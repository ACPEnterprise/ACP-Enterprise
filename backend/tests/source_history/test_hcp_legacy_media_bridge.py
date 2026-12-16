from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest


def _load_script(name: str):  # type: ignore[no-untyped-def]
    path = Path(__file__).resolve().parents[3] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_loaded_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bridge = _load_script("hcp_legacy_media_bridge")
recovery = _load_script("hcp_media_recovery")


def _write_json(path: Path, value: object, *, mode: int = 0o600) -> None:
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")
    os.chmod(path, mode)


def _fixture(tmp_path: Path) -> argparse.Namespace:
    tmp_path.mkdir(mode=0o700, parents=True, exist_ok=True)
    addendum = tmp_path / "addendum"
    addendum.mkdir(mode=0o700)
    body = b"original-custody-body"
    signed_url = (
        "https://housecall-web-request-attachments-production-us-west-2."
        "s3-accelerate.amazonaws.com/attachments/photo.jpg?signature=protected"
    )
    detail = {
        "id": "job-1",
        "company_id": "provider-1",
        "customer": {"id": "customer-1"},
        "updated_at": "2026-01-02T03:04:05Z",
        "attachments": [
            {
                "id": "attachment-1",
                "url": signed_url,
                "file_name": "photo.jpg",
                "file_type": "image/jpeg",
            }
        ],
    }
    detail_bytes = json.dumps(detail).encode()
    detail_path = addendum / (
        "open-job-expanded-"
        + hashlib.sha256(b"job-1").hexdigest()
        + "-http-200.json"
    )
    detail_path.write_bytes(detail_bytes)
    os.chmod(detail_path, 0o600)
    addendum_manifest = {
        "contract": "hcp-open-work-artifact-addendum/v1",
        "http_method_allowlist": ["GET"],
        "open_jobs": 1,
        "artifacts": [
            {
                "artifact": detail_path.name,
                "family": "open-job-expanded",
                "http_status": 200,
                "request": "GET /jobs/job-1?expand[]=attachments",
                "sha256": hashlib.sha256(detail_bytes).hexdigest(),
                "size_bytes": len(detail_bytes),
            }
        ],
        "state": "COMPLETE",
    }
    addendum_manifest["raw_page_seal"] = bridge._digest(
        [
            {
                "artifact": detail_path.name,
                "sha256": hashlib.sha256(detail_bytes).hexdigest(),
                "size_bytes": len(detail_bytes),
            }
        ]
    )
    addendum_manifest["digest"] = bridge._digest(addendum_manifest)
    addendum_manifest_path = addendum / "open-work-artifact-addendum-manifest.json"
    _write_json(addendum_manifest_path, addendum_manifest)

    custody = tmp_path / "custody"
    custody.mkdir(mode=0o700)
    legacy_artifact = custody / "attachment-original.bin"
    legacy_artifact.write_bytes(body)
    os.chmod(legacy_artifact, 0o600)
    content_sha = hashlib.sha256(body).hexdigest()
    legacy_row = {
        "artifact": legacy_artifact.name,
        "content_sha256": content_sha,
        "content_type": "image/jpeg",
        "size_bytes": len(body),
        "source_id": "attachment-1",
        "source_url_sha256": hashlib.sha256(signed_url.encode()).hexdigest(),
    }
    custody_manifest = {
        "contract": "hcp-open-work-attachment-custody/v1",
        "http_method_allowlist": ["GET"],
        "attachments": [legacy_row],
        "count": 1,
        "raw_content_seal": bridge._digest(
            [
                {
                    "artifact": legacy_artifact.name,
                    "content_sha256": content_sha,
                    "size_bytes": len(body),
                    "source_id": "attachment-1",
                }
            ]
        ),
        "source_artifact_addendum_digest": addendum_manifest["digest"],
        "state": "COMPLETE",
        "total_bytes": len(body),
    }
    custody_manifest["digest"] = bridge._digest(custody_manifest)
    custody_manifest_path = custody / "attachment-custody-manifest.json"
    _write_json(custody_manifest_path, custody_manifest)

    authority = {
        "contract": "hcp-legacy-media-bridge-authority/v1",
        "mode": "SYNTHETIC_QUALIFICATION",
        "company_id": "company-1",
        "branch_id": "branch-1",
        "provider_company_id": "provider-1",
        "application_sha": "a" * 40,
        "legacy_custody_manifest_sha256": hashlib.sha256(
            custody_manifest_path.read_bytes()
        ).hexdigest(),
        "artifact_addendum_manifest_sha256": hashlib.sha256(
            addendum_manifest_path.read_bytes()
        ).hexdigest(),
        "expected_reference_count": 1,
        "expected_declared_bytes": len(body),
    }
    authority_path = tmp_path / "authority.json"
    _write_json(authority_path, authority)
    return argparse.Namespace(
        authority=authority_path,
        legacy_custody=custody,
        artifact_addendum=addendum,
        output=tmp_path / "staging",
    )


def test_bridges_original_custody_without_urls_and_reverifies_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = _fixture(tmp_path)
    receipt = bridge.build(args)

    assert receipt["reference_count"] == 1
    assert receipt["provider_network_accessed"] is False
    serialized = "".join(
        path.read_text()
        for path in (
            args.output / "approved-media-get-references.json",
            args.output / "media-recovery-checkpoint.json",
            args.output / "bridge-receipt.json",
        )
    )
    assert "signature=protected" not in serialized
    assert "https://" not in serialized
    assert (args.output / "media").stat().st_mode & 0o777 == 0o700
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in args.output.rglob("*.*"))

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hcp_media_recovery.py",
            "--references",
            str(args.output / "approved-media-get-references.json"),
            "--checkpoint",
            str(args.output / "media-recovery-checkpoint.json"),
            "--output",
            str(args.output / "media"),
        ],
    )
    assert recovery.main() == 0
    recovery_receipt = json.loads(
        (args.output / "media" / "recovery-receipt.json").read_text()
    )
    assert recovery_receipt["custody"]["custody_complete"] is True
    assert recovery_receipt["custody"]["locally_reverified_body_count"] == 1
    references = json.loads(
        (args.output / "approved-media-get-references.json").read_text()
    )
    custody = json.loads((args.output / "media" / "attachment-custody-manifest.json").read_bytes())
    for field in ("company_id", "branch_id", "provider_company_id", "mode",
                  "bridge_authority_digest", "application_sha"):
        assert custody[field] == references[field]
    assert references["attachments"][0]["source_updated_at"] is None


@pytest.mark.parametrize(
    "mutation, match",
    [
        (lambda detail: detail.update(company_id="provider-2"), "provider company"),
        (
            lambda detail: detail["attachments"][0].update(job_id="job-2"),
            "source job",
        ),
        (
            lambda detail: detail["attachments"][0].update(customer_id="customer-2"),
            "source customer",
        ),
    ],
)
def test_expanded_references_require_exact_scope_and_parents(
    mutation, match: str
) -> None:  # type: ignore[no-untyped-def]
    detail = {
        "id": "job-1",
        "company_id": "provider-1",
        "customer": {"id": "customer-1"},
        "updated_at": "job-version-must-not-be-substituted",
        "attachments": [
            {
                "id": "attachment-1",
                "url": "https://example.invalid/protected",
            }
        ],
    }
    mutation(detail)
    with pytest.raises(ValueError, match=match):
        bridge._expanded_references([detail], provider_company_id="provider-1")


@pytest.mark.parametrize(
    "field, value, match",
    [
        ("http_method_allowlist", ["GET", "POST"], "GET-only"),
        ("raw_page_seal", "0" * 64, "raw page seal"),
        ("open_jobs", 2, "open-job coverage"),
    ],
)
def test_addendum_requires_get_only_seal_and_complete_coverage(
    tmp_path: Path, field: str, value: object, match: str
) -> None:
    args = _fixture(tmp_path)
    manifest_path = args.artifact_addendum / "open-work-artifact-addendum-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest[field] = value
    manifest["digest"] = bridge._digest(
        {key: item for key, item in manifest.items() if key != "digest"}
    )
    _write_json(manifest_path, manifest)
    with pytest.raises(ValueError, match=match):
        bridge._sealed_addendum(
            args.artifact_addendum,
            hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        )


@pytest.mark.parametrize(
    "mutation, match",
    [
        (lambda value: value.update(branch_id="branch-2"), "branch_id mismatch"),
        (
            lambda value: value.update(bridge_authority_digest="b" * 64),
            "bridge_authority_digest mismatch",
        ),
    ],
)
def test_recovery_rejects_reused_checkpoint_outside_bound_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mutation,
    match: str,
) -> None:  # type: ignore[no-untyped-def]
    args = _fixture(tmp_path)
    bridge.build(args)
    checkpoint_path = args.output / "media-recovery-checkpoint.json"
    checkpoint = json.loads(checkpoint_path.read_text())
    mutation(checkpoint)
    _write_json(checkpoint_path, checkpoint)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hcp_media_recovery.py",
            "--references",
            str(args.output / "approved-media-get-references.json"),
            "--checkpoint",
            str(checkpoint_path),
            "--output",
            str(args.output / "media"),
        ],
    )
    with pytest.raises(ValueError, match=match):
        recovery.main()


def test_protected_authority_requires_exact_all_county_controls(tmp_path: Path) -> None:
    args = _fixture(tmp_path)
    authority = json.loads(args.authority.read_text())
    authority["mode"] = "PROTECTED_ADMISSION"
    _write_json(args.authority, authority)
    with pytest.raises(ValueError, match="protected attachment custody controls"):
        bridge.build(args)


def test_bridge_rejects_dirty_output_wrong_url_and_body_mode(tmp_path: Path) -> None:
    args = _fixture(tmp_path)
    args.output.mkdir()
    with pytest.raises(FileExistsError, match="staging"):
        bridge.build(args)
    args.output.rmdir()

    custody_path = args.legacy_custody / "attachment-custody-manifest.json"
    custody = json.loads(custody_path.read_text())
    custody["attachments"][0]["source_url_sha256"] = "b" * 64
    custody["digest"] = bridge._digest(
        {key: value for key, value in custody.items() if key != "digest"}
    )
    _write_json(custody_path, custody)
    authority = json.loads(args.authority.read_text())
    authority["legacy_custody_manifest_sha256"] = hashlib.sha256(
        custody_path.read_bytes()
    ).hexdigest()
    _write_json(args.authority, authority)
    with pytest.raises(ValueError, match="URL evidence"):
        bridge.build(args)

    args = _fixture(tmp_path / "mode")
    os.chmod(args.legacy_custody / "attachment-original.bin", 0o644)
    with pytest.raises(ValueError, match="mode 0600"):
        bridge.build(args)


def test_verified_copy_removes_target_when_source_evidence_changes(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    target = tmp_path / "target.bin"
    source.write_bytes(b"changed-body")
    os.chmod(source, 0o600)
    with pytest.raises(ValueError, match="body evidence"):
        bridge._copy_verified_body(
            source,
            target,
            expected_digest=hashlib.sha256(b"original-body").hexdigest(),
            expected_size=len(b"original-body"),
        )
    assert not target.exists()


def test_recovery_retains_orphan_as_incomplete_during_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = _fixture(tmp_path)
    bridge.build(args)
    checkpoint_path = args.output / "media-recovery-checkpoint.json"
    checkpoint = json.loads(checkpoint_path.read_text())
    orphan_id = "orphan-1"
    orphan_body = b"orphan"
    orphan_name = recovery.artifact_name(orphan_id)
    (args.output / "media" / orphan_name).write_bytes(orphan_body)
    os.chmod(args.output / "media" / orphan_name, 0o600)
    checkpoint["recovered"].append(
        {
            "source_attachment_id": orphan_id,
            "content_sha256": hashlib.sha256(orphan_body).hexdigest(),
            "size_bytes": len(orphan_body),
            "artifact_name": orphan_name,
            "reference_digest": None,
        }
    )
    _write_json(checkpoint_path, checkpoint)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hcp_media_recovery.py",
            "--references",
            str(args.output / "approved-media-get-references.json"),
            "--checkpoint",
            str(checkpoint_path),
            "--output",
            str(args.output / "media"),
            "--recover",
        ],
    )
    assert recovery.main() == 0
    receipt = json.loads((args.output / "media" / "recovery-receipt.json").read_text())
    assert receipt["custody"]["custody_complete"] is False
    assert receipt["custody"]["orphaned_reverified_body_count"] == 1
    rewritten = json.loads(checkpoint_path.read_text())
    assert {row["source_attachment_id"] for row in rewritten["recovered"]} == {
        "attachment-1",
        "orphan-1",
    }
