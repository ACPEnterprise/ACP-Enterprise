"""Governed QBO customer-credit/refund evidence; never mutates financial facts."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.accounting.models import Account, AccountSourceIdentity
from app.invoicing.models import ARLedgerEntry
from app.payments.models import Refund
from app.platform.audit.service import AuditEntry, AuditService
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .contracts import QboSourceEnvelope
from .credit_refund_admission_models import (
    QboHistoricalCreditRefundAdmission,
    QboHistoricalCreditRefundHold,
    QboHistoricalCreditRefundLineEvidence,
)
from .historical_invoice_admission import ItemIncomeAuthority, item_income_authorities
from .invoice_admission_models import QboHistoricalInvoiceAdmission


class QboHistoricalCreditRefundAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CreditRefundLineDraft:
    position: int
    source_line_id: str
    source_item_id: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal


@dataclass(frozen=True, slots=True)
class CreditRefundDraft:
    source_family: str
    provider_id: str
    provider_version: str
    source_customer_id: str
    source_invoice_id: str
    transaction_date: date
    currency: str
    total: Decimal
    allocation_amount: Decimal
    lines: tuple[CreditRefundLineDraft, ...]
    source_digest: str
    acquired_at: datetime


@dataclass(frozen=True, slots=True)
class CreditRefundBindingReceipt:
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
            "contract": "twelvehats.qbo-credit-refund-binding-receipt.v1",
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
            raise QboHistoricalCreditRefundAdmissionError(
                "binding_receipt_digest_mismatch"
            )
        identities: set[tuple[str, str]] = set()
        native_effects: set[tuple[str, str]] = set()
        for binding in self.exact_bindings:
            family = str(binding.get("source_family", ""))
            provider_id = str(binding.get("provider_transaction_id", ""))
            native_effect = str(binding.get("native_effect_id", ""))
            if family not in {"credit_memo", "refund_receipt"} or not provider_id:
                raise QboHistoricalCreditRefundAdmissionError(
                    "binding_identity_is_invalid"
                )
            if (family, provider_id) in identities or (
                family,
                native_effect,
            ) in native_effects:
                raise QboHistoricalCreditRefundAdmissionError(
                    "binding_identity_is_duplicate"
                )
            if (
                len(str(binding.get("binding_digest", ""))) != 64
                or len(str(binding.get("duplicate_exclusion_digest", ""))) != 64
            ):
                raise QboHistoricalCreditRefundAdmissionError(
                    "binding_evidence_is_incomplete"
                )
            identities.add((family, provider_id))
            native_effects.add((family, native_effect))


def load_credit_refund_binding_receipt(
    path: Path, *, expected_sha256: str
) -> CreditRefundBindingReceipt:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise QboHistoricalCreditRefundAdmissionError(
            "binding_receipt_file_digest_mismatch"
        )
    payload = json.loads(raw)
    if not isinstance(payload, Mapping):
        raise QboHistoricalCreditRefundAdmissionError(
            "binding_receipt_is_not_an_object"
        )
    receipt = CreditRefundBindingReceipt(
        company_id=str(payload.get("company_id", "")),
        branch_id=str(payload.get("branch_id", "")),
        realm_id=str(payload.get("realm_id", "")),
        cutoff=str(payload.get("cutoff", "")),
        currency=str(payload.get("currency", "")),
        source_manifest_sha256=str(payload.get("source_manifest_sha256", "")),
        family_plan_digest=str(payload.get("family_plan_digest", "")),
        exact_bindings=tuple(payload.get("exact_bindings", ())),
        held_records=tuple(payload.get("held_records", ())),
        digest=str(payload.get("digest", "")),
    )
    receipt.verify()
    return receipt


@dataclass(frozen=True, slots=True)
class CreditRefundAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


def credit_refund_draft(
    envelope: QboSourceEnvelope, *, cutoff: date, currency: str
) -> CreditRefundDraft:
    family = envelope.native_entity_type
    if family not in {"credit_memo", "refund_receipt"}:
        raise QboHistoricalCreditRefundAdmissionError(
            "source_family_is_not_credit_or_refund"
        )
    if (
        envelope.snapshot.environment != "production"
        or envelope.snapshot.accounting_date_cutoff != cutoff
    ):
        raise QboHistoricalCreditRefundAdmissionError("source_scope_is_invalid")
    if envelope.currency != currency or currency != "USD":
        raise QboHistoricalCreditRefundAdmissionError("source_currency_conflicts")
    if not envelope.sync_token or len(envelope.sync_token) > 80:
        raise QboHistoricalCreditRefundAdmissionError("provider_version_is_missing")
    payload = envelope.raw_payload
    if _text(payload, "Id") != envelope.native_id:
        raise QboHistoricalCreditRefundAdmissionError("provider_identity_conflicts")
    customer_id = _reference(payload, "CustomerRef")
    txn_date = _date(payload, "TxnDate")
    total = _money(payload.get("TotalAmt"), "total")
    if not customer_id or txn_date > cutoff or total <= 0:
        raise QboHistoricalCreditRefundAdmissionError("source_header_is_invalid")
    tax_detail = payload.get("TxnTaxDetail")
    if tax_detail is not None and (
        not isinstance(tax_detail, Mapping)
        or _money(tax_detail.get("TotalTax", 0), "tax") != 0
    ):
        raise QboHistoricalCreditRefundAdmissionError("tax_account_mapping_is_required")
    raw_lines = payload.get("Line")
    if not isinstance(raw_lines, Sequence) or isinstance(raw_lines, (str, bytes)):
        raise QboHistoricalCreditRefundAdmissionError("source_lines_are_missing")
    lines: list[CreditRefundLineDraft] = []
    linked: dict[str, Decimal] = {}
    for raw in raw_lines:
        if not isinstance(raw, Mapping):
            raise QboHistoricalCreditRefundAdmissionError("source_line_is_invalid")
        detail_type = raw.get("DetailType")
        if detail_type == "SubTotalLineDetail":
            continue
        if detail_type != "SalesItemLineDetail":
            raise QboHistoricalCreditRefundAdmissionError(
                "discount_or_line_type_is_unsupported"
            )
        detail = raw.get("SalesItemLineDetail")
        if not isinstance(detail, Mapping):
            raise QboHistoricalCreditRefundAdmissionError("item_detail_is_missing")
        line_id = _text(raw, "Id")
        item_id = _reference(detail, "ItemRef")
        amount = _money(raw.get("Amount"), "line_amount")
        quantity = _quantity(detail.get("Qty", 1), "line_quantity")
        unit_price = _unit_price(
            detail.get("UnitPrice", amount / quantity), "line_unit_price"
        )
        if (
            not line_id
            or not item_id
            or amount <= 0
            or (quantity * unit_price).quantize(Decimal("0.01")) != amount
        ):
            raise QboHistoricalCreditRefundAdmissionError("source_line_is_incomplete")
        for relation in (
            raw.get("LinkedTxn", ())
            if isinstance(raw.get("LinkedTxn", ()), Sequence)
            else ()
        ):
            if (
                isinstance(relation, Mapping)
                and str(relation.get("TxnType", "")).lower() == "invoice"
            ):
                invoice_id = str(relation.get("TxnId", "")).strip()
                if not invoice_id:
                    raise QboHistoricalCreditRefundAdmissionError(
                        "invoice_allocation_identity_is_missing"
                    )
                linked[invoice_id] = linked.get(invoice_id, Decimal("0.00")) + amount
        lines.append(
            CreditRefundLineDraft(
                len(lines) + 1, line_id, item_id, quantity, unit_price, amount
            )
        )
    if (
        not lines
        or len({line.source_line_id for line in lines}) != len(lines)
        or sum((line.amount for line in lines), Decimal("0.00")) != total
    ):
        raise QboHistoricalCreditRefundAdmissionError("source_lines_do_not_tie")
    if len(linked) != 1 or next(iter(linked.values())) != total:
        raise QboHistoricalCreditRefundAdmissionError(
            "exact_invoice_allocation_is_required"
        )
    invoice_id, allocation = next(iter(linked.items()))
    return CreditRefundDraft(
        family,
        envelope.native_id,
        envelope.sync_token,
        customer_id,
        invoice_id,
        txn_date,
        currency,
        total,
        allocation,
        tuple(lines),
        envelope.raw_sha256,
        envelope.acquired_at,
    )


class QboHistoricalCreditRefundAdmissionService:
    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
        binding_receipt: CreditRefundBindingReceipt,
    ) -> CreditRefundAdmissionResult:
        binding_receipt.verify()
        records = tuple(
            envelope
            for _, envelope in envelopes
            if envelope.native_entity_type in {"credit_memo", "refund_receipt"}
        )
        families = {item.family: item for item in authority.family_authorities}
        authorized = all(
            families.get(name) is not None
            and families[name].disposition
            == "ADMIT_EXACT_CROSSWALKED_CREDIT_REFUND_EVIDENCE"
            for name in ("credit_memo", "refund_receipt")
        )
        if not authorized:
            return CreditRefundAdmissionResult(
                False, len(records), 0, 0, len(records), None
            )
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboHistoricalCreditRefundAdmissionError(
                "reconciliation_and_finance_approval_required"
            )
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            raise QboHistoricalCreditRefundAdmissionError(
                "active_authorized_branch_is_required"
            )
        scopes = {
            (record.snapshot.realm_id, record.snapshot.accounting_date_cutoff)
            for record in records
        }
        if len(scopes) != 1 or not records or authority.chart_currency is None:
            raise QboHistoricalCreditRefundAdmissionError("population_scope_is_invalid")
        realm_id, cutoff = next(iter(scopes))
        if (
            binding_receipt.company_id,
            binding_receipt.branch_id,
            binding_receipt.realm_id,
            binding_receipt.cutoff,
            binding_receipt.currency,
            binding_receipt.source_manifest_sha256,
            binding_receipt.family_plan_digest,
        ) != (
            str(context.company.id),
            str(branch.id),
            realm_id,
            cutoff.isoformat(),
            authority.chart_currency,
            authority.source_manifest_sha256,
            authority.family_plan_digest,
        ):
            raise QboHistoricalCreditRefundAdmissionError(
                "binding_receipt_scope_conflicts"
            )
        items = item_income_authorities(
            envelopes, cutoff=cutoff, currency=authority.chart_currency
        )
        bindings = {
            (str(row["source_family"]), str(row["provider_transaction_id"])): row
            for row in binding_receipt.exact_bindings
        }
        authority_digest = _digest(
            {
                "contract": "twelvehats.qbo-credit-refund-admission.v1",
                "company_id": str(context.company.id),
                "branch_id": str(branch.id),
                "realm_id": realm_id,
                "cutoff": cutoff.isoformat(),
                "currency": authority.chart_currency,
                "source_manifest_sha256": authority.source_manifest_sha256,
                "family_plan_digest": authority.family_plan_digest,
                "binding_receipt_digest": binding_receipt.digest,
                "mutation_authority": "none",
                "posting_authority": "none",
                "provider_write_authority": "none",
            }
        )
        created = replayed = held = 0
        for envelope in records:
            try:
                draft = credit_refund_draft(
                    envelope, cutoff=cutoff, currency=authority.chart_currency
                )
                binding = bindings.get((draft.source_family, draft.provider_id))
                if binding is None:
                    raise QboHistoricalCreditRefundAdmissionError(
                        "exact_binding_is_missing"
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
            except QboHistoricalCreditRefundAdmissionError as error:
                outcome = await self._hold(
                    factory,
                    context=context,
                    branch_id=branch.id,
                    realm_id=realm_id,
                    envelope=envelope,
                    authority_digest=authority_digest,
                    reason=str(error),
                )
            created += outcome == "created"
            replayed += outcome == "replayed"
            held += outcome == "held"
        return CreditRefundAdmissionResult(
            True, len(records), int(created), int(replayed), int(held), authority_digest
        )

    async def _bind(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        branch_id: UUID,
        realm_id: str,
        draft: CreditRefundDraft,
        binding: Mapping[str, object],
        items: Mapping[str, ItemIncomeAuthority],
        binding_receipt_digest: str,
        authority_digest: str,
    ) -> str:
        if (
            str(binding.get("qbo_customer_id")) != draft.source_customer_id
            or str(binding.get("qbo_invoice_id")) != draft.source_invoice_id
            or str(binding.get("provider_version")) != draft.provider_version
            or str(binding.get("source_digest")) != draft.source_digest
        ):
            raise QboHistoricalCreditRefundAdmissionError("binding_source_conflicts")
        invoice_admission_id = _uuid(
            binding.get("invoice_admission_id"), "invoice_admission_id"
        )
        native_invoice_id = _uuid(binding.get("native_invoice_id"), "native_invoice_id")
        native_customer_id = _uuid(
            binding.get("native_customer_id"), "native_customer_id"
        )
        native_effect_id = _uuid(binding.get("native_effect_id"), "native_effect_id")
        line_authority_digest = _digest(
            {
                "draft": asdict(draft),
                "items": [
                    asdict(items[line.source_item_id])
                    if line.source_item_id in items
                    else None
                    for line in draft.lines
                ],
            }
        )
        async with factory() as session, session.begin():
            current = await session.scalar(
                select(QboHistoricalCreditRefundAdmission).where(
                    QboHistoricalCreditRefundAdmission.company_id == context.company.id,
                    QboHistoricalCreditRefundAdmission.realm_id == realm_id,
                    QboHistoricalCreditRefundAdmission.source_family
                    == draft.source_family,
                    QboHistoricalCreditRefundAdmission.provider_transaction_id
                    == draft.provider_id,
                )
            )
            if current is not None:
                if (
                    current.provider_version != draft.provider_version
                    or current.source_digest != draft.source_digest
                    or current.binding_digest != str(binding.get("binding_digest"))
                    or current.authority_digest != authority_digest
                ):
                    raise QboHistoricalCreditRefundAdmissionError(
                        "admitted_source_revision_changed"
                    )
                return "replayed"
            invoice_admission = await session.scalar(
                select(QboHistoricalInvoiceAdmission).where(
                    QboHistoricalInvoiceAdmission.company_id == context.company.id,
                    QboHistoricalInvoiceAdmission.branch_id == branch_id,
                    QboHistoricalInvoiceAdmission.id == invoice_admission_id,
                    QboHistoricalInvoiceAdmission.native_invoice_id
                    == native_invoice_id,
                    QboHistoricalInvoiceAdmission.native_customer_id
                    == native_customer_id,
                    QboHistoricalInvoiceAdmission.provider_invoice_id
                    == draft.source_invoice_id,
                    QboHistoricalInvoiceAdmission.qbo_customer_id
                    == draft.source_customer_id,
                )
            )
            if invoice_admission is None:
                raise QboHistoricalCreditRefundAdmissionError(
                    "exact_invoice_admission_is_missing"
                )
            if draft.source_family == "credit_memo":
                effect = await session.scalar(
                    select(ARLedgerEntry).where(
                        ARLedgerEntry.company_id == context.company.id,
                        ARLedgerEntry.branch_id == branch_id,
                        ARLedgerEntry.id == native_effect_id,
                        ARLedgerEntry.invoice_id == native_invoice_id,
                        ARLedgerEntry.customer_id == native_customer_id,
                        ARLedgerEntry.entry_type == "credit_memo",
                        ARLedgerEntry.currency == draft.currency,
                    )
                )
                if effect is None or abs(Decimal(effect.amount)) != draft.total:
                    raise QboHistoricalCreditRefundAdmissionError(
                        "native_credit_evidence_conflicts"
                    )
            else:
                effect = await session.scalar(
                    select(Refund).where(
                        Refund.company_id == context.company.id,
                        Refund.branch_id == branch_id,
                        Refund.id == native_effect_id,
                        Refund.currency == draft.currency,
                        Refund.status == "succeeded",
                    )
                )
                if (
                    effect is None
                    or Decimal(effect.amount) != draft.total
                    or effect.evidence_digest is None
                ):
                    raise QboHistoricalCreditRefundAdmissionError(
                        "native_refund_evidence_conflicts"
                    )
            resolved: list[
                tuple[CreditRefundLineDraft, ItemIncomeAuthority, AccountSourceIdentity]
            ] = []
            for line in draft.lines:
                item = items.get(line.source_item_id)
                if item is None:
                    raise QboHistoricalCreditRefundAdmissionError(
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
                    raise QboHistoricalCreditRefundAdmissionError(
                        "approved_income_account_mapping_is_missing"
                    )
                resolved.append((line, item, mapping))
            evidence_digest = _digest(
                {
                    "contract": "twelvehats.qbo-credit-refund-evidence.v1",
                    "company_id": str(context.company.id),
                    "branch_id": str(branch_id),
                    "realm_id": realm_id,
                    "draft": asdict(draft),
                    "binding_digest": binding.get("binding_digest"),
                    "duplicate_exclusion_digest": binding.get(
                        "duplicate_exclusion_digest"
                    ),
                    "line_authority_digest": line_authority_digest,
                    "authority_digest": authority_digest,
                    "financial_mutation_authority": "none",
                }
            )
            admission = QboHistoricalCreditRefundAdmission(
                company_id=context.company.id,
                branch_id=branch_id,
                realm_id=realm_id,
                source_family=draft.source_family,
                provider_transaction_id=draft.provider_id,
                provider_version=draft.provider_version,
                source_digest=draft.source_digest,
                qbo_customer_id=draft.source_customer_id,
                qbo_invoice_id=draft.source_invoice_id,
                invoice_admission_id=invoice_admission_id,
                native_invoice_id=native_invoice_id,
                native_customer_id=native_customer_id,
                native_effect_id=native_effect_id,
                transaction_date=draft.transaction_date,
                currency=draft.currency,
                total_amount=draft.total,
                allocation_amount=draft.allocation_amount,
                line_count=len(draft.lines),
                binding_receipt_digest=binding_receipt_digest,
                binding_digest=str(binding["binding_digest"]),
                duplicate_exclusion_digest=str(binding["duplicate_exclusion_digest"]),
                line_authority_digest=line_authority_digest,
                authority_digest=authority_digest,
                evidence_digest=evidence_digest,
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
                    QboHistoricalCreditRefundLineEvidence(
                        company_id=context.company.id,
                        admission_id=admission.id,
                        position=line.position,
                        source_line_id=line.source_line_id,
                        source_item_id=line.source_item_id,
                        item_provider_version=item.provider_version,
                        item_source_digest=item.source_digest,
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
                    action="qbo.historical_credit_refund_evidence.admitted",
                    resource_type=draft.source_family,
                    resource_id=native_effect_id,
                    actor_user_id=context.user.id,
                    company_id=context.company.id,
                    details={
                        "provider_transaction_id": draft.provider_id,
                        "source_digest": draft.source_digest,
                        "authority_digest": authority_digest,
                        "financial_mutation_performed": False,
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
        family = (
            envelope.native_entity_type
            if envelope.native_entity_type in {"credit_memo", "refund_receipt"}
            else "credit_memo"
        )
        provider_version = envelope.sync_token or "missing"
        hold_digest = _digest(
            {
                "contract": "twelvehats.qbo-credit-refund-hold.v1",
                "company_id": str(context.company.id),
                "branch_id": str(branch_id),
                "realm_id": realm_id,
                "source_family": family,
                "provider_transaction_id": envelope.native_id,
                "provider_version": provider_version,
                "source_digest": envelope.raw_sha256,
                "reason": reason,
                "authority_digest": authority_digest,
            }
        )
        async with factory() as session, session.begin():
            current = await session.scalar(
                select(QboHistoricalCreditRefundHold).where(
                    QboHistoricalCreditRefundHold.company_id == context.company.id,
                    QboHistoricalCreditRefundHold.realm_id == realm_id,
                    QboHistoricalCreditRefundHold.source_family == family,
                    QboHistoricalCreditRefundHold.provider_transaction_id
                    == envelope.native_id,
                    QboHistoricalCreditRefundHold.provider_version == provider_version,
                    QboHistoricalCreditRefundHold.source_digest == envelope.raw_sha256,
                )
            )
            if current is not None:
                if (
                    current.hold_digest != hold_digest
                    or current.authority_digest != authority_digest
                ):
                    raise QboHistoricalCreditRefundAdmissionError(
                        "hold_evidence_changed"
                    )
                return "held"
            session.add(
                QboHistoricalCreditRefundHold(
                    company_id=context.company.id,
                    branch_id=branch_id,
                    realm_id=realm_id,
                    source_family=family,
                    provider_transaction_id=envelope.native_id,
                    provider_version=provider_version,
                    source_digest=envelope.raw_sha256,
                    reason_code=reason.split(":", 1)[0][:120],
                    reason_detail=reason,
                    authority_digest=authority_digest,
                    hold_digest=hold_digest,
                    evidence={
                        "financial_mutation_authority": "none",
                        "provider_write_authority": "none",
                    },
                    held_by_user_id=context.user.id,
                )
            )
            return "held"


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _text(value: Mapping[str, object], key: str) -> str:
    raw = value.get(key)
    return str(raw).strip() if raw is not None else ""


def _reference(value: Mapping[str, object], key: str) -> str:
    raw = value.get(key)
    return _text(raw, "value") if isinstance(raw, Mapping) else ""


def _date(value: Mapping[str, object], key: str) -> date:
    try:
        return date.fromisoformat(_text(value, key))
    except ValueError as error:
        raise QboHistoricalCreditRefundAdmissionError(f"{key}_is_invalid") from error


def _money(value: object, name: str) -> Decimal:
    try:
        result = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise QboHistoricalCreditRefundAdmissionError(f"{name}_is_invalid") from error
    if not result.is_finite():
        raise QboHistoricalCreditRefundAdmissionError(f"{name}_is_invalid")
    return result


def _quantity(value: object, name: str) -> Decimal:
    try:
        result = Decimal(str(value)).quantize(Decimal("0.000001"))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise QboHistoricalCreditRefundAdmissionError(f"{name}_is_invalid") from error
    if result <= 0:
        raise QboHistoricalCreditRefundAdmissionError(f"{name}_is_invalid")
    return result


def _unit_price(value: object, name: str) -> Decimal:
    try:
        result = Decimal(str(value)).quantize(Decimal("0.0001"))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise QboHistoricalCreditRefundAdmissionError(f"{name}_is_invalid") from error
    if result < 0:
        raise QboHistoricalCreditRefundAdmissionError(f"{name}_is_invalid")
    return result


def _uuid(value: object, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError) as error:
        raise QboHistoricalCreditRefundAdmissionError(f"{name}_is_invalid") from error


qbo_historical_credit_refund_admission_service = (
    QboHistoricalCreditRefundAdmissionService()
)
