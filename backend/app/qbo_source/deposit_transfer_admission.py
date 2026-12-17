"""Governed QBO Deposit/Transfer evidence admission with no financial mutation."""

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
from .contracts import QboSourceEnvelope
from .deposit_transfer_admission_models import (
    QboHistoricalCashEvidenceAdmission,
    QboHistoricalCashEvidenceHold,
    QboHistoricalCashEvidenceLeg,
)


class QboDepositTransferAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CashEvidenceLegDraft:
    position: int
    source_line_id: str
    source_account_id: str
    direction: str
    amount: Decimal
    linked_transaction_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CashEvidenceDraft:
    family: str
    provider_id: str
    provider_version: str
    transaction_date: date
    currency: str
    total: Decimal
    primary_account_id: str
    legs: tuple[CashEvidenceLegDraft, ...]
    source_digest: str


@dataclass(frozen=True, slots=True)
class DuplicateDisposition:
    family: str
    provider_id: str
    disposition: str
    linked_transaction_ids: tuple[str, ...]
    related_provider_transaction_id: str | None
    evidence_digest: str


@dataclass(frozen=True, slots=True)
class DuplicateExclusionRegister:
    realm_id: str
    cutoff: date
    source_manifest_sha256: str
    records: tuple[DuplicateDisposition, ...]
    digest: str

    def verify(self) -> None:
        if len(self.source_manifest_sha256) != 64:
            raise QboDepositTransferAdmissionError(
                "duplicate_register_source_manifest_is_invalid"
            )
        unsigned = {
            "contract": "twelvehats.qbo-deposit-transfer-duplicate-register.v1",
            "realm_id": self.realm_id,
            "cutoff": self.cutoff.isoformat(),
            "source_manifest_sha256": self.source_manifest_sha256,
            "records": [
                {
                    "family": item.family,
                    "provider_id": item.provider_id,
                    "disposition": item.disposition,
                    "linked_transaction_ids": list(item.linked_transaction_ids),
                    "related_provider_transaction_id": (
                        item.related_provider_transaction_id
                    ),
                    "evidence_digest": item.evidence_digest,
                }
                for item in self.records
            ],
        }
        if _digest(unsigned) != self.digest:
            raise QboDepositTransferAdmissionError(
                "duplicate_register_digest_mismatch"
            )
        keys = [(item.family, item.provider_id) for item in self.records]
        if len(keys) != len(set(keys)):
            raise QboDepositTransferAdmissionError(
                "duplicate_register_contains_duplicate_source"
            )
        for item in self.records:
            if (
                item.family not in {"deposit", "transfer"}
                or len(item.evidence_digest) != 64
                or item.disposition
                not in {
                    "UNIQUE_EXTERNAL_DEPOSIT",
                    "DEPOSIT_OF_EXISTING_RECEIPTS",
                    "INTER_ACCOUNT_TRANSFER",
                    "DUPLICATE_EXISTING_NATIVE",
                    "AMBIGUOUS_HELD",
                }
            ):
                raise QboDepositTransferAdmissionError(
                    "duplicate_register_record_is_invalid"
                )


@dataclass(frozen=True, slots=True)
class HistoricalCashAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


@dataclass(frozen=True, slots=True)
class _AccountBinding:
    identity: AccountSourceIdentity
    account: Account


def load_duplicate_exclusion_register(
    value: Mapping[str, object],
) -> DuplicateExclusionRegister:
    if value.get("contract") != "twelvehats.qbo-deposit-transfer-duplicate-register.v1":
        raise QboDepositTransferAdmissionError(
            "duplicate_register_contract_is_invalid"
        )
    records = value.get("records")
    if not isinstance(records, Sequence) or isinstance(records, (str, bytes)):
        raise QboDepositTransferAdmissionError(
            "duplicate_register_records_are_missing"
        )
    try:
        parsed = DuplicateExclusionRegister(
            realm_id=_required_text(value, "realm_id"),
            cutoff=date.fromisoformat(_required_text(value, "cutoff")),
            source_manifest_sha256=_digest_text(value, "source_manifest_sha256"),
            records=tuple(
                DuplicateDisposition(
                    family=_required_text(_mapping(item), "family"),
                    provider_id=_required_text(_mapping(item), "provider_id"),
                    disposition=_required_text(_mapping(item), "disposition"),
                    linked_transaction_ids=tuple(
                        sorted(_string_sequence(_mapping(item).get("linked_transaction_ids", ())))
                    ),
                    related_provider_transaction_id=_optional_text(
                        _mapping(item), "related_provider_transaction_id"
                    ),
                    evidence_digest=_digest_text(_mapping(item), "evidence_digest"),
                )
                for item in records
            ),
            digest=_digest_text(value, "digest"),
        )
    except (TypeError, ValueError) as error:
        raise QboDepositTransferAdmissionError(
            "duplicate_register_is_invalid"
        ) from error
    parsed.verify()
    return parsed


def load_duplicate_exclusion_register_file(
    path: Path, *, expected_sha256: str
) -> DuplicateExclusionRegister:
    if (
        path.is_symlink()
        or not path.is_file()
        or len(expected_sha256) != 64
        or any(char not in "0123456789abcdef" for char in expected_sha256)
    ):
        raise QboDepositTransferAdmissionError(
            "duplicate_register_file_is_invalid"
        )
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise QboDepositTransferAdmissionError(
            "duplicate_register_file_digest_mismatch"
        )
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QboDepositTransferAdmissionError(
            "duplicate_register_file_is_invalid"
        ) from error
    if not isinstance(value, Mapping):
        raise QboDepositTransferAdmissionError(
            "duplicate_register_file_is_invalid"
        )
    return load_duplicate_exclusion_register(value)


def historical_cash_draft(
    envelope: QboSourceEnvelope, *, cutoff: date, currency: str
) -> CashEvidenceDraft:
    if envelope.native_entity_type not in {"deposit", "transfer"}:
        raise QboDepositTransferAdmissionError("source_family_is_not_deposit_transfer")
    if envelope.snapshot.environment != "production":
        raise QboDepositTransferAdmissionError("source_environment_is_not_production")
    if envelope.snapshot.accounting_date_cutoff != cutoff:
        raise QboDepositTransferAdmissionError("source_cutoff_conflicts_with_authority")
    if envelope.currency != currency or currency != "USD":
        raise QboDepositTransferAdmissionError("source_currency_conflicts_with_authority")
    if not envelope.sync_token or len(envelope.sync_token) > 80:
        raise QboDepositTransferAdmissionError("source_provider_version_is_missing")
    payload = envelope.raw_payload
    if _required_text(payload, "Id") != envelope.native_id:
        raise QboDepositTransferAdmissionError("source_provider_identity_conflicts")
    source_currency = _reference(payload, "CurrencyRef")
    if source_currency and source_currency != currency:
        raise QboDepositTransferAdmissionError(
            "source_payload_currency_conflicts_with_authority"
        )
    transaction_date = _date(payload, "TxnDate")
    if transaction_date > cutoff:
        raise QboDepositTransferAdmissionError("source_date_exceeds_cutoff")
    if envelope.native_entity_type == "deposit":
        return _deposit_draft(envelope, transaction_date=transaction_date)
    return _transfer_draft(envelope, transaction_date=transaction_date)


def _deposit_draft(
    envelope: QboSourceEnvelope, *, transaction_date: date
) -> CashEvidenceDraft:
    payload = envelope.raw_payload
    primary_account = _reference(payload, "DepositToAccountRef")
    total = _money(payload.get("TotalAmt"), "deposit_total")
    raw_lines = payload.get("Line")
    if (
        not primary_account
        or total <= 0
        or not isinstance(raw_lines, Sequence)
        or isinstance(raw_lines, (str, bytes))
    ):
        raise QboDepositTransferAdmissionError("deposit_header_or_lines_are_invalid")
    legs: list[CashEvidenceLegDraft] = []
    for raw_value in raw_lines:
        raw = _mapping(raw_value)
        if raw.get("DetailType") != "DepositLineDetail":
            raise QboDepositTransferAdmissionError("deposit_line_type_is_unsupported")
        detail = _mapping(raw.get("DepositLineDetail"))
        account_id = _reference(detail, "AccountRef")
        line_id = _required_text(raw, "Id")
        amount = _money(raw.get("Amount"), "deposit_line_amount")
        linked = _linked_transaction_ids(raw.get("LinkedTxn", ()))
        if not account_id or amount <= 0 or account_id == primary_account:
            raise QboDepositTransferAdmissionError("deposit_line_is_incomplete")
        legs.append(
            CashEvidenceLegDraft(
                position=len(legs) + 1,
                source_line_id=line_id,
                source_account_id=account_id,
                direction="in",
                amount=amount,
                linked_transaction_ids=linked,
            )
        )
    if (
        not legs
        or len({item.source_line_id for item in legs}) != len(legs)
        or sum((item.amount for item in legs), Decimal("0.00")) != total
    ):
        raise QboDepositTransferAdmissionError("deposit_lines_do_not_tie")
    return CashEvidenceDraft(
        family="deposit",
        provider_id=envelope.native_id,
        provider_version=envelope.sync_token or "",
        transaction_date=transaction_date,
        currency=envelope.currency or "",
        total=total,
        primary_account_id=primary_account,
        legs=tuple(legs),
        source_digest=envelope.raw_sha256,
    )


def _transfer_draft(
    envelope: QboSourceEnvelope, *, transaction_date: date
) -> CashEvidenceDraft:
    payload = envelope.raw_payload
    source_account = _reference(payload, "FromAccountRef")
    target_account = _reference(payload, "ToAccountRef")
    amount = _money(payload.get("Amount"), "transfer_amount")
    if (
        not source_account
        or not target_account
        or source_account == target_account
        or amount <= 0
    ):
        raise QboDepositTransferAdmissionError("transfer_legs_are_invalid")
    return CashEvidenceDraft(
        family="transfer",
        provider_id=envelope.native_id,
        provider_version=envelope.sync_token or "",
        transaction_date=transaction_date,
        currency=envelope.currency or "",
        total=amount,
        primary_account_id=target_account,
        legs=(
            CashEvidenceLegDraft(
                position=1,
                source_line_id=f"{envelope.native_id}:from",
                source_account_id=source_account,
                direction="out",
                amount=amount,
                linked_transaction_ids=(),
            ),
            CashEvidenceLegDraft(
                position=2,
                source_line_id=f"{envelope.native_id}:to",
                source_account_id=target_account,
                direction="in",
                amount=amount,
                linked_transaction_ids=(),
            ),
        ),
        source_digest=envelope.raw_sha256,
    )


def assert_duplicate_disposition(
    draft: CashEvidenceDraft, disposition: DuplicateDisposition
) -> None:
    if disposition.family != draft.family or disposition.provider_id != draft.provider_id:
        raise QboDepositTransferAdmissionError("duplicate_disposition_identity_conflicts")
    if disposition.disposition in {"DUPLICATE_EXISTING_NATIVE", "AMBIGUOUS_HELD"}:
        raise QboDepositTransferAdmissionError(
            f"duplicate_disposition_requires_hold:{disposition.disposition}"
        )
    links = tuple(
        sorted({item for leg in draft.legs for item in leg.linked_transaction_ids})
    )
    if draft.family == "deposit":
        expected = (
            "DEPOSIT_OF_EXISTING_RECEIPTS" if links else "UNIQUE_EXTERNAL_DEPOSIT"
        )
        if disposition.disposition != expected:
            raise QboDepositTransferAdmissionError(
                "deposit_duplicate_disposition_conflicts_with_source"
            )
        if tuple(sorted(disposition.linked_transaction_ids)) != links:
            raise QboDepositTransferAdmissionError(
                "deposit_payment_links_conflict_with_duplicate_register"
            )
    elif (
        disposition.disposition != "INTER_ACCOUNT_TRANSFER"
        or disposition.linked_transaction_ids
        or not disposition.related_provider_transaction_id
    ):
        raise QboDepositTransferAdmissionError(
            "transfer_duplicate_disposition_is_incomplete"
        )


class QboDepositTransferAdmissionService:
    """Persist evidence/holds only; never mutate native financial facts."""

    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
        duplicate_register: DuplicateExclusionRegister,
    ) -> HistoricalCashAdmissionResult:
        duplicate_register.verify()
        sources = tuple(
            envelope
            for _, envelope in envelopes
            if envelope.native_entity_type in {"deposit", "transfer"}
        )
        expected_dispositions = {
            "deposit": "ADMIT_GOVERNED_HISTORICAL_DEPOSIT_EVIDENCE",
            "transfer": "ADMIT_GOVERNED_HISTORICAL_TRANSFER_EVIDENCE",
        }
        family_authorities = {
            item.family: item for item in authority.family_authorities
        }
        if any(
            family_authorities.get(family) is None
            or family_authorities[family].disposition != disposition
            or family_authorities[family].source_count
            != sum(item.native_entity_type == family for item in sources)
            for family, disposition in expected_dispositions.items()
            if any(item.native_entity_type == family for item in sources)
        ):
            return HistoricalCashAdmissionResult(
                False, len(sources), 0, 0, len(sources), None
            )
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboDepositTransferAdmissionError(
                "reconciliation_and_finance_approval_are_required"
            )
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            raise QboDepositTransferAdmissionError(
                "active_authorized_branch_is_required"
            )
        if not sources or authority.chart_currency is None:
            raise QboDepositTransferAdmissionError("source_population_is_empty")
        scopes = {
            (item.snapshot.realm_id, item.snapshot.accounting_date_cutoff)
            for item in sources
        }
        if len(scopes) != 1:
            raise QboDepositTransferAdmissionError("source_scope_is_ambiguous")
        realm_id, cutoff = next(iter(scopes))
        account_source_digests: dict[str, str] = {}
        for _, envelope in envelopes:
            if envelope.native_entity_type != "account":
                continue
            if (
                envelope.snapshot.realm_id != realm_id
                or envelope.snapshot.accounting_date_cutoff != cutoff
                or envelope.snapshot.environment != "production"
                or envelope.currency not in (None, authority.chart_currency)
                or not envelope.sync_token
                or envelope.native_id in account_source_digests
            ):
                raise QboDepositTransferAdmissionError(
                    "account_source_authority_is_invalid"
                )
            account_source_digests[envelope.native_id] = envelope.raw_sha256
        if (
            duplicate_register.realm_id != realm_id
            or duplicate_register.cutoff != cutoff
            or duplicate_register.source_manifest_sha256
            != authority.source_manifest_sha256
        ):
            raise QboDepositTransferAdmissionError(
                "duplicate_register_scope_conflicts_with_authority"
            )
        register = {
            (item.family, item.provider_id): item
            for item in duplicate_register.records
        }
        if set(register) != {
            (item.native_entity_type, item.native_id) for item in sources
        }:
            raise QboDepositTransferAdmissionError(
                "duplicate_register_population_is_incomplete"
            )
        authority_digest = _digest(
            {
                "contract": "twelvehats.qbo-deposit-transfer-evidence-admission.v1",
                "company_id": str(context.company.id),
                "branch_id": str(branch.id),
                "realm_id": realm_id,
                "cutoff": cutoff.isoformat(),
                "currency": authority.chart_currency,
                "source_manifest_sha256": authority.source_manifest_sha256,
                "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
                "family_plan_digest": authority.family_plan_digest,
                "duplicate_register_digest": duplicate_register.digest,
                "deposit_count": sum(
                    item.native_entity_type == "deposit" for item in sources
                ),
                "transfer_count": sum(
                    item.native_entity_type == "transfer" for item in sources
                ),
                "bank_mutation_authority": "none",
                "cash_mutation_authority": "none",
                "posting_authority": "none",
                "provider_write_authority": "none",
            }
        )
        created = replayed = held = 0
        for envelope in sources:
            try:
                draft = historical_cash_draft(
                    envelope, cutoff=cutoff, currency=authority.chart_currency
                )
                disposition = register[(draft.family, draft.provider_id)]
                assert_duplicate_disposition(draft, disposition)
                outcome = await self._bind(
                    factory,
                    context=context,
                    branch_id=branch.id,
                    realm_id=realm_id,
                    draft=draft,
                    disposition=disposition,
                    duplicate_register_digest=duplicate_register.digest,
                    authority_digest=authority_digest,
                    account_source_digests=account_source_digests,
                )
            except QboDepositTransferAdmissionError as error:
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
        return HistoricalCashAdmissionResult(
            True, len(sources), created, replayed, held, authority_digest
        )

    async def _bind(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        branch_id: UUID,
        realm_id: str,
        draft: CashEvidenceDraft,
        disposition: DuplicateDisposition,
        duplicate_register_digest: str,
        authority_digest: str,
        account_source_digests: Mapping[str, str],
    ) -> str:
        source_ids = {draft.primary_account_id} | {
            item.source_account_id for item in draft.legs
        }
        async with factory() as session:
            rows = (
                await session.execute(
                    select(AccountSourceIdentity, Account)
                    .join(Account, Account.id == AccountSourceIdentity.account_id)
                    .where(
                        AccountSourceIdentity.company_id == context.company.id,
                        AccountSourceIdentity.source_system == "quickbooks_online",
                        AccountSourceIdentity.source_company_id == realm_id,
                        AccountSourceIdentity.source_account_id.in_(source_ids),
                        Account.company_id == context.company.id,
                        Account.status == "active",
                        Account.effective_from <= draft.transaction_date,
                    )
                )
            ).all()
            bindings = {
                identity.source_account_id: _AccountBinding(identity, account)
                for identity, account in rows
                if account.effective_to is None
                or account.effective_to >= draft.transaction_date
            }
            if set(bindings) != source_ids:
                raise QboDepositTransferAdmissionError(
                    "source_account_mapping_is_incomplete"
                )
            if any(
                account_source_digests.get(source_id)
                != bindings[source_id].identity.source_checksum
                for source_id in source_ids
            ):
                raise QboDepositTransferAdmissionError(
                    "source_account_revision_conflicts_with_current_mapping"
                )
            primary = bindings[draft.primary_account_id]
            if primary.account.classification != "asset":
                raise QboDepositTransferAdmissionError(
                    "primary_cash_account_must_be_asset"
                )
            if draft.family == "transfer" and any(
                bindings[item.source_account_id].account.classification != "asset"
                for item in draft.legs
            ):
                raise QboDepositTransferAdmissionError(
                    "transfer_accounts_must_be_assets"
                )
            if draft.family == "deposit" and any(
                bindings[item.source_account_id].account.classification == "asset"
                and disposition.disposition == "UNIQUE_EXTERNAL_DEPOSIT"
                for item in draft.legs
            ):
                raise QboDepositTransferAdmissionError(
                    "asset_to_asset_deposit_requires_transfer_disposition"
                )
            account_authority_digest = _digest(
                [
                    {
                        "source_account_id": source_id,
                        "identity_id": str(bindings[source_id].identity.id),
                        "account_id": str(bindings[source_id].account.id),
                        "source_checksum": bindings[source_id].identity.source_checksum,
                        "classification": bindings[source_id].account.classification,
                        "effective_from": bindings[source_id].account.effective_from.isoformat(),
                        "effective_to": (
                            bindings[source_id].account.effective_to.isoformat()
                            if bindings[source_id].account.effective_to
                            else None
                        ),
                    }
                    for source_id in sorted(source_ids)
                ]
            )
            evidence = {
                "family": draft.family,
                "provider_id": draft.provider_id,
                "provider_version": draft.provider_version,
                "source_digest": draft.source_digest,
                "transaction_date": draft.transaction_date.isoformat(),
                "currency": draft.currency,
                "total": str(draft.total),
                "primary_account_id": draft.primary_account_id,
                "legs": [
                    {
                        "position": item.position,
                        "source_line_id": item.source_line_id,
                        "source_account_id": item.source_account_id,
                        "direction": item.direction,
                        "amount": str(item.amount),
                        "linked_transaction_ids": list(item.linked_transaction_ids),
                    }
                    for item in draft.legs
                ],
                "duplicate_disposition": disposition.disposition,
                "duplicate_evidence_digest": disposition.evidence_digest,
                "related_provider_transaction_id": (
                    disposition.related_provider_transaction_id
                ),
                "duplicate_register_digest": duplicate_register_digest,
                "account_authority_digest": account_authority_digest,
                "authority_digest": authority_digest,
            }
            evidence_digest = _digest(evidence)
            existing = await session.scalar(
                select(QboHistoricalCashEvidenceAdmission).where(
                    QboHistoricalCashEvidenceAdmission.company_id
                    == context.company.id,
                    QboHistoricalCashEvidenceAdmission.realm_id == realm_id,
                    QboHistoricalCashEvidenceAdmission.family == draft.family,
                    QboHistoricalCashEvidenceAdmission.provider_transaction_id
                    == draft.provider_id,
                )
            )
            if existing is not None:
                if existing.evidence_digest != evidence_digest:
                    raise QboDepositTransferAdmissionError(
                        "source_revision_conflicts_with_existing_evidence"
                    )
                return "replayed"
            admission = QboHistoricalCashEvidenceAdmission(
                company_id=context.company.id,
                branch_id=branch_id,
                realm_id=realm_id,
                family=draft.family,
                provider_transaction_id=draft.provider_id,
                provider_version=draft.provider_version,
                source_digest=draft.source_digest,
                transaction_date=draft.transaction_date,
                currency=draft.currency,
                total_amount=draft.total,
                primary_account_source_identity_id=primary.identity.id,
                primary_account_id=primary.account.id,
                leg_count=len(draft.legs),
                duplicate_disposition=disposition.disposition,
                related_provider_transaction_id=(
                    disposition.related_provider_transaction_id
                ),
                duplicate_register_digest=duplicate_register_digest,
                account_authority_digest=account_authority_digest,
                authority_digest=authority_digest,
                evidence_digest=evidence_digest,
                status="BOUND_SOURCE_EVIDENCE_NO_POSTING",
                admitted_by_user_id=context.user.id,
            )
            session.add(admission)
            await session.flush()
            for item in draft.legs:
                binding = bindings[item.source_account_id]
                mapping_digest = _digest(
                    {
                        "source_account_id": item.source_account_id,
                        "identity_id": str(binding.identity.id),
                        "account_id": str(binding.account.id),
                        "source_checksum": binding.identity.source_checksum,
                    }
                )
                session.add(
                    QboHistoricalCashEvidenceLeg(
                        company_id=context.company.id,
                        admission_id=admission.id,
                        position=item.position,
                        source_line_id=item.source_line_id,
                        source_account_id=item.source_account_id,
                        account_source_identity_id=binding.identity.id,
                        account_id=binding.account.id,
                        direction=item.direction,
                        amount=item.amount,
                        linked_transaction_ids=list(item.linked_transaction_ids),
                        account_mapping_digest=mapping_digest,
                        leg_digest=_digest(
                            {
                                "evidence_digest": evidence_digest,
                                "position": item.position,
                                "source_line_id": item.source_line_id,
                                "direction": item.direction,
                                "amount": str(item.amount),
                                "mapping_digest": mapping_digest,
                                "linked_transaction_ids": list(
                                    item.linked_transaction_ids
                                ),
                            }
                        ),
                    )
                )
            await session.commit()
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
        evidence = {
            "family": envelope.native_entity_type,
            "provider_id": envelope.native_id,
            "provider_version": envelope.sync_token or "missing",
            "source_digest": envelope.raw_sha256,
            "reason_code": reason_code,
            "reason": reason,
            "authority_digest": authority_digest,
        }
        hold_digest = _digest(evidence)
        async with factory() as session:
            existing = await session.scalar(
                select(QboHistoricalCashEvidenceHold).where(
                    QboHistoricalCashEvidenceHold.company_id == context.company.id,
                    QboHistoricalCashEvidenceHold.realm_id == realm_id,
                    QboHistoricalCashEvidenceHold.family
                    == envelope.native_entity_type,
                    QboHistoricalCashEvidenceHold.provider_transaction_id
                    == envelope.native_id,
                    QboHistoricalCashEvidenceHold.provider_version
                    == (envelope.sync_token or "missing"),
                    QboHistoricalCashEvidenceHold.source_digest
                    == envelope.raw_sha256,
                )
            )
            if existing is None:
                session.add(
                    QboHistoricalCashEvidenceHold(
                        company_id=context.company.id,
                        branch_id=branch_id,
                        realm_id=realm_id,
                        family=envelope.native_entity_type,
                        provider_transaction_id=envelope.native_id,
                        provider_version=envelope.sync_token or "missing",
                        source_digest=envelope.raw_sha256,
                        reason_code=reason_code,
                        reason_detail=reason,
                        authority_digest=authority_digest,
                        hold_digest=hold_digest,
                        evidence=evidence,
                        held_by_user_id=context.user.id,
                    )
                )
                await session.commit()
        return "held"


qbo_deposit_transfer_admission_service = QboDepositTransferAdmissionService()


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise QboDepositTransferAdmissionError("evidence_object_is_invalid")
    return value


def _required_text(value: Mapping[str, object], key: str) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item.strip():
        raise QboDepositTransferAdmissionError(f"{key}_is_missing")
    return item.strip()


def _optional_text(value: Mapping[str, object], key: str) -> str | None:
    item = value.get(key)
    if item is None:
        return None
    if not isinstance(item, str) or not item.strip():
        raise QboDepositTransferAdmissionError(f"{key}_is_invalid")
    return item.strip()


def _digest_text(value: Mapping[str, object], key: str) -> str:
    item = _required_text(value, key)
    if len(item) != 64 or any(char not in "0123456789abcdef" for char in item):
        raise QboDepositTransferAdmissionError(f"{key}_is_invalid")
    return item


def _reference(value: Mapping[str, object], key: str) -> str:
    item = value.get(key)
    if not isinstance(item, Mapping):
        return ""
    ref = item.get("value")
    return ref.strip() if isinstance(ref, str) else ""


def _date(value: Mapping[str, object], key: str) -> date:
    try:
        return date.fromisoformat(_required_text(value, key))
    except ValueError as error:
        raise QboDepositTransferAdmissionError(f"{key}_is_invalid") from error


def _money(value: object, label: str) -> Decimal:
    try:
        result = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise QboDepositTransferAdmissionError(f"{label}_is_invalid") from error
    if not result.is_finite():
        raise QboDepositTransferAdmissionError(f"{label}_is_invalid")
    return result


def _linked_transaction_ids(value: object) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise QboDepositTransferAdmissionError("linked_transactions_are_invalid")
    results = []
    for item in value:
        mapping = _mapping(item)
        identifier = _required_text(mapping, "TxnId")
        txn_type = _required_text(mapping, "TxnType")
        results.append(f"{txn_type}:{identifier}")
    if len(results) != len(set(results)):
        raise QboDepositTransferAdmissionError("linked_transactions_are_duplicate")
    return tuple(sorted(results))


def _string_sequence(value: object) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise QboDepositTransferAdmissionError("string_sequence_is_invalid")
    result = tuple(value)
    if any(not isinstance(item, str) or not item for item in result):
        raise QboDepositTransferAdmissionError("string_sequence_is_invalid")
    return result
