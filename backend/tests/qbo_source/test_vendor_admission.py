from dataclasses import replace
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.qbo_source.accounting_admission_package import build_family_admission_plan
from app.qbo_source.admission_authority import QboAdmissionAuthority, QboFamilyAuthority
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity
from app.qbo_source.vendor_admission import (
    QboVendorAdmissionError,
    existing_vendor_outcome,
    qbo_vendor_admission_service,
    vendor_authority_digest,
    vendor_draft,
)

SNAPSHOT = SnapshotIdentity(
    snapshot_id="all-county-vendors-2026-11-19",
    realm_id="all-county-realm",
    environment="production",
    accounting_date_cutoff=date(2026, 11, 19),
    cutoff_timezone="America/New_York",
    started_at=datetime(2026, 11, 19, 20, tzinfo=timezone.utc),
    api_minor_version=75,
)


def vendor(
    index: int,
    *,
    code: str | None = None,
    legal_name: str | None = None,
    display_name: str | None = None,
) -> QboSourceEnvelope:
    payload = {
        "Id": f"provider-vendor-{index}",
        "SyncToken": "1",
        "AcctNum": code if code is not None else f"V-{index:04d}",
        "CompanyName": (
            legal_name if legal_name is not None else f"Legal Vendor {index} LLC"
        ),
        "DisplayName": (
            display_name if display_name is not None else f"Vendor {index}"
        ),
        "Active": True,
        "TermRef": {"value": "7", "name": "Net 30"},
    }
    return QboSourceEnvelope.from_native(
        snapshot=SNAPSHOT,
        native_entity_type="vendor",
        native_id=f"provider-vendor-{index}",
        payload=payload,
        sync_token="1",
        acquired_at=datetime(2026, 11, 19, 21, tzinfo=timezone.utc),
    )


def authority() -> QboAdmissionAuthority:
    return QboAdmissionAuthority(
        source_manifest_sha256="a" * 64,
        bounded_snapshot_sha256="b" * 64,
        admission_plan_sha256="c" * 64,
        admission_plan_digest="d" * 64,
        family_plan_digest="e" * 64,
        accountant_register_sha256="f" * 64,
        accountant_register_digest="1" * 64,
        reconciliation_register_sha256="2" * 64,
        archive_controls_sha256="3" * 64,
        population_reconciliation_sha256="4" * 64,
        archive_custody_manifest_sha256="5" * 64,
        package_receipt_sha256="6" * 64,
        source_record_count=2,
        family_authorities=(),
        chart_currency="USD",
        accounting_basis="accrual",
    )


def test_family_plan_explicitly_authorizes_only_complete_source_backed_vendors() -> None:
    plan = build_family_admission_plan((("a" * 64, vendor(1)),))
    family = plan["families"][0]
    assert family["disposition"] == "ADMIT_COMPLETE_SOURCE_BACKED_NATIVE_VENDORS"
    assert "incomplete vendors are held" in family["integrity_rule"]
    assert plan["posting_authority"] == "none"
    assert plan["qbo_write_authority"] == "none"


@pytest.mark.asyncio
async def test_old_exact_binding_plan_remains_no_create() -> None:
    old_authority = authority()
    old_authority = replace(
        old_authority,
        family_authorities=(
            QboFamilyAuthority(
                family="vendor",
                source_count=1,
                disposition="ADMIT_ONLY_EXACT_EXISTING_NATIVE_BINDINGS",
                integrity_rule="missing exact identity is held independently",
            ),
        ),
    )
    result = await qbo_vendor_admission_service.admit(
        None,  # type: ignore[arg-type]
        context=SimpleNamespace(),  # type: ignore[arg-type]
        authority=old_authority,
        envelopes=(("a" * 64, vendor(1)),),
    )
    assert result.authorized is False
    assert (result.created, result.replayed, result.held) == (0, 0, 1)


def test_complete_vendor_preserves_exact_source_fields_without_financial_state() -> None:
    draft = vendor_draft(vendor(1), cutoff=date(2026, 11, 19))
    assert draft.code == "V-0001"
    assert draft.legal_name == "Legal Vendor 1 LLC"
    assert draft.display_name == "Vendor 1"
    assert draft.default_terms == "Net 30"
    assert draft.status == "active"
    assert not hasattr(draft, "balance")
    assert not hasattr(draft, "bill")


@pytest.mark.parametrize(
    ("overrides", "reason"),
    (
        ({"code": ""}, "code_is_missing"),
        ({"legal_name": ""}, "legal_name_is_missing"),
        ({"display_name": ""}, "display_name_is_missing"),
    ),
)
def test_unsupported_required_vendor_fields_hold_instead_of_being_inferred(
    overrides: dict[str, str], reason: str
) -> None:
    with pytest.raises(QboVendorAdmissionError, match=reason):
        vendor_draft(
            vendor(1, **overrides),
            cutoff=date(2026, 11, 19),
        )


def test_partial_vendor_failure_does_not_block_independent_complete_vendor() -> None:
    sources = (vendor(1), vendor(2, code=""), vendor(3))
    admitted = []
    held = []
    for source in sources:
        try:
            admitted.append(vendor_draft(source, cutoff=date(2026, 11, 19)))
        except QboVendorAdmissionError as error:
            held.append(str(error))
    assert [item.provider_id for item in admitted] == [
        "provider-vendor-1",
        "provider-vendor-3",
    ]
    assert held == ["source_vendor_code_is_missing"]


def test_population_replay_is_exact_and_tenant_or_content_conflicts_hold() -> None:
    company = uuid4()
    draft = vendor_draft(vendor(1), cutoff=date(2026, 11, 19))
    mapping = SimpleNamespace(source_digest=draft.source_checksum)
    existing = SimpleNamespace(
        company_id=company,
        code=draft.code,
        legal_name=draft.legal_name,
        display_name=draft.display_name,
        status=draft.status,
        default_terms=draft.default_terms,
        provenance="quickbooks_online",
    )
    assert (
        existing_vendor_outcome(
            existing, mapping, draft=draft, company_id=company
        )
        == "replayed"
    )
    assert (
        existing_vendor_outcome(
            existing,
            SimpleNamespace(source_digest="f" * 64),
            draft=draft,
            company_id=company,
        )
        == "held"
    )
    assert (
        existing_vendor_outcome(
            existing, mapping, draft=draft, company_id=uuid4()
        )
        == "held"
    )


def test_authority_digest_is_population_replay_stable_and_tenant_bound() -> None:
    company = uuid4()
    kwargs = {
        "authority": authority(),
        "company_id": company,
        "realm_id": "all-county-realm",
        "cutoff": date(2026, 11, 19),
        "vendor_count": 2,
    }
    first = vendor_authority_digest(**kwargs)
    assert first == vendor_authority_digest(**kwargs)
    assert first != vendor_authority_digest(**{**kwargs, "company_id": uuid4()})
    assert first != vendor_authority_digest(**{**kwargs, "vendor_count": 1})
