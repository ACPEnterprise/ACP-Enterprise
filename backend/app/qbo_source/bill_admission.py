"""Governed QBO Bill admission into native A/P without GL or payment authority."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.accounting.models import AccountSourceIdentity
from app.accounts_payable.models import (
    APAccountMapping,
    APSubledgerEntry,
    BillLine,
    BillRevision,
    VendorBill,
    VendorSourceMapping,
)
from app.accounts_payable.service import normalize_document
from app.platform.audit.service import AuditEntry, AuditService
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .contracts import QboSourceEnvelope


class QboBillAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class QboBillLineDraft:
    position: int
    description: str
    source_account_id: str
    amount: Decimal


@dataclass(frozen=True, slots=True)
class QboBillDraft:
    provider_id: str
    source_vendor_id: str
    document_number: str
    bill_date: date
    due_date: date
    terms: str
    currency: str
    total: Decimal
    open_amount: Decimal
    lines: tuple[QboBillLineDraft, ...]
    source_checksum: str
    acquired_at: datetime


@dataclass(frozen=True, slots=True)
class QboBillAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


def bill_draft(
    envelope: QboSourceEnvelope, *, cutoff: date, currency: str
) -> QboBillDraft:
    if envelope.native_entity_type != "bill":
        raise QboBillAdmissionError("source_family_is_not_bill")
    if envelope.snapshot.environment != "production":
        raise QboBillAdmissionError("source_environment_is_not_production")
    if envelope.snapshot.accounting_date_cutoff != cutoff:
        raise QboBillAdmissionError("bill_cutoff_conflicts_with_authority")
    if envelope.currency != currency:
        raise QboBillAdmissionError("bill_currency_conflicts_with_authority")
    payload = envelope.raw_payload
    vendor = _reference(payload, "VendorRef")
    document = _text(payload, "DocNumber")
    bill_date = _date(payload, "TxnDate")
    due_date = _date(payload, "DueDate")
    terms = _reference(payload, "SalesTermRef", prefer_name=True)
    total = _money(payload.get("TotalAmt"), "bill_total")
    balance = _money(payload.get("Balance"), "bill_balance")
    if not vendor:
        raise QboBillAdmissionError("source_bill_vendor_is_missing")
    if not document:
        raise QboBillAdmissionError("source_bill_document_number_is_missing")
    if not terms:
        raise QboBillAdmissionError("source_bill_terms_are_missing")
    if bill_date > cutoff or due_date < bill_date:
        raise QboBillAdmissionError("source_bill_dates_are_invalid")
    if (
        len(envelope.native_id) > 160
        or len(vendor) > 160
        or len(document) > 160
        or len(terms) > 120
    ):
        raise QboBillAdmissionError("source_bill_identity_exceeds_native_limit")
    if total <= 0 or balance != total:
        raise QboBillAdmissionError("source_bill_is_not_fully_open")
    raw_lines = payload.get("Line")
    if not isinstance(raw_lines, Sequence) or isinstance(raw_lines, (str, bytes)):
        raise QboBillAdmissionError("source_bill_lines_are_missing")
    lines: list[QboBillLineDraft] = []
    for position, raw in enumerate(raw_lines, 1):
        if not isinstance(raw, Mapping):
            raise QboBillAdmissionError("source_bill_line_is_invalid")
        if raw.get("DetailType") != "AccountBasedExpenseLineDetail":
            raise QboBillAdmissionError("source_bill_line_type_is_unsupported")
        detail = raw.get("AccountBasedExpenseLineDetail")
        if not isinstance(detail, Mapping):
            raise QboBillAdmissionError("source_bill_account_detail_is_missing")
        description = _text(raw, "Description")
        account = _reference(detail, "AccountRef")
        amount = _money(raw.get("Amount"), "bill_line_amount")
        if not description or not account or amount <= 0:
            raise QboBillAdmissionError("source_bill_line_is_incomplete")
        if len(account) > 160:
            raise QboBillAdmissionError("source_bill_identity_exceeds_native_limit")
        lines.append(QboBillLineDraft(position, description, account, amount))
    if not lines or sum((line.amount for line in lines), Decimal(0)) != total:
        raise QboBillAdmissionError("source_bill_lines_do_not_tie")
    tax = payload.get("TxnTaxDetail")
    if tax is not None and (
        not isinstance(tax, Mapping)
        or _money(tax.get("TotalTax", 0), "bill_tax_total") != 0
    ):
        raise QboBillAdmissionError("source_bill_tax_lines_require_mapping")
    if len(f"QBO-{envelope.native_id}") > 40:
        raise QboBillAdmissionError("source_bill_identity_exceeds_native_limit")
    return QboBillDraft(
        provider_id=envelope.native_id,
        source_vendor_id=vendor,
        document_number=document,
        bill_date=bill_date,
        due_date=due_date,
        terms=terms,
        currency=currency,
        total=total,
        open_amount=balance,
        lines=tuple(lines),
        source_checksum=envelope.raw_sha256,
        acquired_at=envelope.acquired_at,
    )


def bill_economic_digest(
    *,
    draft: QboBillDraft,
    company_id: UUID,
    branch_id: UUID,
    vendor_id: UUID,
    mapping_ids: Sequence[UUID],
) -> str:
    return _digest(
        {
            "contract": "twelvehats.qbo-native-open-bill.v1",
            "company_id": str(company_id),
            "branch_id": str(branch_id),
            "vendor_id": str(vendor_id),
            "provider_id": draft.provider_id,
            "document_number": draft.document_number,
            "bill_date": draft.bill_date.isoformat(),
            "received_date_basis": "source_txn_date_normalization",
            "due_date": draft.due_date.isoformat(),
            "terms": draft.terms,
            "currency": draft.currency,
            "total": str(draft.total),
            "open_amount": str(draft.open_amount),
            "lines": [
                {
                    "position": line.position,
                    "description": line.description,
                    "source_account_id": line.source_account_id,
                    "amount": str(line.amount),
                    "quantity_normalization": "1",
                    "mapping_id": str(mapping_id),
                }
                for line, mapping_id in zip(draft.lines, mapping_ids, strict=True)
            ],
            "source_checksum": draft.source_checksum,
            "acquired_at": draft.acquired_at.isoformat(),
        }
    )


def bill_authority_digest(
    *,
    authority: QboAdmissionAuthority,
    company_id: UUID,
    realm_id: str,
    cutoff: date,
    currency: str,
    bill_count: int,
) -> str:
    return _digest(
        {
            "contract": "twelvehats.qbo-native-open-bill-admission.v1",
            "source_manifest_sha256": authority.source_manifest_sha256,
            "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
            "family_plan_digest": authority.family_plan_digest,
            "company_id": str(company_id),
            "realm_id": realm_id,
            "cutoff": cutoff.isoformat(),
            "currency": currency,
            "bill_count": bill_count,
            "posting_authority": "none",
            "payment_authority": "none",
        }
    )


class QboBillAdmissionService:
    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
    ) -> QboBillAdmissionResult:
        family = next(
            (item for item in authority.family_authorities if item.family == "bill"),
            None,
        )
        bills = tuple(
            envelope
            for _, envelope in envelopes
            if envelope.native_entity_type == "bill"
        )
        if (
            family is None
            or family.disposition != "ADMIT_DEPENDENCY_COMPLETE_OPEN_SOURCE_BILLS"
        ):
            return QboBillAdmissionResult(False, len(bills), 0, 0, len(bills), None)
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboBillAdmissionError(
                "reconciliation and finance approval authority are required"
            )
        if family.source_count != len(bills):
            raise QboBillAdmissionError(
                "bill_population_conflicts_with_family_authority"
            )
        if not bills or authority.chart_currency is None:
            raise QboBillAdmissionError(
                "authorized_bill_population_or_currency_is_missing"
            )
        active_branch = context.active_branch
        if (
            active_branch is None
            or active_branch.id not in context.authorized_branch_ids
        ):
            raise QboBillAdmissionError("active_authorized_branch_is_required")
        scopes = {
            (item.snapshot.realm_id, item.snapshot.accounting_date_cutoff)
            for item in bills
        }
        if len(scopes) != 1 or len({item.native_id for item in bills}) != len(bills):
            raise QboBillAdmissionError("bill_population_scope_or_identity_is_invalid")
        realm, cutoff = next(iter(scopes))
        digest = bill_authority_digest(
            authority=authority,
            company_id=context.company.id,
            realm_id=realm,
            cutoff=cutoff,
            currency=authority.chart_currency,
            bill_count=len(bills),
        )
        created = replayed = held = 0
        for envelope in bills:
            try:
                draft = bill_draft(
                    envelope, cutoff=cutoff, currency=authority.chart_currency
                )
                outcome = await self._bill(
                    factory,
                    context=context,
                    realm_id=realm,
                    branch_id=active_branch.id,
                    draft=draft,
                    authority_digest=digest,
                )
            except QboBillAdmissionError:
                outcome = "held"
            created += int(outcome == "created")
            replayed += int(outcome == "replayed")
            held += int(outcome == "held")
        return QboBillAdmissionResult(True, len(bills), created, replayed, held, digest)

    @staticmethod
    async def _bill(
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        realm_id: str,
        branch_id: UUID,
        draft: QboBillDraft,
        authority_digest: str,
    ) -> str:
        async with factory() as session, session.begin():
            evidence_reference = (
                f"qbo://{realm_id}/bill/{draft.provider_id}#{draft.source_checksum}"
            )
            if len(realm_id) > 160 or len(evidence_reference) > 255:
                return "held"
            existing = await session.scalar(
                select(VendorBill)
                .where(
                    VendorBill.company_id == context.company.id,
                    VendorBill.source_system == "quickbooks_online",
                    VendorBill.source_identity == draft.provider_id,
                )
                .with_for_update()
            )
            vendor = await session.scalar(
                select(VendorSourceMapping).where(
                    VendorSourceMapping.company_id == context.company.id,
                    VendorSourceMapping.source_system == "quickbooks_online",
                    VendorSourceMapping.source_company_id == realm_id,
                    VendorSourceMapping.source_vendor_id == draft.source_vendor_id,
                )
            )
            if vendor is None:
                return "held"
            mappings: list[APAccountMapping] = []
            for line in draft.lines:
                identity = await session.scalar(
                    select(AccountSourceIdentity).where(
                        AccountSourceIdentity.company_id == context.company.id,
                        AccountSourceIdentity.source_system == "quickbooks_online",
                        AccountSourceIdentity.source_company_id == realm_id,
                        AccountSourceIdentity.source_account_id
                        == line.source_account_id,
                    )
                )
                if identity is None:
                    return "held"
                rows = tuple(
                    (
                        await session.scalars(
                            select(APAccountMapping).where(
                                APAccountMapping.company_id == context.company.id,
                                APAccountMapping.account_id == identity.account_id,
                                APAccountMapping.effective_from <= draft.bill_date,
                                or_(
                                    APAccountMapping.effective_to.is_(None),
                                    APAccountMapping.effective_to >= draft.bill_date,
                                ),
                            )
                        )
                    ).all()
                )
                if len(rows) != 1:
                    return "held"
                mappings.append(rows[0])
            economic = bill_economic_digest(
                draft=draft,
                company_id=context.company.id,
                branch_id=branch_id,
                vendor_id=vendor.vendor_id,
                mapping_ids=tuple(row.id for row in mappings),
            )
            if existing is not None:
                revision = await session.scalar(
                    select(BillRevision).where(
                        BillRevision.company_id == context.company.id,
                        BillRevision.bill_id == existing.id,
                        BillRevision.revision == 1,
                    )
                )
                return (
                    "replayed"
                    if (
                        existing.source_digest == draft.source_checksum
                        and existing.branch_id == branch_id
                        and existing.vendor_id == vendor.vendor_id
                        and existing.total_amount == draft.total
                        and existing.open_amount == draft.open_amount
                        and revision is not None
                        and revision.canonical_digest == economic
                    )
                    else "held"
                )
            duplicate = await session.scalar(
                select(VendorBill.id).where(
                    VendorBill.company_id == context.company.id,
                    VendorBill.vendor_id == vendor.vendor_id,
                    VendorBill.normalized_document_number
                    == normalize_document(draft.document_number),
                )
            )
            if duplicate is not None:
                return "held"
            bill_number = f"QBO-{draft.provider_id}"
            number_conflict = await session.scalar(
                select(VendorBill.id).where(
                    VendorBill.company_id == context.company.id,
                    VendorBill.bill_number == bill_number,
                )
            )
            if number_conflict is not None:
                return "held"
            bill = VendorBill(
                company_id=context.company.id,
                branch_id=branch_id,
                vendor_id=vendor.vendor_id,
                bill_number=bill_number,
                vendor_document_number=draft.document_number,
                normalized_document_number=normalize_document(draft.document_number),
                bill_date=draft.bill_date,
                received_date=draft.bill_date,
                due_date=draft.due_date,
                terms_snapshot=draft.terms,
                currency=draft.currency,
                status="approved",
                accounting_status="pending",
                total_amount=draft.total,
                open_amount=draft.open_amount,
                source_system="quickbooks_online",
                source_identity=draft.provider_id,
                source_digest=draft.source_checksum,
                evidence_reference=evidence_reference,
                prepared_by_user_id=context.user.id,
                approved_by_user_id=None,
            )
            session.add(bill)
            await session.flush()
            revision = BillRevision(
                company_id=context.company.id,
                bill_id=bill.id,
                revision=1,
                canonical_digest=economic,
                frozen_at=draft.acquired_at,
                created_by_user_id=context.user.id,
            )
            session.add(revision)
            await session.flush()
            session.add_all(
                [
                    BillLine(
                        company_id=context.company.id,
                        revision_id=revision.id,
                        position=line.position,
                        description=line.description,
                        quantity=Decimal(1),
                        unit=None,
                        net_amount=line.amount,
                        tax_amount=Decimal(0),
                        mapping_id=mapping.id,
                        branch_id=branch_id,
                    )
                    for line, mapping in zip(draft.lines, mappings, strict=True)
                ]
            )
            session.add(
                APSubledgerEntry(
                    company_id=context.company.id,
                    branch_id=branch_id,
                    vendor_id=vendor.vendor_id,
                    currency=draft.currency,
                    entry_type="bill",
                    source_id=bill.id,
                    effective_date=draft.bill_date,
                    amount=draft.total,
                    idempotency_key=f"qbo-bill:{realm_id}:{draft.provider_id}",
                    evidence_digest=economic,
                    actor_user_id=context.user.id,
                    posting_status="pending",
                )
            )
            AuditService.stage(
                session,
                AuditEntry(
                    action="qbo.bill.admitted",
                    resource_type="ap_bill",
                    resource_id=bill.id,
                    actor_user_id=context.user.id,
                    company_id=context.company.id,
                    details={
                        "provider_record_id": draft.provider_id,
                        "source_checksum": draft.source_checksum,
                        "authority_digest": authority_digest,
                        "received_date_basis": "source_txn_date_normalization",
                        "quantity_basis": "provider_lump_sum_normalized_to_one",
                        "branch_assignment_basis": "authorized_operator_active_branch",
                        "approval_event_performed": False,
                        "posting_authority": "none",
                        "payment_authority": "none",
                    },
                ),
            )
            return "created"


def _text(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return value.strip() if isinstance(value, str) else ""


def _reference(
    payload: Mapping[str, object], key: str, *, prefer_name: bool = False
) -> str:
    value = payload.get(key)
    if not isinstance(value, Mapping):
        return ""
    keys = ("name", "value") if prefer_name else ("value",)
    return next((_text(value, name) for name in keys if _text(value, name)), "")


def _date(payload: Mapping[str, object], key: str) -> date:
    value = _text(payload, key)
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise QboBillAdmissionError(f"source_{key.lower()}_is_invalid") from error


def _money(value: object, label: str) -> Decimal:
    if isinstance(value, bool):
        raise QboBillAdmissionError(f"source_{label}_is_invalid")
    try:
        result = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as error:
        raise QboBillAdmissionError(f"source_{label}_is_invalid") from error
    if not result.is_finite() or result < 0:
        raise QboBillAdmissionError(f"source_{label}_is_invalid")
    return result


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


qbo_bill_admission_service = QboBillAdmissionService()
