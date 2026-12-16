"""Governed QBO Vendor admission without bills, balances, or posting authority."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.accounts_payable.models import AccountingVendor, VendorSourceMapping
from app.platform.audit.service import AuditEntry, AuditService
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .contracts import QboSourceEnvelope


class QboVendorAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class QboVendorDraft:
    provider_id: str
    code: str
    legal_name: str
    display_name: str
    status: str
    default_terms: str | None
    source_checksum: str


@dataclass(frozen=True, slots=True)
class QboVendorAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    authority_digest: str | None


class ExistingVendor(Protocol):
    company_id: UUID
    code: str
    legal_name: str
    display_name: str
    status: str
    default_terms: str | None
    provenance: str


class ExistingVendorMapping(Protocol):
    source_digest: str


def vendor_draft(
    envelope: QboSourceEnvelope, *, cutoff: date
) -> QboVendorDraft:
    if envelope.native_entity_type != "vendor":
        raise QboVendorAdmissionError("source_family_is_not_vendor")
    if envelope.snapshot.environment != "production":
        raise QboVendorAdmissionError("source_environment_is_not_production")
    if envelope.snapshot.accounting_date_cutoff != cutoff:
        raise QboVendorAdmissionError("vendor_cutoff_conflicts_with_authority")
    payload = envelope.raw_payload
    # AccountingVendor requires all three identities. QBO AcctNum is the only
    # source field admitted as code; provider IDs and names are never repurposed.
    code = _text(payload, "AcctNum")
    legal_name = _text(payload, "CompanyName")
    display_name = _text(payload, "DisplayName")
    if not code:
        raise QboVendorAdmissionError("source_vendor_code_is_missing")
    if not legal_name:
        raise QboVendorAdmissionError("source_vendor_legal_name_is_missing")
    if not display_name:
        raise QboVendorAdmissionError("source_vendor_display_name_is_missing")
    active = payload.get("Active", True)
    if not isinstance(active, bool):
        raise QboVendorAdmissionError("source_vendor_status_is_invalid")
    term = payload.get("TermRef")
    if term is not None and not isinstance(term, Mapping):
        raise QboVendorAdmissionError("source_vendor_terms_are_invalid")
    default_terms = None
    if isinstance(term, Mapping):
        default_terms = _text(term, "name") or _text(term, "value") or None
    return QboVendorDraft(
        provider_id=envelope.native_id,
        code=code,
        legal_name=legal_name,
        display_name=display_name,
        status="active" if active else "archived",
        default_terms=default_terms,
        source_checksum=envelope.raw_sha256,
    )


def existing_vendor_outcome(
    vendor: ExistingVendor | None,
    mapping: ExistingVendorMapping,
    *,
    draft: QboVendorDraft,
    company_id: UUID,
) -> str:
    return (
        "replayed"
        if vendor is not None
        and vendor.company_id == company_id
        and mapping.source_digest == draft.source_checksum
        and vendor.code == draft.code
        and vendor.legal_name == draft.legal_name
        and vendor.display_name == draft.display_name
        and vendor.status == draft.status
        and vendor.default_terms == draft.default_terms
        and vendor.provenance == "quickbooks_online"
        else "held"
    )


def vendor_authority_digest(
    *,
    authority: QboAdmissionAuthority,
    company_id: UUID,
    realm_id: str,
    cutoff: date,
    vendor_count: int,
) -> str:
    return hashlib.sha256(
        json.dumps(
            {
                "contract": "twelvehats.qbo-native-vendor-admission.v1",
                "source_manifest_sha256": authority.source_manifest_sha256,
                "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
                "family_plan_digest": authority.family_plan_digest,
                "company_id": str(company_id),
                "realm_id": realm_id,
                "cutoff": cutoff.isoformat(),
                "vendor_count": vendor_count,
                "bill_authority": "none",
                "posting_authority": "none",
                "payment_authority": "none",
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


class QboVendorAdmissionService:
    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
    ) -> QboVendorAdmissionResult:
        family = next(
            (item for item in authority.family_authorities if item.family == "vendor"),
            None,
        )
        vendors = tuple(
            envelope
            for _, envelope in envelopes
            if envelope.native_entity_type == "vendor"
        )
        if (
            family is None
            or family.disposition != "ADMIT_COMPLETE_SOURCE_BACKED_NATIVE_VENDORS"
        ):
            return QboVendorAdmissionResult(
                False, len(vendors), 0, 0, len(vendors), None
            )
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboVendorAdmissionError(
                "reconciliation and finance approval authority are required"
            )
        if family.source_count != len(vendors):
            raise QboVendorAdmissionError(
                "vendor_population_conflicts_with_family_authority"
            )
        if not vendors:
            raise QboVendorAdmissionError("authorized_vendor_population_is_empty")
        scopes = {
            (item.snapshot.realm_id, item.snapshot.accounting_date_cutoff)
            for item in vendors
        }
        if len(scopes) != 1:
            raise QboVendorAdmissionError("vendor_population_scope_is_mixed")
        realm_id, cutoff = next(iter(scopes))
        if len({item.native_id for item in vendors}) != len(vendors):
            raise QboVendorAdmissionError("vendor_provider_identity_is_duplicated")
        digest = vendor_authority_digest(
            authority=authority,
            company_id=context.company.id,
            realm_id=realm_id,
            cutoff=cutoff,
            vendor_count=len(vendors),
        )
        drafts: list[QboVendorDraft | None] = []
        for envelope in vendors:
            try:
                drafts.append(vendor_draft(envelope, cutoff=cutoff))
            except QboVendorAdmissionError:
                drafts.append(None)
        duplicate_codes = {
            code
            for code, count in Counter(draft.code for draft in drafts if draft).items()
            if count > 1
        }
        created = replayed = held = 0
        for draft in drafts:
            if draft is None or draft.code in duplicate_codes:
                held += 1
                continue
            outcome = await self._vendor(
                factory,
                context=context,
                realm_id=realm_id,
                draft=draft,
                authority_digest=digest,
            )
            created += int(outcome == "created")
            replayed += int(outcome == "replayed")
            held += int(outcome == "held")
        return QboVendorAdmissionResult(
            True, len(vendors), created, replayed, held, digest
        )

    @staticmethod
    async def _vendor(
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        realm_id: str,
        draft: QboVendorDraft,
        authority_digest: str,
    ) -> str:
        async with factory() as session, session.begin():
            mapping = await session.scalar(
                select(VendorSourceMapping)
                .where(
                    VendorSourceMapping.company_id == context.company.id,
                    VendorSourceMapping.source_system == "quickbooks_online",
                    VendorSourceMapping.source_company_id == realm_id,
                    VendorSourceMapping.source_vendor_id == draft.provider_id,
                )
                .with_for_update()
            )
            if mapping is not None:
                vendor = await session.get(AccountingVendor, mapping.vendor_id)
                return existing_vendor_outcome(
                    vendor,
                    mapping,
                    draft=draft,
                    company_id=context.company.id,
                )
            code_conflict = await session.scalar(
                select(AccountingVendor.id).where(
                    AccountingVendor.company_id == context.company.id,
                    AccountingVendor.code == draft.code,
                )
            )
            if code_conflict is not None:
                return "held"
            vendor = AccountingVendor(
                company_id=context.company.id,
                code=draft.code,
                legal_name=draft.legal_name,
                display_name=draft.display_name,
                status=draft.status,
                default_terms=draft.default_terms,
                provenance="quickbooks_online",
                created_by_user_id=context.user.id,
            )
            session.add(vendor)
            await session.flush()
            session.add(
                VendorSourceMapping(
                    company_id=context.company.id,
                    vendor_id=vendor.id,
                    source_system="quickbooks_online",
                    source_company_id=realm_id,
                    source_vendor_id=draft.provider_id,
                    source_digest=draft.source_checksum,
                    mapped_by_user_id=context.user.id,
                )
            )
            AuditService.stage(
                session,
                AuditEntry(
                    action="qbo.vendor.admitted",
                    resource_type="ap_vendor",
                    resource_id=vendor.id,
                    actor_user_id=context.user.id,
                    company_id=context.company.id,
                    details={
                        "provider_record_id": draft.provider_id,
                        "source_checksum": draft.source_checksum,
                        "authority_digest": authority_digest,
                        "bill_authority": "none",
                        "posting_authority": "none",
                        "payment_authority": "none",
                    },
                ),
            )
            return "created"


def _text(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return value.strip() if isinstance(value, str) else ""


qbo_vendor_admission_service = QboVendorAdmissionService()
