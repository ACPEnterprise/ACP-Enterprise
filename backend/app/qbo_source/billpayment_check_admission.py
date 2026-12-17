"""Fail-closed QBO BillPayment/Check evidence admission contracts.

The module deliberately produces evidence decisions only.  It never changes AP,
cash, bank, or ledger state.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.accounting.models import Account
from app.accounts_payable.models import (
    Disbursement,
    DisbursementApplication,
    VendorBill,
)
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .billpayment_check_admission_models import (
    QboHistoricalBillPaymentAllocationEvidence,
    QboHistoricalBillPaymentCheckAdmission,
    QboHistoricalBillPaymentCheckHold,
)
from .contracts import QboSourceEnvelope


class QboBillPaymentCheckAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class BillAllocation:
    provider_bill_id: str
    native_bill_id: str
    amount: Decimal
    evidence_digest: str


@dataclass(frozen=True, slots=True)
class BillPaymentCheckDraft:
    family: str
    provider_id: str
    provider_version: str
    transaction_date: date
    currency: str
    amount: Decimal
    vendor_id: str
    payment_account_id: str
    instrument: str
    allocations: tuple[BillAllocation, ...]
    source_digest: str


@dataclass(frozen=True, slots=True)
class BillPaymentCheckBinding:
    family: str
    provider_id: str
    provider_version: str
    native_vendor_id: str
    native_disbursement_id: str
    native_payment_account_id: str
    native_bill_ids: tuple[str, ...]
    duplicate_disposition: str
    provider_package_digest: str
    vendor_mapping_digest: str
    disbursement_evidence_digest: str
    account_mapping_digest: str
    allocation_set_digest: str
    duplicate_exclusion_digest: str
    digest: str

    def verify(self, draft: BillPaymentCheckDraft) -> None:
        if (self.family, self.provider_id, self.provider_version) != (
            draft.family,
            draft.provider_id,
            draft.provider_version,
        ):
            raise QboBillPaymentCheckAdmissionError("binding_source_revision_mismatch")
        if self.duplicate_disposition != "UNIQUE_EXISTING_NATIVE_DISBURSEMENT":
            raise QboBillPaymentCheckAdmissionError("duplicate_disposition_not_admissible")
        if not all(
            _is_digest(value)
            for value in (
                self.provider_package_digest,
                self.vendor_mapping_digest,
                self.disbursement_evidence_digest,
                self.account_mapping_digest,
                self.allocation_set_digest,
                self.duplicate_exclusion_digest,
                self.digest,
            )
        ):
            raise QboBillPaymentCheckAdmissionError("binding_digest_is_invalid")
        expected_bills = tuple(sorted(item.native_bill_id for item in draft.allocations))
        if tuple(sorted(self.native_bill_ids)) != expected_bills:
            raise QboBillPaymentCheckAdmissionError("binding_bill_set_mismatch")
        unsigned = {
            "contract": "twelvehats.qbo-billpayment-check-binding.v1",
            "family": self.family,
            "provider_id": self.provider_id,
            "provider_version": self.provider_version,
            "native_vendor_id": self.native_vendor_id,
            "native_disbursement_id": self.native_disbursement_id,
            "native_payment_account_id": self.native_payment_account_id,
            "native_bill_ids": list(self.native_bill_ids),
            "duplicate_disposition": self.duplicate_disposition,
            "provider_package_digest": self.provider_package_digest,
            "vendor_mapping_digest": self.vendor_mapping_digest,
            "disbursement_evidence_digest": self.disbursement_evidence_digest,
            "account_mapping_digest": self.account_mapping_digest,
            "allocation_set_digest": self.allocation_set_digest,
            "duplicate_exclusion_digest": self.duplicate_exclusion_digest,
        }
        if _digest(unsigned) != self.digest:
            raise QboBillPaymentCheckAdmissionError("binding_digest_mismatch")


@dataclass(frozen=True, slots=True)
class BillPaymentCheckDecision:
    disposition: str
    hold_code: str | None
    evidence_digest: str


@dataclass(frozen=True, slots=True)
class BillPaymentCheckAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int


def parse_billpayment_check(
    envelope: QboSourceEnvelope, *, cutoff: date, currency: str
) -> BillPaymentCheckDraft:
    family = envelope.native_entity_type
    if family not in {"bill_payment", "check"}:
        raise QboBillPaymentCheckAdmissionError("source_family_is_not_billpayment_check")
    if envelope.snapshot.environment != "production":
        raise QboBillPaymentCheckAdmissionError("source_environment_is_not_production")
    if envelope.snapshot.accounting_date_cutoff != cutoff:
        raise QboBillPaymentCheckAdmissionError("source_cutoff_conflicts_with_authority")
    if envelope.currency != currency or currency != "USD":
        raise QboBillPaymentCheckAdmissionError("source_currency_conflicts_with_authority")
    if not envelope.sync_token:
        raise QboBillPaymentCheckAdmissionError("source_provider_version_is_missing")
    payload = envelope.raw_payload
    if _text(payload, "Id") != envelope.native_id:
        raise QboBillPaymentCheckAdmissionError("source_provider_identity_conflicts")
    transaction_date = date.fromisoformat(_text(payload, "TxnDate"))
    if transaction_date > cutoff:
        raise QboBillPaymentCheckAdmissionError("source_date_exceeds_cutoff")
    if payload.get("PrivateNote") and "fee" in str(payload["PrivateNote"]).lower():
        raise QboBillPaymentCheckAdmissionError("source_fee_requires_accountant_review")
    if payload.get("TxnStatus") in {"Voided", "Deleted"} or payload.get("Void") is True:
        raise QboBillPaymentCheckAdmissionError("source_is_voided")
    vendor_id = _reference(payload.get("VendorRef") or payload.get("EntityRef"))
    account_id = _reference(
        payload.get("BankAccountRef")
        or payload.get("CreditCardAccountRef")
        or payload.get("AccountRef")
    )
    amount = _money(payload.get("TotalAmt"))
    if amount <= 0:
        raise QboBillPaymentCheckAdmissionError("source_amount_is_invalid")
    allocations: list[BillAllocation] = []
    for position, raw_line in enumerate(_sequence(payload.get("Line")), start=1):
        line = _mapping(raw_line)
        line_amount = _money(line.get("Amount"))
        linked = _sequence(line.get("LinkedTxn"))
        if len(linked) != 1:
            raise QboBillPaymentCheckAdmissionError("source_bill_link_is_incomplete")
        link = _mapping(linked[0])
        if str(link.get("TxnType", "")).lower() != "bill":
            raise QboBillPaymentCheckAdmissionError("source_link_is_not_bill")
        provider_bill_id = _text(link, "TxnId")
        native_bill_id = _text(line, "NativeBillId")
        evidence_digest = _text(line, "NativeApplicationEvidenceDigest")
        if not _is_digest(evidence_digest):
            raise QboBillPaymentCheckAdmissionError("native_application_evidence_missing")
        allocations.append(
            BillAllocation(provider_bill_id, native_bill_id, line_amount, evidence_digest)
        )
    if not allocations or sum((a.amount for a in allocations), Decimal(0)) != amount:
        raise QboBillPaymentCheckAdmissionError("source_allocations_do_not_tie")
    instrument = str(payload.get("PayType") or payload.get("PaymentType") or "check").lower()
    return BillPaymentCheckDraft(
        family=family,
        provider_id=envelope.native_id,
        provider_version=envelope.sync_token,
        transaction_date=transaction_date,
        currency=currency,
        amount=amount,
        vendor_id=vendor_id,
        payment_account_id=account_id,
        instrument=instrument,
        allocations=tuple(allocations),
        source_digest=envelope.raw_sha256,
    )


def decide_billpayment_check(
    draft: BillPaymentCheckDraft, binding: BillPaymentCheckBinding
) -> BillPaymentCheckDecision:
    try:
        binding.verify(draft)
    except QboBillPaymentCheckAdmissionError as error:
        return BillPaymentCheckDecision(
            disposition="HOLD",
            hold_code=str(error),
            evidence_digest=_digest(
                {"source_digest": draft.source_digest, "hold_code": str(error)}
            ),
        )
    evidence_digest = _digest(
        {
            "source_digest": draft.source_digest,
            "binding_digest": binding.digest,
            "amount": str(draft.amount),
            "allocations": [
                {
                    "provider_bill_id": item.provider_bill_id,
                    "native_bill_id": item.native_bill_id,
                    "amount": str(item.amount),
                    "evidence_digest": item.evidence_digest,
                }
                for item in draft.allocations
            ],
            "financial_mutation_performed": False,
        }
    )
    return BillPaymentCheckDecision("BOUND_SOURCE_EVIDENCE_NO_POSTING", None, evidence_digest)


def load_binding(value: Mapping[str, object]) -> BillPaymentCheckBinding:
    if value.get("contract") != "twelvehats.qbo-billpayment-check-binding.v1":
        raise QboBillPaymentCheckAdmissionError("binding_contract_is_invalid")
    return BillPaymentCheckBinding(
        family=_text(value, "family"),
        provider_id=_text(value, "provider_id"),
        provider_version=_text(value, "provider_version"),
        native_vendor_id=_text(value, "native_vendor_id"),
        native_disbursement_id=_text(value, "native_disbursement_id"),
        native_payment_account_id=_text(value, "native_payment_account_id"),
        native_bill_ids=tuple(sorted(str(v) for v in _sequence(value.get("native_bill_ids")))),
        duplicate_disposition=_text(value, "duplicate_disposition"),
        provider_package_digest=_text(value, "provider_package_digest"),
        vendor_mapping_digest=_text(value, "vendor_mapping_digest"),
        disbursement_evidence_digest=_text(value, "disbursement_evidence_digest"),
        account_mapping_digest=_text(value, "account_mapping_digest"),
        allocation_set_digest=_text(value, "allocation_set_digest"),
        duplicate_exclusion_digest=_text(value, "duplicate_exclusion_digest"),
        digest=_text(value, "digest"),
    )


def load_binding_register_file(path: Path, *, expected_sha256: str) -> tuple[dict[tuple[str, str], BillPaymentCheckBinding], str]:
    if path.is_symlink() or not path.is_file() or not _is_digest(expected_sha256):
        raise QboBillPaymentCheckAdmissionError("binding_register_file_is_invalid")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise QboBillPaymentCheckAdmissionError("binding_register_file_digest_mismatch")
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QboBillPaymentCheckAdmissionError("binding_register_file_is_invalid") from error
    if not isinstance(value, Mapping) or value.get("contract") != "twelvehats.qbo-billpayment-check-binding-register.v1":
        raise QboBillPaymentCheckAdmissionError("binding_register_contract_is_invalid")
    records = tuple(load_binding(_mapping(item)) for item in _sequence(value.get("records")))
    register_digest = _text(value, "digest")
    unsigned = dict(value); unsigned.pop("digest", None)
    if not _is_digest(register_digest) or _digest(unsigned) != register_digest:
        raise QboBillPaymentCheckAdmissionError("binding_register_digest_mismatch")
    keys = [(item.family, item.provider_id) for item in records]
    if len(keys) != len(set(keys)):
        raise QboBillPaymentCheckAdmissionError("binding_register_contains_duplicates")
    return dict(zip(keys, records, strict=True)), register_digest


class QboBillPaymentCheckAdmissionService:
    """Persist exact source bindings or immutable holds, never financial facts."""

    async def admit(self, factory: async_sessionmaker[AsyncSession], *, context: AuthorizationContext, authority: QboAdmissionAuthority, envelopes: Sequence[tuple[str, QboSourceEnvelope]], bindings: Mapping[tuple[str, str], BillPaymentCheckBinding]) -> BillPaymentCheckAdmissionResult:
        sources = tuple(e for _, e in envelopes if e.native_entity_type in {"bill_payment", "check"})
        required = {"bill_payment": "ADMIT_GOVERNED_HISTORICAL_BILL_PAYMENT_EVIDENCE", "check": "ADMIT_GOVERNED_HISTORICAL_CHECK_EVIDENCE"}
        family_authority = {item.family: item for item in authority.family_authorities}
        if any(family_authority.get(f) is None or family_authority[f].disposition != d or family_authority[f].source_count != sum(e.native_entity_type == f for e in sources) for f, d in required.items() if any(e.native_entity_type == f for e in sources)):
            return BillPaymentCheckAdmissionResult(False, len(sources), 0, 0, len(sources))
        if not context.has_permission(AccountingPermission.RECONCILE) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboBillPaymentCheckAdmissionError("reconciliation_and_finance_approval_are_required")
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids or not authority.chart_currency:
            raise QboBillPaymentCheckAdmissionError("active_authorized_branch_is_required")
        created = replayed = held = 0
        async with factory() as session:
            for envelope in sources:
                try:
                    draft = parse_billpayment_check(envelope, cutoff=envelope.snapshot.accounting_date_cutoff, currency=authority.chart_currency)
                    binding = bindings[(draft.family, draft.provider_id)]
                    decision = decide_billpayment_check(draft, binding)
                    if decision.disposition != "BOUND_SOURCE_EVIDENCE_NO_POSTING":
                        raise QboBillPaymentCheckAdmissionError(decision.hold_code or "binding_held")
                    existing = await session.scalar(select(QboHistoricalBillPaymentCheckAdmission).where(QboHistoricalBillPaymentCheckAdmission.company_id == context.company.id, QboHistoricalBillPaymentCheckAdmission.realm_id == envelope.snapshot.realm_id, QboHistoricalBillPaymentCheckAdmission.family == draft.family, QboHistoricalBillPaymentCheckAdmission.provider_transaction_id == draft.provider_id))
                    if existing is not None:
                        if existing.provider_version != draft.provider_version or existing.source_digest != draft.source_digest or existing.evidence_digest != decision.evidence_digest:
                            raise QboBillPaymentCheckAdmissionError("admitted_source_revision_conflicts")
                        replayed += 1
                        continue
                    vendor_id = UUID(binding.native_vendor_id); disbursement_id = UUID(binding.native_disbursement_id); account_id = UUID(binding.native_payment_account_id)
                    disbursement = await session.scalar(select(Disbursement).where(Disbursement.company_id == context.company.id, Disbursement.id == disbursement_id, Disbursement.vendor_id == vendor_id, Disbursement.status == "recorded", Disbursement.amount == draft.amount, Disbursement.currency == draft.currency, Disbursement.effective_date == draft.transaction_date))
                    account = await session.scalar(select(Account).where(Account.company_id == context.company.id, Account.id == account_id, Account.status == "active"))
                    bill_ids = [UUID(item.native_bill_id) for item in draft.allocations]
                    bills = tuple((await session.scalars(select(VendorBill).where(VendorBill.company_id == context.company.id, VendorBill.id.in_(bill_ids), VendorBill.vendor_id == vendor_id))).all())
                    applications = tuple((await session.scalars(select(DisbursementApplication).where(DisbursementApplication.company_id == context.company.id, DisbursementApplication.disbursement_id == disbursement_id, DisbursementApplication.bill_id.in_(bill_ids), DisbursementApplication.status == "applied"))).all())
                    if disbursement is None or account is None or len(bills) != len(bill_ids) or len(applications) != len(bill_ids) or sum((a.amount for a in applications), Decimal(0)) != draft.amount:
                        raise QboBillPaymentCheckAdmissionError("native_disbursement_allocations_do_not_tie")
                    admission = QboHistoricalBillPaymentCheckAdmission(company_id=context.company.id, branch_id=branch.id, realm_id=envelope.snapshot.realm_id, family=draft.family, provider_transaction_id=draft.provider_id, provider_version=draft.provider_version, source_digest=draft.source_digest, native_vendor_id=vendor_id, native_disbursement_id=disbursement_id, native_payment_account_id=account_id, transaction_date=draft.transaction_date, currency=draft.currency, amount=draft.amount, instrument=draft.instrument, allocation_count=len(draft.allocations), binding_digest=binding.digest, evidence_digest=decision.evidence_digest, status=decision.disposition, admitted_by_user_id=context.user.id)
                    session.add(admission); await session.flush()
                    for position, item in enumerate(draft.allocations, start=1):
                        session.add(QboHistoricalBillPaymentAllocationEvidence(company_id=context.company.id, admission_id=admission.id, position=position, provider_bill_id=item.provider_bill_id, native_bill_id=UUID(item.native_bill_id), amount=item.amount, evidence_digest=item.evidence_digest))
                    created += 1
                except (KeyError, ValueError, QboBillPaymentCheckAdmissionError) as error:
                    code = str(error)[:100]
                    hold = await session.scalar(select(QboHistoricalBillPaymentCheckHold.id).where(QboHistoricalBillPaymentCheckHold.company_id == context.company.id, QboHistoricalBillPaymentCheckHold.realm_id == envelope.snapshot.realm_id, QboHistoricalBillPaymentCheckHold.family == envelope.native_entity_type, QboHistoricalBillPaymentCheckHold.provider_transaction_id == envelope.native_id, QboHistoricalBillPaymentCheckHold.provider_version == (envelope.sync_token or "missing"), QboHistoricalBillPaymentCheckHold.source_digest == envelope.raw_sha256))
                    if hold is None:
                        session.add(QboHistoricalBillPaymentCheckHold(company_id=context.company.id, branch_id=branch.id, realm_id=envelope.snapshot.realm_id, family=envelope.native_entity_type, provider_transaction_id=envelope.native_id, provider_version=envelope.sync_token or "missing", source_digest=envelope.raw_sha256, authority_digest=authority.family_plan_digest, hold_code=code, hold_detail="Held without AP, GL, cash, bank, or provider mutation.", hold_digest=_digest({"source": envelope.raw_sha256, "authority": authority.family_plan_digest, "hold": code}), recorded_by_user_id=context.user.id))
                    held += 1
            await session.commit()
        return BillPaymentCheckAdmissionResult(True, len(sources), created, replayed, held)


qbo_billpayment_check_admission_service = QboBillPaymentCheckAdmissionService()


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _is_digest(value: str) -> bool:
    return len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise QboBillPaymentCheckAdmissionError("source_mapping_is_invalid")
    return value


def _sequence(value: object) -> Sequence[object]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise QboBillPaymentCheckAdmissionError("source_sequence_is_invalid")
    return value


def _text(value: Mapping[str, object], key: str) -> str:
    result = value.get(key)
    if not isinstance(result, str) or not result.strip():
        raise QboBillPaymentCheckAdmissionError(f"source_{key}_is_missing")
    return result.strip()


def _reference(value: object) -> str:
    return _text(_mapping(value), "value")


def _money(value: object) -> Decimal:
    try:
        result = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise QboBillPaymentCheckAdmissionError("source_amount_is_invalid") from error
    return result
