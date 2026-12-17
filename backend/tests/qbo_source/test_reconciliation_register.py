from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from app.qbo_source.errors import QboEvidenceProjectionError
from app.qbo_source.reconciliation import load_reconciliation_register


def _write_register(root: Path, manifest: Path) -> None:
    register = {
        "contract_version": "qbo-reconciliation-register/v1",
        "source_manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "source_cutoff": "2026-11-19",
        "fresh_record_count": 20864,
        "historical_bounded_record_count": 20748,
        "historical_archive_record_count": 20702,
        "population_delta": {"customers": 5, "payments": 8},
        "unlinked_payments": {"count": 77, "total": {"amount": "108114.91", "currency": "USD"}},
        "historical_unlinked_payments": {"count": 73, "total": {"amount": "85414.91", "currency": "USD"}},
        "exceptions": [{
            "id": "D-003",
            "classification": "UNLINKED_PAYMENT_POPULATION",
            "recommended_resolution": "Accountant crosswalk by provider payment ID.",
            "evidence": ["source_manifest_sha256"],
        }],
        "individual_payment_evidence": "NOT_ADMITTED",
    }
    (root / "reconciliation-register.json").write_text(json.dumps(register), encoding="utf-8")


def test_register_is_digest_bound_and_preserves_77_payment_exception(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"run_id":"fresh"}', encoding="utf-8")
    _write_register(tmp_path, manifest)

    result = load_reconciliation_register(root=tmp_path, manifest_path=manifest, run_id="fresh")

    assert result is not None
    assert result["unlinked_payments"]["count"] == 77
    assert result["historical_unlinked_payments"]["count"] == 73
    assert result["mutation_authority"] == "none"
    assert result["individual_payment_evidence"] == "NOT_ADMITTED"


def test_register_manifest_mismatch_fails_closed(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"run_id":"fresh"}', encoding="utf-8")
    _write_register(tmp_path, manifest)
    path = tmp_path / "reconciliation-register.json"
    value = json.loads(path.read_text())
    value["source_manifest_sha256"] = "0" * 64
    path.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(QboEvidenceProjectionError, match="manifest_mismatch"):
        load_reconciliation_register(root=tmp_path, manifest_path=manifest, run_id="fresh")


def test_admitted_payment_crosswalk_is_digest_bound_and_totals_checked(
    tmp_path: Path,
) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"run_id":"fresh"}', encoding="utf-8")
    manifest_digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    crosswalk = {
        "contract_version": "qbo-payment-crosswalk/v1",
        "source_manifest_sha256": manifest_digest,
        "payments": [
            {
                "provider_payment_id": "payment-1",
                "amount": {"amount": "10.00", "currency": "USD"},
                "transaction_date": "2026-11-19",
                "customer_reference": "customer-1",
                "invoice_candidate_evidence": [
                    {"provider_invoice_id": "invoice-1", "reason": "Exact provider reference"}
                ],
                "source_version": "SyncToken-4",
                "custody_digest": "a" * 64,
                "classification": "MATCHED",
            }
        ],
    }
    crosswalk_path = tmp_path / "payment-crosswalk.json"
    crosswalk_path.write_text(json.dumps(crosswalk), encoding="utf-8")
    register = {
        "source_manifest_sha256": manifest_digest,
        "source_cutoff": "2026-11-19",
        "fresh_record_count": 1,
        "historical_bounded_record_count": 1,
        "historical_archive_record_count": 1,
        "population_delta": {},
        "unlinked_payments": {"count": 1, "total": {"amount": "10.00", "currency": "USD"}},
        "historical_unlinked_payments": {"count": 0, "total": {"amount": "0.00", "currency": "USD"}},
        "exceptions": [],
        "individual_payment_evidence": "ADMITTED",
        "payment_crosswalk": {
            "file": crosswalk_path.name,
            "sha256": hashlib.sha256(crosswalk_path.read_bytes()).hexdigest(),
            "record_count": 1,
        },
    }
    (tmp_path / "reconciliation-register.json").write_text(
        json.dumps(register), encoding="utf-8"
    )

    result = load_reconciliation_register(
        root=tmp_path, manifest_path=manifest, run_id="fresh"
    )

    assert result is not None
    projected = result["payment_crosswalk"]
    assert projected["state"] == "ADMITTED"
    assert projected["record_count"] == 1
    assert projected["total"]["amount"] == "10.00"
    assert projected["classification_counts"]["MATCHED"] == 1
    assert projected["records"][0]["provider_payment_id"] == "payment-1"


def test_admitted_payment_crosswalk_rejects_duplicate_provider_ids(
    tmp_path: Path,
) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"run_id":"fresh"}', encoding="utf-8")
    manifest_digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    record = {
        "provider_payment_id": "payment-1",
        "amount": {"amount": "5.00", "currency": "USD"},
        "transaction_date": "2026-11-19",
        "customer_reference": None,
        "invoice_candidate_evidence": [],
        "source_version": "SyncToken-1",
        "custody_digest": "b" * 64,
        "classification": "AMBIGUOUS",
    }
    crosswalk = {
        "source_manifest_sha256": manifest_digest,
        "payments": [record, record],
    }
    crosswalk_path = tmp_path / "payment-crosswalk.json"
    crosswalk_path.write_text(json.dumps(crosswalk), encoding="utf-8")
    register = {
        "source_manifest_sha256": manifest_digest,
        "source_cutoff": "2026-11-19",
        "fresh_record_count": 2,
        "historical_bounded_record_count": 2,
        "historical_archive_record_count": 2,
        "population_delta": {},
        "unlinked_payments": {"count": 2, "total": {"amount": "10.00", "currency": "USD"}},
        "historical_unlinked_payments": {"count": 0, "total": {"amount": "0.00", "currency": "USD"}},
        "exceptions": [],
        "individual_payment_evidence": "ADMITTED",
        "payment_crosswalk": {
            "file": crosswalk_path.name,
            "sha256": hashlib.sha256(crosswalk_path.read_bytes()).hexdigest(),
            "record_count": 2,
        },
    }
    (tmp_path / "reconciliation-register.json").write_text(
        json.dumps(register), encoding="utf-8"
    )

    with pytest.raises(QboEvidenceProjectionError, match="duplicate_payment"):
        load_reconciliation_register(
            root=tmp_path, manifest_path=manifest, run_id="fresh"
        )
