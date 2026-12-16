from dataclasses import replace
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.qbo_source.accounting_admission_package import build_family_admission_plan
from app.qbo_source.admission_authority import QboAdmissionAuthority, QboFamilyAuthority
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity
from app.qbo_source.vendor_credit_admission import (
    QboVendorCreditAdmissionError,
    qbo_vendor_credit_admission_service,
    vendor_credit_authority_digest,
    vendor_credit_draft,
    vendor_credit_economic_digest,
)

SNAPSHOT = SnapshotIdentity(
    snapshot_id="all-county-vendor-credits-2026-11-19",
    realm_id="all-county-realm",
    environment="production",
    accounting_date_cutoff=date(2026, 11, 19),
    cutoff_timezone="America/New_York",
    started_at=datetime(2026, 11, 19, 20, tzinfo=timezone.utc),
    api_minor_version=75,
)


def credit(index: int, **overrides: object) -> QboSourceEnvelope:
    payload: dict[str, object] = {
        "Id": f"provider-credit-{index}",
        "SyncToken": "1",
        "DocNumber": f"CREDIT-{index:04d}",
        "TxnDate": "2026-11-01",
        "VendorRef": {"value": f"provider-vendor-{index}"},
        "CurrencyRef": {"value": "USD"},
        "TotalAmt": "25.50",
        "Balance": "25.50",
        "LinkedTxn": [],
        "TxnTaxDetail": {"TotalTax": "0.00"},
        "Line": [
            {
                "Id": "1",
                "Description": "Verified source-backed vendor credit",
                "Amount": "25.50",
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
        native_entity_type="vendor_credit",
        native_id=f"provider-credit-{index}",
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


def test_family_plan_authorizes_only_dependency_complete_unapplied_credits() -> None:
    family = build_family_admission_plan((("a" * 64, credit(1)),))["families"][0]
    assert (
        family["disposition"]
        == "ADMIT_DEPENDENCY_COMPLETE_UNAPPLIED_VENDOR_CREDITS"
    )
    assert "fully-unapplied balance evidence" in family["integrity_rule"]
    assert "no application" in family["integrity_rule"]
    assert "no application" in build_family_admission_plan(
        (("a" * 64, credit(1)),)
    )["families"][0]["integrity_rule"]


@pytest.mark.asyncio
async def test_old_vendor_credit_plan_remains_no_create() -> None:
    old = replace(
        authority(),
        family_authorities=(
            QboFamilyAuthority(
                family="vendor_credit",
                source_count=1,
                disposition="HOLD_SEPARATE_AUTHORITY_OR_UNSUPPORTED",
                integrity_rule="legacy plan has no create authority",
            ),
        ),
    )
    result = await qbo_vendor_credit_admission_service.admit(
        None,  # type: ignore[arg-type]
        context=SimpleNamespace(),  # type: ignore[arg-type]
        authority=old,
        envelopes=(("a" * 64, credit(1)),),
    )
    assert result.authorized is False
    assert (result.created, result.replayed, result.held) == (0, 0, 1)


def test_complete_unapplied_credit_preserves_exact_economics() -> None:
    draft = vendor_credit_draft(
        credit(1), cutoff=date(2026, 11, 19), currency="USD"
    )
    assert draft.provider_id == "provider-credit-1"
    assert draft.source_vendor_id == "provider-vendor-1"
    assert draft.document_number == "CREDIT-0001"
    assert draft.amount == draft.available_amount == draft.lines[0].amount
    assert draft.lines[0].source_account_id == "provider-account-44"
    assert not hasattr(draft, "application")
    assert not hasattr(draft, "journal")
    assert not hasattr(draft, "payment")


@pytest.mark.parametrize(
    ("overrides", "reason"),
    (
        ({"Balance": "10.00"}, "not_fully_unapplied"),
        ({"VendorRef": {}}, "vendor_is_missing"),
        ({"DocNumber": ""}, "document_number_is_missing"),
        ({"Id": "different-credit"}, "provider_identity_conflicts"),
        ({"TxnDate": "2026-12-01"}, "date_is_invalid"),
        ({"LinkedTxn": [{"TxnId": "bill-1"}]}, "application_history"),
        ({"Line": []}, "lines_do_not_tie"),
        (
            {
                "Line": [
                    {
                        "Description": "Item mapping is ambiguous",
                        "Amount": "25.50",
                        "DetailType": "ItemBasedExpenseLineDetail",
                        "ItemBasedExpenseLineDetail": {
                            "ItemRef": {"value": "item-1"}
                        },
                    }
                ]
            },
            "line_type_is_unsupported",
        ),
        ({"TxnTaxDetail": {"TotalTax": "5.00"}}, "tax_lines_require_mapping"),
    ),
)
def test_dependency_bearing_or_applied_credits_hold(
    overrides: dict[str, object], reason: str
) -> None:
    with pytest.raises(QboVendorCreditAdmissionError, match=reason):
        vendor_credit_draft(
            credit(1, **overrides), cutoff=date(2026, 11, 19), currency="USD"
        )


def test_economic_and_authority_digests_bind_tenant_branch_and_mapping() -> None:
    draft = vendor_credit_draft(
        credit(1), cutoff=date(2026, 11, 19), currency="USD"
    )
    company, branch, vendor, mapping = uuid4(), uuid4(), uuid4(), uuid4()
    first = vendor_credit_economic_digest(
        draft=draft,
        company_id=company,
        branch_id=branch,
        vendor_id=vendor,
        mapping_id=mapping,
    )
    assert first == vendor_credit_economic_digest(
        draft=draft,
        company_id=company,
        branch_id=branch,
        vendor_id=vendor,
        mapping_id=mapping,
    )
    assert first != vendor_credit_economic_digest(
        draft=draft,
        company_id=company,
        branch_id=uuid4(),
        vendor_id=vendor,
        mapping_id=mapping,
    )
    kwargs = {
        "authority": authority(),
        "company_id": company,
        "realm_id": "all-county-realm",
        "cutoff": date(2026, 11, 19),
        "currency": "USD",
        "credit_count": 1,
    }
    admitted = vendor_credit_authority_digest(**kwargs)
    assert admitted == vendor_credit_authority_digest(**kwargs)
    assert admitted != vendor_credit_authority_digest(
        **{**kwargs, "company_id": uuid4()}
    )
