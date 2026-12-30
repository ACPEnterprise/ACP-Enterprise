import hashlib
import json
from pathlib import Path

from app.operational_migration.hcp_current_provider_qualification import (
    qualify_current_provider_package,
)


def _write_package(tmp_path: Path) -> Path:
    root = tmp_path / "package"
    (root / "raw" / "customers").mkdir(parents=True)
    (root / "raw" / "jobs").mkdir(parents=True)
    (root / "raw" / "job-details").mkdir(parents=True)
    files = []

    def write(relative: str, value: object, family: str) -> None:
        path = root / relative
        path.write_text(json.dumps(value))
        files.append(
            {
                "family": family,
                "file": relative,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )

    write("raw/customers/page-0001.json", {"customers": [{"id": "c-1"}]}, "customers")
    write("raw/jobs/page-0001.json", {"jobs": [{"id": "j-1"}]}, "jobs")
    write("raw/job-details/detail-1.json", {"id": "j-1"}, "job-details")
    (root / "current-source-manifest.json").write_text(
        json.dumps(
            {
                "contract": "hcp-current-provider-acquisition/v1",
                "company_id": "company-1",
                "company_binding": "All County Plumbing & Leak — Migration",
                "counts": {
                    "appointments": 0,
                    "customers": 1,
                    "estimates": 0,
                    "invoices": 0,
                    "jobs": 1,
                },
                "files": files,
                "job_detail_files": 1,
                "policy": "GET_ONLY",
                "request_methods": ["GET"],
                "source_provider": "housecall_pro",
            }
        )
    )
    return root


def test_qualifies_get_only_package_and_counts(tmp_path: Path) -> None:
    receipt = qualify_current_provider_package(
        _write_package(tmp_path), expected_company_id="company-1"
    )

    assert receipt["state"] == "PASS_CURRENT_PROVIDER_PACKAGE"
    assert receipt["counts"] == {"customers": 1, "jobs": 1}
    assert receipt["identity_counts"] == {
        "appointments": 0,
        "customers": 1,
        "estimates": 0,
        "invoices": 0,
        "jobs": 1,
    }
    assert receipt["job_detail_count"] == 1
    assert receipt["job_detail_error_count"] == 0
    assert receipt["external_mutations"] == 0


def test_blocks_tampered_artifact(tmp_path: Path) -> None:
    root = _write_package(tmp_path)
    (root / "raw" / "jobs" / "page-0001.json").write_text(
        json.dumps({"jobs": [{"id": "j-tampered"}]})
    )

    receipt = qualify_current_provider_package(root)

    assert receipt["state"] == "BLOCKED_SOURCE_INVALID"
    assert any("artifact_sha256_mismatch" in error for error in receipt["errors"])


def test_blocks_provider_error_payload(tmp_path: Path) -> None:
    root = _write_package(tmp_path)
    path = root / "raw" / "job-details" / "detail-1.json"
    path.write_text(json.dumps({"error": {"code": "unavailable"}}))
    manifest_path = root / "current-source-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["files"]:
        if entry["file"] == "raw/job-details/detail-1.json":
            entry["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))

    receipt = qualify_current_provider_package(root)

    assert receipt["state"] == "BLOCKED_SOURCE_INVALID"
    assert receipt["job_detail_error_count"] == 1
    assert "job_detail_provider_error_payloads" in receipt["errors"]


def test_blocks_wrong_provider_identity(tmp_path: Path) -> None:
    root = _write_package(tmp_path)
    manifest_path = root / "current-source-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["source_provider"] = "not_housecall_pro"
    manifest_path.write_text(json.dumps(manifest))

    receipt = qualify_current_provider_package(root)

    assert receipt["state"] == "BLOCKED_SOURCE_INVALID"
    assert "source_package_provider_mismatch" in receipt["errors"]


def test_discloses_archived_appointment_unavailability(tmp_path: Path) -> None:
    root = _write_package(tmp_path)
    old_path = root / "raw" / "job-details" / "detail-1.json"
    path = root / "raw" / "job-details" / "job-appointments-hash-http-400.json"
    path.write_text(json.dumps({"error": {"message": "Archived job"}}))
    old_path.unlink()
    manifest_path = root / "current-source-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["files"]:
        if entry["file"] == "raw/job-details/detail-1.json":
            entry["file"] = "raw/job-details/job-appointments-hash-http-400.json"
            entry["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))

    receipt = qualify_current_provider_package(root)

    assert receipt["state"] == "PASS_CURRENT_PROVIDER_PACKAGE_WITH_DISCLOSED_LIMITATIONS"
    assert receipt["archived_appointment_error_count"] == 1
    assert receipt["job_detail_error_count"] == 0
    assert "archived_job_appointments_unavailable" in receipt["limitations"]
