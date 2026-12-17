"""Governed QBO master/dimension/commitment evidence; never mutates native facts."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .contracts import QboSourceEnvelope
from .dimension_master_admission_models import (
    FAMILIES,
    QboHistoricalDimensionMasterAdmission,
    QboHistoricalDimensionMasterHold,
)


class QboDimensionMasterAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class MasterBinding:
    family: str
    provider_id: str
    provider_version: str
    source_digest: str
    disposition: str
    native_target_id: str | None
    parent_source_id: str | None
    mapping_digest: str
    duplicate_exclusion_digest: str
    reference_mappings: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class DimensionMasterBindingReceipt:
    company_id: str
    branch_id: str
    realm_id: str
    cutoff: date
    currency: str
    source_manifest_sha256: str
    family_plan_digest: str
    records: tuple[MasterBinding, ...]
    digest: str

    def verify(self) -> None:
        unsigned = {
            "contract": "twelvehats.qbo-dimension-master-binding-receipt.v1",
            "company_id": self.company_id,
            "branch_id": self.branch_id,
            "realm_id": self.realm_id,
            "cutoff": self.cutoff.isoformat(),
            "currency": self.currency,
            "source_manifest_sha256": self.source_manifest_sha256,
            "family_plan_digest": self.family_plan_digest,
            "records": [_binding_document(item) for item in self.records],
        }
        if _digest(unsigned) != self.digest:
            raise QboDimensionMasterAdmissionError("binding_receipt_digest_mismatch")
        seen: set[tuple[str, str]] = set()
        for record in self.records:
            key = record.family, record.provider_id
            if record.family not in FAMILIES or key in seen:
                raise QboDimensionMasterAdmissionError("binding_identity_is_invalid")
            seen.add(key)
            if record.disposition not in {"EXACT", "HOLD"}:
                raise QboDimensionMasterAdmissionError("binding_disposition_is_invalid")
            if record.native_target_id is not None:
                try:
                    UUID(record.native_target_id)
                except ValueError as error:
                    raise QboDimensionMasterAdmissionError(
                        "native_target_id_is_invalid"
                    ) from error
            _require_digest(record.source_digest, "source_digest")
            _require_digest(record.mapping_digest, "mapping_digest")
            _require_digest(
                record.duplicate_exclusion_digest, "duplicate_exclusion_digest"
            )
            refs = dict(record.reference_mappings)
            if len(refs) != len(record.reference_mappings):
                raise QboDimensionMasterAdmissionError("reference_mapping_is_duplicate")
            expected = _digest(
                {
                    "family": record.family,
                    "provider_id": record.provider_id,
                    "native_target_id": record.native_target_id,
                    "parent_source_id": record.parent_source_id,
                    "references": refs,
                }
            )
            if record.mapping_digest != expected:
                raise QboDimensionMasterAdmissionError("mapping_digest_mismatch")


@dataclass(frozen=True, slots=True)
class DimensionMasterDraft:
    family: str
    provider_id: str
    provider_version: str
    source_effective_date: date | None
    currency: str | None
    parent_source_id: str | None
    references: tuple[tuple[str, str], ...]
    evidence: Mapping[str, object]
    source_digest: str


@dataclass(frozen=True, slots=True)
class HistoricalDimensionMasterAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


def load_dimension_master_binding_receipt(
    path: Path, *, expected_sha256: str
) -> DimensionMasterBindingReceipt:
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise QboDimensionMasterAdmissionError("binding_receipt_sha256_mismatch")
    try:
        value = json.loads(payload)
        records = tuple(
            MasterBinding(
                family=_text(item, "family"),
                provider_id=_text(item, "provider_id"),
                provider_version=_text(item, "provider_version"),
                source_digest=_digest_text(item, "source_digest"),
                disposition=_text(item, "disposition"),
                native_target_id=_optional_text(item.get("native_target_id")),
                parent_source_id=_optional_text(item.get("parent_source_id")),
                mapping_digest=_digest_text(item, "mapping_digest"),
                duplicate_exclusion_digest=_digest_text(
                    item, "duplicate_exclusion_digest"
                ),
                reference_mappings=tuple(
                    sorted(
                        (_text(x, "source_identity"), _text(x, "native_identity"))
                        for x in _sequence(
                            item.get("reference_mappings"), "reference_mappings"
                        )
                    )
                ),
            )
            for item in _sequence(value.get("records"), "records")
        )
        receipt = DimensionMasterBindingReceipt(
            company_id=_text(value, "company_id"),
            branch_id=_text(value, "branch_id"),
            realm_id=_text(value, "realm_id"),
            cutoff=date.fromisoformat(_text(value, "cutoff")),
            currency=_text(value, "currency"),
            source_manifest_sha256=_digest_text(value, "source_manifest_sha256"),
            family_plan_digest=_digest_text(value, "family_plan_digest"),
            records=records,
            digest=_digest_text(value, "digest"),
        )
        receipt.verify()
        return receipt
    except (KeyError, TypeError, ValueError) as error:
        raise QboDimensionMasterAdmissionError("binding_receipt_is_invalid") from error


def parse_dimension_master(envelope: QboSourceEnvelope) -> DimensionMasterDraft:
    family = envelope.native_entity_type
    if family not in FAMILIES:
        raise QboDimensionMasterAdmissionError("source_family_is_not_supported")
    if envelope.snapshot.environment != "production" or not envelope.sync_token:
        raise QboDimensionMasterAdmissionError("source_revision_is_invalid")
    payload = envelope.raw_payload
    if (
        payload.get("Id") != envelope.native_id
        or str(payload.get("SyncToken", "")) != envelope.sync_token
    ):
        raise QboDimensionMasterAdmissionError("source_identity_or_version_conflicts")
    if payload.get("Active") is False:
        raise QboDimensionMasterAdmissionError("inactive_source_record_requires_hold")
    effective = _effective_date(family, payload)
    if effective is not None and effective > envelope.snapshot.accounting_date_cutoff:
        raise QboDimensionMasterAdmissionError("source_effective_date_exceeds_cutoff")
    currency = _currency(payload)
    if currency not in (None, "USD") or envelope.currency != currency:
        raise QboDimensionMasterAdmissionError("source_currency_conflicts")
    refs = _references(payload)
    parent = _ref(payload.get("ParentRef"))
    _validate_family(family, payload, refs)
    evidence = {
        "name": payload.get("Name")
        or payload.get("DisplayName")
        or payload.get("DocNumber"),
        "active": payload.get("Active", True),
        "references": dict(refs),
        "parent_source_id": parent,
        "effective_date": effective.isoformat() if effective else None,
        "currency": currency,
        "source_version": envelope.sync_token,
    }
    return DimensionMasterDraft(
        family,
        envelope.native_id,
        envelope.sync_token,
        effective,
        currency,
        parent,
        refs,
        evidence,
        envelope.raw_sha256,
    )


def _validate_family(
    family: str, payload: Mapping[str, object], refs: tuple[tuple[str, str], ...]
) -> None:
    ref_keys = {key for key, _ in refs}
    if family in {
        "item",
        "class",
        "department",
        "term",
        "payment_method",
    } and not isinstance(payload.get("Name"), str):
        raise QboDimensionMasterAdmissionError("source_name_is_missing")
    if family in {"tax_agency", "employee"} and not isinstance(
        payload.get("DisplayName"), str
    ):
        raise QboDimensionMasterAdmissionError("source_display_name_is_missing")
    if family == "item":
        if payload.get("Type") not in {
            "Service",
            "NonInventory",
            "Inventory",
            "Category",
        }:
            raise QboDimensionMasterAdmissionError("item_type_is_unsupported")
        if payload.get("Type") != "Category" and not (
            {"IncomeAccountRef", "ExpenseAccountRef", "AssetAccountRef"} & ref_keys
        ):
            raise QboDimensionMasterAdmissionError("item_account_mapping_is_missing")
    elif family == "purchase_order":
        if (
            "VendorRef" not in ref_keys
            or not isinstance(payload.get("Line"), (list, tuple))
            or not payload.get("Line")
        ):
            raise QboDimensionMasterAdmissionError(
                "purchase_order_dependencies_are_missing"
            )
        if any(
            not isinstance(line, Mapping)
            or not isinstance(line.get("Amount"), (int, float, str))
            for line in payload["Line"]
        ):
            raise QboDimensionMasterAdmissionError("purchase_order_line_is_invalid")
    elif family == "time_activity":
        if (
            not ({"EmployeeRef", "VendorRef"} & ref_keys)
            or "CustomerRef" not in ref_keys
        ):
            raise QboDimensionMasterAdmissionError(
                "time_activity_dependencies_are_missing"
            )
        hours, minutes = payload.get("Hours", 0), payload.get("Minutes", 0)
        if (
            not isinstance(hours, int)
            or not isinstance(minutes, int)
            or hours < 0
            or minutes < 0
            or minutes > 59
            or (hours == 0 and minutes == 0)
        ):
            raise QboDimensionMasterAdmissionError("time_activity_duration_is_invalid")


class QboDimensionMasterAdmissionService:
    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
        binding_receipt: DimensionMasterBindingReceipt,
    ) -> HistoricalDimensionMasterAdmissionResult:
        binding_receipt.verify()
        sources = tuple(
            item for _, item in envelopes if item.native_entity_type in FAMILIES
        )
        family_authorities = {
            item.family: item for item in authority.family_authorities
        }
        observed = {
            family: sum(item.native_entity_type == family for item in sources)
            for family in FAMILIES
            if any(item.native_entity_type == family for item in sources)
        }
        if not sources or any(
            family_authorities.get(family) is None
            or family_authorities[family].disposition
            != "ADMIT_EXACT_SOURCE_EVIDENCE_NO_POSTING"
            or family_authorities[family].source_count != count
            for family, count in observed.items()
        ):
            return HistoricalDimensionMasterAdmissionResult(
                False, len(sources), 0, 0, len(sources), None
            )
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboDimensionMasterAdmissionError(
                "reconciliation_and_finance_approval_are_required"
            )
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            raise QboDimensionMasterAdmissionError(
                "active_authorized_branch_is_required"
            )
        scopes = {
            (item.snapshot.realm_id, item.snapshot.accounting_date_cutoff)
            for item in sources
        }
        if len(scopes) != 1 or authority.chart_currency is None:
            raise QboDimensionMasterAdmissionError("source_scope_is_invalid")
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
            cutoff,
            authority.chart_currency,
            authority.source_manifest_sha256,
            authority.family_plan_digest,
        ):
            raise QboDimensionMasterAdmissionError("binding_receipt_scope_conflicts")
        register = {
            (item.family, item.provider_id): item for item in binding_receipt.records
        }
        if set(register) != {
            (item.native_entity_type, item.native_id) for item in sources
        }:
            raise QboDimensionMasterAdmissionError(
                "binding_receipt_population_is_incomplete"
            )
        authority_digest = _digest(
            {
                "receipt": binding_receipt.digest,
                "manifest": authority.source_manifest_sha256,
                "family_plan": authority.family_plan_digest,
                "company": str(context.company.id),
                "branch": str(branch.id),
            }
        )
        created = replayed = held = 0
        async with factory() as session:
            for envelope in sources:
                binding = register[(envelope.native_entity_type, envelope.native_id)]
                try:
                    draft = parse_dimension_master(envelope)
                    _validate_binding(draft, binding)
                    if binding.disposition != "EXACT":
                        raise QboDimensionMasterAdmissionError(
                            "record_is_explicitly_held"
                        )
                    outcome = await self._persist(
                        session,
                        context,
                        branch.id,
                        realm_id,
                        draft,
                        binding,
                        binding_receipt.digest,
                        authority_digest,
                    )
                    created += outcome == "created"
                    replayed += outcome == "replayed"
                except QboDimensionMasterAdmissionError as error:
                    await self._hold(
                        session,
                        context,
                        branch.id,
                        realm_id,
                        envelope,
                        authority_digest,
                        str(error),
                    )
                    held += 1
            await session.commit()
        return HistoricalDimensionMasterAdmissionResult(
            True, len(sources), created, replayed, held, authority_digest
        )

    async def _persist(
        self,
        session: AsyncSession,
        context: AuthorizationContext,
        branch_id: UUID,
        realm_id: str,
        draft: DimensionMasterDraft,
        binding: MasterBinding,
        receipt_digest: str,
        authority_digest: str,
    ) -> str:
        existing = await session.scalar(
            select(QboHistoricalDimensionMasterAdmission).where(
                QboHistoricalDimensionMasterAdmission.company_id == context.company.id,
                QboHistoricalDimensionMasterAdmission.realm_id == realm_id,
                QboHistoricalDimensionMasterAdmission.family == draft.family,
                QboHistoricalDimensionMasterAdmission.provider_record_id
                == draft.provider_id,
            )
        )
        evidence_digest = _digest(
            {
                "draft": asdict(draft),
                "binding": _binding_document(binding),
                "authority": authority_digest,
            }
        )
        if existing is not None:
            if (
                existing.provider_version != draft.provider_version
                or existing.source_digest != draft.source_digest
                or existing.evidence_digest != evidence_digest
            ):
                raise QboDimensionMasterAdmissionError(
                    "binding_source_revision_conflicts"
                )
            return "replayed"
        session.add(
            QboHistoricalDimensionMasterAdmission(
                company_id=context.company.id,
                branch_id=branch_id,
                realm_id=realm_id,
                family=draft.family,
                provider_record_id=draft.provider_id,
                provider_version=draft.provider_version,
                source_digest=draft.source_digest,
                source_effective_date=draft.source_effective_date,
                currency=draft.currency,
                parent_source_id=draft.parent_source_id,
                native_target_id=UUID(binding.native_target_id)
                if binding.native_target_id
                else None,
                binding_receipt_digest=receipt_digest,
                mapping_digest=binding.mapping_digest,
                duplicate_exclusion_digest=binding.duplicate_exclusion_digest,
                authority_digest=authority_digest,
                evidence_digest=evidence_digest,
                evidence=dict(draft.evidence),
                status="BOUND_SOURCE_EVIDENCE_NO_POSTING",
                admitted_by_user_id=context.user.id,
            )
        )
        await session.flush()
        return "created"

    async def _hold(
        self,
        session: AsyncSession,
        context: AuthorizationContext,
        branch_id: UUID,
        realm_id: str,
        envelope: QboSourceEnvelope,
        authority_digest: str,
        reason: str,
    ) -> None:
        hold_digest = _digest(
            {
                "family": envelope.native_entity_type,
                "id": envelope.native_id,
                "version": envelope.sync_token,
                "source": envelope.raw_sha256,
                "reason": reason,
                "authority": authority_digest,
            }
        )
        existing = await session.scalar(
            select(QboHistoricalDimensionMasterHold).where(
                QboHistoricalDimensionMasterHold.company_id == context.company.id,
                QboHistoricalDimensionMasterHold.realm_id == realm_id,
                QboHistoricalDimensionMasterHold.family == envelope.native_entity_type,
                QboHistoricalDimensionMasterHold.provider_record_id
                == envelope.native_id,
                QboHistoricalDimensionMasterHold.provider_version
                == envelope.sync_token,
                QboHistoricalDimensionMasterHold.source_digest == envelope.raw_sha256,
            )
        )
        if existing is None:
            session.add(
                QboHistoricalDimensionMasterHold(
                    company_id=context.company.id,
                    branch_id=branch_id,
                    realm_id=realm_id,
                    family=envelope.native_entity_type,
                    provider_record_id=envelope.native_id,
                    provider_version=envelope.sync_token,
                    source_digest=envelope.raw_sha256,
                    reason_code=reason[:120],
                    reason_detail=reason,
                    authority_digest=authority_digest,
                    hold_digest=hold_digest,
                    evidence={"native_entity_type": envelope.native_entity_type},
                    held_by_user_id=context.user.id,
                )
            )


qbo_dimension_master_admission_service = QboDimensionMasterAdmissionService()


def _validate_binding(draft: DimensionMasterDraft, binding: MasterBinding) -> None:
    if (
        binding.family,
        binding.provider_id,
        binding.provider_version,
        binding.source_digest,
        binding.parent_source_id,
    ) != (
        draft.family,
        draft.provider_id,
        draft.provider_version,
        draft.source_digest,
        draft.parent_source_id,
    ):
        raise QboDimensionMasterAdmissionError("binding_source_identity_conflicts")
    required_refs = {value for _, value in draft.references}
    mapped_refs = {value for value, _ in binding.reference_mappings}
    if required_refs != mapped_refs or any(
        not target for _, target in binding.reference_mappings
    ):
        raise QboDimensionMasterAdmissionError("reference_mapping_population_conflicts")


def _references(value: object, prefix: str = "") -> tuple[tuple[str, str], ...]:
    result: list[tuple[str, str]] = []
    if isinstance(value, Mapping):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if str(key) == "CurrencyRef":
                continue
            if str(key).endswith("Ref"):
                ref = _ref(child)
                if ref:
                    result.append((path, ref))
            else:
                result.extend(_references(child, path))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            result.extend(_references(child, f"{prefix}[{index}]"))
    identities: dict[str, str] = {}
    for path, identity in result:
        if path in identities and identities[path] != identity:
            raise QboDimensionMasterAdmissionError("source_reference_conflicts")
        identities[path] = identity
    return tuple(sorted(identities.items()))


def _effective_date(family: str, payload: Mapping[str, object]) -> date | None:
    for key in (
        ("TxnDate", "StartTime")
        if family in {"purchase_order", "time_activity"}
        else ("MetaData.CreateTime",)
    ):
        value: object = payload
        for part in key.split("."):
            value = value.get(part) if isinstance(value, Mapping) else None
        if isinstance(value, str):
            try:
                return date.fromisoformat(value[:10])
            except ValueError as error:
                raise QboDimensionMasterAdmissionError(
                    "source_effective_date_is_invalid"
                ) from error
    return None


def _currency(payload: Mapping[str, object]) -> str | None:
    return _ref(payload.get("CurrencyRef"))


def _ref(value: object) -> str | None:
    if value is None:
        return None
    if (
        not isinstance(value, Mapping)
        or not isinstance(value.get("value"), str)
        or not value["value"].strip()
    ):
        raise QboDimensionMasterAdmissionError("source_reference_is_invalid")
    return value["value"].strip()


def _binding_document(item: MasterBinding) -> dict[str, object]:
    return {
        "family": item.family,
        "provider_id": item.provider_id,
        "provider_version": item.provider_version,
        "source_digest": item.source_digest,
        "disposition": item.disposition,
        "native_target_id": item.native_target_id,
        "parent_source_id": item.parent_source_id,
        "mapping_digest": item.mapping_digest,
        "duplicate_exclusion_digest": item.duplicate_exclusion_digest,
        "reference_mappings": [
            {"source_identity": source, "native_identity": target}
            for source, target in item.reference_mappings
        ],
    }


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _require_digest(value: str, name: str) -> str:
    if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise QboDimensionMasterAdmissionError(f"{name}_is_invalid")
    return value


def _text(value: Mapping[str, object], key: str) -> str:
    result = value.get(key)
    if not isinstance(result, str) or not result.strip():
        raise QboDimensionMasterAdmissionError(f"{key}_is_missing")
    return result.strip()


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise QboDimensionMasterAdmissionError("optional_text_is_invalid")
    return value.strip()


def _digest_text(value: Mapping[str, object], key: str) -> str:
    return _require_digest(_text(value, key), key)


def _sequence(value: object, name: str) -> Sequence[Mapping[str, object]]:
    if not isinstance(value, (list, tuple)) or any(
        not isinstance(item, Mapping) for item in value
    ):
        raise QboDimensionMasterAdmissionError(f"{name}_is_invalid")
    return value
