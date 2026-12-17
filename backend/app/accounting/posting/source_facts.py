"""Source-linked PostingFacts for governed revenue-cycle accounting."""

from __future__ import annotations

import json
from datetime import timezone, tzinfo
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.business_calendar import company_zone
from app.accounting.errors import (
    AccountingConflict,
    AccountingNotFound,
    AccountingValidation,
)
from app.accounting.models import AccountingSourcePostingReceipt, Journal
from app.accounting.posting.contracts import PostingFact, PostingOutcome, PostingReceipt
from app.accounts_payable.models import (
    APPostingReceipt,
    APSubledgerEntry,
    BillLine,
    BillRevision,
    Disbursement,
    DisbursementApplication,
    VendorBill,
    VendorCredit,
)
from app.events.models import BusinessEvent
from app.events.types import EventType
from app.inventory.models import (
    InventoryReservation,
    MaterialIssue,
    ReservationAllocation,
    StockMovement,
)
from app.invoicing.models import Invoice, ManualPaymentReceipt
from app.jobs.models import Job
from app.payments.models import PaymentReceipt, Refund, Settlement
from app.payroll.commission_models import CommissionEarningAuthority
from app.payroll.models import EmployeeCompensationAuthorityVersion
from app.platform.employees.models import Employee
from app.timekeeping.models import JobWorkedIntervalRevision, PayPeriod

INVOICE_SOURCE_TYPE = "invoice"
MANUAL_PAYMENT_SOURCE_TYPE = "invoice_manual_payment"
INVOICE_COMPONENT_AR = "accounts_receivable_control"
INVOICE_COMPONENT_REVENUE = "sales_revenue"
INVOICE_COMPONENT_TAX = "sales_tax_payable"
PAYMENT_COMPONENT_CLEARING = "payment_clearing"
INVENTORY_MATERIAL_ISSUE_SOURCE_TYPE = "inventory_material_issue"
INVENTORY_COMPONENT_ASSET = "inventory_asset"
INVENTORY_COMPONENT_COGS = "inventory_cogs"
COMMISSION_SOURCE_TYPE = "payroll_commission_earning_authority"
COMMISSION_EVENT_TYPE = "payroll.commission_earning_approved"
COMMISSION_ENTITY_TYPE = "payroll_commission_earning_authority"
JOB_LABOR_SOURCE_TYPE = "timekeeping_job_labor"
JOB_LABOR_EVENT_TYPE = "timekeeping.job_work_clock_recorded"
JOB_LABOR_COMPONENT_EXPENSE = "direct_labor_expense"
JOB_LABOR_COMPONENT_LIABILITY = "payroll_liability"
AP_BILL_SOURCE_TYPE = "bill"
AP_BILL_EVENT_TYPE = EventType.ACCOUNTS_PAYABLE_BILL_APPROVED.value
AP_BILL_COMPONENT_CONTROL = "accounts_payable_control"
AP_BILL_MAPPING_COMPONENT_PREFIX = "expense_mapping:"
AP_VENDOR_CREDIT_SOURCE_TYPE = "vendor_credit"
AP_VENDOR_CREDIT_EVENT_TYPE = EventType.ACCOUNTS_PAYABLE_VENDOR_CREDIT_ISSUED.value
AP_DISBURSEMENT_SOURCE_TYPE = "disbursement"
AP_DISBURSEMENT_EVENT_TYPE = EventType.ACCOUNTS_PAYABLE_DISBURSEMENT_APPLIED.value
AP_DISBURSEMENT_COMPONENT_CLEARING = "cash_disbursement_clearing"
AP_BILL_REVERSAL_SOURCE_TYPE = "accounts_payable_bill_reversal"
AP_BILL_REVERSAL_EVENT_TYPE = EventType.ACCOUNTS_PAYABLE_BILL_REVERSED.value
AP_DISBURSEMENT_REVERSAL_SOURCE_TYPE = "accounts_payable_disbursement_reversal"
AP_DISBURSEMENT_REVERSAL_EVENT_TYPE = (
    EventType.ACCOUNTS_PAYABLE_DISBURSEMENT_REVERSED.value
)
COMMISSION_COMPONENT = "commission"
COMMISSION_COMPONENT_LIABILITY = "payroll_liability"
# Descriptive aliases keep the source contract easy to consume without
# duplicating the canonical wire values.
COMMISSION_EARNING_SOURCE_TYPE = COMMISSION_SOURCE_TYPE
COMMISSION_EARNING_APPROVED_EVENT = COMMISSION_EVENT_TYPE
FACT_SCHEMA_VERSION = "1.0"
PAYMENT_CAPTURE_SOURCE_TYPE = "payment_receipt_capture"
PAYMENT_CAPTURE_EVENT_TYPE = EventType.PAYMENT_RECEIPT_CAPTURED.value
PAYMENT_REFUND_SOURCE_TYPE = "payment_refund"
PAYMENT_REFUND_EVENT_TYPE = EventType.PAYMENT_REFUND_SUCCEEDED.value
PAYMENT_SETTLEMENT_SOURCE_TYPE = "payment_settlement"
PAYMENT_SETTLEMENT_EVENT_TYPE = EventType.PAYMENT_SETTLEMENT_RECEIVED.value
PAYMENT_COMPONENT_RECEIPT = "customer_payment_receipt"
PAYMENT_COMPONENT_REFUND = "customer_payment_refund"
PAYMENT_COMPONENT_BANK = "settlement_bank_cash"
PAYMENT_COMPONENT_FEES = "settlement_fees"
PAYMENT_COMPONENT_REFUNDS = "settlement_refunds"
PAYMENT_COMPONENT_DISPUTES = "settlement_disputes"
PAYMENT_COMPONENT_ADJUSTMENT_DEBIT = "settlement_adjustment_debit"
PAYMENT_COMPONENT_ADJUSTMENT_CREDIT = "settlement_adjustment_credit"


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


def _payment_event_match(
    *, event: BusinessEvent, record: Any, event_type: str, entity_type: str
) -> None:
    if event.event_type != event_type:
        raise AccountingValidation("Payment source event has the wrong economic type")
    if (
        event.company_id != record.company_id
        or event.entity_type != entity_type
        or event.entity_id != record.id
        or event.branch_id != getattr(record, "branch_id", None)
    ):
        raise AccountingConflict("Payment source event is outside the source scope")
    _require_payload_match(event.payload, "currency", record.currency)
    _require_payload_match(event.payload, "evidence_digest", record.evidence_digest)


def payment_capture_fact(
    *, receipt: PaymentReceipt, event: BusinessEvent, zone: tzinfo = timezone.utc
) -> PostingFact:
    _payment_event_match(
        event=event,
        record=receipt,
        event_type=PAYMENT_CAPTURE_EVENT_TYPE,
        entity_type="paymentreceipt",
    )
    if receipt.captured_amount <= 0:
        raise AccountingValidation("Captured payment amount must be positive")
    _require_payload_match(event.payload, "amount", receipt.captured_amount)
    amount = _decimal(receipt.captured_amount, "captured_amount")
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=receipt.company_id,
        branch_id=receipt.branch_id,
        source_event_id=event.id,
        source_type=PAYMENT_CAPTURE_SOURCE_TYPE,
        source_id=receipt.id,
        event_type=event.event_type,
        effective_date=receipt.captured_at.astimezone(zone).date(),
        occurred_at=event.occurred_at,
        currency=receipt.currency,
        components={
            PAYMENT_COMPONENT_RECEIPT: amount,
            PAYMENT_COMPONENT_CLEARING: amount,
        },
        evidence_digest=_digest(receipt.evidence_digest, "evidence_digest"),
    )


def payment_refund_fact(
    *, refund: Refund, event: BusinessEvent, zone: tzinfo = timezone.utc
) -> PostingFact:
    _payment_event_match(
        event=event,
        record=refund,
        event_type=PAYMENT_REFUND_EVENT_TYPE,
        entity_type="refund",
    )
    if refund.status != "succeeded" or refund.evidence_digest is None:
        raise AccountingValidation("Only a succeeded refund is an accounting fact")
    _require_payload_match(event.payload, "amount", refund.amount)
    amount = _decimal(refund.amount, "amount")
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=refund.company_id,
        branch_id=refund.branch_id,
        source_event_id=event.id,
        source_type=PAYMENT_REFUND_SOURCE_TYPE,
        source_id=refund.id,
        event_type=event.event_type,
        effective_date=event.occurred_at.astimezone(zone).date(),
        occurred_at=event.occurred_at,
        currency=refund.currency,
        components={
            PAYMENT_COMPONENT_REFUND: amount,
            PAYMENT_COMPONENT_CLEARING: amount,
        },
        evidence_digest=_digest(refund.evidence_digest, "evidence_digest"),
    )


def payment_settlement_fact(
    *, settlement: Settlement, event: BusinessEvent
) -> PostingFact:
    _payment_event_match(
        event=event,
        record=settlement,
        event_type=PAYMENT_SETTLEMENT_EVENT_TYPE,
        entity_type="settlement",
    )
    expected = (
        settlement.gross_amount
        - settlement.refund_amount
        - settlement.dispute_amount
        - settlement.fee_amount
        + settlement.adjustment_amount
    )
    if settlement.status != "received" or expected != settlement.net_amount:
        raise AccountingValidation("Only a balanced received settlement is postable")
    components = {
        PAYMENT_COMPONENT_CLEARING: _decimal(settlement.gross_amount, "gross_amount"),
        PAYMENT_COMPONENT_BANK: _decimal(settlement.net_amount, "net_amount"),
    }
    optional = (
        (PAYMENT_COMPONENT_REFUNDS, settlement.refund_amount),
        (PAYMENT_COMPONENT_DISPUTES, settlement.dispute_amount),
        (PAYMENT_COMPONENT_FEES, settlement.fee_amount),
        (
            PAYMENT_COMPONENT_ADJUSTMENT_DEBIT
            if settlement.adjustment_amount < 0
            else PAYMENT_COMPONENT_ADJUSTMENT_CREDIT,
            abs(settlement.adjustment_amount),
        ),
    )
    components.update(
        (component, _decimal(amount, component))
        for component, amount in optional
        if amount > 0
    )
    if any(amount <= 0 for amount in components.values()):
        raise AccountingValidation("Settlement components must be positive")
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=settlement.company_id,
        branch_id=None,
        source_event_id=event.id,
        source_type=PAYMENT_SETTLEMENT_SOURCE_TYPE,
        source_id=settlement.id,
        event_type=event.event_type,
        effective_date=settlement.settlement_date,
        occurred_at=event.occurred_at,
        currency=settlement.currency,
        components=components,
        evidence_digest=_digest(settlement.evidence_digest, "evidence_digest"),
    )


def _inventory_evidence_digest(
    *,
    issue: MaterialIssue,
    reservation: InventoryReservation,
    allocation: ReservationAllocation,
    movement: StockMovement,
    job: Job,
    event: BusinessEvent,
) -> str:
    """Digest the complete validated inventory-to-job evidence chain.

    Inventory issues do not carry a caller-supplied evidence digest.  The digest
    is therefore derived only after all authoritative records have been checked,
    so a posting cannot be based on a caller-provided amount or an unbound
    inventory movement.
    """
    evidence = {
        "allocation_id": str(allocation.id),
        "allocation_quantity": str(allocation.quantity),
        "branch_id": str(issue.branch_id),
        "company_id": str(issue.company_id),
        "event_id": str(event.id),
        "event_type": event.event_type,
        "issue_id": str(issue.id),
        "issue_quantity": str(issue.quantity),
        "item_id": str(issue.item_id),
        "job_id": str(job.id),
        "location_id": str(issue.location_id),
        "movement_id": str(movement.id),
        "movement_quantity": str(movement.quantity),
        "stocking_unit": issue.stocking_unit,
        "unit_cost": str(movement.unit_cost),
        "currency": movement.currency,
        "valuation_method": movement.valuation_method,
        "reservation_id": str(reservation.id),
    }
    return sha256(
        json.dumps(evidence, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


def approved_bill_fact(
    *,
    bill: VendorBill,
    revision: BillRevision,
    lines: tuple[BillLine, ...],
    entry: APSubledgerEntry,
    event: BusinessEvent,
) -> PostingFact:
    """Derive a payable fact from frozen, approved source-domain evidence."""
    if event.event_type != AP_BILL_EVENT_TYPE:
        raise AccountingValidation(
            "Bill source event is not accounts_payable.bill_approved"
        )
    if (
        event.company_id != bill.company_id
        or event.entity_type != "accounts_payable"
        or event.entity_id != bill.id
        or revision.company_id != bill.company_id
        or revision.bill_id != bill.id
        or entry.company_id != bill.company_id
        or entry.source_id != bill.id
    ):
        raise AccountingConflict("Bill source evidence is not bound to the bill")
    if (
        bill.approved_by_user_id is None
        or event.user_id != bill.approved_by_user_id
        or entry.actor_user_id != bill.approved_by_user_id
    ):
        raise AccountingConflict("Bill approval actors do not match source evidence")
    if bill.status not in {"approved", "posted", "partially_paid", "paid", "credited"}:
        raise AccountingValidation("Only an approved bill can produce a posting fact")
    if revision.revision != bill.current_revision or revision.frozen_at is None:
        raise AccountingConflict("Bill posting requires its frozen current revision")
    if entry.entry_type != "bill" or entry.evidence_digest != revision.canonical_digest:
        raise AccountingConflict("Bill subledger evidence does not match the revision")
    if entry.branch_id != bill.branch_id or entry.currency != bill.currency:
        raise AccountingConflict("Bill subledger scope does not match the bill")
    if entry.effective_date != bill.bill_date or entry.amount != bill.total_amount:
        raise AccountingConflict("Bill subledger economics do not match the bill")
    if event.branch_id not in {None, bill.branch_id}:
        raise AccountingConflict("Bill source event crosses Branch scope")
    payload = event.payload
    _require_payload_match(payload, "bill_id", bill.id)
    _require_payload_match(payload, "amount", bill.total_amount)
    _require_payload_match(payload, "currency", bill.currency)
    if not lines or any(
        line.company_id != bill.company_id
        or line.revision_id != revision.id
        or line.branch_id != bill.branch_id
        for line in lines
    ):
        raise AccountingConflict("Bill lines are incomplete or outside bill scope")

    components: dict[str, Decimal] = {
        AP_BILL_COMPONENT_CONTROL: _decimal(bill.total_amount, "total_amount")
    }
    line_total = Decimal("0.00")
    for line in lines:
        amount = _decimal(line.net_amount, "line_net_amount") + _decimal(
            line.tax_amount, "line_tax_amount"
        )
        if amount <= 0:
            raise AccountingValidation(
                "Every bill line must have a positive posting amount"
            )
        component = f"{AP_BILL_MAPPING_COMPONENT_PREFIX}{line.mapping_id}"
        components[component] = components.get(component, Decimal("0.00")) + amount
        line_total += amount
    if line_total != components[AP_BILL_COMPONENT_CONTROL] or line_total <= 0:
        raise AccountingConflict("Bill lines do not reconcile to the approved total")
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=bill.company_id,
        branch_id=bill.branch_id,
        source_event_id=event.id,
        source_type=AP_BILL_SOURCE_TYPE,
        source_id=bill.id,
        event_type=event.event_type,
        effective_date=bill.bill_date,
        occurred_at=event.occurred_at,
        currency=bill.currency,
        components=components,
        evidence_digest=revision.canonical_digest,
    )


def vendor_credit_fact(
    *, credit: VendorCredit, entry: APSubledgerEntry, event: BusinessEvent
) -> PostingFact:
    if event.event_type != AP_VENDOR_CREDIT_EVENT_TYPE:
        raise AccountingValidation(
            "Credit source event is not accounts_payable.vendor_credit_issued"
        )
    if (
        event.company_id != credit.company_id
        or event.entity_type != "accounts_payable"
        or event.entity_id != credit.id
        or event.user_id != credit.created_by_user_id
        or entry.company_id != credit.company_id
        or entry.source_id != credit.id
        or entry.actor_user_id != credit.created_by_user_id
    ):
        raise AccountingConflict("Vendor credit evidence is not bound to the credit")
    if (
        entry.entry_type != "credit"
        or entry.currency != credit.currency
        or entry.effective_date != credit.credit_date
        or entry.amount != -credit.amount
        or entry.evidence_digest != credit.source_digest
    ):
        raise AccountingConflict("Vendor credit subledger evidence is contradictory")
    _require_payload_match(event.payload, "credit_id", credit.id)
    _require_payload_match(event.payload, "amount", credit.amount)
    amount = _decimal(credit.amount, "credit_amount")
    if amount <= 0:
        raise AccountingValidation("Vendor credit amount must be positive")
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=credit.company_id,
        branch_id=None,
        source_event_id=event.id,
        source_type=AP_VENDOR_CREDIT_SOURCE_TYPE,
        source_id=credit.id,
        event_type=event.event_type,
        effective_date=credit.credit_date,
        occurred_at=event.occurred_at,
        currency=credit.currency,
        components={
            AP_BILL_COMPONENT_CONTROL: amount,
            f"{AP_BILL_MAPPING_COMPONENT_PREFIX}{credit.mapping_id}": amount,
        },
        evidence_digest=credit.source_digest,
    )


def disbursement_application_fact(
    *,
    application: DisbursementApplication,
    disbursement: Disbursement,
    bill: VendorBill,
    entry: APSubledgerEntry,
    event: BusinessEvent,
) -> PostingFact:
    if event.event_type != AP_DISBURSEMENT_EVENT_TYPE:
        raise AccountingValidation(
            "Disbursement source event is not accounts_payable.disbursement_applied"
        )
    if (
        application.company_id != disbursement.company_id
        or application.company_id != bill.company_id
        or application.disbursement_id != disbursement.id
        or application.bill_id != bill.id
        or disbursement.vendor_id != bill.vendor_id
        or disbursement.currency != bill.currency
    ):
        raise AccountingConflict("Disbursement application crosses source boundaries")
    if (
        event.company_id != application.company_id
        or event.entity_type != "accounts_payable"
        or event.entity_id != application.id
        or event.user_id != application.actor_user_id
        or entry.company_id != application.company_id
        or entry.source_id != application.id
        or entry.actor_user_id != application.actor_user_id
    ):
        raise AccountingConflict(
            "Disbursement evidence is not bound to the application"
        )
    if (
        application.status != "applied"
        or entry.entry_type != "disbursement"
        or entry.branch_id != bill.branch_id
        or entry.currency != bill.currency
        or entry.effective_date != disbursement.effective_date
        or entry.amount != -application.amount
        or entry.evidence_digest != disbursement.evidence_digest
    ):
        raise AccountingConflict("Disbursement subledger evidence is contradictory")
    payload = event.payload
    _require_payload_match(payload, "disbursement_application_id", application.id)
    _require_payload_match(payload, "disbursement_id", disbursement.id)
    _require_payload_match(payload, "bill_id", bill.id)
    _require_payload_match(payload, "amount", application.amount)
    _require_payload_match(payload, "currency", bill.currency)
    amount = _decimal(application.amount, "disbursement_amount")
    if amount <= 0:
        raise AccountingValidation("Disbursement application amount must be positive")
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=application.company_id,
        branch_id=bill.branch_id,
        source_event_id=event.id,
        source_type=AP_DISBURSEMENT_SOURCE_TYPE,
        source_id=application.id,
        event_type=event.event_type,
        effective_date=disbursement.effective_date,
        occurred_at=event.occurred_at,
        currency=bill.currency,
        components={
            AP_BILL_COMPONENT_CONTROL: amount,
            AP_DISBURSEMENT_COMPONENT_CLEARING: amount,
        },
        evidence_digest=disbursement.evidence_digest,
    )


def bill_reversal_fact(
    *,
    bill: VendorBill,
    revision: BillRevision,
    lines: tuple[BillLine, ...],
    entry: APSubledgerEntry,
    original_receipt: APPostingReceipt,
    event: BusinessEvent,
) -> PostingFact:
    if event.event_type != AP_BILL_REVERSAL_EVENT_TYPE:
        raise AccountingValidation("Bill reversal has the wrong economic event")
    if (
        bill.status != "reversed"
        or bill.accounting_status != "reversed"
        or bill.open_amount != 0
        or event.company_id != bill.company_id
        or event.entity_type != "accounts_payable"
        or event.entity_id != bill.id
        or entry.company_id != bill.company_id
        or entry.source_id != bill.id
        or entry.entry_type != "bill_reversal"
        or entry.branch_id != bill.branch_id
        or entry.currency != bill.currency
        or entry.amount != -bill.total_amount
        or entry.actor_user_id != event.user_id
    ):
        raise AccountingConflict("Bill reversal evidence is contradictory")
    if (
        original_receipt.company_id != bill.company_id
        or original_receipt.source_type != AP_BILL_SOURCE_TYPE
        or original_receipt.source_id != bill.id
        or original_receipt.status != "posted"
        or original_receipt.journal_id is None
        or original_receipt.journal_version is None
    ):
        raise AccountingConflict("Bill reversal requires the posted original bill")
    _require_payload_match(event.payload, "bill_id", bill.id)
    _require_payload_match(event.payload, "reason_digest", entry.evidence_digest)
    components: dict[str, Decimal] = {
        AP_BILL_COMPONENT_CONTROL: _decimal(bill.total_amount, "total_amount")
    }
    line_total = Decimal("0.00")
    for line in lines:
        if (
            line.company_id != bill.company_id
            or line.revision_id != revision.id
            or line.branch_id != bill.branch_id
        ):
            raise AccountingConflict("Bill reversal line scope is contradictory")
        amount = _decimal(line.net_amount, "line_net_amount") + _decimal(
            line.tax_amount, "line_tax_amount"
        )
        component = f"{AP_BILL_MAPPING_COMPONENT_PREFIX}{line.mapping_id}"
        components[component] = components.get(component, Decimal("0.00")) + amount
        line_total += amount
    if line_total != bill.total_amount or line_total <= 0:
        raise AccountingConflict("Bill reversal lines do not reconcile")
    evidence_digest = sha256(
        json.dumps(
            {
                "bill_revision_digest": revision.canonical_digest,
                "reason_digest": entry.evidence_digest,
                "original_journal_id": str(original_receipt.journal_id),
                "original_journal_version": original_receipt.journal_version,
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=bill.company_id,
        branch_id=bill.branch_id,
        source_event_id=event.id,
        source_type=AP_BILL_REVERSAL_SOURCE_TYPE,
        source_id=bill.id,
        event_type=event.event_type,
        effective_date=entry.effective_date,
        occurred_at=event.occurred_at,
        currency=bill.currency,
        components=components,
        evidence_digest=evidence_digest,
    )


def disbursement_reversal_fact(
    *,
    disbursement: Disbursement,
    applications: tuple[DisbursementApplication, ...],
    entry: APSubledgerEntry,
    original_receipts: tuple[APPostingReceipt, ...],
    event: BusinessEvent,
) -> PostingFact:
    if event.event_type != AP_DISBURSEMENT_REVERSAL_EVENT_TYPE:
        raise AccountingValidation("Disbursement reversal has the wrong economic event")
    if (
        disbursement.status != "reversed"
        or disbursement.available_amount != 0
        or event.company_id != disbursement.company_id
        or event.entity_type != "accounts_payable"
        or event.entity_id != disbursement.id
        or entry.company_id != disbursement.company_id
        or entry.source_id != disbursement.id
        or entry.entry_type != "disbursement_reversal"
        or entry.branch_id != disbursement.branch_id
        or entry.currency != disbursement.currency
        or entry.actor_user_id != event.user_id
    ):
        raise AccountingConflict("Disbursement reversal evidence is contradictory")
    _require_payload_match(event.payload, "disbursement_id", disbursement.id)
    _require_payload_match(event.payload, "reason_digest", entry.evidence_digest)
    applied = sum(
        (_decimal(row.amount, "application_amount") for row in applications),
        Decimal("0.00"),
    )
    if (
        not applications
        or any(
            row.company_id != disbursement.company_id
            or row.disbursement_id != disbursement.id
            or row.status != "reversed"
            for row in applications
        )
        or applied <= 0
        or entry.amount != applied
    ):
        raise AccountingConflict("Disbursement reversal applications do not reconcile")
    receipts = {row.source_id: row for row in original_receipts}
    if (
        len(original_receipts) != len(applications)
        or set(receipts) != {row.id for row in applications}
        or any(
            row.company_id != disbursement.company_id
            or row.source_type != AP_DISBURSEMENT_SOURCE_TYPE
            or row.status != "posted"
            or row.journal_id is None
            or row.journal_version is None
            for row in original_receipts
        )
    ):
        raise AccountingConflict("Every reversed application requires a posted receipt")
    evidence_digest = sha256(
        json.dumps(
            {
                "reason_digest": entry.evidence_digest,
                "disbursement_evidence_digest": disbursement.evidence_digest,
                "applications": [
                    {
                        "id": str(row.id),
                        "amount": str(_decimal(row.amount, "application_amount")),
                        "journal_id": str(receipts[row.id].journal_id),
                        "journal_version": receipts[row.id].journal_version,
                    }
                    for row in sorted(applications, key=lambda value: str(value.id))
                ],
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=disbursement.company_id,
        branch_id=disbursement.branch_id,
        source_event_id=event.id,
        source_type=AP_DISBURSEMENT_REVERSAL_SOURCE_TYPE,
        source_id=disbursement.id,
        event_type=event.event_type,
        effective_date=entry.effective_date,
        occurred_at=event.occurred_at,
        currency=disbursement.currency,
        components={
            AP_BILL_COMPONENT_CONTROL: applied,
            AP_DISBURSEMENT_COMPONENT_CLEARING: applied,
        },
        evidence_digest=evidence_digest,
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
    *,
    invoice: Invoice,
    payment: ManualPaymentReceipt,
    event: BusinessEvent,
    zone: tzinfo = timezone.utc,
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
        effective_date=payment.occurred_at.astimezone(zone).date(),
        occurred_at=event.occurred_at,
        currency=payment.currency,
        components={
            PAYMENT_COMPONENT_CLEARING: amount,
            INVOICE_COMPONENT_AR: amount,
        },
        evidence_digest=evidence_digest,
    )


def material_issue_fact(
    *,
    issue: MaterialIssue,
    reservation: InventoryReservation,
    allocation: ReservationAllocation,
    movement: StockMovement,
    job: Job,
    event: BusinessEvent,
) -> PostingFact:
    """Derive COGS from a tenant-bound, job-bound material issue.

    The amount is calculated exclusively from the authoritative stock movement
    valuation and issued quantity.  Every related record must agree on company,
    branch, item, location, job, quantity, and source event; absent valuation is
    a hard failure and is never replaced with zero.
    """
    if event.event_type != EventType.INVENTORY_MATERIAL_ISSUED.value:
        raise AccountingValidation(
            "Inventory source event is not inventory.material_issued"
        )
    if issue.issue_type != "issue":
        raise AccountingValidation("Only an original material issue can produce COGS")
    if issue.external_reference_type != "job" or issue.external_reference_id is None:
        raise AccountingValidation("Material issue is not bound to a Job")
    if issue.quantity <= 0 or allocation.quantity <= 0 or movement.quantity <= 0:
        raise AccountingValidation("Material issue quantities must be positive")

    company_id = issue.company_id
    branch_id = issue.branch_id
    if (
        event.company_id != company_id
        or reservation.company_id != company_id
        or allocation.company_id != company_id
        or movement.company_id != company_id
        or job.company_id != company_id
    ):
        raise AccountingConflict("Inventory source evidence crosses company boundaries")
    if (
        event.branch_id != branch_id
        or reservation.branch_id != branch_id
        or allocation.branch_id != branch_id
        or movement.branch_id != branch_id
        or job.branch_id != branch_id
    ):
        raise AccountingConflict("Inventory source evidence crosses branch boundaries")
    if event.entity_type != "inventory_material_issue" or event.entity_id != issue.id:
        raise AccountingConflict("Inventory source event is not bound to the issue")
    if issue.external_reference_id != job.id:
        raise AccountingConflict("Material issue is not bound to the source Job")
    if reservation.id != issue.reservation_id:
        raise AccountingConflict("Material issue reservation does not match the issue")
    if (
        reservation.demand_type != "job"
        or reservation.demand_id != job.id
        or reservation.item_id != issue.item_id
        or reservation.location_id != issue.location_id
    ):
        raise AccountingConflict("Reservation is not bound to the source Job and item")
    if (
        allocation.id != issue.allocation_id
        or allocation.reservation_id != reservation.id
        or allocation.item_id != issue.item_id
        or allocation.location_id != issue.location_id
        or allocation.quantity != issue.quantity
    ):
        raise AccountingConflict("Material allocation is not bound to the issue")
    if reservation.issued_quantity < issue.quantity:
        raise AccountingConflict("Reservation issued quantity is below the issue")
    if (
        movement.id != issue.movement_id
        or movement.movement_type != "material_issue"
        or movement.item_id != issue.item_id
        or movement.source_location_id != issue.location_id
        or movement.destination_location_id is not None
        or movement.quantity != issue.quantity
        or movement.stocking_unit != issue.stocking_unit
        or movement.provenance_type != "material_issue"
        or movement.provenance_id != issue.id
    ):
        raise AccountingConflict("Stock movement is not bound to the material issue")

    if movement.unit_cost is None or movement.currency is None:
        raise AccountingValidation("Material issue valuation is incomplete")
    if movement.valuation_method is None or not movement.valuation_method.strip():
        raise AccountingValidation("Material issue valuation method is missing")
    if movement.currency != movement.currency.upper() or len(movement.currency) != 3:
        raise AccountingValidation("Material issue currency is invalid")
    unit_cost = _decimal(movement.unit_cost, "unit_cost")
    quantity = _decimal(issue.quantity, "quantity")
    if unit_cost <= 0:
        raise AccountingValidation("Material issue unit cost must be positive")
    amount = (unit_cost * quantity).quantize(Decimal("0.01"))
    if amount <= 0:
        raise AccountingValidation("Material issue valuation must be positive")

    payload = event.payload
    _require_payload_match(payload, "job_id", job.id)
    _require_payload_match(payload, "item_id", issue.item_id)
    _require_payload_match(payload, "location_id", issue.location_id)
    _require_payload_match(payload, "quantity", issue.quantity)
    _require_payload_match(payload, "unit", issue.stocking_unit)
    _require_payload_match(payload, "movement_id", movement.id)
    if event.occurred_at < issue.occurred_at:
        raise AccountingConflict("Inventory source event predates the material issue")

    evidence_digest = _inventory_evidence_digest(
        issue=issue,
        reservation=reservation,
        allocation=allocation,
        movement=movement,
        job=job,
        event=event,
    )
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=company_id,
        branch_id=branch_id,
        source_event_id=event.id,
        source_type=INVENTORY_MATERIAL_ISSUE_SOURCE_TYPE,
        source_id=issue.id,
        event_type=event.event_type,
        effective_date=issue.occurred_at.date(),
        occurred_at=event.occurred_at,
        currency=movement.currency,
        components={
            INVENTORY_COMPONENT_COGS: amount,
            INVENTORY_COMPONENT_ASSET: amount,
        },
        evidence_digest=evidence_digest,
    )


def commission_earning_fact(
    *,
    commission: CommissionEarningAuthority,
    job: Job,
    employee: Employee,
    pay_period: PayPeriod,
    event: BusinessEvent,
) -> PostingFact:
    """Derive a commission posting fact from approved, tenant-bound evidence.

    Commission amounts are authoritative only after the earning authority is
    approved and its approval event binds the job, employee, and pay period.
    No caller-supplied amount or missing valuation is substituted here.
    """
    if event.event_type != COMMISSION_EVENT_TYPE:
        raise AccountingValidation(
            "Commission source event is not payroll.commission_earning_approved"
        )
    if commission.status != "approved":
        raise AccountingValidation(
            "Only an approved commission earning can produce a posting fact"
        )
    company_id = commission.company_id
    branch_id = commission.branch_id
    if (
        event.company_id != company_id
        or job.company_id != company_id
        or employee.company_id != company_id
        or pay_period.company_id != company_id
    ):
        raise AccountingConflict(
            "Commission source evidence crosses company boundaries"
        )
    if (
        event.branch_id != branch_id
        or job.branch_id != branch_id
        or (
            employee.home_branch_id is not None and employee.home_branch_id != branch_id
        )
    ):
        raise AccountingConflict("Commission source evidence crosses branch boundaries")
    if event.entity_type != COMMISSION_ENTITY_TYPE or event.entity_id != commission.id:
        raise AccountingConflict("Commission source event is not bound to the earning")
    if job.id != commission.job_id:
        raise AccountingConflict("Commission earning is not bound to the source Job")
    if employee.id != commission.employee_id:
        raise AccountingConflict(
            "Commission earning is not bound to the source Employee"
        )
    if pay_period.id != commission.pay_period_id:
        raise AccountingConflict(
            "Commission earning is not bound to the source pay period"
        )
    if job.status != "completed":
        raise AccountingValidation(
            "Only a completed Job can produce a commission posting fact"
        )
    if pay_period.period_end < pay_period.period_start:
        raise AccountingValidation("Commission pay period dates are invalid")
    if (
        pay_period.processing_date < pay_period.period_end
        or pay_period.payday < pay_period.processing_date
    ):
        raise AccountingValidation("Commission pay period processing dates are invalid")

    amount = _decimal(commission.amount, "commission_amount")
    if amount <= 0:
        raise AccountingValidation("Commission amount must be positive")
    if (
        not commission.currency
        or commission.currency != commission.currency.upper()
        or len(commission.currency) != 3
    ):
        raise AccountingValidation("Commission currency is invalid")
    if not commission.policy_version.strip():
        raise AccountingValidation("Commission policy version is missing")
    evidence_digest = _digest(commission.evidence_digest, "evidence_digest")
    _digest(commission.request_digest, "request_digest")

    payload = event.payload
    _require_payload_match(payload, "commission_id", commission.id)
    _require_payload_match(payload, "job_id", job.id)
    _require_payload_match(payload, "employee_id", employee.id)
    _require_payload_match(payload, "pay_period_id", pay_period.id)
    _require_payload_match(payload, "amount", commission.amount)
    _require_payload_match(payload, "currency", commission.currency)
    _require_payload_match(payload, "policy_version", commission.policy_version)
    _require_payload_match(payload, "evidence_digest", commission.evidence_digest)
    _require_payload_match(payload, "request_digest", commission.request_digest)
    _require_payload_match(payload, "status", commission.status)

    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=company_id,
        branch_id=branch_id,
        source_event_id=event.id,
        source_type=COMMISSION_SOURCE_TYPE,
        source_id=commission.id,
        event_type=event.event_type,
        effective_date=pay_period.period_end,
        occurred_at=event.occurred_at,
        currency=commission.currency,
        components={
            COMMISSION_COMPONENT: amount,
            COMMISSION_COMPONENT_LIABILITY: amount,
        },
        evidence_digest=evidence_digest,
    )


def job_labor_fact(
    *,
    interval: JobWorkedIntervalRevision,
    job: Job,
    employee: Employee,
    compensation: Any,
    event: BusinessEvent,
) -> PostingFact:
    """Derive direct labor from an authoritative, completed job interval.

    The interval and approved hourly authority are the only valuation inputs.
    Missing or non-hourly compensation is rejected rather than treated as zero.
    """
    if event.event_type != JOB_LABOR_EVENT_TYPE:
        raise AccountingValidation("Job labor source event is not a stopped job clock")
    if (
        interval.company_id != job.company_id
        or interval.company_id != employee.company_id
        or event.company_id != interval.company_id
        or interval.branch_id != job.branch_id
        or event.branch_id != interval.branch_id
        or interval.job_id != job.id
        or interval.employee_id != employee.id
    ):
        raise AccountingConflict("Job labor evidence is not tenant- and job-bound")
    if interval.validity != "valid" or interval.confidence != "authoritative":
        raise AccountingValidation(
            "Only authoritative valid job intervals can be posted"
        )
    if interval.correction_state == "superseded":
        raise AccountingValidation("Superseded job interval cannot be posted")
    if (
        compensation.company_id != interval.company_id
        or compensation.employee_id != employee.id
    ):
        raise AccountingConflict(
            "Compensation authority is not bound to the job employee"
        )
    if compensation.lifecycle != "approved":
        raise AccountingValidation(
            "Approved compensation authority is required for job labor"
        )
    if compensation.effective_start > interval.start_at.date() or (
        compensation.effective_end is not None
        and interval.start_at.date() >= compensation.effective_end
    ):
        raise AccountingValidation(
            "No effective compensation authority covers job labor"
        )
    labor_rate_basis = "hourly_rate"
    if compensation.compensation_type == "hourly":
        hourly_rate = _decimal(compensation.hourly_rate, "hourly_rate")
    else:
        labor_component = next(
            (
                item
                for item in (compensation.recurring_components or [])
                if isinstance(item, dict)
                and item.get("kind") == "job_labor_hourly_equivalent"
            ),
            None,
        )
        if not isinstance(labor_component, dict):
            raise AccountingValidation(
                "Salaried job labor requires an evidence-bound hourly equivalent"
            )
        if not labor_component.get("evidence_digest"):
            raise AccountingValidation(
                "Salaried job labor equivalent must include evidence digest"
            )
        hourly_rate = _decimal(
            labor_component.get("hourly_rate"), "job_labor_hourly_equivalent"
        )
        labor_rate_basis = "job_labor_hourly_equivalent"
    if hourly_rate <= 0:
        raise AccountingValidation("Hourly compensation authority must be positive")
    payload = event.payload
    _require_payload_match(payload, "employee_id", employee.id)
    _require_payload_match(payload, "job_id", job.id)
    if str(payload.get("kind")) != "stop":
        raise AccountingValidation("Job labor source event must be the stop event")
    # The immutable timekeeping event is the interval lineage identity.  The
    # BusinessEvent used by the accounting seam is a separate envelope whose
    # entity_id points at that timekeeping event.
    if str(event.entity_id) not in {str(value) for value in interval.source_event_ids}:
        raise AccountingConflict(
            "Job labor source event is not in the interval lineage"
        )
    hours = (Decimal(interval.duration_seconds) / Decimal(3600)).quantize(
        Decimal("0.0001")
    )
    amount = (hours * hourly_rate).quantize(Decimal("0.01"))
    if amount <= 0:
        raise AccountingValidation("Job labor valuation must be positive")
    evidence_document = {
        "company_id": str(interval.company_id),
        "employee_id": str(interval.employee_id),
        "event_id": str(event.id),
        "hourly_rate": str(hourly_rate),
        "labor_rate_basis": labor_rate_basis,
        "labor_rate_evidence_digest": (
            next(
                (
                    str(item.get("evidence_digest"))
                    for item in (compensation.recurring_components or [])
                    if isinstance(item, dict)
                    and item.get("kind") == "job_labor_hourly_equivalent"
                ),
                None,
            )
            if labor_rate_basis == "job_labor_hourly_equivalent"
            else None
        ),
        "interval_id": str(interval.id),
        "job_id": str(interval.job_id),
        "duration_seconds": interval.duration_seconds,
        "compensation_authority_id": str(compensation.id),
    }
    evidence_digest = sha256(
        json.dumps(evidence_document, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=interval.company_id,
        branch_id=interval.branch_id,
        source_event_id=event.id,
        source_type=JOB_LABOR_SOURCE_TYPE,
        source_id=interval.id,
        event_type=event.event_type,
        effective_date=interval.stop_at.date(),
        occurred_at=event.occurred_at,
        currency="USD",
        components={
            JOB_LABOR_COMPONENT_EXPENSE: amount,
            JOB_LABOR_COMPONENT_LIABILITY: amount,
        },
        evidence_digest=evidence_digest,
    )


# Public contract name used by source-posting callers; retain the descriptive
# implementation name for callers that already use the commission-earning term.
commission_fact = commission_earning_fact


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


async def _unique_ap_entry(
    session: AsyncSession, company_id: UUID, entry_type: str, source_id: UUID
) -> APSubledgerEntry | None:
    # A matching digest on one row cannot excuse contradictory duplicate evidence.
    entries = (
        await session.scalars(
            select(APSubledgerEntry)
            .where(
                APSubledgerEntry.company_id == company_id,
                APSubledgerEntry.entry_type == entry_type,
                APSubledgerEntry.source_id == source_id,
            )
            .limit(2)
        )
    ).all()
    if len(entries) > 1:
        raise AccountingConflict("Multiple AP subledger entries for one posting source")
    return entries[0] if entries else None


async def derive_approved_bill_fact(
    session: AsyncSession, *, company_id: UUID, bill_id: UUID, source_event_id: UUID
) -> PostingFact:
    bill = await session.scalar(
        select(VendorBill).where(
            VendorBill.company_id == company_id, VendorBill.id == bill_id
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id, BusinessEvent.id == source_event_id
        )
    )
    if bill is None or event is None:
        raise AccountingNotFound(
            "Authoritative approved bill source evidence was not found"
        )
    revision = await session.scalar(
        select(BillRevision).where(
            BillRevision.company_id == company_id,
            BillRevision.bill_id == bill.id,
            BillRevision.revision == bill.current_revision,
        )
    )
    if revision is None:
        raise AccountingNotFound("Authoritative frozen bill revision was not found")
    lines = tuple(
        (
            await session.scalars(
                select(BillLine)
                .where(
                    BillLine.company_id == company_id,
                    BillLine.revision_id == revision.id,
                )
                .order_by(BillLine.position, BillLine.id)
            )
        ).all()
    )
    entry = await _unique_ap_entry(session, company_id, "bill", bill.id)
    if entry is None:
        raise AccountingNotFound("Authoritative bill subledger evidence was not found")
    return approved_bill_fact(
        bill=bill, revision=revision, lines=lines, entry=entry, event=event
    )


async def derive_vendor_credit_fact(
    session: AsyncSession, *, company_id: UUID, credit_id: UUID, source_event_id: UUID
) -> PostingFact:
    credit = await session.scalar(
        select(VendorCredit).where(
            VendorCredit.company_id == company_id, VendorCredit.id == credit_id
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id, BusinessEvent.id == source_event_id
        )
    )
    entry = await _unique_ap_entry(session, company_id, "credit", credit_id)
    if credit is None or event is None or entry is None:
        raise AccountingNotFound("Authoritative vendor credit evidence was not found")
    return vendor_credit_fact(credit=credit, entry=entry, event=event)


async def derive_disbursement_application_fact(
    session: AsyncSession,
    *,
    company_id: UUID,
    application_id: UUID,
    source_event_id: UUID,
) -> PostingFact:
    application = await session.scalar(
        select(DisbursementApplication).where(
            DisbursementApplication.company_id == company_id,
            DisbursementApplication.id == application_id,
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id, BusinessEvent.id == source_event_id
        )
    )
    entry = await _unique_ap_entry(session, company_id, "disbursement", application_id)
    if application is None or event is None or entry is None:
        raise AccountingNotFound("Authoritative disbursement application was not found")
    disbursement = await session.scalar(
        select(Disbursement).where(
            Disbursement.company_id == company_id,
            Disbursement.id == application.disbursement_id,
        )
    )
    bill = await session.scalar(
        select(VendorBill).where(
            VendorBill.company_id == company_id, VendorBill.id == application.bill_id
        )
    )
    if disbursement is None or bill is None:
        raise AccountingNotFound("Disbursement source relationships were not found")
    return disbursement_application_fact(
        application=application,
        disbursement=disbursement,
        bill=bill,
        entry=entry,
        event=event,
    )


async def derive_bill_reversal_fact(
    session: AsyncSession, *, company_id: UUID, bill_id: UUID, source_event_id: UUID
) -> PostingFact:
    bill = await session.scalar(
        select(VendorBill).where(
            VendorBill.company_id == company_id, VendorBill.id == bill_id
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id, BusinessEvent.id == source_event_id
        )
    )
    if bill is None or event is None:
        raise AccountingNotFound("Authoritative bill reversal was not found")
    revision = await session.scalar(
        select(BillRevision).where(
            BillRevision.company_id == company_id,
            BillRevision.bill_id == bill.id,
            BillRevision.revision == bill.current_revision,
        )
    )
    lines = (
        tuple(
            (
                await session.scalars(
                    select(BillLine)
                    .where(
                        BillLine.company_id == company_id,
                        BillLine.revision_id == revision.id,
                    )
                    .order_by(BillLine.position, BillLine.id)
                )
            ).all()
        )
        if revision is not None
        else ()
    )
    entry = await _unique_ap_entry(session, company_id, "bill_reversal", bill.id)
    receipt = await session.scalar(
        select(APPostingReceipt).where(
            APPostingReceipt.company_id == company_id,
            APPostingReceipt.source_type == AP_BILL_SOURCE_TYPE,
            APPostingReceipt.source_id == bill.id,
            APPostingReceipt.status == "posted",
        )
    )
    if revision is None or entry is None or receipt is None:
        raise AccountingNotFound("Bill reversal lacks posted original evidence")
    return bill_reversal_fact(
        bill=bill,
        revision=revision,
        lines=lines,
        entry=entry,
        original_receipt=receipt,
        event=event,
    )


async def derive_disbursement_reversal_fact(
    session: AsyncSession,
    *,
    company_id: UUID,
    disbursement_id: UUID,
    source_event_id: UUID,
) -> PostingFact:
    disbursement = await session.scalar(
        select(Disbursement).where(
            Disbursement.company_id == company_id, Disbursement.id == disbursement_id
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id, BusinessEvent.id == source_event_id
        )
    )
    entry = await _unique_ap_entry(session, company_id, "disbursement_reversal", disbursement_id)
    if disbursement is None or event is None or entry is None:
        raise AccountingNotFound("Authoritative disbursement reversal was not found")
    applications = tuple(
        (
            await session.scalars(
                select(DisbursementApplication)
                .where(
                    DisbursementApplication.company_id == company_id,
                    DisbursementApplication.disbursement_id == disbursement_id,
                )
                .order_by(DisbursementApplication.id)
            )
        ).all()
    )
    application_ids = tuple(row.id for row in applications)
    receipts = (
        tuple(
            (
                await session.scalars(
                    select(APPostingReceipt)
                    .where(
                        APPostingReceipt.company_id == company_id,
                        APPostingReceipt.source_type == AP_DISBURSEMENT_SOURCE_TYPE,
                        APPostingReceipt.source_id.in_(application_ids),
                        APPostingReceipt.status == "posted",
                    )
                    .order_by(APPostingReceipt.source_id)
                )
            ).all()
        )
        if application_ids
        else ()
    )
    return disbursement_reversal_fact(
        disbursement=disbursement,
        applications=applications,
        entry=entry,
        original_receipts=receipts,
        event=event,
    )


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
    return manual_payment_fact(
        invoice=invoice,
        payment=payment,
        event=matches[0],
        zone=await company_zone(session, company_id),
    )


async def derive_material_issue_fact(
    session: AsyncSession, *, company_id: UUID, issue_id: UUID, source_event_id: UUID
) -> PostingFact:
    """Load and validate the complete authoritative material-issue chain."""
    issue = await session.scalar(
        select(MaterialIssue).where(
            MaterialIssue.company_id == company_id,
            MaterialIssue.id == issue_id,
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id,
            BusinessEvent.id == source_event_id,
        )
    )
    if issue is None or event is None:
        raise AccountingNotFound(
            "Authoritative material issue source evidence was not found"
        )
    if issue.external_reference_id is None:
        raise AccountingValidation("Material issue has no authoritative Job binding")
    reservation = await session.scalar(
        select(InventoryReservation).where(
            InventoryReservation.company_id == company_id,
            InventoryReservation.branch_id == issue.branch_id,
            InventoryReservation.id == issue.reservation_id,
        )
    )
    allocation = await session.scalar(
        select(ReservationAllocation).where(
            ReservationAllocation.company_id == company_id,
            ReservationAllocation.branch_id == issue.branch_id,
            ReservationAllocation.id == issue.allocation_id,
        )
    )
    movement = await session.scalar(
        select(StockMovement).where(
            StockMovement.company_id == company_id,
            StockMovement.branch_id == issue.branch_id,
            StockMovement.id == issue.movement_id,
        )
    )
    job = await session.scalar(
        select(Job).where(
            Job.company_id == company_id,
            Job.branch_id == issue.branch_id,
            Job.id == issue.external_reference_id,
        )
    )
    if any(value is None for value in (reservation, allocation, movement, job)):
        raise AccountingNotFound(
            "Material issue source chain is incomplete or outside the tenant"
        )
    assert reservation is not None
    assert allocation is not None
    assert movement is not None
    assert job is not None
    return material_issue_fact(
        issue=issue,
        reservation=reservation,
        allocation=allocation,
        movement=movement,
        job=job,
        event=event,
    )


async def derive_commission_earning_fact(
    session: AsyncSession,
    *,
    company_id: UUID,
    commission_id: UUID,
    source_event_id: UUID,
) -> PostingFact:
    """Load and validate the complete authoritative commission evidence chain."""
    commission = await session.scalar(
        select(CommissionEarningAuthority).where(
            CommissionEarningAuthority.company_id == company_id,
            CommissionEarningAuthority.id == commission_id,
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id,
            BusinessEvent.id == source_event_id,
        )
    )
    if commission is None or event is None:
        raise AccountingNotFound(
            "Authoritative commission source evidence was not found"
        )
    job = await session.scalar(
        select(Job).where(
            Job.company_id == company_id,
            Job.branch_id == commission.branch_id,
            Job.id == commission.job_id,
        )
    )
    employee = await session.scalar(
        select(Employee).where(
            Employee.company_id == company_id,
            Employee.id == commission.employee_id,
        )
    )
    pay_period = await session.scalar(
        select(PayPeriod).where(
            PayPeriod.company_id == company_id,
            PayPeriod.id == commission.pay_period_id,
        )
    )
    if any(value is None for value in (job, employee, pay_period)):
        raise AccountingNotFound(
            "Commission source chain is incomplete or outside the tenant"
        )
    assert job is not None
    assert employee is not None
    assert pay_period is not None
    return commission_earning_fact(
        commission=commission,
        job=job,
        employee=employee,
        pay_period=pay_period,
        event=event,
    )


async def derive_job_labor_fact(
    session: AsyncSession,
    *,
    company_id: UUID,
    interval_id: UUID,
    source_event_id: UUID,
) -> PostingFact:
    """Load the tenant-bound interval, stop event, job, employee and rate authority."""
    interval = await session.scalar(
        select(JobWorkedIntervalRevision).where(
            JobWorkedIntervalRevision.company_id == company_id,
            JobWorkedIntervalRevision.interval_id == interval_id,
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id,
            BusinessEvent.id == source_event_id,
        )
    )
    if interval is None or event is None:
        raise AccountingNotFound(
            "Authoritative job labor source evidence was not found"
        )
    job = await session.scalar(
        select(Job).where(
            Job.company_id == company_id,
            Job.branch_id == interval.branch_id,
            Job.id == interval.job_id,
        )
    )
    employee = await session.scalar(
        select(Employee).where(
            Employee.company_id == company_id,
            Employee.id == interval.employee_id,
        )
    )
    compensation = await session.scalar(
        select(EmployeeCompensationAuthorityVersion)
        .where(
            EmployeeCompensationAuthorityVersion.company_id == company_id,
            EmployeeCompensationAuthorityVersion.employee_id == interval.employee_id,
            EmployeeCompensationAuthorityVersion.lifecycle == "approved",
            EmployeeCompensationAuthorityVersion.effective_start
            <= interval.start_at.date(),
        )
        .order_by(desc(EmployeeCompensationAuthorityVersion.effective_start))
    )
    if any(value is None for value in (job, employee, compensation)):
        raise AccountingNotFound(
            "Job labor source chain is incomplete or outside the tenant"
        )
    assert job is not None
    assert employee is not None
    assert compensation is not None
    return job_labor_fact(
        interval=interval,
        job=job,
        employee=employee,
        compensation=compensation,
        event=event,
    )


# Keep the bounded source-posting contract concise while retaining the
# implementation-specific alias for compatibility with existing callers.
derive_commission_fact = derive_commission_earning_fact


async def derive_payment_capture_fact(
    session: AsyncSession, *, company_id: UUID, receipt_id: UUID, source_event_id: UUID
) -> PostingFact:
    receipt = await session.scalar(
        select(PaymentReceipt).where(
            PaymentReceipt.company_id == company_id, PaymentReceipt.id == receipt_id
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id, BusinessEvent.id == source_event_id
        )
    )
    if receipt is None or event is None:
        raise AccountingNotFound("Authoritative payment capture evidence was not found")
    return payment_capture_fact(
        receipt=receipt, event=event, zone=await company_zone(session, company_id)
    )


async def derive_payment_refund_fact(
    session: AsyncSession, *, company_id: UUID, refund_id: UUID, source_event_id: UUID
) -> PostingFact:
    refund = await session.scalar(
        select(Refund).where(Refund.company_id == company_id, Refund.id == refund_id)
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id, BusinessEvent.id == source_event_id
        )
    )
    if refund is None or event is None:
        raise AccountingNotFound("Authoritative payment refund evidence was not found")
    return payment_refund_fact(
        refund=refund, event=event, zone=await company_zone(session, company_id)
    )


async def derive_payment_settlement_fact(
    session: AsyncSession,
    *,
    company_id: UUID,
    settlement_id: UUID,
    source_event_id: UUID,
) -> PostingFact:
    settlement = await session.scalar(
        select(Settlement).where(
            Settlement.company_id == company_id, Settlement.id == settlement_id
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id, BusinessEvent.id == source_event_id
        )
    )
    if settlement is None or event is None:
        raise AccountingNotFound(
            "Authoritative payment settlement evidence was not found"
        )
    return payment_settlement_fact(settlement=settlement, event=event)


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
        # Serialize receipt retries on the journal, then verify its committed
        # authority within the same transaction as the append-only receipt.
        journal = await session.scalar(
            select(Journal)
            .where(Journal.company_id == fact.company_id, Journal.id == receipt.journal_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            journal is None
            or journal.status != "posted"
            or journal.journal_type != "automated"
            or journal.source_system != "acp_enterprise"
            or journal.source_type != fact.source_type
            or journal.source_identity != fact.source_identity
            or journal.source_digest != fact.canonical_digest()
            or journal.currency != fact.currency
            or journal.effective_date != fact.effective_date
            or journal.posting_rule_version != receipt.policy_version
            or journal.version != receipt.journal_version
            or journal.posted_at != receipt.posted_at
        ):
            raise AccountingConflict("Receipt conflicts with the posted source journal")
        existing = await session.scalar(
            select(AccountingSourcePostingReceipt).where(
                AccountingSourcePostingReceipt.company_id == fact.company_id,
                AccountingSourcePostingReceipt.source_identity == fact.source_identity,
            )
        )
        if existing is not None:
            if (
                existing.fact_digest != fact.canonical_digest()
                or existing.source_digest != fact.evidence_digest
                or existing.branch_id != fact.branch_id
                or existing.posting_rule_version != receipt.policy_version
                or existing.status != receipt.status.value
                or existing.posted_at != receipt.posted_at
                or existing.effective_date != receipt.effective_date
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
