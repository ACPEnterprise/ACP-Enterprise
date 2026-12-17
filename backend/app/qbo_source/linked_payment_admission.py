"""Governed QBO linked-payment evidence admission with zero financial mutation."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.invoicing.models import PaymentReceiptEvidence
from app.operational_migration.hcp_qbo_invoice_crosswalk import CrosswalkReceipt
from app.payments.models import PaymentReceipt, ReceiptEvent
from app.platform.audit.service import AuditEntry, AuditService
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .contracts import QboSourceEnvelope
from .invoice_admission_models import QboHistoricalInvoiceAdmission
from .linked_payment_admission_models import (
    QboHistoricalLinkedPaymentAdmission,
    QboHistoricalLinkedPaymentApplicationEvidence,
    QboHistoricalLinkedPaymentHold,
)

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CENT = Decimal("0.01")


class QboHistoricalLinkedPaymentAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class LinkedPaymentApplicationDraft:
    position: int
    provider_invoice_id: str
    amount: Decimal


@dataclass(frozen=True, slots=True)
class LinkedPaymentDraft:
    provider_id: str
    provider_version: str
    source_customer_id: str
    transaction_date: date
    currency: str
    total: Decimal
    unapplied: Decimal
    applications: tuple[LinkedPaymentApplicationDraft, ...]
    source_digest: str
    acquired_at: datetime


@dataclass(frozen=True, slots=True)
class LinkedPaymentBindingReceipt:
    contract: str
    source_manifest_sha256: str
    invoice_crosswalk_digest: str
    generated_at: str
    bindings: tuple[dict[str, object], ...]
    held_records: tuple[dict[str, object], ...]
    authority: dict[str, object]
    digest: str

    def verify(self) -> None:
        payload = asdict(self)
        expected = payload.pop("digest")
        if (
            self.contract
            != "twelvehats.qbo-linked-payment-binding-receipt.v1"
            or not _is_digest(self.source_manifest_sha256)
            or not _is_digest(self.invoice_crosswalk_digest)
            or _digest(payload) != expected
        ):
            raise QboHistoricalLinkedPaymentAdmissionError(
                "linked_payment_binding_receipt_is_invalid"
            )
        if self.authority != {
            "classification": "READ_ONLY_EXACT_PAYMENT_APPLICATION_BINDING",
            "native_mutation_authority": "none",
            "financial_posting_authority": "none",
            "provider_write_authority": "none",
        }:
            raise QboHistoricalLinkedPaymentAdmissionError(
                "linked_payment_binding_authority_is_invalid"
            )
        seen_provider: set[str] = set()
        seen_receipt: set[str] = set()
        for binding in self.bindings:
            provider = _required_text(binding, "qbo_payment_id")
            receipt = _uuid_text(binding.get("native_receipt_id"), "native_receipt_id")
            if provider in seen_provider or receipt in seen_receipt:
                raise QboHistoricalLinkedPaymentAdmissionError(
                    "linked_payment_binding_identity_is_duplicate"
                )
            seen_provider.add(provider)
            seen_receipt.add(receipt)
            _verify_binding(binding)


@dataclass(frozen=True, slots=True)
class HistoricalLinkedPaymentAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


def load_linked_payment_binding_receipt(
    path: Path, *, expected_sha256: str
) -> LinkedPaymentBindingReceipt:
    if not _is_digest(expected_sha256) or path.is_symlink() or not path.is_file():
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_binding_artifact_is_unavailable"
        )
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_binding_artifact_sha256_mismatch"
        )
    try:
        document = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_binding_artifact_is_invalid"
        ) from error
    if not isinstance(document, Mapping):
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_binding_artifact_is_invalid"
        )
    try:
        receipt = LinkedPaymentBindingReceipt(
            contract=str(document["contract"]),
            source_manifest_sha256=str(document["source_manifest_sha256"]),
            invoice_crosswalk_digest=str(document["invoice_crosswalk_digest"]),
            generated_at=str(document["generated_at"]),
            bindings=tuple(dict(item) for item in document["bindings"]),
            held_records=tuple(dict(item) for item in document["held_records"]),
            authority=dict(document["authority"]),
            digest=str(document["digest"]),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_binding_artifact_is_invalid"
        ) from error
    receipt.verify()
    return receipt


def historical_linked_payment_draft(
    envelope: QboSourceEnvelope, *, cutoff: date, currency: str
) -> LinkedPaymentDraft:
    if envelope.native_entity_type != "payment":
        raise QboHistoricalLinkedPaymentAdmissionError(
            "source_family_is_not_payment"
        )
    if (
        envelope.snapshot.environment != "production"
        or envelope.snapshot.accounting_date_cutoff != cutoff
        or envelope.currency != currency
        or currency != "USD"
        or not envelope.sync_token
        or len(envelope.sync_token) > 80
    ):
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_source_scope_is_invalid"
        )
    payload = envelope.raw_payload
    if _text(payload, "Id") != envelope.native_id:
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_provider_identity_conflicts"
        )
    if any(key in payload for key in ("RefundReceiptRef", "ProcessingFee", "DiscountRef")):
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_fee_refund_or_discount_requires_separate_authority"
        )
    customer = _reference(payload, "CustomerRef")
    transaction_date = _date(payload, "TxnDate")
    total = _money(payload.get("TotalAmt"), "payment_total")
    unapplied = _money(payload.get("UnappliedAmt", 0), "payment_unapplied")
    if not customer or transaction_date > cutoff or total <= 0 or unapplied != 0:
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_header_is_invalid_or_not_fully_applied"
        )
    raw_lines = payload.get("Line")
    if not isinstance(raw_lines, Sequence) or isinstance(raw_lines, (str, bytes)):
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_applications_are_missing"
        )
    applications: list[LinkedPaymentApplicationDraft] = []
    for raw in raw_lines:
        if not isinstance(raw, Mapping):
            raise QboHistoricalLinkedPaymentAdmissionError(
                "linked_payment_application_is_invalid"
            )
        amount = _money(raw.get("Amount"), "payment_application_amount")
        links = raw.get("LinkedTxn")
        if (
            amount <= 0
            or not isinstance(links, Sequence)
            or isinstance(links, (str, bytes))
            or len(links) != 1
            or not isinstance(links[0], Mapping)
            or links[0].get("TxnType") != "Invoice"
        ):
            raise QboHistoricalLinkedPaymentAdmissionError(
                "linked_payment_application_is_incomplete_or_unsupported"
            )
        invoice_id = _required_text(links[0], "TxnId")
        applications.append(
            LinkedPaymentApplicationDraft(
                position=len(applications) + 1,
                provider_invoice_id=invoice_id,
                amount=amount,
            )
        )
    if (
        not applications
        or len({item.provider_invoice_id for item in applications})
        != len(applications)
        or sum((item.amount for item in applications), Decimal("0.00")) != total
    ):
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_applications_do_not_tie"
        )
    return LinkedPaymentDraft(
        provider_id=envelope.native_id,
        provider_version=envelope.sync_token,
        source_customer_id=customer,
        transaction_date=transaction_date,
        currency=currency,
        total=total,
        unapplied=unapplied,
        applications=tuple(applications),
        source_digest=envelope.raw_sha256,
        acquired_at=envelope.acquired_at,
    )


class QboHistoricalLinkedPaymentAdmissionService:
    """Bind exact payment evidence; never apply cash, AR, or ledger facts."""

    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
        invoice_crosswalk: CrosswalkReceipt,
        binding_receipt: LinkedPaymentBindingReceipt,
    ) -> HistoricalLinkedPaymentAdmissionResult:
        invoice_crosswalk.verify()
        binding_receipt.verify()
        payments = tuple(
            envelope
            for _, envelope in envelopes
            if envelope.native_entity_type == "payment"
            and _has_invoice_links(envelope.raw_payload)
        )
        family = next(
            (item for item in authority.family_authorities if item.family == "payment"),
            None,
        )
        if (
            family is None
            or family.disposition
            != "ADMIT_EXACT_LINKED_PAYMENT_APPLICATION_EVIDENCE"
        ):
            return HistoricalLinkedPaymentAdmissionResult(
                False, len(payments), 0, 0, len(payments), None
            )
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboHistoricalLinkedPaymentAdmissionError(
                "reconciliation_and_finance_approval_authority_are_required"
            )
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            raise QboHistoricalLinkedPaymentAdmissionError(
                "active_authorized_branch_is_required"
            )
        if (
            not payments
            or authority.chart_currency is None
            or binding_receipt.source_manifest_sha256
            != authority.source_manifest_sha256
            or binding_receipt.invoice_crosswalk_digest != invoice_crosswalk.digest
        ):
            raise QboHistoricalLinkedPaymentAdmissionError(
                "linked_payment_authority_scope_conflicts"
            )
        scopes = {
            (item.snapshot.realm_id, item.snapshot.accounting_date_cutoff)
            for item in payments
        }
        if len(scopes) != 1 or len(
            {(item.native_id, item.sync_token) for item in payments}
        ) != len(payments):
            raise QboHistoricalLinkedPaymentAdmissionError(
                "linked_payment_population_scope_or_identity_is_invalid"
            )
        realm_id, cutoff = next(iter(scopes))
        authority_digest = _digest(
            {
                "contract": "twelvehats.qbo-linked-payment-admission.v1",
                "company_id": str(context.company.id),
                "branch_id": str(branch.id),
                "realm_id": realm_id,
                "cutoff": cutoff.isoformat(),
                "currency": authority.chart_currency,
                "source_manifest_sha256": authority.source_manifest_sha256,
                "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
                "family_plan_digest": authority.family_plan_digest,
                "invoice_crosswalk_digest": invoice_crosswalk.digest,
                "binding_receipt_digest": binding_receipt.digest,
                "native_mutation_authority": "none",
                "ar_mutation_authority": "none",
                "posting_authority": "none",
                "provider_write_authority": "none",
            }
        )
        exact = {
            str(item["qbo_payment_id"]): item for item in binding_receipt.bindings
        }
        created = replayed = held = 0
        for envelope in payments:
            binding = exact.get(envelope.native_id)
            try:
                if binding is None:
                    raise QboHistoricalLinkedPaymentAdmissionError(
                        "exact_linked_payment_binding_is_missing"
                    )
                draft = historical_linked_payment_draft(
                    envelope, cutoff=cutoff, currency=authority.chart_currency
                )
                outcome = await self._bind(
                    factory,
                    context=context,
                    branch_id=branch.id,
                    realm_id=realm_id,
                    draft=draft,
                    binding=binding,
                    invoice_crosswalk=invoice_crosswalk,
                    binding_receipt_digest=binding_receipt.digest,
                    authority_digest=authority_digest,
                )
            except QboHistoricalLinkedPaymentAdmissionError as error:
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
        return HistoricalLinkedPaymentAdmissionResult(
            True, len(payments), created, replayed, held, authority_digest
        )

    async def _bind(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        branch_id: UUID,
        realm_id: str,
        draft: LinkedPaymentDraft,
        binding: Mapping[str, object],
        invoice_crosswalk: CrosswalkReceipt,
        binding_receipt_digest: str,
        authority_digest: str,
    ) -> str:
        _verify_binding(binding)
        if (
            str(binding.get("company_id")) != str(context.company.id)
            or str(binding.get("branch_id")) != str(branch_id)
            or str(binding.get("qbo_customer_id")) != draft.source_customer_id
            or str(binding.get("currency")) != draft.currency
            or str(binding.get("payment_date")) != draft.transaction_date.isoformat()
            or _money(binding.get("total_amount"), "binding_total") != draft.total
        ):
            raise QboHistoricalLinkedPaymentAdmissionError(
                "linked_payment_binding_scope_or_financials_conflict"
            )
        native_receipt_id = _uuid(binding.get("native_receipt_id"), "native_receipt_id")
        native_customer_id = _uuid(
            binding.get("native_customer_id"), "native_customer_id"
        )
        applications = binding.get("applications")
        assert isinstance(applications, Sequence)
        by_invoice = {
            str(item["qbo_invoice_id"]): item
            for item in applications
            if isinstance(item, Mapping)
        }
        if set(by_invoice) != {item.provider_invoice_id for item in draft.applications}:
            raise QboHistoricalLinkedPaymentAdmissionError(
                "linked_payment_binding_application_population_conflicts"
            )
        crosswalk = {
            str(item["qbo_invoice_id"]): item
            for item in invoice_crosswalk.exact_bindings
        }
        duplicate_digest = _duplicate_exclusion_digest(binding)
        application_set_digest = _digest(
            {
                "source_applications": [asdict(item) for item in draft.applications],
                "binding_applications": applications,
            }
        )
        async with factory() as session, session.begin():
            current = await session.scalar(
                select(QboHistoricalLinkedPaymentAdmission).where(
                    QboHistoricalLinkedPaymentAdmission.company_id
                    == context.company.id,
                    QboHistoricalLinkedPaymentAdmission.realm_id == realm_id,
                    QboHistoricalLinkedPaymentAdmission.provider_payment_id
                    == draft.provider_id,
                )
            )
            if current is not None:
                if (
                    current.provider_version != draft.provider_version
                    or current.source_digest != draft.source_digest
                    or current.native_receipt_id != native_receipt_id
                    or current.binding_receipt_digest != binding_receipt_digest
                    or current.application_set_digest != application_set_digest
                    or current.authority_digest != authority_digest
                ):
                    raise QboHistoricalLinkedPaymentAdmissionError(
                        "admitted_linked_payment_source_revision_changed"
                    )
                return "replayed"
            receipt = await session.scalar(
                select(PaymentReceipt).where(
                    PaymentReceipt.company_id == context.company.id,
                    PaymentReceipt.branch_id == branch_id,
                    PaymentReceipt.id == native_receipt_id,
                    PaymentReceipt.customer_id == native_customer_id,
                )
            )
            receipt_evidence = await session.scalar(
                select(PaymentReceiptEvidence).where(
                    PaymentReceiptEvidence.company_id == context.company.id,
                    PaymentReceiptEvidence.branch_id == branch_id,
                    PaymentReceiptEvidence.customer_id == native_customer_id,
                    PaymentReceiptEvidence.receipt_id == native_receipt_id,
                )
            )
            if (
                receipt is None
                or receipt_evidence is None
                or receipt.currency != draft.currency
                or receipt.captured_amount != draft.total
                or receipt.refunded_amount != 0
                or receipt.disputed_amount != 0
                or receipt.applied_amount != draft.total
                or receipt.available_amount != 0
                or receipt.status != "fully_applied"
                or receipt.captured_at.date() != draft.transaction_date
                or receipt_evidence.currency != draft.currency
                or receipt_evidence.verified_amount != draft.total
            ):
                raise QboHistoricalLinkedPaymentAdmissionError(
                    "successful_native_receipt_evidence_conflicts"
                )
            resolved: list[
                tuple[
                    LinkedPaymentApplicationDraft,
                    QboHistoricalInvoiceAdmission,
                    ReceiptEvent,
                ]
            ] = []
            for application in draft.applications:
                binding_application = by_invoice[application.provider_invoice_id]
                crosswalk_binding = crosswalk.get(application.provider_invoice_id)
                if crosswalk_binding is None:
                    raise QboHistoricalLinkedPaymentAdmissionError(
                        "exact_invoice_crosswalk_binding_is_missing"
                    )
                native_invoice_id = _uuid(
                    binding_application.get("native_invoice_id"), "native_invoice_id"
                )
                if (
                    str(crosswalk_binding.get("native_invoice_id"))
                    != str(native_invoice_id)
                    or str(crosswalk_binding.get("qbo_customer_id"))
                    != draft.source_customer_id
                    or _money(binding_application.get("amount"), "binding_application")
                    != application.amount
                ):
                    raise QboHistoricalLinkedPaymentAdmissionError(
                        "invoice_crosswalk_or_application_amount_conflicts"
                    )
                invoice_admission = await session.scalar(
                    select(QboHistoricalInvoiceAdmission).where(
                        QboHistoricalInvoiceAdmission.company_id
                        == context.company.id,
                        QboHistoricalInvoiceAdmission.branch_id == branch_id,
                        QboHistoricalInvoiceAdmission.realm_id == realm_id,
                        QboHistoricalInvoiceAdmission.provider_invoice_id
                        == application.provider_invoice_id,
                        QboHistoricalInvoiceAdmission.native_invoice_id
                        == native_invoice_id,
                        QboHistoricalInvoiceAdmission.native_customer_id
                        == native_customer_id,
                    )
                )
                event_id = _uuid(
                    binding_application.get("native_receipt_event_id"),
                    "native_receipt_event_id",
                )
                event = await session.scalar(
                    select(ReceiptEvent).where(
                        ReceiptEvent.company_id == context.company.id,
                        ReceiptEvent.receipt_id == native_receipt_id,
                        ReceiptEvent.id == event_id,
                        ReceiptEvent.event_type == "application_observed",
                        ReceiptEvent.invoice_id == native_invoice_id,
                        ReceiptEvent.amount == application.amount,
                    )
                )
                if invoice_admission is None or event is None:
                    raise QboHistoricalLinkedPaymentAdmissionError(
                        "native_invoice_or_application_evidence_is_missing"
                    )
                resolved.append((application, invoice_admission, event))
            if sum((event.amount for _, _, event in resolved), Decimal("0.00")) != draft.total:
                raise QboHistoricalLinkedPaymentAdmissionError(
                    "native_application_evidence_does_not_tie"
                )
            evidence_digest = _digest(
                {
                    "contract": "twelvehats.qbo-linked-payment-evidence.v1",
                    "company_id": str(context.company.id),
                    "branch_id": str(branch_id),
                    "realm_id": realm_id,
                    "draft": asdict(draft),
                    "native_receipt_id": str(native_receipt_id),
                    "native_receipt_evidence_digest": receipt.evidence_digest,
                    "invoice_crosswalk_digest": invoice_crosswalk.digest,
                    "binding_receipt_digest": binding_receipt_digest,
                    "duplicate_exclusion_digest": duplicate_digest,
                    "application_set_digest": application_set_digest,
                    "authority_digest": authority_digest,
                    "native_mutation_authority": "none",
                    "ar_mutation_authority": "none",
                    "posting_authority": "none",
                }
            )
            admission = QboHistoricalLinkedPaymentAdmission(
                company_id=context.company.id,
                branch_id=branch_id,
                realm_id=realm_id,
                provider_payment_id=draft.provider_id,
                provider_version=draft.provider_version,
                source_digest=draft.source_digest,
                qbo_customer_id=draft.source_customer_id,
                native_receipt_id=native_receipt_id,
                native_customer_id=native_customer_id,
                payment_date=draft.transaction_date,
                currency=draft.currency,
                total_amount=draft.total,
                unapplied_amount=draft.unapplied,
                application_count=len(draft.applications),
                binding_receipt_digest=binding_receipt_digest,
                invoice_crosswalk_digest=invoice_crosswalk.digest,
                duplicate_exclusion_digest=duplicate_digest,
                application_set_digest=application_set_digest,
                authority_digest=authority_digest,
                evidence_digest=evidence_digest,
                status="BOUND_EXISTING_NATIVE_RECEIPT_EVIDENCE",
                admitted_by_user_id=context.user.id,
            )
            session.add(admission)
            await session.flush()
            for application, invoice_admission, event in resolved:
                session.add(
                    QboHistoricalLinkedPaymentApplicationEvidence(
                        company_id=context.company.id,
                        admission_id=admission.id,
                        position=application.position,
                        provider_invoice_id=application.provider_invoice_id,
                        invoice_admission_id=invoice_admission.id,
                        native_invoice_id=invoice_admission.native_invoice_id,
                        native_receipt_event_id=event.id,
                        amount=application.amount,
                        application_digest=_digest(asdict(application)),
                        native_application_evidence_digest=event.evidence_digest,
                    )
                )
            AuditService.stage(
                session,
                AuditEntry(
                    action="qbo.historical_linked_payment_evidence.admitted",
                    resource_type="payment_receipt",
                    resource_id=native_receipt_id,
                    actor_user_id=context.user.id,
                    company_id=context.company.id,
                    details={
                        "provider_payment_id": draft.provider_id,
                        "source_digest": draft.source_digest,
                        "authority_digest": authority_digest,
                        "native_receipt_mutated": False,
                        "ar_mutated": False,
                        "journal_posted": False,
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
        code = reason.split(":", 1)[0][:120]
        hold_digest = _digest(
            {
                "provider_payment_id": envelope.native_id,
                "provider_version": envelope.sync_token or "missing",
                "source_digest": envelope.raw_sha256,
                "authority_digest": authority_digest,
                "reason": reason,
            }
        )
        async with factory() as session, session.begin():
            prior = await session.scalar(
                select(QboHistoricalLinkedPaymentHold).where(
                    QboHistoricalLinkedPaymentHold.company_id == context.company.id,
                    QboHistoricalLinkedPaymentHold.realm_id == realm_id,
                    QboHistoricalLinkedPaymentHold.provider_payment_id
                    == envelope.native_id,
                    QboHistoricalLinkedPaymentHold.provider_version
                    == (envelope.sync_token or "missing"),
                    QboHistoricalLinkedPaymentHold.source_digest
                    == envelope.raw_sha256,
                )
            )
            if prior is not None:
                if prior.hold_digest != hold_digest:
                    raise QboHistoricalLinkedPaymentAdmissionError(
                        "linked_payment_hold_evidence_changed"
                    )
                return "held"
            session.add(
                QboHistoricalLinkedPaymentHold(
                    company_id=context.company.id,
                    branch_id=branch_id,
                    realm_id=realm_id,
                    provider_payment_id=envelope.native_id,
                    provider_version=envelope.sync_token or "missing",
                    source_digest=envelope.raw_sha256,
                    reason_code=code,
                    reason_detail=reason,
                    authority_digest=authority_digest,
                    hold_digest=hold_digest,
                    evidence={
                        "native_mutation": False,
                        "financial_mutation": False,
                        "provider_write": False,
                    },
                    held_by_user_id=context.user.id,
                )
            )
        return "held"


def _verify_binding(binding: Mapping[str, object]) -> None:
    _required_text(binding, "qbo_payment_id")
    _required_text(binding, "qbo_customer_id")
    _uuid_text(binding.get("native_receipt_id"), "native_receipt_id")
    _uuid_text(binding.get("native_customer_id"), "native_customer_id")
    _date(binding, "payment_date")
    if _required_text(binding, "currency") != "USD":
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_binding_currency_is_invalid"
        )
    total = _money(binding.get("total_amount"), "binding_total")
    applications = binding.get("applications")
    if (
        total <= 0
        or not isinstance(applications, Sequence)
        or isinstance(applications, (str, bytes))
        or not applications
    ):
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_binding_applications_are_invalid"
        )
    observed: set[str] = set()
    application_total = Decimal("0.00")
    for raw in applications:
        if not isinstance(raw, Mapping):
            raise QboHistoricalLinkedPaymentAdmissionError(
                "linked_payment_binding_application_is_invalid"
            )
        invoice_id = _required_text(raw, "qbo_invoice_id")
        if invoice_id in observed:
            raise QboHistoricalLinkedPaymentAdmissionError(
                "linked_payment_binding_application_is_duplicate"
            )
        observed.add(invoice_id)
        _uuid_text(raw.get("native_invoice_id"), "native_invoice_id")
        _uuid_text(raw.get("native_receipt_event_id"), "native_receipt_event_id")
        application_total += _money(raw.get("amount"), "binding_application")
    if application_total != total:
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_binding_applications_do_not_tie"
        )
    _duplicate_exclusion_digest(binding)
    if _digest({key: value for key, value in binding.items() if key != "binding_digest"}) != binding.get("binding_digest"):
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_binding_digest_mismatch"
        )


def _duplicate_exclusion_digest(binding: Mapping[str, object]) -> str:
    exclusions = binding.get("duplicate_exclusions")
    if not isinstance(exclusions, Mapping) or set(exclusions) != {
        "hcp",
        "manual",
        "processor",
    }:
        raise QboHistoricalLinkedPaymentAdmissionError(
            "linked_payment_duplicate_exclusions_are_incomplete"
        )
    normalized: dict[str, dict[str, str]] = {}
    for source in ("hcp", "manual", "processor"):
        evidence = exclusions.get(source)
        if (
            not isinstance(evidence, Mapping)
            or evidence.get("disposition")
            not in {"NO_CONFLICTING_RECEIPT", "SAME_NATIVE_RECEIPT"}
            or not _is_digest(evidence.get("evidence_digest"))
        ):
            raise QboHistoricalLinkedPaymentAdmissionError(
                "linked_payment_duplicate_exclusion_is_invalid"
            )
        normalized[source] = {
            "disposition": str(evidence["disposition"]),
            "evidence_digest": str(evidence["evidence_digest"]),
        }
    return _digest(normalized)


def _has_invoice_links(payload: Mapping[str, object]) -> bool:
    lines = payload.get("Line")
    return isinstance(lines, Sequence) and not isinstance(lines, (str, bytes)) and any(
        isinstance(line, Mapping) and bool(line.get("LinkedTxn")) for line in lines
    )


def _text(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return value.strip() if isinstance(value, str) else ""


def _required_text(payload: Mapping[str, object], key: str) -> str:
    value = _text(payload, key)
    if not value:
        raise QboHistoricalLinkedPaymentAdmissionError(f"{key}_is_missing")
    return value


def _reference(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return _text(value, "value") if isinstance(value, Mapping) else ""


def _date(payload: Mapping[str, object], key: str) -> date:
    try:
        return date.fromisoformat(_required_text(payload, key))
    except ValueError as error:
        raise QboHistoricalLinkedPaymentAdmissionError(
            f"source_{key.lower()}_is_invalid"
        ) from error


def _money(value: object, label: str) -> Decimal:
    if isinstance(value, bool):
        raise QboHistoricalLinkedPaymentAdmissionError(f"source_{label}_is_invalid")
    try:
        raw = Decimal(str(value))
        amount = raw.quantize(_CENT)
    except (InvalidOperation, ValueError) as error:
        raise QboHistoricalLinkedPaymentAdmissionError(
            f"source_{label}_is_invalid"
        ) from error
    if not amount.is_finite() or raw != amount or amount < 0:
        raise QboHistoricalLinkedPaymentAdmissionError(f"source_{label}_is_invalid")
    return amount


def _uuid(value: object, label: str) -> UUID:
    try:
        return UUID(str(value))
    except ValueError as error:
        raise QboHistoricalLinkedPaymentAdmissionError(f"{label}_is_invalid") from error


def _uuid_text(value: object, label: str) -> str:
    return str(_uuid(value, label))


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


qbo_historical_linked_payment_admission_service = (
    QboHistoricalLinkedPaymentAdmissionService()
)
