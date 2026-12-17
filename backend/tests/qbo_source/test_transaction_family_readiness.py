import hashlib
import json
from dataclasses import replace

import pytest
from app.qbo_source.admission_authority import (
    QboAdmissionAuthority,
    QboFamilyAuthority,
)
from app.qbo_source.family_universe import (
    APPROVED_NON_ACCOUNTING_FAMILIES,
    AUTHORITY_EVIDENCE_FAMILIES,
)
from app.qbo_source.transaction_family_readiness import (
    EVIDENCE_ONLY_FAMILIES,
    NATIVE_FINANCIAL_APPLICATION_FAMILIES,
    NATIVE_MASTER_VERIFICATION_FAMILIES,
    SUPPORTED_EVIDENCE_FAMILIES,
    QboTransactionFamilyReadinessError,
    build_transaction_family_readiness,
)


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _authority(*, source_count: int = 2) -> QboAdmissionAuthority:
    token = "a" * 64
    return QboAdmissionAuthority(
        source_manifest_sha256="1" * 64,
        bounded_snapshot_sha256="2" * 64,
        admission_plan_sha256="3" * 64,
        admission_plan_digest="4" * 64,
        family_plan_digest="5" * 64,
        accountant_register_sha256="6" * 64,
        accountant_register_digest="7" * 64,
        reconciliation_register_sha256="8" * 64,
        archive_controls_sha256="9" * 64,
        population_reconciliation_sha256="b" * 64,
        archive_custody_manifest_sha256="c" * 64,
        package_receipt_sha256="d" * 64,
        source_record_count=source_count,
        family_authorities=(
            QboFamilyAuthority(
                family="invoice",
                source_count=source_count,
                disposition="HOLD_PENDING_NATIVE_TRANSACTION_CONTRACT",
                integrity_rule="exact evidence required",
            ),
        ),
        chart_currency="USD",
        accounting_basis="accrual",
        population_authority_version="all-county/v1",
        population_authority_digest=token,
        population_authority_sha256="e" * 64,
    )


def _manifest(records: list[dict[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {
        "contract": "twelvehats.qbo-transaction-family-evidence-manifest.v1",
        "scope": {
            "source_manifest_sha256": "1" * 64,
            "family_plan_digest": "5" * 64,
            "population_authority_version": "all-county/v1",
            "population_authority_digest": "a" * 64,
        },
        "evidence_receipts": [
            {
                "receipt_id": "invoice-receipt",
                "contract": "twelvehats.qbo-historical-invoice-evidence.v1",
                "receipt_digest": "6" * 64,
                "file_sha256": "7" * 64,
                "families": ["invoice"],
                "state": "VERIFIED_EXACT_EVIDENCE",
            }
        ],
        "source_records": records,
    }
    value["manifest_digest"] = _digest(value)
    return value


def _record(identity: str, **updates: object) -> dict[str, object]:
    value: dict[str, object] = {
        "family": "invoice",
        "provider_id": identity,
        "source_digest": "8" * 64,
        "receipt_id": "invoice-receipt",
        "binding_digest": "9" * 64,
        "dependency_digest": "b" * 64,
        "duplicate_exclusion_digest": "c" * 64,
        "hold_codes": [],
    }
    value.update(updates)
    return value


def _family_authority(family: str) -> QboAdmissionAuthority:
    authority = _authority(source_count=1)
    return replace(
        authority,
        family_authorities=(
            QboFamilyAuthority(
                family=family,
                source_count=1,
                disposition="HOLD_PENDING_NATIVE_TRANSACTION_CONTRACT",
                integrity_rule="exact evidence required",
            ),
        ),
    )


def _family_manifest(family: str, **record_updates: object) -> dict[str, object]:
    if family in APPROVED_NON_ACCOUNTING_FAMILIES:
        record_updates.setdefault("non_admissible_policy_receipt_digest", "2" * 64)
    value = _manifest([_record(f"{family}-1", family=family, **record_updates)])
    value["evidence_receipts"][0]["families"] = [family]  # type: ignore[index]
    value["manifest_digest"] = _digest(
        {key: item for key, item in value.items() if key != "manifest_digest"}
    )
    return value


def test_readiness_advances_only_with_exact_successor_evidence() -> None:
    manifest = _manifest(
        [
            _record("held", hold_codes=["DEPENDENCY_MISSING"]),
            _record(
                "verified",
                evidence_admission_receipt_digest="d" * 64,
                native_application_contract_digest="e" * 64,
                native_application_approval_digest="f" * 64,
                native_application_receipt_digest="0" * 64,
                native_application_verification_digest="1" * 64,
            ),
        ]
    )

    register = build_transaction_family_readiness(manifest, authority=_authority())

    records = {item["provider_id"]: item for item in register["records"]}
    assert records["held"]["readiness_state"] == "HOLD"
    assert records["verified"]["readiness_state"] == "NATIVE_APPLICATION_VERIFIED"
    assert register["families"][0]["readiness_state"] == "HOLD"
    assert register["state"] == "HOLD_OR_PARTIAL_READINESS"
    assert register["native_financial_mutation_authority"] == "none"
    assert register["financial_posting_authority"] == "none"


def test_binding_receipt_without_native_authority_is_only_evidence_ready() -> None:
    register = build_transaction_family_readiness(
        _manifest([_record("invoice-1")]), authority=_authority(source_count=1)
    )

    assert register["records"][0]["readiness_state"] == "EVIDENCE_ADMISSION_READY"
    assert register["records"][0]["native_application_receipt_digest"] is None


def test_missing_receipt_is_a_hold_not_inferred_readiness() -> None:
    record = _record("invoice-1", receipt_id="unknown")
    register = build_transaction_family_readiness(
        _manifest([record]), authority=_authority(source_count=1)
    )

    assert register["records"][0]["readiness_state"] == "HOLD"
    assert "EXACT_EVIDENCE_RECEIPT_REQUIRED" in register["records"][0]["hold_codes"]


def test_rejects_incomplete_source_population() -> None:
    with pytest.raises(
        QboTransactionFamilyReadinessError, match="family_population_incomplete"
    ):
        build_transaction_family_readiness(
            _manifest([_record("invoice-1")]), authority=_authority(source_count=2)
        )


def test_rejects_scope_or_manifest_digest_change() -> None:
    manifest = _manifest([_record("invoice-1")])
    manifest["scope"]["family_plan_digest"] = "f" * 64  # type: ignore[index]
    with pytest.raises(QboTransactionFamilyReadinessError, match="scope_mismatch"):
        build_transaction_family_readiness(manifest, authority=_authority(source_count=1))


def test_every_extended_family_has_an_explicit_application_disposition() -> None:
    assert SUPPORTED_EVIDENCE_FAMILIES == (
        NATIVE_FINANCIAL_APPLICATION_FAMILIES
        | NATIVE_MASTER_VERIFICATION_FAMILIES
        | EVIDENCE_ONLY_FAMILIES
    )
    assert {"credit_card_payment", "tax_payment"} <= (
        NATIVE_FINANCIAL_APPLICATION_FAMILIES
    )
    assert {
        "item",
        "class",
        "department",
        "term",
        "payment_method",
        "tax_agency",
    } <= NATIVE_MASTER_VERIFICATION_FAMILIES
    assert {
        "employee",
        "purchase_order",
        "time_activity",
        "company_info",
        "estimate",
        "attachable",
    } == EVIDENCE_ONLY_FAMILIES


@pytest.mark.parametrize("family", sorted(EVIDENCE_ONLY_FAMILIES))
def test_evidence_only_families_cannot_advance_to_native_application(
    family: str,
) -> None:
    register = build_transaction_family_readiness(
        _family_manifest(
            family,
            evidence_admission_receipt_digest="d" * 64,
            native_application_contract_digest="e" * 64,
            native_application_approval_digest="f" * 64,
            native_application_receipt_digest="0" * 64,
            native_application_verification_digest="1" * 64,
        ),
        authority=_family_authority(family),
    )

    record = register["records"][0]
    summary = register["families"][0]
    assert record["readiness_state"] == "EVIDENCE_ADMISSION_READY"
    if family in AUTHORITY_EVIDENCE_FAMILIES:
        assert record["native_application_disposition"] == "AUTHORITY_EVIDENCE_ONLY"
    elif family in APPROVED_NON_ACCOUNTING_FAMILIES:
        assert record["native_application_disposition"] == (
            "APPROVED_NON_ACCOUNTING_NON_ADMISSIBLE"
        )
    else:
        assert record["native_application_disposition"] == (
            "EVIDENCE_ONLY_NO_GOVERNED_NATIVE_TARGET"
        )
    assert summary["maximum_readiness_state"] == "EVIDENCE_ADMISSION_READY"


@pytest.mark.parametrize("family", sorted(APPROVED_NON_ACCOUNTING_FAMILIES))
def test_non_accounting_family_requires_policy_receipt(family: str) -> None:
    register = build_transaction_family_readiness(
        _family_manifest(family, non_admissible_policy_receipt_digest=None),
        authority=_family_authority(family),
    )

    assert register["records"][0]["readiness_state"] == "HOLD"
    assert "NON_ADMISSIBLE_POLICY_REQUIRED" in register["records"][0]["hold_codes"]


def test_legacy_check_population_is_merged_into_purchase_without_double_count() -> None:
    authority = replace(
        _authority(source_count=2),
        family_authorities=(
            QboFamilyAuthority(
                family="purchase",
                source_count=1,
                disposition="HOLD_PURCHASE",
                integrity_rule="exact evidence required",
            ),
            QboFamilyAuthority(
                family="check",
                source_count=1,
                disposition="HOLD_LEGACY_CHECK",
                integrity_rule="legacy Purchase subtype",
            ),
        ),
    )
    manifest = _manifest(
        [
            _record("purchase-1", family="purchase"),
            _record("check-1", family="check"),
        ]
    )
    manifest["evidence_receipts"][0]["families"] = ["purchase", "check"]  # type: ignore[index]
    manifest["manifest_digest"] = _digest(
        {key: item for key, item in manifest.items() if key != "manifest_digest"}
    )

    register = build_transaction_family_readiness(manifest, authority=authority)

    assert [row["family"] for row in register["records"]] == ["purchase", "purchase"]
    assert len(register["families"]) == 1
    assert register["families"][0]["source_count"] == 2
    assert register["families"][0]["family_plan_disposition"] == (
        "HOLD_LEGACY_CHECK+HOLD_PURCHASE"
    )


@pytest.mark.parametrize(
    ("family", "disposition"),
    [
        ("credit_card_payment", "NATIVE_FINANCIAL_APPLICATION"),
        ("tax_payment", "NATIVE_FINANCIAL_APPLICATION"),
        ("item", "NATIVE_MASTER_IDENTITY_VERIFICATION"),
        ("tax_agency", "NATIVE_MASTER_IDENTITY_VERIFICATION"),
    ],
)
def test_extended_application_families_advance_only_with_exact_authority(
    family: str, disposition: str
) -> None:
    register = build_transaction_family_readiness(
        _family_manifest(
            family,
            evidence_admission_receipt_digest="d" * 64,
            native_application_contract_digest="e" * 64,
            native_application_approval_digest="f" * 64,
        ),
        authority=_family_authority(family),
    )

    assert register["records"][0]["readiness_state"] == "NATIVE_APPLICATION_READY"
    assert register["families"][0]["native_application_disposition"] == disposition

    manifest = _manifest([_record("invoice-1")])
    manifest["source_records"][0]["provider_id"] = "changed"  # type: ignore[index]
    with pytest.raises(QboTransactionFamilyReadinessError, match="digest_mismatch"):
        build_transaction_family_readiness(manifest, authority=_authority(source_count=1))
