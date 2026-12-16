from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest
from app.source_history.hcp_media_recovery import RecoveredMedia, artifact_name


def _load_script() -> ModuleType:
    script = Path(__file__).resolve().parents[3] / "scripts" / "hcp_media_recovery.py"
    spec = importlib.util.spec_from_file_location("hcp_media_recovery_cli", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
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
                "recovered": [
                    {
                        "source_attachment_id": evidence.source_attachment_id,
                        "content_sha256": evidence.content_sha256,
                        "size_bytes": evidence.size_bytes,
                        "artifact_name": evidence.artifact_name,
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
