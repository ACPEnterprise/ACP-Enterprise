"""Governed QBO card/tax payment evidence with zero financial mutation."""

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

from app.accounting.models import Account, AccountSourceIdentity
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .card_tax_admission_models import (
    QboHistoricalCardTaxPaymentAdmission,
    QboHistoricalCardTaxPaymentHold,
    QboHistoricalCardTaxPaymentLeg,
)
from .contracts import QboSourceEnvelope


class QboCardTaxAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CardTaxLegDraft:
    position: int
    source_account_id: str
    direction: str
    amount: Decimal


@dataclass(frozen=True, slots=True)
class CardTaxDraft:
    family: str
    provider_id: str
    provider_version: str
    source_digest: str
    transaction_date: date
    currency: str
    total: Decimal
    legs: tuple[CardTaxLegDraft, CardTaxLegDraft]
    tax_agency_source_id: str | None = None
    tax_period_start: date | None = None
    tax_period_end: date | None = None


@dataclass(frozen=True, slots=True)
class CardTaxAuthorityRecord:
    family: str
    provider_id: str
    disposition: str
    source_digest: str
    account_mapping_digests: tuple[tuple[str, str], ...]
    duplicate_exclusion_digest: str
    tax_agency_source_id: str | None
    tax_period_start: date | None
    tax_period_end: date | None
    tax_liability_evidence_digest: str | None
    record_digest: str


@dataclass(frozen=True, slots=True)
class CardTaxBindingReceipt:
    realm_id: str
    cutoff: date
    currency: str
    source_manifest_sha256: str
    records: tuple[CardTaxAuthorityRecord, ...]
    digest: str

    def verify(self) -> None:
        unsigned = {
            "contract": "twelvehats.qbo-card-tax-payment-binding-receipt.v1",
            "realm_id": self.realm_id,
            "cutoff": self.cutoff.isoformat(),
            "currency": self.currency,
            "source_manifest_sha256": self.source_manifest_sha256,
            "records": [_record_document(item) for item in self.records],
        }
        if _digest(unsigned) != self.digest:
            raise QboCardTaxAdmissionError("binding_receipt_digest_mismatch")
        keys = [(item.family, item.provider_id) for item in self.records]
        if len(keys) != len(set(keys)):
            raise QboCardTaxAdmissionError("binding_receipt_contains_duplicate_source")
        for item in self.records:
            if item.family not in {"credit_card_payment", "tax_payment"}:
                raise QboCardTaxAdmissionError("binding_family_is_invalid")
            if item.disposition not in {
                "ADMIT_EXACT_SOURCE_EVIDENCE",
                "DUPLICATE_EXISTING_NATIVE",
                "AMBIGUOUS_HELD",
            }:
                raise QboCardTaxAdmissionError("binding_disposition_is_invalid")
            if len(item.source_digest) != 64 or len(item.record_digest) != 64:
                raise QboCardTaxAdmissionError("binding_record_digest_is_invalid")
            unsigned_record = _record_document(item, include_digest=False)
            if _digest(unsigned_record) != item.record_digest:
                raise QboCardTaxAdmissionError("binding_record_digest_mismatch")
            mappings = dict(item.account_mapping_digests)
            if len(mappings) != 2 or any(len(value) != 64 for value in mappings.values()):
                raise QboCardTaxAdmissionError("binding_account_mappings_are_invalid")
            if len(item.duplicate_exclusion_digest) != 64:
                raise QboCardTaxAdmissionError("duplicate_exclusion_digest_is_invalid")
            if item.family == "tax_payment" and (
                not item.tax_agency_source_id
                or not item.tax_period_start
                or not item.tax_period_end
                or item.tax_period_start > item.tax_period_end
                or not item.tax_liability_evidence_digest
                or len(item.tax_liability_evidence_digest) != 64
            ):
                raise QboCardTaxAdmissionError("tax_authority_evidence_is_incomplete")
            if item.family == "credit_card_payment" and any(
                value is not None
                for value in (
                    item.tax_agency_source_id,
                    item.tax_period_start,
                    item.tax_period_end,
                    item.tax_liability_evidence_digest,
                )
            ):
                raise QboCardTaxAdmissionError("card_payment_contains_tax_authority")


@dataclass(frozen=True, slots=True)
class HistoricalCardTaxAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


def load_card_tax_binding_receipt(value: Mapping[str, object]) -> CardTaxBindingReceipt:
    if value.get("contract") != "twelvehats.qbo-card-tax-payment-binding-receipt.v1":
        raise QboCardTaxAdmissionError("binding_receipt_contract_is_invalid")
    raw = value.get("records")
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise QboCardTaxAdmissionError("binding_receipt_records_are_missing")
    records = []
    try:
        for child in raw:
            item = _mapping(child)
            mappings = _mapping(item.get("account_mapping_digests"))
            records.append(
                CardTaxAuthorityRecord(
                    family=_required_text(item, "family"),
                    provider_id=_required_text(item, "provider_id"),
                    disposition=_required_text(item, "disposition"),
                    source_digest=_digest_text(item, "source_digest"),
                    account_mapping_digests=tuple(sorted((str(key), _digest_value(value)) for key, value in mappings.items())),
                    duplicate_exclusion_digest=_digest_text(item, "duplicate_exclusion_digest"),
                    tax_agency_source_id=_optional_text(item, "tax_agency_source_id"),
                    tax_period_start=_optional_date(item, "tax_period_start"),
                    tax_period_end=_optional_date(item, "tax_period_end"),
                    tax_liability_evidence_digest=_optional_digest(item, "tax_liability_evidence_digest"),
                    record_digest=_digest_text(item, "record_digest"),
                )
            )
        receipt = CardTaxBindingReceipt(
            realm_id=_required_text(value, "realm_id"),
            cutoff=date.fromisoformat(_required_text(value, "cutoff")),
            currency=_required_text(value, "currency"),
            source_manifest_sha256=_digest_text(value, "source_manifest_sha256"),
            records=tuple(records),
            digest=_digest_text(value, "digest"),
        )
    except (TypeError, ValueError) as error:
        raise QboCardTaxAdmissionError("binding_receipt_is_invalid") from error
    receipt.verify()
    return receipt


def load_card_tax_binding_receipt_file(path: Path, *, expected_sha256: str) -> CardTaxBindingReceipt:
    if path.is_symlink() or not path.is_file() or len(expected_sha256) != 64:
        raise QboCardTaxAdmissionError("binding_receipt_file_is_invalid")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise QboCardTaxAdmissionError("binding_receipt_file_digest_mismatch")
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QboCardTaxAdmissionError("binding_receipt_file_is_invalid") from error
    return load_card_tax_binding_receipt(_mapping(value))


def historical_card_tax_draft(envelope: QboSourceEnvelope, *, cutoff: date, currency: str) -> CardTaxDraft:
    if envelope.native_entity_type not in {"credit_card_payment", "tax_payment"}:
        raise QboCardTaxAdmissionError("source_family_is_not_card_tax_payment")
    if envelope.snapshot.environment != "production" or envelope.snapshot.accounting_date_cutoff != cutoff:
        raise QboCardTaxAdmissionError("source_snapshot_scope_is_invalid")
    if envelope.currency != currency or currency != "USD" or not envelope.sync_token:
        raise QboCardTaxAdmissionError("source_currency_or_revision_is_invalid")
    payload = envelope.raw_payload
    if _required_text(payload, "Id") != envelope.native_id:
        raise QboCardTaxAdmissionError("source_provider_identity_conflicts")
    transaction_date = _date(payload, "TxnDate")
    if transaction_date > cutoff:
        raise QboCardTaxAdmissionError("source_date_exceeds_cutoff")
    amount = _money(payload.get("Amount", payload.get("TotalAmt")), "amount")
    if amount <= 0:
        raise QboCardTaxAdmissionError("source_amount_is_invalid")
    if envelope.native_entity_type == "credit_card_payment":
        bank = _first_reference(payload, "BankAccountRef", "FromAccountRef")
        card = _first_reference(payload, "CreditCardAccountRef", "ToAccountRef")
        if not bank or not card or bank == card:
            raise QboCardTaxAdmissionError("card_payment_accounts_are_invalid")
        return CardTaxDraft(
            family="credit_card_payment", provider_id=envelope.native_id,
            provider_version=envelope.sync_token, source_digest=envelope.raw_sha256,
            transaction_date=transaction_date, currency=currency, total=amount,
            legs=(CardTaxLegDraft(1, card, "debit", amount), CardTaxLegDraft(2, bank, "credit", amount)),
        )
    bank = _first_reference(payload, "BankAccountRef", "PaymentAccountRef", "AccountRef")
    liability = _first_reference(payload, "TaxLiabilityAccountRef", "LiabilityAccountRef")
    agency = _first_reference(payload, "TaxAgencyRef", "VendorRef")
    start = _optional_payload_date(payload, "TaxPeriodStart", "StartDate")
    end = _optional_payload_date(payload, "TaxPeriodEnd", "EndDate")
    if not bank or not liability or bank == liability or not agency or not start or not end or start > end or end > transaction_date:
        raise QboCardTaxAdmissionError("tax_payment_authority_is_incomplete")
    return CardTaxDraft(
        family="tax_payment", provider_id=envelope.native_id,
        provider_version=envelope.sync_token, source_digest=envelope.raw_sha256,
        transaction_date=transaction_date, currency=currency, total=amount,
        legs=(CardTaxLegDraft(1, liability, "debit", amount), CardTaxLegDraft(2, bank, "credit", amount)),
        tax_agency_source_id=agency, tax_period_start=start, tax_period_end=end,
    )


def assert_card_tax_authority(draft: CardTaxDraft, record: CardTaxAuthorityRecord) -> None:
    if (record.family, record.provider_id, record.source_digest) != (draft.family, draft.provider_id, draft.source_digest):
        raise QboCardTaxAdmissionError("binding_source_identity_conflicts")
    if record.disposition != "ADMIT_EXACT_SOURCE_EVIDENCE":
        raise QboCardTaxAdmissionError(f"binding_disposition_requires_hold:{record.disposition}")
    if set(dict(record.account_mapping_digests)) != {item.source_account_id for item in draft.legs}:
        raise QboCardTaxAdmissionError("binding_account_population_conflicts")
    if draft.family == "tax_payment" and (
        record.tax_agency_source_id != draft.tax_agency_source_id
        or record.tax_period_start != draft.tax_period_start
        or record.tax_period_end != draft.tax_period_end
    ):
        raise QboCardTaxAdmissionError("tax_period_or_agency_conflicts")


class QboCardTaxAdmissionService:
    async def admit(self, factory: async_sessionmaker[AsyncSession], *, context: AuthorizationContext, authority: QboAdmissionAuthority, envelopes: Sequence[tuple[str, QboSourceEnvelope]], binding_receipt: CardTaxBindingReceipt) -> HistoricalCardTaxAdmissionResult:
        binding_receipt.verify()
        sources = tuple(item for _, item in envelopes if item.native_entity_type in {"credit_card_payment", "tax_payment"})
        family_authorities = {item.family: item for item in authority.family_authorities}
        required = {"credit_card_payment": "ADMIT_GOVERNED_HISTORICAL_CREDIT_CARD_PAYMENT_EVIDENCE", "tax_payment": "ADMIT_GOVERNED_HISTORICAL_TAX_PAYMENT_EVIDENCE"}
        if any(family_authorities.get(family) is None or family_authorities[family].disposition != disposition or family_authorities[family].source_count != sum(item.native_entity_type == family for item in sources) for family, disposition in required.items() if any(item.native_entity_type == family for item in sources)):
            return HistoricalCardTaxAdmissionResult(False, len(sources), 0, 0, len(sources), None)
        if not context.has_permission(AccountingPermission.RECONCILE) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboCardTaxAdmissionError("reconciliation_and_finance_approval_are_required")
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            raise QboCardTaxAdmissionError("active_authorized_branch_is_required")
        if not sources or authority.chart_currency is None:
            raise QboCardTaxAdmissionError("source_population_is_empty")
        scopes = {(item.snapshot.realm_id, item.snapshot.accounting_date_cutoff) for item in sources}
        if len(scopes) != 1:
            raise QboCardTaxAdmissionError("source_scope_is_ambiguous")
        realm_id, cutoff = next(iter(scopes))
        if (binding_receipt.realm_id, binding_receipt.cutoff, binding_receipt.currency, binding_receipt.source_manifest_sha256) != (realm_id, cutoff, authority.chart_currency, authority.source_manifest_sha256):
            raise QboCardTaxAdmissionError("binding_receipt_scope_conflicts")
        register = {(item.family, item.provider_id): item for item in binding_receipt.records}
        if set(register) != {(item.native_entity_type, item.native_id) for item in sources}:
            raise QboCardTaxAdmissionError("binding_receipt_population_is_incomplete")
        account_digests = {item.native_id: item.raw_sha256 for _, item in envelopes if item.native_entity_type == "account"}
        authority_digest = _digest({"contract": "twelvehats.qbo-card-tax-payment-evidence-admission.v1", "company_id": str(context.company.id), "branch_id": str(branch.id), "realm_id": realm_id, "cutoff": cutoff.isoformat(), "currency": authority.chart_currency, "source_manifest_sha256": authority.source_manifest_sha256, "bounded_snapshot_sha256": authority.bounded_snapshot_sha256, "family_plan_digest": authority.family_plan_digest, "binding_receipt_digest": binding_receipt.digest, "posting_authority": "none", "provider_write_authority": "none"})
        created = replayed = held = 0
        for envelope in sources:
            try:
                draft = historical_card_tax_draft(envelope, cutoff=cutoff, currency=authority.chart_currency)
                record = register[(draft.family, draft.provider_id)]
                assert_card_tax_authority(draft, record)
                outcome = await self._bind(factory, context=context, branch_id=branch.id, realm_id=realm_id, draft=draft, record=record, receipt_digest=binding_receipt.digest, authority_digest=authority_digest, account_source_digests=account_digests)
            except QboCardTaxAdmissionError as error:
                outcome = await self._hold(factory, context=context, branch_id=branch.id, realm_id=realm_id, envelope=envelope, authority_digest=authority_digest, reason=str(error))
            created += outcome == "created"
            replayed += outcome == "replayed"
            held += outcome == "held"
        return HistoricalCardTaxAdmissionResult(True, len(sources), int(created), int(replayed), int(held), authority_digest)

    async def _bind(self, factory: async_sessionmaker[AsyncSession], *, context: AuthorizationContext, branch_id: UUID, realm_id: str, draft: CardTaxDraft, record: CardTaxAuthorityRecord, receipt_digest: str, authority_digest: str, account_source_digests: Mapping[str, str]) -> str:
        source_ids = {item.source_account_id for item in draft.legs}
        async with factory() as session:
            rows = (await session.execute(select(AccountSourceIdentity, Account).join(Account, Account.id == AccountSourceIdentity.account_id).where(AccountSourceIdentity.company_id == context.company.id, AccountSourceIdentity.source_system == "quickbooks_online", AccountSourceIdentity.source_company_id == realm_id, AccountSourceIdentity.source_account_id.in_(source_ids), Account.company_id == context.company.id, Account.status == "active", Account.effective_from <= draft.transaction_date))).all()
            bindings = {identity.source_account_id: (identity, account) for identity, account in rows if account.effective_to is None or account.effective_to >= draft.transaction_date}
            if set(bindings) != source_ids:
                raise QboCardTaxAdmissionError("source_account_mapping_is_incomplete")
            receipt_mappings = dict(record.account_mapping_digests)
            for source_id in source_ids:
                identity, account = bindings[source_id]
                if account_source_digests.get(source_id) != identity.source_checksum:
                    raise QboCardTaxAdmissionError("source_account_revision_conflicts")
                expected = _digest({"source_account_id": source_id, "identity_id": str(identity.id), "account_id": str(account.id), "source_checksum": identity.source_checksum, "classification": account.classification, "effective_from": account.effective_from.isoformat(), "effective_to": account.effective_to.isoformat() if account.effective_to else None})
                if receipt_mappings[source_id] != expected:
                    raise QboCardTaxAdmissionError("account_mapping_digest_conflicts")
            classifications = [bindings[item.source_account_id][1].classification for item in draft.legs]
            if draft.family == "credit_card_payment" and classifications != ["liability", "asset"]:
                raise QboCardTaxAdmissionError("card_payment_accounts_are_not_liability_and_asset")
            if draft.family == "tax_payment" and classifications != ["liability", "asset"]:
                raise QboCardTaxAdmissionError("tax_payment_accounts_are_not_liability_and_asset")
            account_authority_digest = _digest([{"source_account_id": source_id, "mapping_digest": receipt_mappings[source_id]} for source_id in sorted(source_ids)])
            evidence = _evidence_document(draft, receipt_digest=receipt_digest, duplicate_digest=record.duplicate_exclusion_digest, account_authority_digest=account_authority_digest, authority_digest=authority_digest, tax_liability_digest=record.tax_liability_evidence_digest)
            evidence_digest = _digest(evidence)
            existing = (await session.execute(select(QboHistoricalCardTaxPaymentAdmission).where(QboHistoricalCardTaxPaymentAdmission.company_id == context.company.id, QboHistoricalCardTaxPaymentAdmission.realm_id == realm_id, QboHistoricalCardTaxPaymentAdmission.family == draft.family, QboHistoricalCardTaxPaymentAdmission.provider_transaction_id == draft.provider_id))).scalar_one_or_none()
            if existing:
                if existing.provider_version == draft.provider_version and existing.source_digest == draft.source_digest and existing.evidence_digest == evidence_digest:
                    return "replayed"
                raise QboCardTaxAdmissionError("binding_source_revision_conflicts")
            admission = QboHistoricalCardTaxPaymentAdmission(company_id=context.company.id, branch_id=branch_id, realm_id=realm_id, family=draft.family, provider_transaction_id=draft.provider_id, provider_version=draft.provider_version, source_digest=draft.source_digest, transaction_date=draft.transaction_date, currency=draft.currency, total_amount=draft.total, leg_count=2, tax_agency_source_id=draft.tax_agency_source_id, tax_period_start=draft.tax_period_start, tax_period_end=draft.tax_period_end, binding_receipt_digest=receipt_digest, duplicate_exclusion_digest=record.duplicate_exclusion_digest, account_authority_digest=account_authority_digest, authority_digest=authority_digest, evidence_digest=evidence_digest, status="BOUND_SOURCE_EVIDENCE_NO_POSTING", admitted_by_user_id=context.user.id)
            session.add(admission)
            await session.flush()
            for leg in draft.legs:
                identity, account = bindings[leg.source_account_id]
                leg_doc = {"position": leg.position, "source_account_id": leg.source_account_id, "account_id": str(account.id), "direction": leg.direction, "amount": str(leg.amount), "account_mapping_digest": receipt_mappings[leg.source_account_id]}
                session.add(QboHistoricalCardTaxPaymentLeg(company_id=context.company.id, admission_id=admission.id, position=leg.position, source_account_id=leg.source_account_id, account_source_identity_id=identity.id, account_id=account.id, direction=leg.direction, amount=leg.amount, account_mapping_digest=receipt_mappings[leg.source_account_id], leg_digest=_digest(leg_doc)))
            await session.commit()
            return "created"

    async def _hold(self, factory: async_sessionmaker[AsyncSession], *, context: AuthorizationContext, branch_id: UUID, realm_id: str, envelope: QboSourceEnvelope, authority_digest: str, reason: str) -> str:
        reason_code = reason.split(":", 1)[0][:120]
        evidence = {"family": envelope.native_entity_type, "provider_id": envelope.native_id, "provider_version": envelope.sync_token or "", "source_digest": envelope.raw_sha256, "reason_code": reason_code, "authority_digest": authority_digest}
        hold_digest = _digest(evidence)
        async with factory() as session:
            existing = (await session.execute(select(QboHistoricalCardTaxPaymentHold).where(QboHistoricalCardTaxPaymentHold.company_id == context.company.id, QboHistoricalCardTaxPaymentHold.realm_id == realm_id, QboHistoricalCardTaxPaymentHold.family == envelope.native_entity_type, QboHistoricalCardTaxPaymentHold.provider_transaction_id == envelope.native_id, QboHistoricalCardTaxPaymentHold.provider_version == (envelope.sync_token or ""), QboHistoricalCardTaxPaymentHold.source_digest == envelope.raw_sha256))).scalar_one_or_none()
            if existing:
                return "held"
            session.add(QboHistoricalCardTaxPaymentHold(company_id=context.company.id, branch_id=branch_id, realm_id=realm_id, family=envelope.native_entity_type, provider_transaction_id=envelope.native_id, provider_version=envelope.sync_token or "", source_digest=envelope.raw_sha256, reason_code=reason_code, reason_detail=reason[:1000], authority_digest=authority_digest, hold_digest=hold_digest, evidence=evidence, held_by_user_id=context.user.id))
            await session.commit()
            return "held"


qbo_card_tax_admission_service = QboCardTaxAdmissionService()


def _record_document(item: CardTaxAuthorityRecord, *, include_digest: bool = True) -> dict[str, object]:
    result = {"family": item.family, "provider_id": item.provider_id, "disposition": item.disposition, "source_digest": item.source_digest, "account_mapping_digests": dict(item.account_mapping_digests), "duplicate_exclusion_digest": item.duplicate_exclusion_digest, "tax_agency_source_id": item.tax_agency_source_id, "tax_period_start": item.tax_period_start.isoformat() if item.tax_period_start else None, "tax_period_end": item.tax_period_end.isoformat() if item.tax_period_end else None, "tax_liability_evidence_digest": item.tax_liability_evidence_digest}
    if include_digest:
        result["record_digest"] = item.record_digest
    return result


def _evidence_document(draft: CardTaxDraft, **kwargs: object) -> dict[str, object]:
    return {"family": draft.family, "provider_id": draft.provider_id, "provider_version": draft.provider_version, "source_digest": draft.source_digest, "transaction_date": draft.transaction_date.isoformat(), "currency": draft.currency, "total": str(draft.total), "legs": [{"position": item.position, "source_account_id": item.source_account_id, "direction": item.direction, "amount": str(item.amount)} for item in draft.legs], "tax_agency_source_id": draft.tax_agency_source_id, "tax_period_start": draft.tax_period_start.isoformat() if draft.tax_period_start else None, "tax_period_end": draft.tax_period_end.isoformat() if draft.tax_period_end else None, **kwargs, "posting_authority": "none", "provider_write_authority": "none"}


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise QboCardTaxAdmissionError("evidence_object_is_invalid")
    return value


def _required_text(value: Mapping[str, object], key: str) -> str:
    result = value.get(key)
    if not isinstance(result, str) or not result.strip():
        raise QboCardTaxAdmissionError(f"{key}_is_missing")
    return result.strip()


def _optional_text(value: Mapping[str, object], key: str) -> str | None:
    result = value.get(key)
    return result.strip() if isinstance(result, str) and result.strip() else None


def _digest_value(value: object) -> str:
    if not isinstance(value, str) or len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise QboCardTaxAdmissionError("digest_is_invalid")
    return value


def _digest_text(value: Mapping[str, object], key: str) -> str:
    return _digest_value(value.get(key))


def _optional_digest(value: Mapping[str, object], key: str) -> str | None:
    result = value.get(key)
    return None if result in (None, "") else _digest_value(result)


def _optional_date(value: Mapping[str, object], key: str) -> date | None:
    result = value.get(key)
    return date.fromisoformat(result) if isinstance(result, str) and result else None


def _date(value: Mapping[str, object], key: str) -> date:
    try:
        return date.fromisoformat(_required_text(value, key))
    except ValueError as error:
        raise QboCardTaxAdmissionError(f"{key}_is_invalid") from error


def _optional_payload_date(value: Mapping[str, object], *keys: str) -> date | None:
    for key in keys:
        raw = value.get(key)
        if isinstance(raw, str) and raw:
            try:
                return date.fromisoformat(raw)
            except ValueError as error:
                raise QboCardTaxAdmissionError(f"{key}_is_invalid") from error
    return None


def _money(value: object, name: str) -> Decimal:
    try:
        result = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise QboCardTaxAdmissionError(f"{name}_is_invalid") from error
    return result


def _reference(value: Mapping[str, object], key: str) -> str | None:
    raw = value.get(key)
    if isinstance(raw, Mapping):
        raw = raw.get("value")
    return raw.strip() if isinstance(raw, str) and raw.strip() else None


def _first_reference(value: Mapping[str, object], *keys: str) -> str | None:
    return next((found for key in keys if (found := _reference(value, key))), None)
