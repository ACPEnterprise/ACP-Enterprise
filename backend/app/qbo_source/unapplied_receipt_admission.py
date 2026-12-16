"""Governed QBO unapplied-receipt evidence admission without financial mutation."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.customer_migration.models import CustomerSourceIdentity
from app.invoicing.models import PaymentReceiptEvidence
from app.platform.audit.service import AuditEntry, AuditService
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .application_models import (
    QboPaymentReceiptSourceMapping,
    QboUnappliedReceiptDecision,
)
from .contracts import QboSourceEnvelope


class QboUnappliedReceiptAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class QboUnappliedReceiptDraft:
    provider_id: str
    provider_version: str
    source_customer_id: str
    transaction_date: date
    currency: str
    amount: Decimal
    deposit_account_reference: str | None
    source_checksum: str
    acquired_at: datetime


@dataclass(frozen=True, slots=True)
class QboUnappliedReceiptAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


def unapplied_receipt_draft(
    envelope: QboSourceEnvelope, *, cutoff: date, currency: str
) -> QboUnappliedReceiptDraft:
    if envelope.native_entity_type != "payment":
        raise QboUnappliedReceiptAdmissionError("source_family_is_not_payment")
    if envelope.snapshot.environment != "production":
        raise QboUnappliedReceiptAdmissionError("source_environment_is_not_production")
    if envelope.snapshot.accounting_date_cutoff != cutoff:
        raise QboUnappliedReceiptAdmissionError(
            "payment_cutoff_conflicts_with_authority"
        )
    if envelope.currency != currency or currency != "USD":
        raise QboUnappliedReceiptAdmissionError(
            "payment_currency_conflicts_with_authority"
        )
    if not envelope.sync_token or len(envelope.sync_token) > 80:
        raise QboUnappliedReceiptAdmissionError("payment_provider_version_is_missing")
    payload = envelope.raw_payload
    if _text(payload, "Id") != envelope.native_id:
        raise QboUnappliedReceiptAdmissionError("payment_provider_identity_conflicts")
    customer = _reference(payload, "CustomerRef")
    transaction_date = _date(payload, "TxnDate")
    amount = _money(payload.get("TotalAmt"), "payment_total")
    unapplied = _money(payload.get("UnappliedAmt"), "payment_unapplied")
    if not customer or transaction_date > cutoff or amount <= 0 or unapplied != amount:
        raise QboUnappliedReceiptAdmissionError("payment_is_not_fully_unapplied")
    if len(envelope.native_id) > 191 or len(customer) > 191:
        raise QboUnappliedReceiptAdmissionError("payment_identity_exceeds_native_limit")
    if _has_links(payload):
        raise QboUnappliedReceiptAdmissionError("payment_has_invoice_applications")
    deposit = _reference(payload, "DepositToAccountRef") or None
    if deposit is not None and len(deposit) > 191:
        raise QboUnappliedReceiptAdmissionError(
            "deposit_reference_exceeds_native_limit"
        )
    return QboUnappliedReceiptDraft(
        provider_id=envelope.native_id,
        provider_version=envelope.sync_token,
        source_customer_id=customer,
        transaction_date=transaction_date,
        currency=currency,
        amount=amount,
        deposit_account_reference=deposit,
        source_checksum=envelope.raw_sha256,
        acquired_at=envelope.acquired_at,
    )


def decision_binding_digest(decision: QboUnappliedReceiptDecision) -> str:
    return _digest(
        {
            "contract": "twelvehats.qbo-unapplied-receipt-decision.v1",
            "company_id": str(decision.company_id),
            "branch_id": str(decision.branch_id),
            "realm_id": decision.realm_id,
            "provider_record_id": decision.provider_record_id,
            "provider_version": decision.provider_version,
            "source_digest": decision.source_digest,
            "customer_source_identity_id": str(decision.customer_source_identity_id),
            "customer_id": str(decision.customer_id),
            "transaction_date": decision.transaction_date.isoformat(),
            "currency": decision.currency,
            "amount": str(decision.amount),
            "treatment": decision.treatment,
            "duplicate_disposition": decision.duplicate_disposition,
            "accountant_register_digest": decision.accountant_register_digest,
            "duplicate_register_digest": decision.duplicate_register_digest,
            "hcp_evidence_digest": decision.hcp_evidence_digest,
            "manual_evidence_digest": decision.manual_evidence_digest,
            "processor_evidence_digest": decision.processor_evidence_digest,
            "unapplied_control_digest": decision.unapplied_control_digest,
            "approved_by_user_id": str(decision.approved_by_user_id),
            "approved_at": decision.approved_at.isoformat(),
            "independently_approved_by_user_id": str(
                decision.independently_approved_by_user_id
            ),
            "independently_approved_at": decision.independently_approved_at.isoformat(),
        }
    )


def receipt_evidence_digest(
    *,
    draft: QboUnappliedReceiptDraft,
    realm_id: str,
    company_id: UUID,
    branch_id: UUID,
    customer_id: UUID,
    decision: QboUnappliedReceiptDecision,
) -> str:
    return _digest(
        {
            "contract": "twelvehats.qbo-native-unapplied-receipt.v1",
            "company_id": str(company_id),
            "branch_id": str(branch_id),
            "realm_id": realm_id,
            "provider_record_id": draft.provider_id,
            "provider_version": draft.provider_version,
            "source_digest": draft.source_checksum,
            "customer_id": str(customer_id),
            "customer_source_identity_id": str(decision.customer_source_identity_id),
            "transaction_date": draft.transaction_date.isoformat(),
            "currency": draft.currency,
            "amount": str(draft.amount),
            "deposit_account_reference": draft.deposit_account_reference,
            "decision_id": str(decision.id),
            "decision_digest": decision.decision_digest,
            "duplicate_register_digest": decision.duplicate_register_digest,
            "unapplied_control_digest": decision.unapplied_control_digest,
            "invoice_application_authority": "none",
            "ar_mutation_authority": "none",
            "posting_authority": "none",
            "cash_mutation_authority": "none",
        }
    )


class QboUnappliedReceiptAdmissionService:
    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
    ) -> QboUnappliedReceiptAdmissionResult:
        payments = tuple(
            envelope
            for _, envelope in envelopes
            if envelope.native_entity_type == "payment"
        )
        family = next(
            (item for item in authority.family_authorities if item.family == "payment"),
            None,
        )
        if (
            family is None
            or family.disposition != "ADMIT_GOVERNED_UNAPPLIED_RECEIPT_EVIDENCE"
        ):
            return QboUnappliedReceiptAdmissionResult(
                False, len(payments), 0, 0, len(payments), None
            )
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboUnappliedReceiptAdmissionError(
                "reconciliation and finance approval authority are required"
            )
        if (
            family.source_count != len(payments)
            or not payments
            or authority.chart_currency is None
        ):
            raise QboUnappliedReceiptAdmissionError(
                "payment_population_conflicts_with_authority"
            )
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            raise QboUnappliedReceiptAdmissionError(
                "active_authorized_branch_is_required"
            )
        scopes = {
            (item.snapshot.realm_id, item.snapshot.accounting_date_cutoff)
            for item in payments
        }
        if len(scopes) != 1 or len(
            {(item.native_id, item.sync_token) for item in payments}
        ) != len(payments):
            raise QboUnappliedReceiptAdmissionError(
                "payment_population_scope_is_invalid"
            )
        realm_id, cutoff = next(iter(scopes))
        authority_digest = _digest(
            {
                "contract": "twelvehats.qbo-unapplied-receipt-admission.v1",
                "company_id": str(context.company.id),
                "realm_id": realm_id,
                "cutoff": cutoff.isoformat(),
                "currency": authority.chart_currency,
                "family_plan_digest": authority.family_plan_digest,
                "accountant_register_digest": authority.accountant_register_digest,
                "payment_count": len(payments),
                "external_mutation_authority": "none",
            }
        )
        created = replayed = held = 0
        for envelope in payments:
            try:
                draft = unapplied_receipt_draft(
                    envelope, cutoff=cutoff, currency=authority.chart_currency
                )
                outcome = await self._receipt(
                    factory,
                    context=context,
                    realm_id=realm_id,
                    branch_id=branch.id,
                    draft=draft,
                    authority_digest=authority_digest,
                    accountant_register_digest=authority.accountant_register_digest,
                )
            except QboUnappliedReceiptAdmissionError:
                outcome = "held"
            created += int(outcome == "created")
            replayed += int(outcome == "replayed")
            held += int(outcome == "held")
        return QboUnappliedReceiptAdmissionResult(
            True, len(payments), created, replayed, held, authority_digest
        )

    @staticmethod
    async def _receipt(
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        realm_id: str,
        branch_id: UUID,
        draft: QboUnappliedReceiptDraft,
        authority_digest: str,
        accountant_register_digest: str,
    ) -> str:
        async with factory() as session, session.begin():
            mapping = await session.scalar(
                select(QboPaymentReceiptSourceMapping).where(
                    QboPaymentReceiptSourceMapping.company_id == context.company.id,
                    QboPaymentReceiptSourceMapping.realm_id == realm_id,
                    QboPaymentReceiptSourceMapping.provider_record_id
                    == draft.provider_id,
                    QboPaymentReceiptSourceMapping.provider_version
                    == draft.provider_version,
                )
            )
            decision = await session.scalar(
                select(QboUnappliedReceiptDecision).where(
                    QboUnappliedReceiptDecision.company_id == context.company.id,
                    QboUnappliedReceiptDecision.branch_id == branch_id,
                    QboUnappliedReceiptDecision.realm_id == realm_id,
                    QboUnappliedReceiptDecision.provider_record_id == draft.provider_id,
                    QboUnappliedReceiptDecision.provider_version
                    == draft.provider_version,
                    QboUnappliedReceiptDecision.source_digest == draft.source_checksum,
                )
            )
            if decision is None or decision.decision_digest != decision_binding_digest(
                decision
            ):
                return "held"
            customer_source = await session.scalar(
                select(CustomerSourceIdentity).where(
                    CustomerSourceIdentity.id == decision.customer_source_identity_id,
                    CustomerSourceIdentity.company_id == context.company.id,
                    CustomerSourceIdentity.branch_id == branch_id,
                    CustomerSourceIdentity.customer_id == decision.customer_id,
                    CustomerSourceIdentity.source_system == "quickbooks_online",
                    CustomerSourceIdentity.source_customer_id
                    == draft.source_customer_id,
                )
            )
            if customer_source is None:
                return "held"
            if (
                decision.treatment != "RETAIN_AS_UNAPPLIED_CUSTOMER_RECEIPT"
                or decision.duplicate_disposition != "PROVEN_UNIQUE"
                or decision.accountant_register_digest != accountant_register_digest
                or decision.currency != draft.currency
                or Decimal(decision.amount) != draft.amount
                or decision.transaction_date.date() != draft.transaction_date
                or decision.approved_by_user_id
                == decision.independently_approved_by_user_id
            ):
                return "held"
            evidence = receipt_evidence_digest(
                draft=draft,
                realm_id=realm_id,
                company_id=context.company.id,
                branch_id=branch_id,
                customer_id=decision.customer_id,
                decision=decision,
            )
            receipt_id = uuid5(
                NAMESPACE_URL,
                f"twelvehats:qbo:{realm_id}:payment:{draft.provider_id}:{draft.provider_version}",
            )
            receipt = await session.scalar(
                select(PaymentReceiptEvidence).where(
                    PaymentReceiptEvidence.company_id == context.company.id,
                    PaymentReceiptEvidence.receipt_id == receipt_id,
                )
            )
            if mapping is not None or receipt is not None:
                return (
                    "replayed"
                    if mapping is not None
                    and receipt is not None
                    and mapping.receipt_evidence_id == receipt.id
                    and mapping.source_digest == draft.source_checksum
                    and mapping.decision_id == decision.id
                    and mapping.evidence_digest == evidence
                    and receipt.customer_id == decision.customer_id
                    and receipt.verified_amount == draft.amount
                    and receipt.available_amount == draft.amount
                    and receipt.evidence_digest == evidence
                    else "held"
                )
            occurred_at = datetime.combine(
                draft.transaction_date, time.min, timezone.utc
            )
            receipt = PaymentReceiptEvidence(
                company_id=context.company.id,
                branch_id=branch_id,
                customer_id=decision.customer_id,
                receipt_id=receipt_id,
                currency=draft.currency,
                verified_amount=draft.amount,
                available_amount=draft.amount,
                occurred_at=occurred_at,
                evidence_digest=evidence,
            )
            session.add(receipt)
            await session.flush()
            session.add(
                QboPaymentReceiptSourceMapping(
                    company_id=context.company.id,
                    branch_id=branch_id,
                    realm_id=realm_id,
                    provider_record_id=draft.provider_id,
                    provider_version=draft.provider_version,
                    source_digest=draft.source_checksum,
                    receipt_evidence_id=receipt.id,
                    decision_id=decision.id,
                    customer_source_identity_id=customer_source.id,
                    deposit_account_reference=draft.deposit_account_reference,
                    evidence_digest=evidence,
                    acquired_at=draft.acquired_at,
                )
            )
            AuditService.stage(
                session,
                AuditEntry(
                    action="qbo.unapplied_receipt.admitted",
                    resource_type="payment_receipt_evidence",
                    resource_id=receipt.id,
                    actor_user_id=context.user.id,
                    company_id=context.company.id,
                    details={
                        "provider_record_id": draft.provider_id,
                        "provider_version": draft.provider_version,
                        "source_checksum": draft.source_checksum,
                        "authority_digest": authority_digest,
                        "duplicate_disposition": "PROVEN_UNIQUE",
                        "invoice_application_authority": "none",
                        "ar_mutation_authority": "none",
                        "posting_authority": "none",
                        "cash_mutation_authority": "none",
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
    try:
        return date.fromisoformat(_text(payload, key))
    except ValueError as error:
        raise QboUnappliedReceiptAdmissionError(
            f"source_{key.lower()}_is_invalid"
        ) from error


def _money(value: object, label: str) -> Decimal:
    if isinstance(value, bool):
        raise QboUnappliedReceiptAdmissionError(f"source_{label}_is_invalid")
    try:
        parsed = Decimal(str(value))
        result = parsed.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as error:
        raise QboUnappliedReceiptAdmissionError(f"source_{label}_is_invalid") from error
    if (
        not result.is_finite()
        or parsed != result
        or abs(result) >= Decimal(10000000000000000)
    ):
        raise QboUnappliedReceiptAdmissionError(f"source_{label}_is_invalid")
    return result


def _has_links(payload: Mapping[str, object]) -> bool:
    direct = payload.get("LinkedTxn")
    if direct is not None:
        if not isinstance(direct, Sequence) or isinstance(direct, (str, bytes)):
            return True
        if direct:
            return True
    lines = payload.get("Line")
    if not isinstance(lines, Sequence) or isinstance(lines, (str, bytes)):
        return False
    for line in lines:
        if not isinstance(line, Mapping) or "LinkedTxn" not in line:
            continue
        linked = line.get("LinkedTxn")
        if not isinstance(linked, Sequence) or isinstance(linked, (str, bytes)):
            return True
        if linked:
            return True
    return False


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


qbo_unapplied_receipt_admission_service = QboUnappliedReceiptAdmissionService()
