"""Governed QBO VendorCredit admission without application or GL authority."""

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
    VendorCredit,
    VendorSourceMapping,
)
from app.platform.audit.service import AuditEntry, AuditService
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .contracts import QboSourceEnvelope


class QboVendorCreditAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class QboVendorCreditLineDraft:
    position: int
    description: str
    source_account_id: str
    amount: Decimal


@dataclass(frozen=True, slots=True)
class QboVendorCreditDraft:
    provider_id: str
    source_vendor_id: str
    document_number: str
    credit_date: date
    currency: str
    amount: Decimal
    available_amount: Decimal
    lines: tuple[QboVendorCreditLineDraft, ...]
    source_checksum: str
    acquired_at: datetime


@dataclass(frozen=True, slots=True)
class QboVendorCreditAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


def vendor_credit_draft(
    envelope: QboSourceEnvelope, *, cutoff: date, currency: str
) -> QboVendorCreditDraft:
    if envelope.native_entity_type != "vendor_credit":
        raise QboVendorCreditAdmissionError("source_family_is_not_vendor_credit")
    if envelope.snapshot.environment != "production":
        raise QboVendorCreditAdmissionError("source_environment_is_not_production")
    if envelope.snapshot.accounting_date_cutoff != cutoff:
        raise QboVendorCreditAdmissionError("vendor_credit_cutoff_conflicts_with_authority")
    if envelope.currency != currency:
        raise QboVendorCreditAdmissionError("vendor_credit_currency_conflicts_with_authority")
    payload = envelope.raw_payload
    if _text(payload, "Id") != envelope.native_id:
        raise QboVendorCreditAdmissionError(
            "source_vendor_credit_provider_identity_conflicts"
        )
    vendor = _reference(payload, "VendorRef")
    document = _text(payload, "DocNumber")
    credit_date = _date(payload, "TxnDate")
    amount = _money(payload.get("TotalAmt"), "vendor_credit_total")
    available = _money(payload.get("Balance"), "vendor_credit_balance")
    if not vendor:
        raise QboVendorCreditAdmissionError("source_vendor_credit_vendor_is_missing")
    if not document:
        raise QboVendorCreditAdmissionError(
            "source_vendor_credit_document_number_is_missing"
        )
    if credit_date > cutoff:
        raise QboVendorCreditAdmissionError("source_vendor_credit_date_is_invalid")
    if (
        len(envelope.native_id) > 160
        or len(vendor) > 160
        or len(document) > 80
        or len(f"QBO-{envelope.native_id}") > 80
    ):
        raise QboVendorCreditAdmissionError(
            "source_vendor_credit_identity_exceeds_native_limit"
        )
    if amount <= 0 or available != amount:
        raise QboVendorCreditAdmissionError(
            "source_vendor_credit_is_not_fully_unapplied"
        )
    links = payload.get("LinkedTxn")
    if links is not None and (
        not isinstance(links, Sequence)
        or isinstance(links, (str, bytes))
        or len(links) != 0
    ):
        raise QboVendorCreditAdmissionError(
            "source_vendor_credit_has_application_history"
        )
    raw_lines = payload.get("Line")
    if not isinstance(raw_lines, Sequence) or isinstance(raw_lines, (str, bytes)):
        raise QboVendorCreditAdmissionError("source_vendor_credit_lines_are_missing")
    lines: list[QboVendorCreditLineDraft] = []
    for position, raw in enumerate(raw_lines, 1):
        if not isinstance(raw, Mapping):
            raise QboVendorCreditAdmissionError("source_vendor_credit_line_is_invalid")
        if raw.get("DetailType") != "AccountBasedExpenseLineDetail":
            raise QboVendorCreditAdmissionError(
                "source_vendor_credit_line_type_is_unsupported"
            )
        detail = raw.get("AccountBasedExpenseLineDetail")
        if not isinstance(detail, Mapping):
            raise QboVendorCreditAdmissionError(
                "source_vendor_credit_account_detail_is_missing"
            )
        description = _text(raw, "Description")
        account = _reference(detail, "AccountRef")
        line_amount = _money(raw.get("Amount"), "vendor_credit_line_amount")
        if not description or not account or line_amount <= 0:
            raise QboVendorCreditAdmissionError(
                "source_vendor_credit_line_is_incomplete"
            )
        if len(account) > 160:
            raise QboVendorCreditAdmissionError(
                "source_vendor_credit_identity_exceeds_native_limit"
            )
        lines.append(
            QboVendorCreditLineDraft(position, description, account, line_amount)
        )
    if not lines or sum((line.amount for line in lines), Decimal(0)) != amount:
        raise QboVendorCreditAdmissionError(
            "source_vendor_credit_lines_do_not_tie"
        )
    tax = payload.get("TxnTaxDetail")
    if tax is not None and (
        not isinstance(tax, Mapping)
        or _money(tax.get("TotalTax", 0), "vendor_credit_tax_total") != 0
    ):
        raise QboVendorCreditAdmissionError(
            "source_vendor_credit_tax_lines_require_mapping"
        )
    return QboVendorCreditDraft(
        provider_id=envelope.native_id,
        source_vendor_id=vendor,
        document_number=document,
        credit_date=credit_date,
        currency=currency,
        amount=amount,
        available_amount=available,
        lines=tuple(lines),
        source_checksum=envelope.raw_sha256,
        acquired_at=envelope.acquired_at,
    )


def vendor_credit_economic_digest(
    *,
    draft: QboVendorCreditDraft,
    company_id: UUID,
    branch_id: UUID,
    vendor_id: UUID,
    mapping_id: UUID,
) -> str:
    return _digest(
        {
            "contract": "twelvehats.qbo-native-unapplied-vendor-credit.v1",
            "company_id": str(company_id),
            "branch_id": str(branch_id),
            "vendor_id": str(vendor_id),
            "provider_id": draft.provider_id,
            "document_number": draft.document_number,
            "credit_date": draft.credit_date.isoformat(),
            "currency": draft.currency,
            "amount": str(draft.amount),
            "available_amount": str(draft.available_amount),
            "mapping_id": str(mapping_id),
            "lines": [
                {
                    "position": line.position,
                    "description": line.description,
                    "source_account_id": line.source_account_id,
                    "amount": str(line.amount),
                }
                for line in draft.lines
            ],
            "source_checksum": draft.source_checksum,
            "acquired_at": draft.acquired_at.isoformat(),
            "application_authority": "none",
        }
    )


def vendor_credit_authority_digest(
    *,
    authority: QboAdmissionAuthority,
    company_id: UUID,
    realm_id: str,
    cutoff: date,
    currency: str,
    credit_count: int,
) -> str:
    return _digest(
        {
            "contract": "twelvehats.qbo-native-unapplied-vendor-credit-admission.v1",
            "source_manifest_sha256": authority.source_manifest_sha256,
            "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
            "family_plan_digest": authority.family_plan_digest,
            "company_id": str(company_id),
            "realm_id": realm_id,
            "cutoff": cutoff.isoformat(),
            "currency": currency,
            "credit_count": credit_count,
            "application_authority": "none",
            "posting_authority": "none",
            "payment_authority": "none",
        }
    )


class QboVendorCreditAdmissionService:
    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
    ) -> QboVendorCreditAdmissionResult:
        family = next(
            (
                item
                for item in authority.family_authorities
                if item.family == "vendor_credit"
            ),
            None,
        )
        credits = tuple(
            envelope
            for _, envelope in envelopes
            if envelope.native_entity_type == "vendor_credit"
        )
        if (
            family is None
            or family.disposition
            != "ADMIT_DEPENDENCY_COMPLETE_UNAPPLIED_VENDOR_CREDITS"
        ):
            return QboVendorCreditAdmissionResult(
                False, len(credits), 0, 0, len(credits), None
            )
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboVendorCreditAdmissionError(
                "reconciliation and finance approval authority are required"
            )
        if family.source_count != len(credits):
            raise QboVendorCreditAdmissionError(
                "vendor_credit_population_conflicts_with_family_authority"
            )
        if not credits or authority.chart_currency is None:
            raise QboVendorCreditAdmissionError(
                "authorized_vendor_credit_population_or_currency_is_missing"
            )
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            raise QboVendorCreditAdmissionError("active_authorized_branch_is_required")
        scopes = {
            (item.snapshot.realm_id, item.snapshot.accounting_date_cutoff)
            for item in credits
        }
        if len(scopes) != 1 or len({item.native_id for item in credits}) != len(
            credits
        ):
            raise QboVendorCreditAdmissionError(
                "vendor_credit_population_scope_or_identity_is_invalid"
            )
        realm, cutoff = next(iter(scopes))
        digest = vendor_credit_authority_digest(
            authority=authority,
            company_id=context.company.id,
            realm_id=realm,
            cutoff=cutoff,
            currency=authority.chart_currency,
            credit_count=len(credits),
        )
        created = replayed = held = 0
        for envelope in credits:
            try:
                draft = vendor_credit_draft(
                    envelope, cutoff=cutoff, currency=authority.chart_currency
                )
                outcome = await self._credit(
                    factory,
                    context=context,
                    realm_id=realm,
                    branch_id=branch.id,
                    draft=draft,
                    authority_digest=digest,
                )
            except QboVendorCreditAdmissionError:
                outcome = "held"
            created += int(outcome == "created")
            replayed += int(outcome == "replayed")
            held += int(outcome == "held")
        return QboVendorCreditAdmissionResult(
            True, len(credits), created, replayed, held, digest
        )

    @staticmethod
    async def _credit(
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        realm_id: str,
        branch_id: UUID,
        draft: QboVendorCreditDraft,
        authority_digest: str,
    ) -> str:
        async with factory() as session, session.begin():
            evidence_reference = (
                f"qbo://{realm_id}/vendor_credit/{draft.provider_id}"
                f"#{draft.source_checksum}"
            )
            if len(realm_id) > 160 or len(evidence_reference) > 255:
                return "held"
            existing = await session.scalar(
                select(VendorCredit)
                .where(
                    VendorCredit.company_id == context.company.id,
                    VendorCredit.source_system == "quickbooks_online",
                    VendorCredit.source_identity == draft.provider_id,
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
                                APAccountMapping.effective_from <= draft.credit_date,
                                or_(
                                    APAccountMapping.effective_to.is_(None),
                                    APAccountMapping.effective_to >= draft.credit_date,
                                ),
                            )
                        )
                    ).all()
                )
                if len(rows) != 1 or rows[0].approved_by_user_id is None:
                    return "held"
                mappings.append(rows[0])
            mapping_ids = {row.id for row in mappings}
            if len(mapping_ids) != 1:
                return "held"
            mapping_id = next(iter(mapping_ids))
            economic = vendor_credit_economic_digest(
                draft=draft,
                company_id=context.company.id,
                branch_id=branch_id,
                vendor_id=vendor.vendor_id,
                mapping_id=mapping_id,
            )
            if existing is not None:
                entry = await session.scalar(
                    select(APSubledgerEntry).where(
                        APSubledgerEntry.company_id == context.company.id,
                        APSubledgerEntry.source_id == existing.id,
                        APSubledgerEntry.entry_type == "credit",
                    )
                )
                return (
                    "replayed"
                    if (
                        existing.source_digest == draft.source_checksum
                        and existing.vendor_id == vendor.vendor_id
                        and existing.credit_number == f"QBO-{draft.provider_id}"
                        and existing.credit_date == draft.credit_date
                        and existing.currency == draft.currency
                        and existing.amount == draft.amount
                        and existing.available_amount == draft.available_amount
                        and existing.mapping_id == mapping_id
                        and entry is not None
                        and entry.evidence_digest == economic
                        and entry.amount == -draft.amount
                        and entry.posting_status == "pending"
                    )
                    else "held"
                )
            number = f"QBO-{draft.provider_id}"
            if await session.scalar(
                select(VendorCredit.id).where(
                    VendorCredit.company_id == context.company.id,
                    VendorCredit.credit_number == number,
                )
            ):
                return "held"
            credit = VendorCredit(
                company_id=context.company.id,
                vendor_id=vendor.vendor_id,
                credit_number=number,
                credit_date=draft.credit_date,
                currency=draft.currency,
                amount=draft.amount,
                available_amount=draft.available_amount,
                reason="QBO source-backed fully unapplied vendor credit",
                mapping_id=mapping_id,
                source_system="quickbooks_online",
                source_identity=draft.provider_id,
                source_digest=draft.source_checksum,
                status="issued",
                created_by_user_id=context.user.id,
            )
            session.add(credit)
            await session.flush()
            session.add(
                APSubledgerEntry(
                    company_id=context.company.id,
                    branch_id=branch_id,
                    vendor_id=vendor.vendor_id,
                    currency=draft.currency,
                    entry_type="credit",
                    source_id=credit.id,
                    effective_date=draft.credit_date,
                    amount=-draft.amount,
                    idempotency_key=f"qbo-vendor-credit:{realm_id}:{draft.provider_id}",
                    evidence_digest=economic,
                    actor_user_id=context.user.id,
                    posting_status="pending",
                )
            )
            AuditService.stage(
                session,
                AuditEntry(
                    action="qbo.vendor_credit.admitted",
                    resource_type="ap_vendor_credit",
                    resource_id=credit.id,
                    actor_user_id=context.user.id,
                    company_id=context.company.id,
                    details={
                        "provider_record_id": draft.provider_id,
                        "source_checksum": draft.source_checksum,
                        "authority_digest": authority_digest,
                        "evidence_reference": evidence_reference,
                        "application_authority": "none",
                        "posting_authority": "none",
                        "payment_authority": "none",
                    },
                ),
            )
            return "created"


def _text(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return value.strip() if isinstance(value, str) else ""


def _reference(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return _text(value, "value") if isinstance(value, Mapping) else ""


def _date(payload: Mapping[str, object], key: str) -> date:
    value = _text(payload, key)
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise QboVendorCreditAdmissionError(
            f"source_{key.lower()}_is_invalid"
        ) from error


def _money(value: object, label: str) -> Decimal:
    if isinstance(value, bool):
        raise QboVendorCreditAdmissionError(f"source_{label}_is_invalid")
    try:
        result = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as error:
        raise QboVendorCreditAdmissionError(f"source_{label}_is_invalid") from error
    if not result.is_finite() or result < 0:
        raise QboVendorCreditAdmissionError(f"source_{label}_is_invalid")
    return result


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


qbo_vendor_credit_admission_service = QboVendorCreditAdmissionService()
