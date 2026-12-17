import hashlib
import json

import pytest
from app.qbo_source.admission_authority import (
    QboAdmissionAuthority,
    QboFamilyAuthority,
)
from app.qbo_source.transaction_family_readiness import (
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

    manifest = _manifest([_record("invoice-1")])
    manifest["source_records"][0]["provider_id"] = "changed"  # type: ignore[index]
    with pytest.raises(QboTransactionFamilyReadinessError, match="digest_mismatch"):
        build_transaction_family_readiness(manifest, authority=_authority(source_count=1))
