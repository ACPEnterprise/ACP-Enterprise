from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from app.qbo_source.admission_authority import QboAdmissionAuthority, QboFamilyAuthority
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity
from app.qbo_source.dimension_master_admission import (
    DimensionMasterBindingReceipt,
    MasterBinding,
    QboDimensionMasterAdmissionError,
    _binding_document,
    _digest,
    _validate_binding,
    parse_dimension_master,
    qbo_dimension_master_admission_service,
)

DIGEST = "a" * 64


def _snapshot() -> SnapshotIdentity:
    return SnapshotIdentity(
        snapshot_id="source-run",
        realm_id="realm",
        environment="production",
        accounting_date_cutoff=date(2026, 12, 1),
        cutoff_timezone="America/New_York",
        started_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        api_minor_version=75,
    )


def _envelope(family: str, payload: dict[str, object]) -> QboSourceEnvelope:
    payload = {"Id": f"{family}-1", "SyncToken": "4", **payload}
    currency = "USD" if "CurrencyRef" in payload else None
    return QboSourceEnvelope.from_native(
        snapshot=_snapshot(),
        native_entity_type=family,
        native_id=f"{family}-1",
        payload=payload,
        sync_token="4",
        currency=currency,
    )


@pytest.mark.parametrize(
    "family,payload,expected_ref",
    [
        (
            "item",
            {
                "Name": "Leak service",
                "Type": "Service",
                "IncomeAccountRef": {"value": "income-1"},
            },
            "income-1",
        ),
        (
            "class",
            {"Name": "Residential", "ParentRef": {"value": "class-parent"}},
            "class-parent",
        ),
        ("department", {"Name": "Plumbing"}, None),
        ("term", {"Name": "Net 30", "DueDays": 30}, None),
        ("payment_method", {"Name": "Check", "Type": "NON_CREDIT_CARD"}, None),
        ("tax_agency", {"DisplayName": "Florida DOR"}, None),
        ("employee", {"DisplayName": "Synthetic Tech"}, None),
        (
            "purchase_order",
            {
                "TxnDate": "2026-11-30",
                "CurrencyRef": {"value": "USD"},
                "VendorRef": {"value": "vendor-1"},
                "Line": [
                    {
                        "Id": "line-1",
                        "Amount": "15.00",
                        "AccountBasedExpenseLineDetail": {
                            "AccountRef": {"value": "expense-1"}
                        },
                    }
                ],
            },
            "vendor-1",
        ),
        (
            "time_activity",
            {
                "TxnDate": "2026-11-30",
                "EmployeeRef": {"value": "employee-1"},
                "CustomerRef": {"value": "customer-1"},
                "ItemRef": {"value": "item-1"},
                "Hours": 1,
                "Minutes": 15,
            },
            "employee-1",
        ),
    ],
)
def test_parser_preserves_exact_source_and_reference_evidence(
    family: str, payload: dict[str, object], expected_ref: str | None
) -> None:
    draft = parse_dimension_master(_envelope(family, payload))
    assert (draft.family, draft.provider_version) == (family, "4")
    assert draft.source_digest
    if expected_ref is not None:
        assert expected_ref in dict(draft.references).values()


@pytest.mark.parametrize(
    "family,payload,reason",
    [
        (
            "item",
            {"Name": "unsupported", "Type": "Bundle"},
            "item_type_is_unsupported",
        ),
        (
            "class",
            {"Name": "inactive", "Active": False},
            "inactive_source_record_requires_hold",
        ),
        (
            "purchase_order",
            {"TxnDate": "2026-11-30", "Line": []},
            "purchase_order_dependencies_are_missing",
        ),
        (
            "time_activity",
            {
                "TxnDate": "2026-11-30",
                "EmployeeRef": {"value": "employee-1"},
                "CustomerRef": {"value": "customer-1"},
                "Hours": 0,
                "Minutes": 0,
            },
            "time_activity_duration_is_invalid",
        ),
    ],
)
def test_parser_holds_unsupported_or_incomplete_records(
    family: str, payload: dict[str, object], reason: str
) -> None:
    with pytest.raises(QboDimensionMasterAdmissionError, match=reason):
        parse_dimension_master(_envelope(family, payload))


def test_exact_binding_requires_every_source_reference() -> None:
    draft = parse_dimension_master(
        _envelope(
            "item",
            {
                "Name": "Leak service",
                "Type": "Service",
                "IncomeAccountRef": {"value": "income-1"},
            },
        )
    )
    mapping = {
        "family": "item",
        "provider_id": draft.provider_id,
        "native_target_id": "00000000-0000-0000-0000-000000000001",
        "parent_source_id": None,
        "references": {"income-1": "00000000-0000-0000-0000-000000000002"},
    }
    binding = MasterBinding(
        family="item",
        provider_id=draft.provider_id,
        provider_version="4",
        source_digest=draft.source_digest,
        disposition="EXACT",
        native_target_id=mapping["native_target_id"],
        parent_source_id=None,
        mapping_digest=_digest(mapping),
        duplicate_exclusion_digest=DIGEST,
        reference_mappings=(("income-1", mapping["references"]["income-1"]),),
    )
    _validate_binding(draft, binding)
    with pytest.raises(
        QboDimensionMasterAdmissionError,
        match="reference_mapping_population_conflicts",
    ):
        _validate_binding(
            draft,
            replace(binding, reference_mappings=()),
        )


def test_binding_receipt_digest_is_scope_and_population_bound() -> None:
    binding = MasterBinding(
        family="term",
        provider_id="term-1",
        provider_version="2",
        source_digest=DIGEST,
        disposition="HOLD",
        native_target_id=None,
        parent_source_id=None,
        mapping_digest=_digest(
            {
                "family": "term",
                "provider_id": "term-1",
                "native_target_id": None,
                "parent_source_id": None,
                "references": {},
            }
        ),
        duplicate_exclusion_digest="b" * 64,
        reference_mappings=(),
    )
    unsigned = {
        "contract": "twelvehats.qbo-dimension-master-binding-receipt.v1",
        "company_id": "company",
        "branch_id": "branch",
        "realm_id": "realm",
        "cutoff": "2026-12-01",
        "currency": "USD",
        "source_manifest_sha256": DIGEST,
        "family_plan_digest": "b" * 64,
        "records": [_binding_document(binding)],
    }
    receipt = DimensionMasterBindingReceipt(
        "company",
        "branch",
        "realm",
        date(2026, 12, 1),
        "USD",
        DIGEST,
        "b" * 64,
        (binding,),
        _digest(unsigned),
    )
    receipt.verify()
    changed = json.loads(json.dumps(unsigned))
    changed["branch_id"] = "other"
    with pytest.raises(QboDimensionMasterAdmissionError, match="digest_mismatch"):
        DimensionMasterBindingReceipt(
            "company",
            "other",
            "realm",
            date(2026, 12, 1),
            "USD",
            DIGEST,
            "b" * 64,
            (binding,),
            receipt.digest,
        ).verify()


@pytest.mark.asyncio
async def test_current_hold_plan_never_authorizes_persistence() -> None:
    envelope = _envelope(
        "item",
        {
            "Name": "Leak service",
            "Type": "Service",
            "IncomeAccountRef": {"value": "income-1"},
        },
    )
    reference_mappings = (("income-1", "00000000-0000-0000-0000-000000000002"),)
    mapping_digest = _digest(
        {
            "family": "item",
            "provider_id": "item-1",
            "native_target_id": "00000000-0000-0000-0000-000000000001",
            "parent_source_id": None,
            "references": dict(reference_mappings),
        }
    )
    binding = MasterBinding(
        "item",
        "item-1",
        "4",
        envelope.raw_sha256,
        "EXACT",
        "00000000-0000-0000-0000-000000000001",
        None,
        mapping_digest,
        DIGEST,
        reference_mappings,
    )
    unsigned = {
        "contract": "twelvehats.qbo-dimension-master-binding-receipt.v1",
        "company_id": "company",
        "branch_id": "branch",
        "realm_id": "realm",
        "cutoff": "2026-12-01",
        "currency": "USD",
        "source_manifest_sha256": DIGEST,
        "family_plan_digest": DIGEST,
        "records": [_binding_document(binding)],
    }
    receipt = DimensionMasterBindingReceipt(
        "company",
        "branch",
        "realm",
        date(2026, 12, 1),
        "USD",
        DIGEST,
        DIGEST,
        (binding,),
        _digest(unsigned),
    )
    authority = QboAdmissionAuthority(
        DIGEST,
        DIGEST,
        DIGEST,
        DIGEST,
        DIGEST,
        DIGEST,
        DIGEST,
        DIGEST,
        DIGEST,
        DIGEST,
        DIGEST,
        DIGEST,
        1,
        (QboFamilyAuthority("item", 1, "HOLD", "source_digest"),),
        "USD",
        "accrual",
    )
    result = await qbo_dimension_master_admission_service.admit(
        None,  # type: ignore[arg-type]
        context=SimpleNamespace(),
        authority=authority,
        envelopes=((DIGEST, envelope),),
        binding_receipt=receipt,
    )
    assert (result.authorized, result.processed, result.held) == (False, 1, 1)
