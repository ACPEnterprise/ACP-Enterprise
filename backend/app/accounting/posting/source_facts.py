"""Source-linked PostingFacts for governed revenue-cycle accounting."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.errors import (
    AccountingConflict,
    AccountingNotFound,
    AccountingValidation,
)
from app.accounting.models import AccountingSourcePostingReceipt
from app.accounting.posting.contracts import PostingFact, PostingOutcome, PostingReceipt
from app.events.models import BusinessEvent
from app.events.types import EventType
from app.invoicing.models import Invoice, ManualPaymentReceipt

INVOICE_SOURCE_TYPE = "invoice"
MANUAL_PAYMENT_SOURCE_TYPE = "invoice_manual_payment"
INVOICE_COMPONENT_AR = "accounts_receivable_control"
INVOICE_COMPONENT_REVENUE = "sales_revenue"
INVOICE_COMPONENT_TAX = "sales_tax_payable"
PAYMENT_COMPONENT_CLEARING = "payment_clearing"
FACT_SCHEMA_VERSION = "1.0"


def _decimal(value: Any, field: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise AccountingValidation(
            f"Source evidence field {field} is not money"
        ) from error
    if not parsed.is_finite():
        raise AccountingValidation(f"Source evidence field {field} is not finite")
    return parsed.quantize(Decimal("0.01"))


def _digest(value: Any, field: str) -> str:
    digest = str(value or "")
    if len(digest) != 64 or any(
        character not in "0123456789abcdef" for character in digest
    ):
        raise AccountingValidation(
            f"Source evidence field {field} has an invalid digest"
        )
    return digest


def _require_payload_match(payload: dict[str, Any], field: str, expected: Any) -> None:
    if str(payload.get(field)) != str(expected):
        raise AccountingConflict(
            f"Source event {field} does not match the source record"
        )


def invoice_issued_fact(*, invoice: Invoice, event: BusinessEvent) -> PostingFact:
    """Derive an invoice fact exclusively from an issued invoice and its event."""
    if event.event_type != EventType.INVOICE_ISSUED.value:
        raise AccountingValidation("Invoice source event is not invoice.issued")
    if (
        event.company_id != invoice.company_id
        or event.branch_id != invoice.branch_id
        or event.entity_type != "invoice"
        or event.entity_id != invoice.id
    ):
        raise AccountingConflict("Invoice source event is not bound to the invoice")

    payload = event.payload
    _require_payload_match(payload, "invoice_id", invoice.id)
    _require_payload_match(payload, "customer_id", invoice.customer_id)
    _require_payload_match(payload, "currency", invoice.currency)
    _require_payload_match(payload, "subtotal", invoice.subtotal_amount)
    _require_payload_match(payload, "discount", invoice.discount_amount)
    _require_payload_match(payload, "tax", invoice.tax_amount)
    _require_payload_match(payload, "total", invoice.total_amount)
    evidence_digest = _digest(payload.get("calculation_digest"), "calculation_digest")
    if evidence_digest != invoice.calculation_digest:
        raise AccountingConflict(
            "Invoice calculation evidence does not match the invoice"
        )
    if invoice.status in {"draft", "voided", "cancelled"}:
        raise AccountingValidation(
            "Only a non-voided issued invoice can produce a posting fact"
        )

    net_revenue = _decimal(invoice.subtotal_amount, "subtotal") - _decimal(
        invoice.discount_amount, "discount"
    )
    tax = _decimal(invoice.tax_amount, "tax")
    total = _decimal(invoice.total_amount, "total")
    if net_revenue <= 0 or total <= 0 or tax < 0 or net_revenue + tax != total:
        raise AccountingConflict("Invoice amounts do not form a balanced source fact")

    components: dict[str, Decimal] = {
        INVOICE_COMPONENT_AR: total,
        INVOICE_COMPONENT_REVENUE: net_revenue,
    }
    if tax > 0:
        components[INVOICE_COMPONENT_TAX] = tax
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=invoice.company_id,
        branch_id=invoice.branch_id,
        source_event_id=event.id,
        source_type=INVOICE_SOURCE_TYPE,
        source_id=invoice.id,
        event_type=event.event_type,
        effective_date=invoice.issue_date,
        occurred_at=event.occurred_at,
        currency=invoice.currency,
        components=components,
        evidence_digest=evidence_digest,
    )


def manual_payment_fact(
    *, invoice: Invoice, payment: ManualPaymentReceipt, event: BusinessEvent
) -> PostingFact:
    """Derive payment evidence from the receipt and its explicit business event link."""
    if event.event_type != EventType.INVOICE_MANUAL_PAYMENT_RECORDED.value:
        raise AccountingValidation(
            "Payment source event is not invoice.manual_payment_recorded"
        )
    if (
        payment.company_id != invoice.company_id
        or payment.branch_id != invoice.branch_id
        or payment.invoice_id != invoice.id
        or event.company_id != payment.company_id
        or event.branch_id != payment.branch_id
        or event.entity_type != "invoice"
        or event.entity_id != invoice.id
    ):
        raise AccountingConflict("Manual payment evidence is not bound to the invoice")
    if payment.accounting_state != "not_posted":
        raise AccountingConflict(
            "Manual payment is not available for first-time posting"
        )

    payload = event.payload
    _require_payload_match(payload, "invoice_id", invoice.id)
    _require_payload_match(payload, "manual_payment_receipt_id", payment.id)
    _require_payload_match(payload, "manual_payment_amount", payment.amount)
    _require_payload_match(payload, "manual_payment_method", payment.payment_method)
    _require_payload_match(payload, "currency", payment.currency)
    evidence_digest = _digest(
        payload.get("manual_payment_evidence_digest"),
        "manual_payment_evidence_digest",
    )
    if evidence_digest != payment.evidence_digest:
        raise AccountingConflict(
            "Manual payment evidence digest does not match the receipt"
        )
    amount = _decimal(payment.amount, "manual_payment_amount")
    if amount <= 0:
        raise AccountingValidation("Manual payment amount must be positive")
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=payment.company_id,
        branch_id=payment.branch_id,
        source_event_id=event.id,
        source_type=MANUAL_PAYMENT_SOURCE_TYPE,
        source_id=payment.id,
        event_type=event.event_type,
        effective_date=payment.occurred_at.date(),
        occurred_at=event.occurred_at,
        currency=payment.currency,
        components={
            PAYMENT_COMPONENT_CLEARING: amount,
            INVOICE_COMPONENT_AR: amount,
        },
        evidence_digest=evidence_digest,
    )


async def derive_invoice_issued_fact(
    session: AsyncSession, *, company_id: UUID, invoice_id: UUID, source_event_id: UUID
) -> PostingFact:
    invoice = await session.scalar(
        select(Invoice).where(
            Invoice.company_id == company_id, Invoice.id == invoice_id
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id,
            BusinessEvent.id == source_event_id,
        )
    )
    if invoice is None or event is None:
        raise AccountingNotFound("Authoritative invoice source evidence was not found")
    return invoice_issued_fact(invoice=invoice, event=event)


async def derive_manual_payment_fact(
    session: AsyncSession, *, company_id: UUID, payment_id: UUID
) -> PostingFact:
    payment = await session.scalar(
        select(ManualPaymentReceipt).where(
            ManualPaymentReceipt.company_id == company_id,
            ManualPaymentReceipt.id == payment_id,
        )
    )
    if payment is None:
        raise AccountingNotFound(
            "Authoritative manual payment source evidence was not found"
        )
    invoice = await session.scalar(
        select(Invoice).where(
            Invoice.company_id == company_id,
            Invoice.id == payment.invoice_id,
        )
    )
    events = tuple(
        (
            await session.scalars(
                select(BusinessEvent).where(
                    BusinessEvent.company_id == company_id,
                    BusinessEvent.entity_type == "invoice",
                    BusinessEvent.entity_id == payment.invoice_id,
                    BusinessEvent.event_type
                    == EventType.INVOICE_MANUAL_PAYMENT_RECORDED.value,
                )
            )
        ).all()
    )
    matches = tuple(
        event
        for event in events
        if str(event.payload.get("manual_payment_receipt_id")) == str(payment.id)
    )
    if invoice is None or len(matches) != 1:
        raise AccountingConflict(
            "Manual payment requires exactly one authoritative source event"
        )
    return manual_payment_fact(invoice=invoice, payment=payment, event=matches[0])


async def record_posted_source_receipt(
    session: AsyncSession,
    *,
    fact: PostingFact,
    receipt: PostingReceipt,
    recorded_by_user_id: UUID,
) -> AccountingSourcePostingReceipt:
    """Persist a receipt only when the posted journal exactly matches the fact."""
    if receipt.status is not PostingOutcome.POSTED:
        raise AccountingValidation("Only a posted Accounting outcome may be recorded")
    if (
        receipt.company_id != fact.company_id
        or receipt.branch_id != fact.branch_id
        or receipt.source_event_id != fact.source_event_id
        or receipt.source_type != fact.source_type
        or receipt.source_id != fact.source_id
        or receipt.effective_date != fact.effective_date
        or receipt.journal_id is None
        or receipt.journal_version is None
        or receipt.posted_at is None
    ):
        raise AccountingConflict("Posted receipt does not match the source fact")
    async with session.begin():
        existing = await session.scalar(
            select(AccountingSourcePostingReceipt).where(
                AccountingSourcePostingReceipt.company_id == fact.company_id,
                AccountingSourcePostingReceipt.source_identity == fact.source_identity,
            )
        )
        if existing is not None:
            if (
                existing.fact_digest != fact.canonical_digest()
                or existing.journal_id != receipt.journal_id
                or existing.journal_version != receipt.journal_version
            ):
                raise AccountingConflict("Source posting receipt conflicts with replay")
            return existing
        value = AccountingSourcePostingReceipt(
            company_id=fact.company_id,
            branch_id=fact.branch_id,
            source_type=fact.source_type,
            source_id=fact.source_id,
            source_event_id=fact.source_event_id,
            source_identity=fact.source_identity,
            source_digest=fact.evidence_digest,
            fact_digest=fact.canonical_digest(),
            posting_rule_version=receipt.policy_version,
            journal_id=receipt.journal_id,
            journal_version=receipt.journal_version,
            status=receipt.status.value,
            effective_date=fact.effective_date,
            posted_at=receipt.posted_at,
            recorded_by_user_id=recorded_by_user_id,
        )
        session.add(value)
        await session.flush()
        return value
