from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from dataclasses import asdict
from pathlib import Path
from types import ModuleType

import pytest
from app.source_history.hcp_media_recovery import RecoveredMedia, artifact_name


def _load_script() -> ModuleType:
    script = Path(__file__).resolve().parents[3] / "scripts" / "hcp_media_recovery.py"
    spec = importlib.util.spec_from_file_location("hcp_media_recovery_cli", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _recovered(identifier: str, body: bytes) -> RecoveredMedia:
    return RecoveredMedia(
        identifier,
        hashlib.sha256(body).hexdigest(),
        len(body),
        artifact_name(identifier),
    )


@pytest.mark.parametrize("failure", ["absent", "changed", "truncated", "symlink"])
def test_checkpoint_metadata_never_proves_body_custody(
    tmp_path: Path, failure: str
) -> None:
    module = _load_script()
    output = tmp_path / "media"
    output.mkdir()
    original = b"source-body"
    evidence = _recovered("attachment-1", original)
    target = output / evidence.artifact_name
    if failure == "changed":
        target.write_bytes(b"changed-body")
    elif failure == "truncated":
        target.write_bytes(original[:-1])
    elif failure == "symlink":
        source = tmp_path / "outside"
        source.write_bytes(original)
        target.symlink_to(source)

    verified, dispositions = module._reverify_checkpoint(output, (evidence,))

    assert verified == ()
    assert dispositions[0]["disposition"] == module.METADATA_ONLY_UNAVAILABLE
    assert dispositions[0]["source_attachment_id"] == "attachment-1"


def test_checkpoint_body_is_reopened_and_stream_verified(tmp_path: Path) -> None:
    module = _load_script()
    output = tmp_path / "media"
    output.mkdir()
    body = b"source-body"
    evidence = _recovered("attachment-1", body)
    (output / evidence.artifact_name).write_bytes(body)

    verified, dispositions = module._reverify_checkpoint(output, (evidence,))

    assert verified == (evidence,)
    assert dispositions == [
        {
            "source_attachment_id": "attachment-1",
            "disposition": module.LOCALLY_REVERIFIED,
            "content_sha256": hashlib.sha256(body).hexdigest(),
            "size_bytes": len(body),
        }
    ]


def test_checkpoint_rejects_unknown_contract() -> None:
    module = _load_script()
    with pytest.raises(ValueError, match="unsupported media checkpoint contract"):
        module._checkpoint({"contract": "unknown/v1", "recovered": []})


def test_receipt_requires_reference_and_byte_controls_for_complete_custody(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_script()
    body = b"verified-source-body"
    identifier = "attachment-1"
    evidence = _recovered(identifier, body)
    output = tmp_path / "media"
    output.mkdir()
    (output / evidence.artifact_name).write_bytes(body)
    references = tmp_path / "references.json"
    references.write_text(
        json.dumps(
            {
                "contract": "hcp-approved-media-get-references/v1",
                "company_id": "company-1",
                "expected_reference_count": 1,
                "expected_declared_bytes": len(body),
                "attachments": [
                    {
                        "source_attachment_id": identifier,
                        "source_job_id": "job-1",
                        "source_customer_id": "customer-1",
                        "source_updated_at": "2026-01-01T00:00:00Z",
                        "original_file_name": "photo.jpg",
                        "content_type": "image/jpeg",
                        "signed_get_url": None,
                    }
                ],
            }
        )
    )
    checkpoint = tmp_path / "checkpoint.json"
    checkpoint.write_text(
        json.dumps(
            {
                "contract": "hcp-media-recovery-checkpoint/v1",
                "company_id": "company-1",
                "recovered": [
                    {
                        "source_attachment_id": evidence.source_attachment_id,
                        "content_sha256": evidence.content_sha256,
                        "size_bytes": evidence.size_bytes,
                        "artifact_name": evidence.artifact_name,
                        "reference_digest": module._reference_digest(
                            module.AttachmentReference(
                                identifier,
                                "job-1",
                                "customer-1",
                                "2026-01-01T00:00:00Z",
                                "photo.jpg",
                                "image/jpeg",
                                None,
                            )
                        ),
                    }
                ],
            }
        )
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hcp_media_recovery.py",
            "--references",
            str(references),
            "--checkpoint",
            str(checkpoint),
            "--output",
            str(output),
        ],
    )

    assert module.main() == 0

    receipt = json.loads((output / "recovery-receipt.json").read_text())
    assert receipt["protected_recovery_executed"] is False
    assert receipt["custody"]["locally_reverified_body_count"] == 1
    assert receipt["custody"]["downloaded_body_count"] == 0
    assert receipt["custody"]["metadata_only_unavailable_count"] == 0
    assert receipt["custody"]["reference_count_reconciled"] is True
    assert receipt["custody"]["declared_bytes_reconciled"] is True
    assert receipt["custody"]["custody_complete"] is True
    custody = json.loads((output / "attachment-custody-manifest.json").read_text())
    assert custody["contract"] == "hcp-attachment-custody-manifest/v1"
    assert custody["company_id"] == "company-1"
    assert custody["custody_complete"] is True
    assert custody["expected_reference_count"] == 1
    assert custody["expected_declared_bytes"] == len(body)
    assert custody["plan_digest"] == receipt["plan_digest"]
    assert custody["attachments"] == [{
        "artifact": evidence.artifact_name,
        "content_sha256": evidence.content_sha256,
        "customer_id": "customer-1",
        "file_name": "photo.jpg",
        "file_type": "image/jpeg",
        "job_id": "job-1",
        "size_bytes": evidence.size_bytes,
        "source_id": identifier,
        "source_updated_at": "2026-01-01T00:00:00Z",
        "status": "RECOVERED",
    }]
    assert (output / "attachment-custody-manifest.json").stat().st_mode & 0o777 == 0o600


def test_missing_controls_cannot_claim_complete_custody(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_script()
    body = b"verified-source-body"
    evidence = _recovered("attachment-1", body)
    output = tmp_path / "media"
    output.mkdir()
    (output / evidence.artifact_name).write_bytes(body)
    references = tmp_path / "references.json"
    references.write_text(
        json.dumps(
            {
                "contract": "hcp-approved-media-get-references/v1",
                "attachments": [
                    {
                        "source_attachment_id": evidence.source_attachment_id,
                        "source_job_id": "job-1",
                        "source_customer_id": "customer-1",
                        "source_updated_at": None,
                        "original_file_name": None,
                        "content_type": None,
                        "signed_get_url": None,
                    }
                ],
            }
        )
    )
    checkpoint = tmp_path / "checkpoint.json"
    checkpoint.write_text(
        json.dumps(
            {
                "contract": "hcp-media-recovery-checkpoint/v1",
                "recovered": [
                    {
                        "source_attachment_id": evidence.source_attachment_id,
                        "content_sha256": evidence.content_sha256,
                        "size_bytes": evidence.size_bytes,
                        "artifact_name": evidence.artifact_name,
                        "reference_digest": module._reference_digest(
                            module.AttachmentReference(
                                evidence.source_attachment_id,
                                "job-1",
                                "customer-1",
                                None,
                                None,
                                None,
                                None,
                            )
                        ),
                    }
                ],
            }
        )
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hcp_media_recovery.py",
            "--references",
            str(references),
            "--checkpoint",
            str(checkpoint),
            "--output",
            str(output),
        ],
    )

    assert module.main() == 0
    receipt = json.loads((output / "recovery-receipt.json").read_text())
    assert receipt["counts"]["recovered"] == 1
    assert receipt["custody"]["custody_complete"] is False
    custody = json.loads((output / "attachment-custody-manifest.json").read_text())
    assert custody["custody_complete"] is False


def test_unavailable_orphan_checkpoint_body_blocks_complete_custody(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_script()
    body = b"verified-source-body"
    evidence = _recovered("attachment-1", body)
    orphan = _recovered("orphan", b"missing-orphan-body")
    output = tmp_path / "media"
    output.mkdir()
    (output / evidence.artifact_name).write_bytes(body)
    references = tmp_path / "references.json"
    references.write_text(
        json.dumps(
            {
                "contract": "hcp-approved-media-get-references/v1",
                "expected_reference_count": 1,
                "expected_declared_bytes": len(body),
                "attachments": [
                    {
                        "source_attachment_id": evidence.source_attachment_id,
                        "source_job_id": "job-1",
                        "source_customer_id": "customer-1",
                        "source_updated_at": None,
                        "original_file_name": None,
                        "content_type": None,
                        "signed_get_url": None,
                    }
                ],
            }
        )
    )
    checkpoint = tmp_path / "checkpoint.json"
    checkpoint.write_text(
        json.dumps(
            {
                "contract": "hcp-media-recovery-checkpoint/v1",
                "recovered": [
                    {
                        "source_attachment_id": row.source_attachment_id,
                        "content_sha256": row.content_sha256,
                        "size_bytes": row.size_bytes,
                        "artifact_name": row.artifact_name,
                        **(
                            {
                                "reference_digest": module._reference_digest(
                                    module.AttachmentReference(
                                        evidence.source_attachment_id,
                                        "job-1",
                                        "customer-1",
                                        None,
                                        None,
                                        None,
                                        None,
                                    )
                                )
                            }
                            if row.source_attachment_id == evidence.source_attachment_id
                            else {}
                        ),
                    }
                    for row in (evidence, orphan)
                ],
            }
        )
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hcp_media_recovery.py",
            "--references",
            str(references),
            "--checkpoint",
            str(checkpoint),
            "--output",
            str(output),
        ],
    )

    assert module.main() == 0
    receipt = json.loads((output / "recovery-receipt.json").read_text())
    assert receipt["counts"]["recovered"] == 1
    assert receipt["custody"]["metadata_only_unavailable_count"] == 1
    assert receipt["custody"]["custody_complete"] is False
    manifest = json.loads((output / "attachment-custody-manifest.json").read_text())
    assert manifest["custody_complete"] is False


def test_reference_without_checkpoint_has_explicit_unavailable_disposition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_script()
    output = tmp_path / "media"
    references = tmp_path / "references.json"
    references.write_text(
        json.dumps(
            {
                "contract": "hcp-approved-media-get-references/v1",
                "expected_reference_count": 1,
                "expected_declared_bytes": 0,
                "attachments": [
                    {
                        "source_attachment_id": "attachment-1",
                        "source_job_id": "job-1",
                        "source_customer_id": "customer-1",
                        "source_updated_at": None,
                        "original_file_name": None,
                        "content_type": None,
                        "signed_get_url": None,
                    }
                ],
            }
        )
    )
    checkpoint = tmp_path / "checkpoint.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hcp_media_recovery.py",
            "--references",
            str(references),
            "--checkpoint",
            str(checkpoint),
            "--output",
            str(output),
        ],
    )

    assert module.main() == 0
    receipt = json.loads((output / "recovery-receipt.json").read_text())
    assert receipt["custody"]["unavailable_custody_count"] == 1
    assert receipt["custody"]["items"] == [
        {
            "source_attachment_id": "attachment-1",
            "disposition": module.UNAVAILABLE,
            "reason": "NO_APPROVED_GET_REFERENCE",
        }
    ]
    assert receipt["custody"]["custody_complete"] is False
    custody = json.loads((output / "attachment-custody-manifest.json").read_text())
    assert custody["recovered_count"] == 0
    assert custody["unavailable_count"] == 1
    assert custody["attachments"] == [
        {
            "artifact": None,
            "content_sha256": None,
            "customer_id": "customer-1",
            "file_name": None,
            "file_type": None,
            "job_id": "job-1",
            "size_bytes": None,
            "source_id": "attachment-1",
            "source_updated_at": None,
            "status": "UNAVAILABLE",
            "unavailable_disposition": module.UNAVAILABLE,
            "unavailable_reason": "NO_APPROVED_GET_REFERENCE",
        }
    ]


def test_retrieved_body_is_reopened_and_classified_as_downloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_script()
    body = b"downloaded-source-body"
    identifier = "attachment-1"
    output = tmp_path / "media"
    references = tmp_path / "references.json"
    references.write_text(
        json.dumps(
            {
                "contract": "hcp-approved-media-get-references/v1",
                "expected_reference_count": 1,
                "expected_declared_bytes": len(body),
                "attachments": [
                    {
                        "source_attachment_id": identifier,
                        "source_job_id": "job-1",
                        "source_customer_id": "customer-1",
                        "source_updated_at": None,
                        "original_file_name": "photo.jpg",
                        "content_type": "image/jpeg",
                        "signed_get_url": (
                            "https://housecall-web-request-attachments-production-us-west-2."
                            "s3-accelerate.amazonaws.com/attachments/photo.jpg?signature=secret"
                        ),
                    }
                ],
            }
        )
    )
    checkpoint = tmp_path / "checkpoint.json"

    def download(_url: str, target: Path) -> RecoveredMedia:
        target.write_bytes(body)
        return RecoveredMedia(
            "",
            hashlib.sha256(body).hexdigest(),
            len(body),
            target.name,
        )

    monkeypatch.setattr(module, "_download", download)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hcp_media_recovery.py",
            "--references",
            str(references),
            "--checkpoint",
            str(checkpoint),
            "--output",
            str(output),
            "--recover",
        ],
    )

    assert module.main() == 0
    receipt = json.loads((output / "recovery-receipt.json").read_text())
    assert receipt["custody"]["downloaded_body_count"] == 1
    assert receipt["custody"]["locally_reverified_body_count"] == 0
    assert receipt["custody"]["custody_complete"] is True
    assert len(receipt["receipt_digest"]) == 64
    assert "secret" not in json.dumps(receipt)


@pytest.mark.parametrize(
    ("field", "changed"),
    [
        ("source_job_id", "job-2"),
        ("source_customer_id", "customer-2"),
        ("source_updated_at", "2026-01-02T00:00:00Z"),
    ],
)
def test_checkpoint_is_bound_to_source_parent_and_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    changed: str,
) -> None:
    module = _load_script()
    body = b"verified-source-body"
    identifier = "attachment-1"
    evidence = _recovered(identifier, body)
    original = {
        "source_attachment_id": identifier,
        "source_job_id": "job-1",
        "source_customer_id": "customer-1",
        "source_updated_at": "2026-01-01T00:00:00Z",
        "original_file_name": "photo.jpg",
        "content_type": "image/jpeg",
        "signed_get_url": None,
    }
    current = dict(original)
    current[field] = changed
    output = tmp_path / "media"
    output.mkdir()
    (output / evidence.artifact_name).write_bytes(body)
    references = tmp_path / "references.json"
    references.write_text(
        json.dumps(
            {
                "contract": "hcp-approved-media-get-references/v1",
                "expected_reference_count": 1,
                "expected_declared_bytes": len(body),
                "attachments": [current],
            }
        )
    )
    checkpoint = tmp_path / "checkpoint.json"
    checkpoint.write_text(
        json.dumps(
            {
                "contract": "hcp-media-recovery-checkpoint/v1",
                "recovered": [
                    {
                        **asdict(evidence),
                        "reference_digest": module._reference_digest(
                            module.AttachmentReference(**original)
                        ),
                    }
                ],
            }
        )
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hcp_media_recovery.py",
            "--references",
            str(references),
            "--checkpoint",
            str(checkpoint),
            "--output",
            str(output),
        ],
    )

    assert module.main() == 0
    receipt = json.loads((output / "recovery-receipt.json").read_text())
    assert receipt["counts"]["recovered"] == 0
    assert receipt["custody"]["custody_complete"] is False
    assert receipt["custody"]["items"][0]["reason"] == ("CHECKPOINT_REFERENCE_MISMATCH")


def test_failed_get_replaces_stale_complete_receipt_and_archives_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_script()
    identifier = "attachment-1"
    output = tmp_path / "media"
    output.mkdir()
    stale = {
        "contract": "hcp-media-recovery-receipt/v1",
        "custody": {"custody_complete": True},
        "receipt_digest": "a" * 64,
    }
    (output / "recovery-receipt.json").write_text(json.dumps(stale))
    stale_custody = {
        "contract": "hcp-attachment-custody-manifest/v1",
        "custody_complete": True,
        "attachments": [{"source_id": identifier, "status": "RECOVERED"}],
    }
    (output / "attachment-custody-manifest.json").write_text(
        json.dumps(stale_custody)
    )
    preserved_body = output / "preserved-sealed-body.bin"
    preserved_body.write_bytes(b"preserve-me")
    references = tmp_path / "references.json"
    references.write_text(
        json.dumps(
            {
                "contract": "hcp-approved-media-get-references/v1",
                "expected_reference_count": 1,
                "expected_declared_bytes": 1,
                "attachments": [
                    {
                        "source_attachment_id": identifier,
                        "source_job_id": "job-1",
                        "source_customer_id": "customer-1",
                        "source_updated_at": "2026-01-01T00:00:00Z",
                        "original_file_name": "photo.jpg",
                        "content_type": "image/jpeg",
                        "signed_get_url": (
                            "https://housecall-web-request-attachments-production-us-west-2."
                            "s3-accelerate.amazonaws.com/attachments/photo.jpg?signature=test"
                        ),
                    }
                ],
            }
        )
    )
    checkpoint = tmp_path / "checkpoint.json"

    def fail_download(_url: str, _target: Path) -> RecoveredMedia:
        raise RuntimeError("synthetic GET failure")

    monkeypatch.setattr(module, "_download", fail_download)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hcp_media_recovery.py",
            "--references",
            str(references),
            "--checkpoint",
            str(checkpoint),
            "--output",
            str(output),
            "--recover",
        ],
    )

    with pytest.raises(RuntimeError, match="synthetic GET failure"):
        module.main()

    current = json.loads((output / "recovery-receipt.json").read_text())
    assert current["contract"] == "hcp-media-recovery-failure-receipt/v1"
    assert current["custody"]["custody_complete"] is False
    assert current["custody"]["failed_source_attachment_id"] == identifier
    custody = json.loads((output / "attachment-custody-manifest.json").read_text())
    assert custody["contract"] == "hcp-attachment-custody-manifest/v1"
    assert custody["custody_complete"] is False
    assert custody != stale_custody
    assert custody["recovered_count"] == 0
    assert custody["attachments"] == [
        {
            "artifact": None,
            "content_sha256": None,
            "customer_id": "customer-1",
            "file_name": "photo.jpg",
            "file_type": "image/jpeg",
            "job_id": "job-1",
            "size_bytes": None,
            "source_id": identifier,
            "source_updated_at": "2026-01-01T00:00:00Z",
            "status": "UNAVAILABLE",
            "unavailable_disposition": "UNAVAILABLE_CUSTODY",
            "unavailable_reason": "RECOVERY_ATTEMPT_FAILED",
        }
    ]
    history = list((output / "recovery-receipt-history").glob("*.json"))
    assert len(history) == 1
    assert json.loads(history[0].read_text()) == stale
    assert preserved_body.read_bytes() == b"preserve-me"


def test_download_failure_never_deletes_foreign_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_script()
    target = tmp_path / "attachment.bin"
    foreign_partial = target.with_suffix(".partial")
    foreign_partial.write_bytes(b"foreign-progress")

    def fail_urlopen(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("synthetic socket block")

    monkeypatch.setattr(module, "urlopen", fail_urlopen)
    with pytest.raises(RuntimeError, match="synthetic socket block"):
        module._download("https://example.invalid/body", target)

    assert foreign_partial.read_bytes() == b"foreign-progress"
    assert list(tmp_path.glob(f".{target.name}.*.partial")) == []


@pytest.mark.parametrize("key", ["company_id", "branch_id", "provider_company_id"])
def test_checkpoint_scope_cannot_be_added_changed_or_stripped(key: str) -> None:
    module = _load_script()
    scope = {"company_id": "co", "branch_id": "br", "provider_company_id": "provider"}
    assert module._validate_checkpoint_scope(None, scope) == scope
    assert module._validate_checkpoint_scope(scope, scope) == scope
    missing = dict(scope)
    missing.pop(key)
    for checkpoint, references in (
        (missing, scope), (scope, missing), (scope, {**scope, key: "other"}),
    ):
        with pytest.raises(ValueError, match=key):
            module._validate_checkpoint_scope(checkpoint, references)
    with pytest.raises(ValueError, match="bridge_authority_digest"):
        module._validate_checkpoint_scope({**scope, "bridge_authority_digest": "a" * 64}, scope)
