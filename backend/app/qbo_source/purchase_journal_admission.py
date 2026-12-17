"""Governed QBO Purchase/JournalEntry evidence with zero financial mutation."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.accounting.models import Account, AccountSourceIdentity
from app.accounts_payable.models import VendorSourceMapping
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .contracts import QboSourceEnvelope
from .purchase_journal_admission_models import (
    QboHistoricalPurchaseJournalAdmission,
    QboHistoricalPurchaseJournalHold,
    QboHistoricalPurchaseJournalLineEvidence,
)


class QboPurchaseJournalAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PurchaseJournalLineDraft:
    position: int
    source_line_id: str
    source_account_id: str
    source_item_id: str | None
    direction: str
    amount: Decimal
    source_class_id: str | None
    source_location_id: str | None


@dataclass(frozen=True, slots=True)
class PurchaseJournalDraft:
    family: str
    provider_id: str
    provider_version: str
    transaction_date: date
    currency: str
    total: Decimal
    source_payee_id: str | None
    payee_type: str | None
    lines: tuple[PurchaseJournalLineDraft, ...]
    source_digest: str


@dataclass(frozen=True, slots=True)
class PurchaseItemAuthority:
    source_item_id: str
    provider_version: str
    source_digest: str
    source_account_id: str


@dataclass(frozen=True, slots=True)
class PurchaseJournalBindingReceipt:
    company_id: str
    branch_id: str
    realm_id: str
    cutoff: str
    currency: str
    source_manifest_sha256: str
    family_plan_digest: str
    exact_bindings: tuple[Mapping[str, object], ...]
    held_records: tuple[Mapping[str, object], ...]
    digest: str

    def verify(self) -> None:
        canonical = {
            "contract": "twelvehats.qbo-purchase-journal-binding-receipt.v1",
            "company_id": self.company_id,
            "branch_id": self.branch_id,
            "realm_id": self.realm_id,
            "cutoff": self.cutoff,
            "currency": self.currency,
            "source_manifest_sha256": self.source_manifest_sha256,
            "family_plan_digest": self.family_plan_digest,
            "exact_bindings": list(self.exact_bindings),
            "held_records": list(self.held_records),
        }
        if _digest(canonical) != self.digest:
            raise QboPurchaseJournalAdmissionError("binding_receipt_digest_mismatch")
        seen: set[tuple[str, str]] = set()
        for binding in self.exact_bindings:
            family = _required_text(binding, "family")
            provider_id = _required_text(binding, "provider_transaction_id")
            if family not in {"purchase", "journal_entry"}:
                raise QboPurchaseJournalAdmissionError("binding_family_is_invalid")
            if (family, provider_id) in seen:
                raise QboPurchaseJournalAdmissionError("binding_identity_is_duplicate")
            _required_text(binding, "provider_version")
            _digest_text(binding, "source_digest")
            _digest_text(binding, "duplicate_exclusion_digest")
            if (
                _required_text(binding, "duplicate_disposition")
                != "NO_CONFLICTING_NATIVE_TRANSACTION"
            ):
                raise QboPurchaseJournalAdmissionError(
                    "duplicate_exclusion_is_not_conclusive"
                )
            expected = _digest(
                {key: value for key, value in binding.items() if key != "binding_digest"}
            )
            if _digest_text(binding, "binding_digest") != expected:
                raise QboPurchaseJournalAdmissionError("binding_digest_mismatch")
            line_mappings = binding.get("line_mappings")
            if not isinstance(line_mappings, Sequence) or isinstance(
                line_mappings, (str, bytes)
            ):
                raise QboPurchaseJournalAdmissionError("line_mappings_are_missing")
            positions: set[int] = set()
            for value in line_mappings:
                item = _mapping(value)
                position = _positive_int(item.get("position"), "mapping_position")
                if position in positions:
                    raise QboPurchaseJournalAdmissionError(
                        "line_mapping_position_is_duplicate"
                    )
                positions.add(position)
                dimension_digest = _digest_text(item, "dimension_mapping_digest")
                if dimension_digest != _digest(
                    {
                        key: value
                        for key, value in item.items()
                        if key != "dimension_mapping_digest"
                    }
                ):
                    raise QboPurchaseJournalAdmissionError(
                        "dimension_mapping_digest_mismatch"
                    )
                for source_key, native_key in (
                    ("source_class_id", "native_class_id"),
                    ("source_location_id", "native_location_id"),
                ):
                    source = item.get(source_key)
                    native = item.get(native_key)
                    if (source is None) != (native is None):
                        raise QboPurchaseJournalAdmissionError(
                            "dimension_mapping_is_incomplete"
                        )
                    if native is not None:
                        _uuid(native, native_key)
            if family == "purchase":
                if _required_text(binding, "payee_type") != "vendor":
                    raise QboPurchaseJournalAdmissionError(
                        "purchase_payee_type_is_unsupported"
                    )
                _required_text(binding, "source_payee_id")
                _uuid(binding.get("native_payee_id"), "native_payee_id")
                _digest_text(binding, "payee_mapping_digest")
            seen.add((family, provider_id))


@dataclass(frozen=True, slots=True)
class HistoricalPurchaseJournalAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


def load_purchase_journal_binding_receipt(
    path: Path, *, expected_sha256: str
) -> PurchaseJournalBindingReceipt:
    if (
        len(expected_sha256) != 64
        or path.is_symlink()
        or not path.is_file()
    ):
        raise QboPurchaseJournalAdmissionError("binding_receipt_is_unavailable")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise QboPurchaseJournalAdmissionError("binding_receipt_sha256_mismatch")
    try:
        value = json.loads(payload)
        if not isinstance(value, Mapping):
            raise TypeError
        receipt = PurchaseJournalBindingReceipt(
            company_id=_required_text(value, "company_id"),
            branch_id=_required_text(value, "branch_id"),
            realm_id=_required_text(value, "realm_id"),
            cutoff=_required_text(value, "cutoff"),
            currency=_required_text(value, "currency"),
            source_manifest_sha256=_digest_text(value, "source_manifest_sha256"),
            family_plan_digest=_digest_text(value, "family_plan_digest"),
            exact_bindings=tuple(
                _mapping(item)
                for item in _sequence(value.get("exact_bindings"), "exact_bindings")
            ),
            held_records=tuple(
                _mapping(item)
                for item in _sequence(value.get("held_records"), "held_records")
            ),
            digest=_digest_text(value, "digest"),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise QboPurchaseJournalAdmissionError(
            "binding_receipt_is_invalid"
        ) from error
    receipt.verify()
    return receipt


def purchase_item_authorities(
    envelopes: Sequence[tuple[str, QboSourceEnvelope]],
    *,
    cutoff: date,
    currency: str,
) -> dict[str, PurchaseItemAuthority]:
    items: dict[str, PurchaseItemAuthority] = {}
    for _, envelope in envelopes:
        if envelope.native_entity_type != "item":
            continue
        if (
            envelope.snapshot.environment != "production"
            or envelope.snapshot.accounting_date_cutoff != cutoff
            or envelope.currency not in {None, currency}
            or not envelope.sync_token
        ):
            raise QboPurchaseJournalAdmissionError("item_source_scope_is_invalid")
        payload = envelope.raw_payload
        if _required_text(payload, "Id") != envelope.native_id:
            raise QboPurchaseJournalAdmissionError("item_identity_conflicts")
        source_account_id = _reference(payload, "ExpenseAccountRef") or _reference(
            payload, "AssetAccountRef"
        )
        if not source_account_id or envelope.native_id in items:
            raise QboPurchaseJournalAdmissionError(
                "item_purchase_account_authority_is_missing_or_duplicate"
            )
        items[envelope.native_id] = PurchaseItemAuthority(
            envelope.native_id,
            envelope.sync_token,
            envelope.raw_sha256,
            source_account_id,
        )
    return items


def purchase_journal_draft(
    envelope: QboSourceEnvelope,
    *,
    cutoff: date,
    currency: str,
    items: Mapping[str, PurchaseItemAuthority] | None = None,
) -> PurchaseJournalDraft:
    family = envelope.native_entity_type
    if family not in {"purchase", "journal_entry"}:
        raise QboPurchaseJournalAdmissionError("source_family_is_not_purchase_journal")
    if (
        envelope.snapshot.environment != "production"
        or envelope.snapshot.accounting_date_cutoff != cutoff
        or envelope.currency != currency
        or currency != "USD"
        or not envelope.sync_token
        or len(envelope.sync_token) > 80
    ):
        raise QboPurchaseJournalAdmissionError("source_scope_is_invalid")
    payload = envelope.raw_payload
    if _required_text(payload, "Id") != envelope.native_id:
        raise QboPurchaseJournalAdmissionError("source_provider_identity_conflicts")
    transaction_date = _date(payload, "TxnDate")
    if transaction_date > cutoff:
        raise QboPurchaseJournalAdmissionError("source_date_exceeds_cutoff")
    tax_detail = payload.get("TxnTaxDetail")
    if tax_detail is not None and (
        not isinstance(tax_detail, Mapping)
        or _money(tax_detail.get("TotalTax", 0), "tax") != 0
    ):
        raise QboPurchaseJournalAdmissionError("tax_mapping_authority_is_required")
    return (
        _purchase_draft(envelope, transaction_date=transaction_date, items=items or {})
        if family == "purchase"
        else _journal_draft(envelope, transaction_date=transaction_date)
    )


def _purchase_draft(
    envelope: QboSourceEnvelope,
    *,
    transaction_date: date,
    items: Mapping[str, PurchaseItemAuthority],
) -> PurchaseJournalDraft:
    payload = envelope.raw_payload
    payment_account = _reference(payload, "AccountRef") or _reference(
        payload, "PaymentAccountRef"
    )
    payee = _reference(payload, "EntityRef")
    payment_type = _required_text(payload, "PaymentType")
    raw_entity = _mapping(payload.get("EntityRef"))
    total = _money(payload.get("TotalAmt"), "purchase_total")
    raw_lines = payload.get("Line")
    if (
        not payment_account
        or not payee
        or raw_entity.get("type") != "Vendor"
        or payment_type not in {"Cash", "Check", "CreditCard"}
        or total <= 0
        or not isinstance(raw_lines, Sequence)
        or isinstance(raw_lines, (str, bytes))
    ):
        raise QboPurchaseJournalAdmissionError("purchase_header_is_invalid")
    lines: list[PurchaseJournalLineDraft] = []
    for raw_value in raw_lines:
        raw = _mapping(raw_value)
        detail_type = raw.get("DetailType")
        line_id = _required_text(raw, "Id")
        amount = _money(raw.get("Amount"), "purchase_line_amount")
        if amount <= 0:
            raise QboPurchaseJournalAdmissionError("purchase_line_amount_is_invalid")
        source_item_id: str | None = None
        if detail_type == "AccountBasedExpenseLineDetail":
            detail = _mapping(raw.get("AccountBasedExpenseLineDetail"))
            account_id = _reference(detail, "AccountRef")
        elif detail_type == "ItemBasedExpenseLineDetail":
            detail = _mapping(raw.get("ItemBasedExpenseLineDetail"))
            source_item_id = _reference(detail, "ItemRef")
            item = items.get(source_item_id)
            if item is None:
                raise QboPurchaseJournalAdmissionError(
                    "purchase_item_account_authority_is_missing"
                )
            account_id = item.source_account_id
        else:
            raise QboPurchaseJournalAdmissionError(
                "purchase_discount_or_line_type_is_unsupported"
            )
        tax_code = _reference(detail, "TaxCodeRef")
        if not account_id or (tax_code and tax_code not in {"NON", "NON-TAXABLE"}):
            raise QboPurchaseJournalAdmissionError(
                "purchase_line_account_or_tax_authority_is_missing"
            )
        lines.append(
            PurchaseJournalLineDraft(
                len(lines) + 1,
                line_id,
                account_id,
                source_item_id,
                "debit",
                amount,
                _reference(detail, "ClassRef") or None,
                _reference(detail, "DepartmentRef") or None,
            )
        )
    if (
        not lines
        or len({line.source_line_id for line in lines}) != len(lines)
        or sum((line.amount for line in lines), Decimal("0.00")) != total
    ):
        raise QboPurchaseJournalAdmissionError("purchase_lines_do_not_tie")
    # The exact cash/card/bank account is retained as the balancing source leg.
    lines.append(
        PurchaseJournalLineDraft(
            len(lines) + 1,
            f"{envelope.native_id}:payment-account",
            payment_account,
            None,
            "credit",
            total,
            None,
            None,
        )
    )
    return PurchaseJournalDraft(
        "purchase",
        envelope.native_id,
        envelope.sync_token or "",
        transaction_date,
        envelope.currency or "",
        total,
        payee,
        "vendor",
        tuple(lines),
        envelope.raw_sha256,
    )


def _journal_draft(
    envelope: QboSourceEnvelope, *, transaction_date: date
) -> PurchaseJournalDraft:
    payload = envelope.raw_payload
    raw_lines = payload.get("Line")
    if not isinstance(raw_lines, Sequence) or isinstance(raw_lines, (str, bytes)):
        raise QboPurchaseJournalAdmissionError("journal_lines_are_missing")
    lines: list[PurchaseJournalLineDraft] = []
    for raw_value in raw_lines:
        raw = _mapping(raw_value)
        if raw.get("DetailType") != "JournalEntryLineDetail":
            raise QboPurchaseJournalAdmissionError("journal_line_type_is_unsupported")
        detail = _mapping(raw.get("JournalEntryLineDetail"))
        line_id = _required_text(raw, "Id")
        account_id = _reference(detail, "AccountRef")
        posting = _required_text(detail, "PostingType").lower()
        amount = _money(raw.get("Amount"), "journal_line_amount")
        if not account_id or posting not in {"debit", "credit"} or amount <= 0:
            raise QboPurchaseJournalAdmissionError("journal_line_is_incomplete")
        entity = detail.get("Entity")
        if entity is not None and entity != {}:
            raise QboPurchaseJournalAdmissionError(
                "journal_entity_mapping_requires_separate_authority"
            )
        lines.append(
            PurchaseJournalLineDraft(
                len(lines) + 1,
                line_id,
                account_id,
                None,
                posting,
                amount,
                _reference(detail, "ClassRef") or None,
                _reference(detail, "DepartmentRef") or None,
            )
        )
    debits = sum(
        (line.amount for line in lines if line.direction == "debit"), Decimal("0.00")
    )
    credits = sum(
        (line.amount for line in lines if line.direction == "credit"), Decimal("0.00")
    )
    if (
        not lines
        or len({line.source_line_id for line in lines}) != len(lines)
        or debits <= 0
        or debits != credits
    ):
        raise QboPurchaseJournalAdmissionError("journal_lines_are_unbalanced")
    return PurchaseJournalDraft(
        "journal_entry",
        envelope.native_id,
        envelope.sync_token or "",
        transaction_date,
        envelope.currency or "",
        debits,
        None,
        None,
        tuple(lines),
        envelope.raw_sha256,
    )


class QboPurchaseJournalAdmissionService:
    """Persist evidence/holds only; never create AP, GL, cash, or bank facts."""

    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
        binding_receipt: PurchaseJournalBindingReceipt,
    ) -> HistoricalPurchaseJournalAdmissionResult:
        binding_receipt.verify()
        sources = tuple(
            envelope
            for _, envelope in envelopes
            if envelope.native_entity_type in {"purchase", "journal_entry"}
        )
        authorized = {
            item.family
            for item in authority.family_authorities
            if item.disposition == "ADMIT_EXACT_SOURCE_EVIDENCE_NO_POSTING"
        }
        selected = tuple(item for item in sources if item.native_entity_type in authorized)
        if not selected:
            return HistoricalPurchaseJournalAdmissionResult(
                False, len(sources), 0, 0, len(sources), None
            )
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboPurchaseJournalAdmissionError(
                "reconciliation_and_finance_approval_authority_are_required"
            )
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            raise QboPurchaseJournalAdmissionError(
                "active_authorized_branch_is_required"
            )
        scopes = {
            (item.snapshot.realm_id, item.snapshot.accounting_date_cutoff)
            for item in selected
        }
        if len(scopes) != 1 or authority.chart_currency is None:
            raise QboPurchaseJournalAdmissionError("source_population_scope_is_invalid")
        realm_id, cutoff = next(iter(scopes))
        if (
            binding_receipt.company_id != str(context.company.id)
            or binding_receipt.branch_id != str(branch.id)
            or binding_receipt.realm_id != realm_id
            or binding_receipt.cutoff != cutoff.isoformat()
            or binding_receipt.currency != authority.chart_currency
            or binding_receipt.source_manifest_sha256
            != authority.source_manifest_sha256
            or binding_receipt.family_plan_digest != authority.family_plan_digest
        ):
            raise QboPurchaseJournalAdmissionError("binding_authority_scope_conflicts")
        items = purchase_item_authorities(
            envelopes, cutoff=cutoff, currency=authority.chart_currency
        )
        authority_digest = _digest(
            {
                "contract": "twelvehats.qbo-purchase-journal-admission.v1",
                "company_id": str(context.company.id),
                "branch_id": str(branch.id),
                "realm_id": realm_id,
                "cutoff": cutoff.isoformat(),
                "currency": authority.chart_currency,
                "source_manifest_sha256": authority.source_manifest_sha256,
                "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
                "family_plan_digest": authority.family_plan_digest,
                "binding_receipt_digest": binding_receipt.digest,
                "native_mutation_authority": "none",
                "financial_posting_authority": "none",
                "provider_write_authority": "none",
            }
        )
        exact = {
            (_required_text(item, "family"), _required_text(item, "provider_transaction_id")): item
            for item in binding_receipt.exact_bindings
        }
        created = replayed = held = 0
        for envelope in selected:
            binding = exact.get((envelope.native_entity_type, envelope.native_id))
            try:
                if binding is None:
                    raise QboPurchaseJournalAdmissionError("exact_binding_is_missing")
                draft = purchase_journal_draft(
                    envelope,
                    cutoff=cutoff,
                    currency=authority.chart_currency,
                    items=items,
                )
                outcome = await self._bind(
                    factory,
                    context=context,
                    branch_id=branch.id,
                    realm_id=realm_id,
                    draft=draft,
                    binding=binding,
                    items=items,
                    binding_receipt_digest=binding_receipt.digest,
                    authority_digest=authority_digest,
                )
            except QboPurchaseJournalAdmissionError as error:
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
        return HistoricalPurchaseJournalAdmissionResult(
            True, len(selected), created, replayed, held, authority_digest
        )

    async def _bind(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        branch_id: UUID,
        realm_id: str,
        draft: PurchaseJournalDraft,
        binding: Mapping[str, object],
        items: Mapping[str, PurchaseItemAuthority],
        binding_receipt_digest: str,
        authority_digest: str,
    ) -> str:
        if _required_text(binding, "provider_transaction_id") != draft.provider_id:
            raise QboPurchaseJournalAdmissionError("binding_provider_identity_conflicts")
        if (
            _required_text(binding, "provider_version") != draft.provider_version
            or _digest_text(binding, "source_digest") != draft.source_digest
            or _required_text(binding, "duplicate_disposition")
            != "NO_CONFLICTING_NATIVE_TRANSACTION"
        ):
            raise QboPurchaseJournalAdmissionError(
                "binding_source_revision_or_duplicate_disposition_conflicts"
            )
        source_ids = {line.source_account_id for line in draft.lines}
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
                        (Account.effective_to.is_(None))
                        | (Account.effective_to >= draft.transaction_date),
                    )
                )
            ).all()
            account_bindings = {
                identity.source_account_id: (identity, account)
                for identity, account in rows
            }
            if set(account_bindings) != source_ids:
                raise QboPurchaseJournalAdmissionError(
                    "source_account_mapping_is_incomplete"
                )
            native_payee_id: UUID | None = None
            if draft.family == "purchase":
                if (
                    _required_text(binding, "source_payee_id")
                    != draft.source_payee_id
                    or _required_text(binding, "payee_type") != "vendor"
                ):
                    raise QboPurchaseJournalAdmissionError(
                        "purchase_payee_binding_conflicts"
                    )
                native_payee_id = _uuid(binding.get("native_payee_id"), "native_payee_id")
                vendor = await session.scalar(
                    select(VendorSourceMapping).where(
                        VendorSourceMapping.company_id == context.company.id,
                        VendorSourceMapping.vendor_id == native_payee_id,
                        VendorSourceMapping.source_system == "quickbooks_online",
                        VendorSourceMapping.source_company_id == realm_id,
                        VendorSourceMapping.source_vendor_id == draft.source_payee_id,
                    )
                )
                if vendor is None:
                    raise QboPurchaseJournalAdmissionError(
                        "exact_vendor_mapping_is_missing"
                    )
                payee_mapping_digest = _digest(
                    {
                        "source_payee_id": draft.source_payee_id,
                        "native_payee_id": str(native_payee_id),
                        "mapping_id": str(vendor.id),
                        "source_digest": vendor.source_digest,
                    }
                )
                if _digest_text(binding, "payee_mapping_digest") != payee_mapping_digest:
                    raise QboPurchaseJournalAdmissionError(
                        "payee_mapping_digest_conflicts"
                    )
            mapping_values = binding.get("line_mappings")
            if not isinstance(mapping_values, Sequence) or isinstance(
                mapping_values, (str, bytes)
            ):
                raise QboPurchaseJournalAdmissionError("line_mappings_are_missing")
            line_mappings = {
                _positive_int(_mapping(item).get("position"), "mapping_position"): _mapping(item)
                for item in mapping_values
            }
            if set(line_mappings) != {line.position for line in draft.lines}:
                raise QboPurchaseJournalAdmissionError(
                    "line_mapping_population_conflicts"
                )
            resolved: list[
                tuple[
                    PurchaseJournalLineDraft,
                    AccountSourceIdentity,
                    Account,
                    Mapping[str, object],
                ]
            ] = []
            for line in draft.lines:
                mapping = line_mappings[line.position]
                if (
                    mapping.get("source_class_id") != line.source_class_id
                    or mapping.get("source_location_id") != line.source_location_id
                ):
                    raise QboPurchaseJournalAdmissionError(
                        "line_dimension_mapping_conflicts"
                    )
                identity, account = account_bindings[line.source_account_id]
                resolved.append((line, identity, account, mapping))
            account_authority_digest = _digest(
                [
                    {
                        "source_account_id": source_id,
                        "identity_id": str(account_bindings[source_id][0].id),
                        "account_id": str(account_bindings[source_id][1].id),
                        "source_checksum": account_bindings[source_id][0].source_checksum,
                        "classification": account_bindings[source_id][1].classification,
                        "effective_from": account_bindings[source_id][1].effective_from.isoformat(),
                        "effective_to": (
                            account_bindings[source_id][1].effective_to.isoformat()
                            if account_bindings[source_id][1].effective_to
                            else None
                        ),
                    }
                    for source_id in sorted(source_ids)
                ]
            )
            used_item_ids = sorted(
                {line.source_item_id for line in draft.lines if line.source_item_id}
            )
            item_authority_digest = _digest(
                [
                    {
                        "source_item_id": item_id,
                        "provider_version": items[item_id].provider_version,
                        "source_digest": items[item_id].source_digest,
                        "source_account_id": items[item_id].source_account_id,
                    }
                    for item_id in used_item_ids
                ]
            )
            evidence = {
                "contract": "twelvehats.qbo-purchase-journal-evidence.v1",
                "company_id": str(context.company.id),
                "branch_id": str(branch_id),
                "realm_id": realm_id,
                "draft": asdict(draft),
                "binding_receipt_digest": binding_receipt_digest,
                "binding_digest": _digest_text(binding, "binding_digest"),
                "duplicate_exclusion_digest": _digest_text(
                    binding, "duplicate_exclusion_digest"
                ),
                "account_authority_digest": account_authority_digest,
                "item_authority_digest": item_authority_digest,
                "authority_digest": authority_digest,
                "native_mutation_authority": "none",
                "financial_posting_authority": "none",
            }
            evidence_digest = _digest(evidence)
            existing = await session.scalar(
                select(QboHistoricalPurchaseJournalAdmission).where(
                    QboHistoricalPurchaseJournalAdmission.company_id
                    == context.company.id,
                    QboHistoricalPurchaseJournalAdmission.realm_id == realm_id,
                    QboHistoricalPurchaseJournalAdmission.family == draft.family,
                    QboHistoricalPurchaseJournalAdmission.provider_transaction_id
                    == draft.provider_id,
                )
            )
            if existing is not None:
                return "replayed" if existing.evidence_digest == evidence_digest else "held"
            admission = QboHistoricalPurchaseJournalAdmission(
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
                line_count=len(draft.lines),
                source_payee_id=draft.source_payee_id,
                native_payee_id=native_payee_id,
                payee_type=draft.payee_type,
                binding_receipt_digest=binding_receipt_digest,
                binding_digest=_digest_text(binding, "binding_digest"),
                account_authority_digest=account_authority_digest,
                duplicate_exclusion_digest=_digest_text(
                    binding, "duplicate_exclusion_digest"
                ),
                authority_digest=authority_digest,
                evidence_digest=evidence_digest,
                status="BOUND_SOURCE_EVIDENCE_NO_POSTING",
                admitted_by_user_id=context.user.id,
            )
            session.add(admission)
            await session.flush()
            for line, identity, account, mapping in resolved:
                dimension_digest = _digest_text(mapping, "dimension_mapping_digest")
                account_digest = _digest(
                    {
                        "source_account_id": line.source_account_id,
                        "identity_id": str(identity.id),
                        "account_id": str(account.id),
                        "source_checksum": identity.source_checksum,
                    }
                )
                session.add(
                    QboHistoricalPurchaseJournalLineEvidence(
                        company_id=context.company.id,
                        admission_id=admission.id,
                        position=line.position,
                        source_line_id=line.source_line_id,
                        source_account_id=line.source_account_id,
                        account_source_identity_id=identity.id,
                        account_id=account.id,
                        source_item_id=line.source_item_id,
                        direction=line.direction,
                        amount=line.amount,
                        source_class_id=line.source_class_id,
                        native_class_id=(
                            _uuid(mapping.get("native_class_id"), "native_class_id")
                            if mapping.get("native_class_id") is not None
                            else None
                        ),
                        source_location_id=line.source_location_id,
                        native_location_id=(
                            _uuid(mapping.get("native_location_id"), "native_location_id")
                            if mapping.get("native_location_id") is not None
                            else None
                        ),
                        account_mapping_digest=account_digest,
                        dimension_mapping_digest=dimension_digest,
                        line_digest=_digest(
                            {
                                "evidence_digest": evidence_digest,
                                "position": line.position,
                                "source_line_id": line.source_line_id,
                                "direction": line.direction,
                                "amount": str(line.amount),
                                "account_mapping_digest": account_digest,
                                "dimension_mapping_digest": dimension_digest,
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
                select(QboHistoricalPurchaseJournalHold).where(
                    QboHistoricalPurchaseJournalHold.company_id == context.company.id,
                    QboHistoricalPurchaseJournalHold.realm_id == realm_id,
                    QboHistoricalPurchaseJournalHold.family
                    == envelope.native_entity_type,
                    QboHistoricalPurchaseJournalHold.provider_transaction_id
                    == envelope.native_id,
                    QboHistoricalPurchaseJournalHold.provider_version
                    == (envelope.sync_token or "missing"),
                    QboHistoricalPurchaseJournalHold.source_digest
                    == envelope.raw_sha256,
                )
            )
            if existing is None:
                session.add(
                    QboHistoricalPurchaseJournalHold(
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


qbo_purchase_journal_admission_service = QboPurchaseJournalAdmissionService()


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise QboPurchaseJournalAdmissionError("evidence_object_is_invalid")
    return value


def _required_text(value: Mapping[str, object], key: str) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item.strip():
        raise QboPurchaseJournalAdmissionError(f"{key}_is_missing")
    return item.strip()


def _digest_text(value: Mapping[str, object], key: str) -> str:
    item = _required_text(value, key)
    if len(item) != 64 or any(char not in "0123456789abcdef" for char in item):
        raise QboPurchaseJournalAdmissionError(f"{key}_is_invalid")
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
        raise QboPurchaseJournalAdmissionError(f"{key}_is_invalid") from error


def _money(value: object, label: str) -> Decimal:
    try:
        result = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise QboPurchaseJournalAdmissionError(f"{label}_is_invalid") from error
    if not result.is_finite():
        raise QboPurchaseJournalAdmissionError(f"{label}_is_invalid")
    return result


def _positive_int(value: object, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise QboPurchaseJournalAdmissionError(f"{label}_is_invalid")
    return value


def _sequence(value: object, label: str) -> Sequence[object]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise QboPurchaseJournalAdmissionError(f"{label}_is_invalid")
    return value


def _uuid(value: object, label: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as error:
        raise QboPurchaseJournalAdmissionError(f"{label}_is_invalid") from error
