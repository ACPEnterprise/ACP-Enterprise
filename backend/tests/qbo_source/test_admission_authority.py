from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from app.core.config import Settings
from app.qbo_source.admission_authority import (
    QboAdmissionAuthorityError,
    load_qbo_admission_authority,
)
from pydantic import ValidationError


def test_protected_package_configuration_requires_root_and_receipt_digest() -> None:
    configured = Settings(
        _env_file=None,
        environment="test",
        qbo_accounting_admission_root="/protected/accounting-admission",
        qbo_accounting_admission_receipt_sha256="a" * 64,
        qbo_historical_invoice_crosswalk_receipt_sha256="b" * 64,
    )
    assert configured.qbo_accounting_admission_root == "/protected/accounting-admission"

    with pytest.raises(ValidationError, match="both required"):
        Settings(
            _env_file=None,
            environment="test",
            qbo_accounting_admission_root="/protected/accounting-admission",
        )

    with pytest.raises(ValidationError, match="crosswalk receipt requires"):
        Settings(
            _env_file=None,
            environment="test",
            qbo_historical_invoice_crosswalk_receipt_sha256="b" * 64,
        )

    with pytest.raises(ValidationError, match="BillPayment/Check register requires"):
        Settings(
            _env_file=None,
            environment="test",
            qbo_historical_billpayment_check_register_sha256="c" * 64,
        )


def _compact(value: object, *, newline: bool = False) -> bytes:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return payload + (b"\n" if newline else b"")


def _digest(value: object, *, newline: bool = False) -> str:
    return hashlib.sha256(_compact(value, newline=newline)).hexdigest()


def _write(path: Path, value: object) -> str:
    payload = _compact(value, newline=True)
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def _package(root: Path, manifest: str = "a" * 64) -> dict[str, str]:
    bounded_snapshot = "b" * 64
    scope = {
        "company_id": "company-1",
        "source_run_id": "run-1",
        "realm_id": "realm-1",
        "accounting_date_cutoff": "2026-11-19",
        "source_manifest_sha256": manifest,
        "bounded_snapshot_sha256": bounded_snapshot,
    }
    population: dict[str, object] = {
        "contract": "all-county-qbo-population-reconciliation/v1",
        "scope": scope,
        "family_counts": {"invoice": 1},
        "records": [
            {
                "family": "invoice",
                "provider_id": "invoice-1",
                "disposition": "MATCHED_ARCHIVE",
                "archive_identity": "archive-invoice-1",
            }
        ],
    }
    population["reconciliation_digest"] = _digest(population)
    population_sha = _write(root / "population-reconciliation.json", population)
    source_register = {"discrepancies": []}
    source_register_sha = _write(
        root / "source-reconciliation-register.json", source_register
    )
    archive_controls = {
        "contract": "all-county-qbo-archive-controls/v1",
        "company_id": "company-1",
        "realm_id": "realm-1",
        "accounting_date_cutoff": "2026-11-19",
    }
    archive_controls_sha = _write(root / "archive-controls.json", archive_controls)
    custody = {
        "contract": "all-county-qbo-archive-custody/v1",
        "company_id": "company-1",
        "realm_id": "realm-1",
        "accounting_date_cutoff": "2026-11-19",
        "source_run_id": "run-1",
        "archive_record_count": 1,
        "population_reconciliation_sha256": population_sha,
        "reconciliation_register_sha256": source_register_sha,
    }
    custody_sha = _write(root / "archive-custody-manifest.json", custody)
    aggregate: dict[str, object] = {
        "decision_id": "QBO-AR-BRIDGE-2026-11-19",
        "family": "accounts_receivable_control",
    }
    aggregate["decision_digest"] = _digest(aggregate)
    register: dict[str, object] = {
        "contract": "all-county-qbo-accountant-decision-register/v1",
        "state": "ACCOUNTANT_DECISIONS_REQUIRED",
        "aggregate_ar_bridge": aggregate,
        "payment_decisions": [],
        "decision_count": 1,
    }
    register["register_digest"] = _digest(register)
    family_plan: dict[str, object] = {
        "contract": "all-county-qbo-accounting-admission-plan/v1",
        "source_record_count": 1,
        "families": [
            {
                "family": "invoice",
                "source_count": 1,
                "disposition": "HOLD_PENDING_NATIVE_TRANSACTION_CONTRACT",
                "integrity_rule": "source-backed reporting remains available; no posting inferred",
            }
        ],
        "safe_admission_definition": (
            "exact source-to-existing-native binding under current Accounting authority"
        ),
        "posting_authority": "none",
        "qbo_write_authority": "none",
    }
    plan = {
        **family_plan,
        "family_plan_digest": _digest(family_plan),
        "source_run_id": "run-1",
        "company_id": "company-1",
        "source_manifest_sha256": manifest,
        "bounded_snapshot_sha256": bounded_snapshot,
        "reconciliation_register_sha256": source_register_sha,
        "archive_controls_sha256": archive_controls_sha,
        "population_reconciliation_sha256": population_sha,
        "archive_custody_manifest_sha256": custody_sha,
        "accountant_register_digest": register["register_digest"],
        "execution": {"required_environment": "authorized isolated recovery copy"},
    }
    plan["plan_digest"] = _digest(plan, newline=True)
    plan_sha = _write(root / "accounting-admission-plan.json", plan)
    register_sha = _write(root / "accountant-decision-register.json", register)
    receipt = {
        "contract": "all-county-accounting-admission-package-receipt/v1",
        "state": "DISPOSITION_PACKAGE_READY",
        "source_record_count": 1,
        "source_manifest_sha256": manifest,
        "bounded_snapshot_sha256": bounded_snapshot,
        "reconciliation_register_sha256": source_register_sha,
        "admission_plan_digest": plan["plan_digest"],
        "family_plan_digest": plan["family_plan_digest"],
        "admission_plan_sha256": plan_sha,
        "accountant_register_sha256": register_sha,
        "accountant_register_digest": register["register_digest"],
        "archive_controls_sha256": archive_controls_sha,
        "population_reconciliation_sha256": population_sha,
        "archive_custody_manifest_sha256": custody_sha,
        "accountant_decisions_required": 1,
        "external_mutation": False,
        "qbo_write_authority": "none",
    }
    receipt_sha = _write(root / "accounting-admission-package-receipt.json", receipt)
    return {
        "manifest": manifest,
        "bounded_snapshot": bounded_snapshot,
        "receipt": receipt_sha,
    }


def test_loads_only_the_exact_digest_linked_package(tmp_path: Path) -> None:
    expected = _package(tmp_path)

    authority = load_qbo_admission_authority(
        tmp_path,
        expected_receipt_sha256=expected["receipt"],
        expected_source_manifest_sha256=expected["manifest"],
        expected_bounded_snapshot_sha256=expected["bounded_snapshot"],
        expected_source_record_count=1,
        expected_archive_record_count=1,
    )

    assert authority.source_manifest_sha256 == expected["manifest"]
    assert authority.package_receipt_sha256 == expected["receipt"]
    assert authority.family_plan_digest
    assert authority.reconciliation_register_sha256
    assert authority.archive_controls_sha256
    assert authority.source_record_count == 1


def test_runtime_never_falls_back_to_hardcoded_population_counts(
    tmp_path: Path,
) -> None:
    expected = _package(tmp_path)

    with pytest.raises(
        QboAdmissionAuthorityError, match="population_authority_artifact_required"
    ):
        load_qbo_admission_authority(
            tmp_path,
            expected_receipt_sha256=expected["receipt"],
            expected_source_manifest_sha256=expected["manifest"],
            expected_bounded_snapshot_sha256=expected["bounded_snapshot"],
        )


@pytest.mark.parametrize("field", ["manifest", "bounded_snapshot", "receipt"])
def test_rejects_a_different_runtime_authority(tmp_path: Path, field: str) -> None:
    expected = _package(tmp_path)
    expected[field] = "f" * 64

    with pytest.raises(QboAdmissionAuthorityError):
        load_qbo_admission_authority(
            tmp_path,
            expected_receipt_sha256=expected["receipt"],
            expected_source_manifest_sha256=expected["manifest"],
            expected_bounded_snapshot_sha256=expected["bounded_snapshot"],
            expected_source_record_count=1,
            expected_archive_record_count=1,
        )


def test_rejects_changed_register_even_if_receipt_is_unchanged(tmp_path: Path) -> None:
    expected = _package(tmp_path)
    register_path = tmp_path / "accountant-decision-register.json"
    register = json.loads(register_path.read_text())
    register["decision_count"] = 99
    _write(register_path, register)

    with pytest.raises(QboAdmissionAuthorityError, match="register_digest_mismatch"):
        load_qbo_admission_authority(
            tmp_path,
            expected_receipt_sha256=expected["receipt"],
            expected_source_manifest_sha256=expected["manifest"],
            expected_bounded_snapshot_sha256=expected["bounded_snapshot"],
            expected_source_record_count=1,
            expected_archive_record_count=1,
        )


def test_rejects_changed_underlying_reconciliation_register(tmp_path: Path) -> None:
    expected = _package(tmp_path)
    source_path = tmp_path / "source-reconciliation-register.json"
    source = json.loads(source_path.read_text())
    source["discrepancies"] = [{"id": "unexpected"}]
    _write(source_path, source)

    with pytest.raises(QboAdmissionAuthorityError, match="archive_custody_digest_mismatch"):
        load_qbo_admission_authority(
            tmp_path,
            expected_receipt_sha256=expected["receipt"],
            expected_source_manifest_sha256=expected["manifest"],
            expected_bounded_snapshot_sha256=expected["bounded_snapshot"],
            expected_source_record_count=1,
            expected_archive_record_count=1,
        )


@pytest.mark.parametrize(
    "field",
    [
        "family_plan_digest",
        "accountant_register_digest",
        "reconciliation_register_sha256",
        "archive_controls_sha256",
    ],
)
def test_rejects_changed_package_authority_with_a_resealed_receipt(
    tmp_path: Path, field: str
) -> None:
    expected = _package(tmp_path)
    receipt_path = tmp_path / "accounting-admission-package-receipt.json"
    receipt = json.loads(receipt_path.read_text())
    receipt[field] = "f" * 64
    expected["receipt"] = _write(receipt_path, receipt)

    with pytest.raises(QboAdmissionAuthorityError, match=f"package_{field}_mismatch"):
        load_qbo_admission_authority(
            tmp_path,
            expected_receipt_sha256=expected["receipt"],
            expected_source_manifest_sha256=expected["manifest"],
            expected_bounded_snapshot_sha256=expected["bounded_snapshot"],
            expected_source_record_count=1,
            expected_archive_record_count=1,
        )


def test_rejects_symlinked_package_artifact(tmp_path: Path) -> None:
    expected = _package(tmp_path)
    plan = tmp_path / "accounting-admission-plan.json"
    target = tmp_path / "copied-plan.json"
    target.write_bytes(plan.read_bytes())
    plan.unlink()
    plan.symlink_to(target)

    with pytest.raises(QboAdmissionAuthorityError, match="package_artifact_invalid"):
        load_qbo_admission_authority(
            tmp_path,
            expected_receipt_sha256=expected["receipt"],
            expected_source_manifest_sha256=expected["manifest"],
            expected_bounded_snapshot_sha256=expected["bounded_snapshot"],
            expected_source_record_count=1,
            expected_archive_record_count=1,
        )
