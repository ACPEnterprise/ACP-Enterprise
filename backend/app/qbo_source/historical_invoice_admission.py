"""Exact QBO historical Invoice evidence admission with no financial mutation."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.accounting.models import Account, AccountSourceIdentity
from app.invoicing.models import Invoice, InvoiceLine
from app.operational_migration.hcp_qbo_invoice_crosswalk import CrosswalkReceipt
from app.operational_migration.models import InvoiceSourceIdentity
from app.platform.audit.service import AuditEntry, AuditService
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .contracts import QboSourceEnvelope
from .invoice_admission_models import (
    QboHistoricalInvoiceAdmission,
    QboHistoricalInvoiceHold,
    QboHistoricalInvoiceLineEvidence,
)


class QboHistoricalInvoiceAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ItemIncomeAuthority:
    source_item_id: str
    provider_version: str
    source_digest: str
    source_account_id: str


@dataclass(frozen=True, slots=True)
class HistoricalInvoiceLineDraft:
    position: int
    source_line_id: str
    source_item_id: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal


@dataclass(frozen=True, slots=True)
class HistoricalInvoiceDraft:
    provider_id: str
    provider_version: str
    source_customer_id: str
    transaction_date: date
    currency: str
    total: Decimal
    open_amount: Decimal
    tax: Decimal
    lines: tuple[HistoricalInvoiceLineDraft, ...]
    source_digest: str
    acquired_at: datetime


@dataclass(frozen=True, slots=True)
class HistoricalInvoiceAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


def item_income_authorities(
    envelopes: Sequence[tuple[str, QboSourceEnvelope]],
    *,
    cutoff: date,
    currency: str,
) -> dict[str, ItemIncomeAuthority]:
    """Return exact current QBO Item -> IncomeAccount references."""

    authorities: dict[str, ItemIncomeAuthority] = {}
    for _, envelope in envelopes:
        if envelope.native_entity_type != "item":
            continue
        if (
            envelope.snapshot.environment != "production"
            or envelope.snapshot.accounting_date_cutoff != cutoff
            or envelope.currency not in (None, currency)
            or not envelope.sync_token
        ):
            raise QboHistoricalInvoiceAdmissionError("item_source_scope_is_invalid")
        payload = envelope.raw_payload
        if _text(payload, "Id") != envelope.native_id:
            raise QboHistoricalInvoiceAdmissionError("item_provider_identity_conflicts")
        income_account = _reference(payload, "IncomeAccountRef")
        item_type = _text(payload, "Type")
        if item_type not in {"Service", "NonInventory", "Inventory"}:
            continue
        if not income_account:
            raise QboHistoricalInvoiceAdmissionError(
                "item_income_account_reference_is_missing"
            )
        if envelope.native_id in authorities:
            raise QboHistoricalInvoiceAdmissionError("item_source_identity_is_duplicate")
        authorities[envelope.native_id] = ItemIncomeAuthority(
            source_item_id=envelope.native_id,
            provider_version=envelope.sync_token,
            source_digest=envelope.raw_sha256,
            source_account_id=income_account,
        )
    return authorities


def historical_invoice_draft(
    envelope: QboSourceEnvelope, *, cutoff: date, currency: str
) -> HistoricalInvoiceDraft:
    if envelope.native_entity_type != "invoice":
        raise QboHistoricalInvoiceAdmissionError("source_family_is_not_invoice")
    if envelope.snapshot.environment != "production":
        raise QboHistoricalInvoiceAdmissionError("source_environment_is_not_production")
    if envelope.snapshot.accounting_date_cutoff != cutoff:
        raise QboHistoricalInvoiceAdmissionError("invoice_cutoff_conflicts_with_authority")
    if envelope.currency != currency or currency != "USD":
        raise QboHistoricalInvoiceAdmissionError("invoice_currency_conflicts_with_authority")
    if not envelope.sync_token or len(envelope.sync_token) > 80:
        raise QboHistoricalInvoiceAdmissionError("invoice_provider_version_is_missing")
    payload = envelope.raw_payload
    if _text(payload, "Id") != envelope.native_id:
        raise QboHistoricalInvoiceAdmissionError("invoice_provider_identity_conflicts")
    customer = _reference(payload, "CustomerRef")
    transaction_date = _date(payload, "TxnDate")
    total = _money(payload.get("TotalAmt"), "invoice_total")
    balance = _money(payload.get("Balance"), "invoice_balance")
    if not customer or transaction_date > cutoff or total <= 0 or balance > total:
        raise QboHistoricalInvoiceAdmissionError("invoice_header_is_invalid")
    tax_detail = payload.get("TxnTaxDetail")
    if tax_detail is None:
        tax = Decimal("0.00")
    elif isinstance(tax_detail, Mapping):
        tax = _money(tax_detail.get("TotalTax", 0), "invoice_tax")
    else:
        raise QboHistoricalInvoiceAdmissionError("invoice_tax_detail_is_invalid")
    # QBO does not expose a source-account reference sufficient to bind sales-tax
    # liability here. Taxed invoices remain source-backed historical holds until a
    # separately approved TaxCode/TaxRate -> liability-account authority exists.
    if tax != 0:
        raise QboHistoricalInvoiceAdmissionError(
            "invoice_tax_account_mapping_is_required"
        )
    raw_lines = payload.get("Line")
    if not isinstance(raw_lines, Sequence) or isinstance(raw_lines, (str, bytes)):
        raise QboHistoricalInvoiceAdmissionError("invoice_lines_are_missing")
    lines: list[HistoricalInvoiceLineDraft] = []
    for raw in raw_lines:
        if not isinstance(raw, Mapping):
            raise QboHistoricalInvoiceAdmissionError("invoice_line_is_invalid")
        detail_type = raw.get("DetailType")
        if detail_type == "SubTotalLineDetail":
            continue
        if detail_type != "SalesItemLineDetail":
            raise QboHistoricalInvoiceAdmissionError(
                "invoice_discount_or_line_type_is_unsupported"
            )
        detail = raw.get("SalesItemLineDetail")
        if not isinstance(detail, Mapping):
            raise QboHistoricalInvoiceAdmissionError("invoice_item_detail_is_missing")
        line_id = _text(raw, "Id")
        item_id = _reference(detail, "ItemRef")
        amount = _money(raw.get("Amount"), "invoice_line_amount")
        quantity = _quantity(detail.get("Qty", 1), "invoice_line_quantity")
        unit_price = _unit_price(
            detail.get("UnitPrice", amount / quantity), "invoice_line_unit_price"
        )
        if (
            not line_id
            or not item_id
            or amount < 0
            or (quantity * unit_price).quantize(Decimal("0.01")) != amount
        ):
            raise QboHistoricalInvoiceAdmissionError("invoice_line_is_incomplete")
        lines.append(
            HistoricalInvoiceLineDraft(
                position=len(lines) + 1,
                source_line_id=line_id,
                source_item_id=item_id,
                description=_text(raw, "Description") or f"QBO Item {item_id}",
                quantity=quantity,
                unit_price=unit_price,
                amount=amount,
            )
        )
    if (
        not lines
        or len({line.source_line_id for line in lines}) != len(lines)
        or sum((line.amount for line in lines), Decimal("0.00")) + tax != total
    ):
        raise QboHistoricalInvoiceAdmissionError("invoice_lines_do_not_tie")
    return HistoricalInvoiceDraft(
        provider_id=envelope.native_id,
        provider_version=envelope.sync_token,
        source_customer_id=customer,
        transaction_date=transaction_date,
        currency=currency,
        total=total,
        open_amount=balance,
        tax=tax,
        lines=tuple(lines),
        source_digest=envelope.raw_sha256,
        acquired_at=envelope.acquired_at,
    )


class QboHistoricalInvoiceAdmissionService:
    """Bind source evidence to existing native Invoices; never create/post them."""

    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
        crosswalk: CrosswalkReceipt,
    ) -> HistoricalInvoiceAdmissionResult:
        crosswalk.verify()
        invoices = tuple(
            envelope
            for _, envelope in envelopes
            if envelope.native_entity_type == "invoice"
        )
        family = next(
            (item for item in authority.family_authorities if item.family == "invoice"),
            None,
        )
        if (
            family is None
            or family.disposition
            != "ADMIT_EXACT_CROSSWALKED_HISTORICAL_INVOICE_EVIDENCE"
        ):
            return HistoricalInvoiceAdmissionResult(
                False, len(invoices), 0, 0, len(invoices), None
            )
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboHistoricalInvoiceAdmissionError(
                "reconciliation and finance approval authority are required"
            )
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            raise QboHistoricalInvoiceAdmissionError(
                "active_authorized_branch_is_required"
            )
        if (
            family.source_count != len(invoices)
            or crosswalk.counts.get("source_records") != len(invoices)
            or not invoices
            or authority.chart_currency is None
        ):
            raise QboHistoricalInvoiceAdmissionError(
                "invoice_population_conflicts_with_authority"
            )
        scopes = {
            (item.snapshot.realm_id, item.snapshot.accounting_date_cutoff)
            for item in invoices
        }
        if len(scopes) != 1 or len(
            {(item.native_id, item.sync_token) for item in invoices}
        ) != len(invoices):
            raise QboHistoricalInvoiceAdmissionError(
                "invoice_population_scope_or_identity_is_invalid"
            )
        realm_id, cutoff = next(iter(scopes))
        items = item_income_authorities(
            envelopes, cutoff=cutoff, currency=authority.chart_currency
        )
        crosswalk_digest = crosswalk.digest
        authority_digest = _digest(
            {
                "contract": "twelvehats.qbo-historical-invoice-admission.v1",
                "company_id": str(context.company.id),
                "branch_id": str(branch.id),
                "realm_id": realm_id,
                "cutoff": cutoff.isoformat(),
                "currency": authority.chart_currency,
                "source_manifest_sha256": authority.source_manifest_sha256,
                "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
                "family_plan_digest": authority.family_plan_digest,
                "crosswalk_receipt_digest": crosswalk_digest,
                "invoice_count": len(invoices),
                "native_invoice_mutation_authority": "none",
                "ar_mutation_authority": "none",
                "posting_authority": "none",
                "notification_authority": "none",
                "provider_write_authority": "none",
            }
        )
        exact = {
            str(binding["qbo_invoice_id"]): binding
            for binding in crosswalk.exact_bindings
        }
        held_reasons = {
            str(record.get("qbo_invoice_id")): tuple(record.get("reason_codes", ()))
            for record in crosswalk.held_records
            if record.get("qbo_invoice_id")
        }
        created = replayed = held = 0
        for envelope in invoices:
            binding = exact.get(envelope.native_id)
            try:
                if binding is None:
                    reasons = held_reasons.get(envelope.native_id, ())
                    raise QboHistoricalInvoiceAdmissionError(
                        "crosswalk_not_exact"
                        + (":" + ",".join(str(item) for item in reasons) if reasons else "")
                    )
                draft = historical_invoice_draft(
                    envelope, cutoff=cutoff, currency=authority.chart_currency
                )
                outcome = await self._bind(
                    factory,
                    context=context,
                    branch_id=branch.id,
                    realm_id=realm_id,
                    draft=draft,
                    binding=binding,
                    items=items,
                    crosswalk_digest=crosswalk_digest,
                    authority_digest=authority_digest,
                )
            except QboHistoricalInvoiceAdmissionError as error:
                outcome = await self._hold(
                    factory,
                    context=context,
                    branch_id=branch.id,
                    realm_id=realm_id,
                    envelope=envelope,
                    authority_digest=authority_digest,
                    reason=str(error),
                )
            created += int(outcome == "created")
            replayed += int(outcome == "replayed")
            held += int(outcome == "held")
        return HistoricalInvoiceAdmissionResult(
            True, len(invoices), created, replayed, held, authority_digest
        )

    async def _bind(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        branch_id: UUID,
        realm_id: str,
        draft: HistoricalInvoiceDraft,
        binding: Mapping[str, object],
        items: Mapping[str, ItemIncomeAuthority],
        crosswalk_digest: str,
        authority_digest: str,
    ) -> str:
        if (
            str(binding.get("company_id")) != str(context.company.id)
            or str(binding.get("branch_id")) != str(branch_id)
            or str(binding.get("qbo_customer_id")) != draft.source_customer_id
        ):
            raise QboHistoricalInvoiceAdmissionError("crosswalk_scope_conflicts")
        financial = binding.get("financial_tie")
        if not isinstance(financial, Mapping) or any(
            str(financial.get(field)) != expected
            for field, expected in {
                "currency": draft.currency,
                "invoice_date": draft.transaction_date.isoformat(),
                "total": str(draft.total),
                "open_balance": str(draft.open_amount),
                "line_count": str(len(draft.lines)),
            }.items()
        ):
            raise QboHistoricalInvoiceAdmissionError("crosswalk_financial_tie_conflicts")
        native_invoice_id = _uuid(binding.get("native_invoice_id"), "native_invoice_id")
        native_customer_id = _uuid(
            binding.get("native_customer_id"), "native_customer_id"
        )
        native_location_id = _uuid(
            binding.get("native_location_id"), "native_location_id"
        )
        native_job_id = _uuid(binding.get("native_job_id"), "native_job_id")
        source_identity_id = _uuid(
            binding.get("invoice_source_identity_id"), "invoice_source_identity_id"
        )
        line_authority = _digest(
            {
                "contract": "twelvehats.qbo-invoice-line-authority.v1",
                "realm_id": realm_id,
                "provider_invoice_id": draft.provider_id,
                "provider_version": draft.provider_version,
                "source_digest": draft.source_digest,
                "lines": [
                    {
                        **asdict(line),
                        "item_authority": asdict(items[line.source_item_id])
                        if line.source_item_id in items
                        else None,
                    }
                    for line in draft.lines
                ],
            }
        )
        async with factory() as session, session.begin():
            current = await session.scalar(
                select(QboHistoricalInvoiceAdmission).where(
                    QboHistoricalInvoiceAdmission.company_id == context.company.id,
                    QboHistoricalInvoiceAdmission.realm_id == realm_id,
                    QboHistoricalInvoiceAdmission.provider_invoice_id
                    == draft.provider_id,
                )
            )
            if current is not None:
                if (
                    current.provider_version != draft.provider_version
                    or current.source_digest != draft.source_digest
                    or current.native_invoice_id != native_invoice_id
                    or current.crosswalk_binding_digest
                    != str(binding.get("binding_digest"))
                    or current.authority_digest != authority_digest
                    or current.line_authority_digest != line_authority
                ):
                    raise QboHistoricalInvoiceAdmissionError(
                        "admitted_invoice_source_revision_changed"
                    )
                return "replayed"
            invoice = await session.scalar(
                select(Invoice).where(
                    Invoice.company_id == context.company.id,
                    Invoice.branch_id == branch_id,
                    Invoice.id == native_invoice_id,
                    Invoice.customer_id == native_customer_id,
                    Invoice.service_location_id == native_location_id,
                    Invoice.job_id == native_job_id,
                )
            )
            if invoice is None:
                raise QboHistoricalInvoiceAdmissionError(
                    "exact_existing_native_invoice_is_missing"
                )
            if (
                invoice.currency != draft.currency
                or invoice.issue_date != draft.transaction_date
                or invoice.total_amount != draft.total
            ):
                raise QboHistoricalInvoiceAdmissionError(
                    "existing_native_invoice_financials_conflict"
                )
            hcp_identity = await session.scalar(
                select(InvoiceSourceIdentity).where(
                    InvoiceSourceIdentity.id == source_identity_id,
                    InvoiceSourceIdentity.company_id == context.company.id,
                    InvoiceSourceIdentity.branch_id == branch_id,
                    InvoiceSourceIdentity.invoice_id == native_invoice_id,
                    InvoiceSourceIdentity.job_id == native_job_id,
                    InvoiceSourceIdentity.customer_id == native_customer_id,
                    InvoiceSourceIdentity.service_location_id == native_location_id,
                    InvoiceSourceIdentity.source_system == "HOUSECALL_PRO",
                    InvoiceSourceIdentity.source_invoice_id
                    == str(binding.get("hcp_invoice_id")),
                )
            )
            if hcp_identity is None:
                raise QboHistoricalInvoiceAdmissionError(
                    "hcp_native_invoice_identity_is_missing"
                )
            native_count, native_total = (
                await session.execute(
                    select(func.count(InvoiceLine.id), func.sum(InvoiceLine.line_total)).where(
                        InvoiceLine.company_id == context.company.id,
                        InvoiceLine.invoice_id == native_invoice_id,
                    )
                )
            ).one()
            if int(native_count or 0) != len(draft.lines) or Decimal(
                native_total or 0
            ) != draft.total:
                raise QboHistoricalInvoiceAdmissionError(
                    "native_invoice_line_population_conflicts"
                )
            resolved: list[tuple[HistoricalInvoiceLineDraft, ItemIncomeAuthority, AccountSourceIdentity]] = []
            for line in draft.lines:
                item = items.get(line.source_item_id)
                if item is None:
                    raise QboHistoricalInvoiceAdmissionError(
                        "current_item_income_mapping_is_missing"
                    )
                mapping = await session.scalar(
                    select(AccountSourceIdentity)
                    .join(Account, Account.id == AccountSourceIdentity.account_id)
                    .where(
                        AccountSourceIdentity.company_id == context.company.id,
                        AccountSourceIdentity.source_system == "quickbooks_online",
                        AccountSourceIdentity.source_company_id == realm_id,
                        AccountSourceIdentity.source_account_id
                        == item.source_account_id,
                        Account.company_id == context.company.id,
                        Account.classification == "revenue",
                        Account.effective_from <= draft.transaction_date,
                        (Account.effective_to.is_(None))
                        | (Account.effective_to >= draft.transaction_date),
                    )
                )
                if mapping is None:
                    raise QboHistoricalInvoiceAdmissionError(
                        "approved_income_account_mapping_is_missing"
                    )
                resolved.append((line, item, mapping))
            evidence = _digest(
                {
                    "contract": "twelvehats.qbo-historical-invoice-evidence.v1",
                    "company_id": str(context.company.id),
                    "branch_id": str(branch_id),
                    "realm_id": realm_id,
                    "draft": asdict(draft),
                    "binding_digest": binding.get("binding_digest"),
                    "crosswalk_receipt_digest": crosswalk_digest,
                    "line_authority_digest": line_authority,
                    "authority_digest": authority_digest,
                    "native_invoice_mutation_authority": "none",
                    "ar_mutation_authority": "none",
                    "posting_authority": "none",
                }
            )
            admission = QboHistoricalInvoiceAdmission(
                company_id=context.company.id,
                branch_id=branch_id,
                realm_id=realm_id,
                provider_invoice_id=draft.provider_id,
                provider_version=draft.provider_version,
                source_digest=draft.source_digest,
                native_invoice_id=native_invoice_id,
                native_customer_id=native_customer_id,
                native_location_id=native_location_id,
                native_job_id=native_job_id,
                hcp_invoice_id=str(binding.get("hcp_invoice_id")),
                qbo_customer_id=draft.source_customer_id,
                invoice_date=draft.transaction_date,
                currency=draft.currency,
                total_amount=draft.total,
                open_amount=draft.open_amount,
                tax_amount=draft.tax,
                line_count=len(draft.lines),
                crosswalk_receipt_digest=crosswalk_digest,
                crosswalk_binding_digest=str(binding.get("binding_digest")),
                line_authority_digest=line_authority,
                authority_digest=authority_digest,
                evidence_digest=evidence,
                status="BOUND_EXISTING_NATIVE_EVIDENCE",
                admitted_by_user_id=context.user.id,
            )
            session.add(admission)
            await session.flush()
            for line, item, mapping in resolved:
                mapping_digest = _digest(
                    {
                        "source_item_id": item.source_item_id,
                        "item_provider_version": item.provider_version,
                        "item_source_digest": item.source_digest,
                        "source_account_id": item.source_account_id,
                        "account_source_identity_id": str(mapping.id),
                        "account_id": str(mapping.account_id),
                    }
                )
                session.add(
                    QboHistoricalInvoiceLineEvidence(
                        company_id=context.company.id,
                        admission_id=admission.id,
                        realm_id=realm_id,
                        source_line_id=line.source_line_id,
                        source_item_id=line.source_item_id,
                        item_provider_version=item.provider_version,
                        item_source_digest=item.source_digest,
                        position=line.position,
                        description=line.description,
                        quantity=line.quantity,
                        unit_price=line.unit_price,
                        amount=line.amount,
                        income_account_source_identity_id=mapping.id,
                        income_account_id=mapping.account_id,
                        mapping_digest=mapping_digest,
                    )
                )
            AuditService.stage(
                session,
                AuditEntry(
                    action="qbo.historical_invoice_evidence.admitted",
                    resource_type="invoice",
                    resource_id=native_invoice_id,
                    actor_user_id=context.user.id,
                    company_id=context.company.id,
                    details={
                        "provider_invoice_id": draft.provider_id,
                        "provider_version": draft.provider_version,
                        "source_digest": draft.source_digest,
                        "crosswalk_receipt_digest": crosswalk_digest,
                        "authority_digest": authority_digest,
                        "native_invoice_mutated": False,
                        "ar_mutated": False,
                        "journal_posted": False,
                        "notification_sent": False,
                        "provider_write_performed": False,
                    },
                ),
            )
            return "created"

    async def _hold(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        branch_id: UUID,
        realm_id: str,
        envelope: QboSourceEnvelope,
        authority_digest: str,
        reason: str,
    ) -> str:
        reason_code = reason.split(":", 1)[0][:120]
        hold_digest = _digest(
            {
                "contract": "twelvehats.qbo-historical-invoice-hold.v1",
                "company_id": str(context.company.id),
                "branch_id": str(branch_id),
                "realm_id": realm_id,
                "provider_invoice_id": envelope.native_id,
                "provider_version": envelope.sync_token or "missing",
                "source_digest": envelope.raw_sha256,
                "reason": reason,
                "authority_digest": authority_digest,
            }
        )
        async with factory() as session, session.begin():
            current = await session.scalar(
                select(QboHistoricalInvoiceHold).where(
                    QboHistoricalInvoiceHold.company_id == context.company.id,
                    QboHistoricalInvoiceHold.realm_id == realm_id,
                    QboHistoricalInvoiceHold.provider_invoice_id
                    == envelope.native_id,
                    QboHistoricalInvoiceHold.provider_version
                    == (envelope.sync_token or "missing"),
                    QboHistoricalInvoiceHold.source_digest == envelope.raw_sha256,
                )
            )
            if current is not None:
                if (
                    current.hold_digest != hold_digest
                    or current.authority_digest != authority_digest
                ):
                    raise QboHistoricalInvoiceAdmissionError(
                        "invoice_hold_evidence_changed"
                    )
                return "held"
            session.add(
                QboHistoricalInvoiceHold(
                    company_id=context.company.id,
                    branch_id=branch_id,
                    realm_id=realm_id,
                    provider_invoice_id=envelope.native_id,
                    provider_version=envelope.sync_token or "missing",
                    source_digest=envelope.raw_sha256,
                    reason_code=reason_code,
                    reason_detail=reason,
                    authority_digest=authority_digest,
                    hold_digest=hold_digest,
                    evidence={
                        "source_status": envelope.source_status,
                        "acquired_at": envelope.acquired_at.isoformat(),
                        "no_financial_mutation": True,
                    },
                    held_by_user_id=context.user.id,
                )
            )
        return "held"


def _text(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return value.strip() if isinstance(value, str) else ""


def _reference(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return _text(value, "value") if isinstance(value, Mapping) else ""


def _date(payload: Mapping[str, object], key: str) -> date:
    try:
        return date.fromisoformat(_text(payload, key))
    except ValueError as error:
        raise QboHistoricalInvoiceAdmissionError(
            f"source_{key.lower()}_is_invalid"
        ) from error


def _money(value: object, label: str) -> Decimal:
    if isinstance(value, bool):
        raise QboHistoricalInvoiceAdmissionError(f"source_{label}_is_invalid")
    try:
        raw = Decimal(str(value))
        amount = raw.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as error:
        raise QboHistoricalInvoiceAdmissionError(
            f"source_{label}_is_invalid"
        ) from error
    if not amount.is_finite() or raw != amount or amount < 0:
        raise QboHistoricalInvoiceAdmissionError(f"source_{label}_is_invalid")
    return amount


def _quantity(value: object, label: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise QboHistoricalInvoiceAdmissionError(
            f"source_{label}_is_invalid"
        ) from error
    if not result.is_finite() or result <= 0 or result.as_tuple().exponent < -6:
        raise QboHistoricalInvoiceAdmissionError(f"source_{label}_is_invalid")
    return result


def _unit_price(value: object, label: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise QboHistoricalInvoiceAdmissionError(
            f"source_{label}_is_invalid"
        ) from error
    if not result.is_finite() or result < 0 or result.as_tuple().exponent < -4:
        raise QboHistoricalInvoiceAdmissionError(f"source_{label}_is_invalid")
    return result


def _uuid(value: object, label: str) -> UUID:
    try:
        return UUID(str(value))
    except ValueError as error:
        raise QboHistoricalInvoiceAdmissionError(f"{label}_is_invalid") from error


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


qbo_historical_invoice_admission_service = QboHistoricalInvoiceAdmissionService()
