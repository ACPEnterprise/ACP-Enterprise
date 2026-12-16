from dataclasses import replace
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.qbo_source.accounting_admission_package import build_family_admission_plan
from app.qbo_source.admission_authority import QboAdmissionAuthority, QboFamilyAuthority
from app.qbo_source.bill_admission import (
    QboBillAdmissionError,
    bill_authority_digest,
    bill_draft,
    bill_economic_digest,
    qbo_bill_admission_service,
)
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity

SNAPSHOT = SnapshotIdentity(
    snapshot_id="all-county-bills-2026-11-19",
    realm_id="all-county-realm",
    environment="production",
    accounting_date_cutoff=date(2026, 11, 19),
    cutoff_timezone="America/New_York",
    started_at=datetime(2026, 11, 19, 20, tzinfo=timezone.utc),
    api_minor_version=75,
)


def bill(index: int, **overrides: object) -> QboSourceEnvelope:
    payload: dict[str, object] = {
        "Id": f"provider-bill-{index}",
        "SyncToken": "1",
        "DocNumber": f"VENDOR-{index:04d}",
        "TxnDate": "2026-11-01",
        "DueDate": "2026-12-01",
        "VendorRef": {"value": f"provider-vendor-{index}"},
        "SalesTermRef": {"value": "7", "name": "Net 30"},
        "CurrencyRef": {"value": "USD"},
        "TotalAmt": "125.50",
        "Balance": "125.50",
        "TxnTaxDetail": {"TotalTax": "0.00"},
        "Line": [
            {
                "Id": "1",
                "Description": "Verified source-backed materials",
                "Amount": "125.50",
                "DetailType": "AccountBasedExpenseLineDetail",
                "AccountBasedExpenseLineDetail": {
                    "AccountRef": {"value": "provider-account-44"}
                },
            }
        ],
    }
    payload.update(overrides)
    return QboSourceEnvelope.from_native(
        snapshot=SNAPSHOT,
        native_entity_type="bill",
        native_id=f"provider-bill-{index}",
        payload=payload,
        sync_token="1",
        currency="USD",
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
        source_record_count=1,
        family_authorities=(),
        chart_currency="USD",
        accounting_basis="accrual",
    )


def test_family_plan_authorizes_only_dependency_complete_open_source_bills() -> None:
    family = build_family_admission_plan((("a" * 64, bill(1)),))["families"][0]
    assert family["disposition"] == "ADMIT_DEPENDENCY_COMPLETE_OPEN_SOURCE_BILLS"
    assert "fully-open balance evidence" in family["integrity_rule"]
    assert "no posting is authorized" in family["integrity_rule"]


@pytest.mark.asyncio
async def test_old_bill_plan_remains_no_create() -> None:
    old = replace(
        authority(),
        family_authorities=(
            QboFamilyAuthority(
                family="bill",
                source_count=1,
                disposition="ADMIT_ONLY_EXACT_EXISTING_NATIVE_BINDINGS",
                integrity_rule="missing exact identity is held independently",
            ),
        ),
    )
    result = await qbo_bill_admission_service.admit(
        None,  # type: ignore[arg-type]
        context=SimpleNamespace(),  # type: ignore[arg-type]
        authority=old,
        envelopes=(("a" * 64, bill(1)),),
    )
    assert result.authorized is False
    assert (result.created, result.replayed, result.held) == (0, 0, 1)


def test_complete_open_bill_preserves_exact_economics_and_relationships() -> None:
    draft = bill_draft(bill(1), cutoff=date(2026, 11, 19), currency="USD")
    assert draft.provider_id == "provider-bill-1"
    assert draft.source_vendor_id == "provider-vendor-1"
    assert draft.document_number == "VENDOR-0001"
    assert draft.total == draft.open_amount
    assert draft.total == draft.lines[0].amount
    assert draft.lines[0].source_account_id == "provider-account-44"
    assert not hasattr(draft, "journal")
    assert not hasattr(draft, "payment")


@pytest.mark.parametrize(
    ("overrides", "reason"),
    (
        ({"Balance": "25.50"}, "not_fully_open"),
        ({"VendorRef": {}}, "vendor_is_missing"),
        ({"DocNumber": ""}, "document_number_is_missing"),
        ({"DueDate": "2026-10-31"}, "dates_are_invalid"),
        ({"Line": []}, "lines_do_not_tie"),
        (
            {
                "Line": [
                    {
                        "Description": "Item line is not an exact account mapping",
                        "Amount": "125.50",
                        "DetailType": "ItemBasedExpenseLineDetail",
                        "ItemBasedExpenseLineDetail": {"ItemRef": {"value": "item-1"}},
                    }
                ]
            },
            "line_type_is_unsupported",
        ),
        ({"TxnTaxDetail": {"TotalTax": "5.00"}}, "tax_lines_require_mapping"),
    ),
)
def test_incomplete_or_dependency_bearing_bills_hold(
    overrides: dict[str, object], reason: str
) -> None:
    with pytest.raises(QboBillAdmissionError, match=reason):
        bill_draft(bill(1, **overrides), cutoff=date(2026, 11, 19), currency="USD")


def test_economic_and_authority_digests_bind_tenant_branch_and_mappings() -> None:
    draft = bill_draft(bill(1), cutoff=date(2026, 11, 19), currency="USD")
    company, branch, vendor, mapping = uuid4(), uuid4(), uuid4(), uuid4()
    first = bill_economic_digest(
        draft=draft,
        company_id=company,
        branch_id=branch,
        vendor_id=vendor,
        mapping_ids=(mapping,),
    )
    assert first == bill_economic_digest(
        draft=draft,
        company_id=company,
        branch_id=branch,
        vendor_id=vendor,
        mapping_ids=(mapping,),
    )
    assert first != bill_economic_digest(
        draft=draft,
        company_id=company,
        branch_id=uuid4(),
        vendor_id=vendor,
        mapping_ids=(mapping,),
    )
    authority_kwargs = {
        "authority": authority(),
        "company_id": company,
        "realm_id": "all-county-realm",
        "cutoff": date(2026, 11, 19),
        "currency": "USD",
        "bill_count": 1,
    }
    admitted = bill_authority_digest(**authority_kwargs)
    assert admitted == bill_authority_digest(**authority_kwargs)
    assert admitted != bill_authority_digest(
        **{**authority_kwargs, "company_id": uuid4()}
    )
