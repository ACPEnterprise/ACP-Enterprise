"""Governed QBO SalesReceipt evidence admission with zero financial mutation."""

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
from app.customer_migration.models import CustomerSourceIdentity
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .contracts import QboSourceEnvelope
from .sales_receipt_admission_models import (
    QboHistoricalSalesReceiptAdmission,
    QboHistoricalSalesReceiptHold,
    QboHistoricalSalesReceiptLineEvidence,
)


class QboSalesReceiptAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SalesItemAuthority:
    source_item_id: str
    provider_version: str
    source_digest: str
    source_income_account_id: str


@dataclass(frozen=True, slots=True)
class SalesReceiptLineDraft:
    position: int
    source_line_id: str
    source_item_id: str
    source_income_account_id: str
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal
    source_tax_code_id: str


@dataclass(frozen=True, slots=True)
class SalesReceiptDraft:
    provider_id: str
    provider_version: str
    transaction_date: date
    currency: str
    total: Decimal
    source_customer_id: str
    source_deposit_account_id: str
    source_payment_method_id: str
    lines: tuple[SalesReceiptLineDraft, ...]
    source_digest: str


@dataclass(frozen=True, slots=True)
class SalesReceiptBindingReceipt:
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
        unsigned = {
            "contract": "twelvehats.qbo-sales-receipt-binding-receipt.v1",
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
        if _digest(unsigned) != self.digest:
            raise QboSalesReceiptAdmissionError("binding_receipt_digest_mismatch")
        seen: set[str] = set()
        for binding in self.exact_bindings:
            source_id = _required_text(binding, "provider_transaction_id")
            if source_id in seen:
                raise QboSalesReceiptAdmissionError("binding_identity_is_duplicate")
            seen.add(source_id)
            _required_text(binding, "provider_version")
            _digest_text(binding, "source_digest")
            for key in (
                "customer_mapping_digest",
                "location_mapping_digest",
                "job_mapping_digest",
                "duplicate_exclusion_digest",
                "payment_link_digest",
            ):
                _digest_text(binding, key)
            for key in (
                "customer_source_identity_id",
                "native_customer_id",
                "native_service_location_id",
                "native_job_id",
            ):
                _uuid(binding.get(key), key)
            if _required_text(binding, "duplicate_disposition") != "PROVEN_UNIQUE":
                raise QboSalesReceiptAdmissionError(
                    "duplicate_exclusion_is_not_conclusive"
                )
            if _required_text(binding, "payment_disposition") not in {
                "LINKED_TO_EXACT_DEPOSIT_EVIDENCE",
                "DIRECT_TO_MAPPED_BANK_ACCOUNT",
            }:
                raise QboSalesReceiptAdmissionError(
                    "payment_deposit_link_is_not_conclusive"
                )
            _required_text(binding, "deposit_reference_id")
            positions: set[int] = set()
            for raw in _sequence(binding.get("line_mappings"), "line_mappings"):
                line = _mapping(raw)
                position = _positive_int(line.get("position"), "line_mapping_position")
                if position in positions:
                    raise QboSalesReceiptAdmissionError(
                        "line_mapping_position_is_duplicate"
                    )
                positions.add(position)
                _required_text(line, "source_item_id")
                _required_text(line, "source_income_account_id")
                _uuid(line.get("native_income_account_id"), "native_income_account_id")
                for key in (
                    "account_mapping_digest",
                    "item_authority_digest",
                    "tax_mapping_digest",
                ):
                    _digest_text(line, key)
            if _digest_text(binding, "binding_digest") != _digest(
                {k: v for k, v in binding.items() if k != "binding_digest"}
            ):
                raise QboSalesReceiptAdmissionError("binding_digest_mismatch")


@dataclass(frozen=True, slots=True)
class HistoricalSalesReceiptAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


def load_sales_receipt_binding_receipt(
    path: Path, *, expected_sha256: str
) -> SalesReceiptBindingReceipt:
    if len(expected_sha256) != 64 or path.is_symlink() or not path.is_file():
        raise QboSalesReceiptAdmissionError("binding_receipt_is_unavailable")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise QboSalesReceiptAdmissionError("binding_receipt_sha256_mismatch")
    try:
        value = json.loads(payload)
        if not isinstance(value, Mapping):
            raise TypeError
        result = SalesReceiptBindingReceipt(
            _required_text(value, "company_id"),
            _required_text(value, "branch_id"),
            _required_text(value, "realm_id"),
            _required_text(value, "cutoff"),
            _required_text(value, "currency"),
            _digest_text(value, "source_manifest_sha256"),
            _digest_text(value, "family_plan_digest"),
            tuple(
                _mapping(x)
                for x in _sequence(value.get("exact_bindings"), "exact_bindings")
            ),
            tuple(
                _mapping(x)
                for x in _sequence(value.get("held_records"), "held_records")
            ),
            _digest_text(value, "digest"),
        )
    except (TypeError, ValueError) as error:
        raise QboSalesReceiptAdmissionError("binding_receipt_is_invalid") from error
    result.verify()
    return result


def sales_item_authorities(
    envelopes: Sequence[tuple[str, QboSourceEnvelope]], *, cutoff: date, currency: str
) -> dict[str, SalesItemAuthority]:
    result: dict[str, SalesItemAuthority] = {}
    for _, envelope in envelopes:
        if envelope.native_entity_type != "item":
            continue
        if (
            envelope.snapshot.environment != "production"
            or envelope.snapshot.accounting_date_cutoff != cutoff
            or envelope.currency not in {None, currency}
            or not envelope.sync_token
        ):
            raise QboSalesReceiptAdmissionError("item_source_scope_is_invalid")
        payload = envelope.raw_payload
        account = _reference(payload, "IncomeAccountRef")
        if (
            _required_text(payload, "Id") != envelope.native_id
            or not account
            or envelope.native_id in result
        ):
            raise QboSalesReceiptAdmissionError(
                "item_income_authority_is_missing_or_duplicate"
            )
        result[envelope.native_id] = SalesItemAuthority(
            envelope.native_id, envelope.sync_token, envelope.raw_sha256, account
        )
    return result


def sales_receipt_draft(
    envelope: QboSourceEnvelope,
    *,
    cutoff: date,
    currency: str,
    items: Mapping[str, SalesItemAuthority],
) -> SalesReceiptDraft:
    if envelope.native_entity_type != "sales_receipt":
        raise QboSalesReceiptAdmissionError("source_family_is_not_sales_receipt")
    if (
        envelope.snapshot.environment != "production"
        or envelope.snapshot.accounting_date_cutoff != cutoff
        or envelope.currency != currency
        or currency != "USD"
        or not envelope.sync_token
        or len(envelope.sync_token) > 80
    ):
        raise QboSalesReceiptAdmissionError("source_scope_is_invalid")
    payload = envelope.raw_payload
    if _required_text(payload, "Id") != envelope.native_id:
        raise QboSalesReceiptAdmissionError("source_provider_identity_conflicts")
    txn_date = _date(payload, "TxnDate")
    if txn_date > cutoff:
        raise QboSalesReceiptAdmissionError("source_date_exceeds_cutoff")
    tax = payload.get("TxnTaxDetail")
    if tax is not None and _money(_mapping(tax).get("TotalTax", 0), "tax") != 0:
        raise QboSalesReceiptAdmissionError(
            "taxed_sales_receipt_requires_separate_authority"
        )
    customer = _reference(payload, "CustomerRef")
    deposit = _reference(payload, "DepositToAccountRef")
    method = _reference(payload, "PaymentMethodRef")
    total = _money(payload.get("TotalAmt"), "sales_receipt_total")
    raw_lines = payload.get("Line")
    if (
        not customer
        or not deposit
        or not method
        or total <= 0
        or not isinstance(raw_lines, Sequence)
        or isinstance(raw_lines, (str, bytes))
    ):
        raise QboSalesReceiptAdmissionError("sales_receipt_header_is_incomplete")
    lines: list[SalesReceiptLineDraft] = []
    for raw_value in raw_lines:
        raw = _mapping(raw_value)
        if raw.get("DetailType") != "SalesItemLineDetail":
            raise QboSalesReceiptAdmissionError(
                "discount_fee_or_line_type_is_unsupported"
            )
        detail = _mapping(raw.get("SalesItemLineDetail"))
        item_id = _reference(detail, "ItemRef")
        item = items.get(item_id)
        amount = _money(raw.get("Amount"), "sales_receipt_line_amount")
        tax_code = _reference(detail, "TaxCodeRef") or "NON"
        if item is None or amount <= 0 or tax_code not in {"NON", "NON-TAXABLE"}:
            raise QboSalesReceiptAdmissionError(
                "line_item_or_tax_authority_is_incomplete"
            )
        quantity = _optional_money(detail.get("Qty"), "quantity")
        unit_price = _optional_money(detail.get("UnitPrice"), "unit_price")
        if (
            quantity is not None
            and unit_price is not None
            and (quantity * unit_price).quantize(Decimal("0.01")) != amount
        ):
            raise QboSalesReceiptAdmissionError("line_quantity_price_does_not_tie")
        lines.append(
            SalesReceiptLineDraft(
                len(lines) + 1,
                _required_text(raw, "Id"),
                item_id,
                item.source_income_account_id,
                _optional_text(raw, "Description"),
                quantity,
                unit_price,
                amount,
                tax_code,
            )
        )
    if (
        not lines
        or len({x.source_line_id for x in lines}) != len(lines)
        or sum((x.amount for x in lines), Decimal("0.00")) != total
    ):
        raise QboSalesReceiptAdmissionError("sales_receipt_lines_do_not_tie")
    return SalesReceiptDraft(
        envelope.native_id,
        envelope.sync_token,
        txn_date,
        envelope.currency,
        total,
        customer,
        deposit,
        method,
        tuple(lines),
        envelope.raw_sha256,
    )


class QboSalesReceiptAdmissionService:
    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
        binding_receipt: SalesReceiptBindingReceipt,
    ) -> HistoricalSalesReceiptAdmissionResult:
        binding_receipt.verify()
        sources = tuple(
            e for _, e in envelopes if e.native_entity_type == "sales_receipt"
        )
        family = next(
            (x for x in authority.family_authorities if x.family == "sales_receipt"),
            None,
        )
        if (
            family is None
            or family.disposition != "ADMIT_EXACT_SOURCE_EVIDENCE_NO_POSTING"
            or family.source_count != len(sources)
        ):
            return HistoricalSalesReceiptAdmissionResult(
                False, len(sources), 0, 0, len(sources), None
            )
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboSalesReceiptAdmissionError(
                "reconciliation_and_finance_approval_are_required"
            )
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            raise QboSalesReceiptAdmissionError("active_authorized_branch_is_required")
        scopes = {
            (e.snapshot.realm_id, e.snapshot.accounting_date_cutoff) for e in sources
        }
        if len(scopes) != 1 or authority.chart_currency is None:
            raise QboSalesReceiptAdmissionError("source_population_scope_is_invalid")
        realm_id, cutoff = next(iter(scopes))
        expected_scope = (
            str(context.company.id),
            str(branch.id),
            realm_id,
            cutoff.isoformat(),
            authority.chart_currency,
            authority.source_manifest_sha256,
            authority.family_plan_digest,
        )
        actual_scope = (
            binding_receipt.company_id,
            binding_receipt.branch_id,
            binding_receipt.realm_id,
            binding_receipt.cutoff,
            binding_receipt.currency,
            binding_receipt.source_manifest_sha256,
            binding_receipt.family_plan_digest,
        )
        if actual_scope != expected_scope:
            raise QboSalesReceiptAdmissionError("binding_authority_scope_conflicts")
        bindings = {
            _required_text(x, "provider_transaction_id"): x
            for x in binding_receipt.exact_bindings
        }
        held_ids = {
            _required_text(x, "provider_transaction_id")
            for x in binding_receipt.held_records
        }
        if set(bindings) | held_ids != {e.native_id for e in sources}:
            raise QboSalesReceiptAdmissionError("binding_population_is_incomplete")
        items = sales_item_authorities(
            envelopes, cutoff=cutoff, currency=authority.chart_currency
        )
        authority_digest = _digest(
            {
                "contract": "twelvehats.qbo-sales-receipt-admission.v1",
                "company_id": str(context.company.id),
                "branch_id": str(branch.id),
                "realm_id": realm_id,
                "cutoff": cutoff.isoformat(),
                "currency": authority.chart_currency,
                "source_manifest_sha256": authority.source_manifest_sha256,
                "family_plan_digest": authority.family_plan_digest,
                "binding_receipt_digest": binding_receipt.digest,
                "source_count": len(sources),
                "financial_mutation_authority": "none",
                "provider_write_authority": "none",
            }
        )
        created = replayed = held = 0
        for envelope in sources:
            try:
                binding = bindings.get(envelope.native_id)
                if binding is None:
                    raise QboSalesReceiptAdmissionError("record_is_explicitly_held")
                draft = sales_receipt_draft(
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
                    binding_receipt_digest=binding_receipt.digest,
                    authority_digest=authority_digest,
                    items=items,
                )
            except QboSalesReceiptAdmissionError as error:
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
        return HistoricalSalesReceiptAdmissionResult(
            True, len(sources), created, replayed, held, authority_digest
        )

    async def _bind(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        branch_id: UUID,
        realm_id: str,
        draft: SalesReceiptDraft,
        binding: Mapping[str, object],
        binding_receipt_digest: str,
        authority_digest: str,
        items: Mapping[str, SalesItemAuthority],
    ) -> str:
        if (
            _required_text(binding, "provider_version") != draft.provider_version
            or _digest_text(binding, "source_digest") != draft.source_digest
            or _required_text(binding, "source_customer_id") != draft.source_customer_id
            or _required_text(binding, "source_deposit_account_id")
            != draft.source_deposit_account_id
            or _required_text(binding, "source_payment_method_id")
            != draft.source_payment_method_id
        ):
            raise QboSalesReceiptAdmissionError("binding_source_revision_conflicts")
        line_mappings = {
            _positive_int(x.get("position"), "line_mapping_position"): x
            for x in (
                _mapping(v)
                for v in _sequence(binding.get("line_mappings"), "line_mappings")
            )
        }
        if set(line_mappings) != {x.position for x in draft.lines}:
            raise QboSalesReceiptAdmissionError("line_mapping_population_is_incomplete")
        source_accounts = {draft.source_deposit_account_id} | {
            x.source_income_account_id for x in draft.lines
        }
        async with factory() as session:
            customer_source = await session.scalar(
                select(CustomerSourceIdentity).where(
                    CustomerSourceIdentity.company_id == context.company.id,
                    CustomerSourceIdentity.branch_id == branch_id,
                    CustomerSourceIdentity.source_system == "quickbooks_online",
                    CustomerSourceIdentity.source_customer_id
                    == draft.source_customer_id,
                    CustomerSourceIdentity.customer_id
                    == _uuid(binding.get("native_customer_id"), "native_customer_id"),
                )
            )
            if customer_source is None or customer_source.id != _uuid(
                binding.get("customer_source_identity_id"),
                "customer_source_identity_id",
            ):
                raise QboSalesReceiptAdmissionError("customer_mapping_is_not_current")
            rows = (
                await session.execute(
                    select(AccountSourceIdentity, Account)
                    .join(Account, Account.id == AccountSourceIdentity.account_id)
                    .where(
                        AccountSourceIdentity.company_id == context.company.id,
                        AccountSourceIdentity.source_system == "quickbooks_online",
                        AccountSourceIdentity.source_company_id == realm_id,
                        AccountSourceIdentity.source_account_id.in_(source_accounts),
                        Account.company_id == context.company.id,
                        Account.status == "active",
                        Account.effective_from <= draft.transaction_date,
                    )
                )
            ).all()
            accounts = {
                i.source_account_id: (i, a)
                for i, a in rows
                if a.effective_to is None or a.effective_to >= draft.transaction_date
            }
            if set(accounts) != source_accounts:
                raise QboSalesReceiptAdmissionError("account_mapping_is_incomplete")
            _, deposit_account = accounts[draft.source_deposit_account_id]
            if deposit_account.classification != "asset":
                raise QboSalesReceiptAdmissionError("deposit_account_must_be_asset")
            for line in draft.lines:
                identity, account = accounts[line.source_income_account_id]
                mapping = line_mappings[line.position]
                expected_mapping = _digest(
                    {
                        "source_account_id": line.source_income_account_id,
                        "identity_id": str(identity.id),
                        "account_id": str(account.id),
                        "source_checksum": identity.source_checksum,
                    }
                )
                if (
                    account.classification != "revenue"
                    or _required_text(mapping, "source_item_id") != line.source_item_id
                    or _required_text(mapping, "source_income_account_id")
                    != line.source_income_account_id
                    or _uuid(
                        mapping.get("native_income_account_id"),
                        "native_income_account_id",
                    )
                    != account.id
                    or _digest_text(mapping, "item_authority_digest")
                    != _digest(asdict(items[line.source_item_id]))
                    or _digest_text(mapping, "account_mapping_digest")
                    != expected_mapping
                ):
                    raise QboSalesReceiptAdmissionError("line_mapping_is_not_current")
            account_authority_digest = _digest(
                [
                    {
                        "source_account_id": k,
                        "identity_id": str(accounts[k][0].id),
                        "account_id": str(accounts[k][1].id),
                        "source_checksum": accounts[k][0].source_checksum,
                        "classification": accounts[k][1].classification,
                    }
                    for k in sorted(accounts)
                ]
            )
            return await self._persist(
                session,
                context=context,
                branch_id=branch_id,
                realm_id=realm_id,
                draft=draft,
                binding=binding,
                line_mappings=line_mappings,
                customer_source=customer_source,
                deposit_account=deposit_account,
                accounts=accounts,
                binding_receipt_digest=binding_receipt_digest,
                account_authority_digest=account_authority_digest,
                authority_digest=authority_digest,
            )

    async def _persist(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        branch_id: UUID,
        realm_id: str,
        draft: SalesReceiptDraft,
        binding: Mapping[str, object],
        line_mappings: Mapping[int, Mapping[str, object]],
        customer_source: CustomerSourceIdentity,
        deposit_account: Account,
        accounts: Mapping[str, tuple[AccountSourceIdentity, Account]],
        binding_receipt_digest: str,
        account_authority_digest: str,
        authority_digest: str,
    ) -> str:
        evidence = {
            "provider_id": draft.provider_id,
            "provider_version": draft.provider_version,
            "source_digest": draft.source_digest,
            "transaction_date": draft.transaction_date.isoformat(),
            "currency": draft.currency,
            "total": str(draft.total),
            "customer_id": str(customer_source.customer_id),
            "location_id": _required_text(binding, "native_service_location_id"),
            "job_id": _required_text(binding, "native_job_id"),
            "deposit_account_id": str(deposit_account.id),
            "deposit_reference_id": _required_text(binding, "deposit_reference_id"),
            "duplicate_exclusion_digest": _digest_text(
                binding, "duplicate_exclusion_digest"
            ),
            "payment_link_digest": _digest_text(binding, "payment_link_digest"),
            "binding_receipt_digest": binding_receipt_digest,
            "account_authority_digest": account_authority_digest,
            "authority_digest": authority_digest,
            "lines": [asdict(x) for x in draft.lines],
        }
        evidence_digest = _digest(evidence)
        existing = await session.scalar(
            select(QboHistoricalSalesReceiptAdmission).where(
                QboHistoricalSalesReceiptAdmission.company_id == context.company.id,
                QboHistoricalSalesReceiptAdmission.realm_id == realm_id,
                QboHistoricalSalesReceiptAdmission.provider_transaction_id
                == draft.provider_id,
            )
        )
        if existing is not None:
            if existing.evidence_digest != evidence_digest:
                raise QboSalesReceiptAdmissionError(
                    "source_revision_conflicts_with_existing_evidence"
                )
            return "replayed"
        admission = QboHistoricalSalesReceiptAdmission(
            company_id=context.company.id,
            branch_id=branch_id,
            realm_id=realm_id,
            provider_transaction_id=draft.provider_id,
            provider_version=draft.provider_version,
            source_digest=draft.source_digest,
            transaction_date=draft.transaction_date,
            currency=draft.currency,
            total_amount=draft.total,
            line_count=len(draft.lines),
            source_customer_id=draft.source_customer_id,
            customer_source_identity_id=customer_source.id,
            customer_id=customer_source.customer_id,
            service_location_id=_uuid(
                binding.get("native_service_location_id"), "native_service_location_id"
            ),
            job_id=_uuid(binding.get("native_job_id"), "native_job_id"),
            deposit_account_source_id=draft.source_deposit_account_id,
            deposit_account_id=deposit_account.id,
            payment_method_source_id=draft.source_payment_method_id,
            deposit_reference_id=_required_text(binding, "deposit_reference_id"),
            binding_receipt_digest=binding_receipt_digest,
            binding_digest=_digest_text(binding, "binding_digest"),
            account_authority_digest=account_authority_digest,
            duplicate_exclusion_digest=_digest_text(
                binding, "duplicate_exclusion_digest"
            ),
            payment_link_digest=_digest_text(binding, "payment_link_digest"),
            authority_digest=authority_digest,
            evidence_digest=evidence_digest,
            status="BOUND_SOURCE_EVIDENCE_NO_POSTING",
            admitted_by_user_id=context.user.id,
        )
        session.add(admission)
        await session.flush()
        for line in draft.lines:
            mapping = line_mappings[line.position]
            account = accounts[line.source_income_account_id][1]
            session.add(
                QboHistoricalSalesReceiptLineEvidence(
                    company_id=context.company.id,
                    admission_id=admission.id,
                    position=line.position,
                    source_line_id=line.source_line_id,
                    source_item_id=line.source_item_id,
                    source_income_account_id=line.source_income_account_id,
                    income_account_id=account.id,
                    description=line.description,
                    quantity=line.quantity,
                    unit_price=line.unit_price,
                    amount=line.amount,
                    source_tax_code_id=line.source_tax_code_id,
                    tax_account_id=None,
                    item_authority_digest=_digest_text(
                        mapping, "item_authority_digest"
                    ),
                    account_mapping_digest=_digest_text(
                        mapping, "account_mapping_digest"
                    ),
                    tax_mapping_digest=_digest_text(mapping, "tax_mapping_digest"),
                    line_digest=_digest(
                        {
                            "evidence_digest": evidence_digest,
                            "position": line.position,
                            "line": asdict(line),
                            "mapping": dict(mapping),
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
                select(QboHistoricalSalesReceiptHold).where(
                    QboHistoricalSalesReceiptHold.company_id == context.company.id,
                    QboHistoricalSalesReceiptHold.realm_id == realm_id,
                    QboHistoricalSalesReceiptHold.provider_transaction_id
                    == envelope.native_id,
                    QboHistoricalSalesReceiptHold.provider_version
                    == (envelope.sync_token or "missing"),
                    QboHistoricalSalesReceiptHold.source_digest == envelope.raw_sha256,
                )
            )
            if existing is None:
                session.add(
                    QboHistoricalSalesReceiptHold(
                        company_id=context.company.id,
                        branch_id=branch_id,
                        realm_id=realm_id,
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


qbo_sales_receipt_admission_service = QboSalesReceiptAdmissionService()


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise QboSalesReceiptAdmissionError("evidence_object_is_invalid")
    return value


def _sequence(value: object, name: str) -> Sequence[object]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise QboSalesReceiptAdmissionError(f"{name}_is_missing")
    return value


def _required_text(value: Mapping[str, object], key: str) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item.strip():
        raise QboSalesReceiptAdmissionError(f"{key}_is_missing")
    return item.strip()


def _optional_text(value: Mapping[str, object], key: str) -> str | None:
    item = value.get(key)
    if item is None:
        return None
    if not isinstance(item, str) or not item.strip():
        raise QboSalesReceiptAdmissionError(f"{key}_is_invalid")
    return item.strip()


def _digest_text(value: Mapping[str, object], key: str) -> str:
    item = _required_text(value, key)
    if len(item) != 64 or any(c not in "0123456789abcdef" for c in item):
        raise QboSalesReceiptAdmissionError(f"{key}_is_invalid")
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
        raise QboSalesReceiptAdmissionError(f"{key}_is_invalid") from error


def _money(value: object, name: str) -> Decimal:
    try:
        result = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise QboSalesReceiptAdmissionError(f"{name}_is_invalid") from error
    if not result.is_finite():
        raise QboSalesReceiptAdmissionError(f"{name}_is_invalid")
    return result


def _optional_money(value: object, name: str) -> Decimal | None:
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise QboSalesReceiptAdmissionError(f"{name}_is_invalid") from error
    if not result.is_finite() or result <= 0:
        raise QboSalesReceiptAdmissionError(f"{name}_is_invalid")
    return result


def _positive_int(value: object, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise QboSalesReceiptAdmissionError(f"{name}_is_invalid")
    return value


def _uuid(value: object, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError) as error:
        raise QboSalesReceiptAdmissionError(f"{name}_is_invalid") from error
