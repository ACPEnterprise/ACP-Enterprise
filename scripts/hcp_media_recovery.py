#!/usr/bin/env python3
"""Reconcile or recover sealed HCP attachment bodies with resumable checkpoints."""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.source_history.hcp_media_recovery import (
    AttachmentReference,
    RecoveredMedia,
    artifact_name,
    reconcile_media,
)

MAX_MEDIA_BYTES = 100 * 1024 * 1024

LOCALLY_REVERIFIED = "LOCALLY_REVERIFIED_BODY"
DOWNLOADED = "DOWNLOADED_BODY"
METADATA_ONLY_UNAVAILABLE = "METADATA_ONLY_UNAVAILABLE_CUSTODY"
UNAVAILABLE = "UNAVAILABLE_CUSTODY"
ORPHANED_REVERIFIED = "ORPHANED_REVERIFIED_BODY"


class CheckpointMedia(NamedTuple):
    source_attachment_id: str
    content_sha256: str
    size_bytes: int
    artifact_name: str
    reference_digest: str | None = None


def _checkpoint_dict(row: CheckpointMedia) -> dict[str, object]:
    return {
        "source_attachment_id": row.source_attachment_id,
        "content_sha256": row.content_sha256,
        "size_bytes": row.size_bytes,
        "artifact_name": row.artifact_name,
        "reference_digest": row.reference_digest,
    }


def _load(path: Path) -> object:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"protected input is unavailable or a symlink: {path}")
    return json.loads(path.read_text())


def _write_private(path: Path, value: object) -> None:
    payload = (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()
    _write_private_bytes(path, payload)


def _write_private_bytes(path: Path, payload: bytes) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    except BaseException:
        if descriptor >= 0:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise


def _references(value: object) -> tuple[AttachmentReference, ...]:
    if not isinstance(value, dict) or not isinstance(value.get("attachments"), list):
        raise TypeError("reference manifest must contain attachments")
    if value.get("contract") == "hcp-open-work-attachment-custody/v1":
        raise ValueError(
            "sealed custody manifest contains artifact metadata only; "
            "an approved GET reference manifest with source job/customer identities "
            "is required before media recovery"
        )
    return tuple(AttachmentReference(**row) for row in value["attachments"])


def _checkpoint(value: object) -> tuple[CheckpointMedia, ...]:
    if not isinstance(value, dict) or not isinstance(value.get("recovered"), list):
        raise TypeError("checkpoint must contain recovered media")
    if value.get("contract") != "hcp-media-recovery-checkpoint/v1":
        raise ValueError("unsupported media checkpoint contract")
    return tuple(CheckpointMedia(**row) for row in value["recovered"])


_SCOPE_FIELDS = (
    "bridge_authority_digest", "company_id", "branch_id",
    "provider_company_id", "application_sha", "mode",
)


def _validate_checkpoint_scope(
    checkpoint: object, reference_manifest: object
) -> dict[str, str]:
    """Bind new checkpoints and reject scope changes in either direction."""
    if not isinstance(reference_manifest, dict):
        raise TypeError("reference manifest is invalid")
    if checkpoint is not None and not isinstance(checkpoint, dict):
        raise TypeError("checkpoint is invalid")
    if "bridge_authority_digest" in reference_manifest:
        if checkpoint is None:
            raise ValueError("bridge-generated references require a scoped checkpoint")
        fields = _SCOPE_FIELDS
    else:
        fields = tuple(
            key for key in _SCOPE_FIELDS
            if key in reference_manifest or (checkpoint is not None and key in checkpoint)
        )
    scope: dict[str, str] = {}
    for field in fields:
        expected = reference_manifest.get(field)
        actual = checkpoint.get(field) if checkpoint is not None else expected
        if not isinstance(expected, str) or not expected.strip() or actual != expected:
            raise ValueError(f"media checkpoint {field} mismatch")
        scope[field] = expected
    return scope


def _reference_digest(reference: AttachmentReference) -> str:
    """Bind recovered bytes to the immutable source parent/version evidence."""
    return hashlib.sha256(
        json.dumps(
            {
                "source_attachment_id": reference.source_attachment_id,
                "source_job_id": reference.source_job_id,
                "source_customer_id": reference.source_customer_id,
                "source_updated_at": reference.source_updated_at,
                "original_file_name": reference.original_file_name,
                "content_type": reference.content_type,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def _is_sha256(value: str) -> bool:
    if len(value) != 64:
        return False
    try:
        return len(bytes.fromhex(value)) == 32
    except ValueError:
        return False


def _ensure_output_directory(path: Path) -> None:
    if path.is_symlink():
        raise ValueError("media output directory cannot be a symlink")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise ValueError("media output directory is unavailable or unsafe")


def _body_evidence(path: Path) -> tuple[str, int]:
    if not hasattr(os, "O_NOFOLLOW"):
        raise RuntimeError("body verification requires no-follow file support")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        raise
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise ValueError("media body is a symlink") from error
        raise
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("media body is not a regular file")
        digest = hashlib.sha256()
        size = 0
        while chunk := os.read(descriptor, 1024 * 1024):
            size += len(chunk)
            digest.update(chunk)
        return digest.hexdigest(), size
    finally:
        os.close(descriptor)


def _reverify_checkpoint(
    output: Path,
    recovered: tuple[RecoveredMedia | CheckpointMedia, ...],
    reference_digests: dict[str, str] | None = None,
) -> tuple[tuple[RecoveredMedia, ...], list[dict[str, object]]]:
    seen: set[str] = set()
    verified: list[RecoveredMedia] = []
    dispositions: list[dict[str, object]] = []
    for row in sorted(recovered, key=lambda value: value.source_attachment_id):
        if not row.source_attachment_id or row.source_attachment_id in seen:
            raise ValueError(
                "checkpoint attachment identities must be complete and unique"
            )
        seen.add(row.source_attachment_id)
        if reference_digests is not None and (
            not isinstance(row, CheckpointMedia)
            or row.reference_digest != reference_digests.get(row.source_attachment_id)
        ):
            dispositions.append(
                {
                    "source_attachment_id": row.source_attachment_id,
                    "disposition": METADATA_ONLY_UNAVAILABLE,
                    "reason": "CHECKPOINT_REFERENCE_MISMATCH",
                }
            )
            continue
        if (
            not _is_sha256(row.content_sha256)
            or row.size_bytes < 0
            or row.artifact_name != artifact_name(row.source_attachment_id)
        ):
            raise ValueError("checkpoint media evidence is invalid")
        target = output / row.artifact_name
        try:
            actual_digest, actual_size = _body_evidence(target)
        except FileNotFoundError:
            dispositions.append(
                {
                    "source_attachment_id": row.source_attachment_id,
                    "disposition": METADATA_ONLY_UNAVAILABLE,
                    "reason": "BODY_ABSENT",
                }
            )
            continue
        except (OSError, ValueError) as error:
            dispositions.append(
                {
                    "source_attachment_id": row.source_attachment_id,
                    "disposition": METADATA_ONLY_UNAVAILABLE,
                    "reason": type(error).__name__.upper(),
                }
            )
            continue
        if actual_digest != row.content_sha256 or actual_size != row.size_bytes:
            dispositions.append(
                {
                    "source_attachment_id": row.source_attachment_id,
                    "disposition": METADATA_ONLY_UNAVAILABLE,
                    "reason": "BODY_EVIDENCE_MISMATCH",
                    "actual_sha256": actual_digest,
                    "actual_size_bytes": actual_size,
                }
            )
            continue
        verified.append(
            RecoveredMedia(
                row.source_attachment_id,
                row.content_sha256,
                row.size_bytes,
                row.artifact_name,
            )
        )
        dispositions.append(
            {
                "source_attachment_id": row.source_attachment_id,
                "disposition": LOCALLY_REVERIFIED,
                "content_sha256": actual_digest,
                "size_bytes": actual_size,
            }
        )
    return tuple(verified), dispositions


def _manifest_controls(value: object) -> tuple[int | None, int | None]:
    if not isinstance(value, dict):
        raise TypeError("reference manifest must be an object")
    expected_count = value.get("expected_reference_count")
    expected_bytes = value.get("expected_declared_bytes")
    if expected_count is not None and (
        not isinstance(expected_count, int)
        or isinstance(expected_count, bool)
        or expected_count < 0
    ):
        raise ValueError("expected reference count must be a non-negative integer")
    if expected_bytes is not None and (
        not isinstance(expected_bytes, int)
        or isinstance(expected_bytes, bool)
        or expected_bytes < 0
    ):
        raise ValueError("expected declared bytes must be a non-negative integer")
    return expected_count, expected_bytes


def _custody_manifest(
    reference_manifest: object,
    references: tuple[AttachmentReference, ...],
    recovered: tuple[RecoveredMedia, ...],
    dispositions: list[dict[str, object]],
    *,
    plan_digest: str,
    reference_manifest_sha256: str,
) -> dict[str, object]:
    """Convert verified recovery evidence into the product custody contract."""
    if not isinstance(reference_manifest, dict):
        raise TypeError("reference manifest must be an object")
    company_id = reference_manifest.get("company_id")
    if company_id is not None and (
        not isinstance(company_id, str) or not company_id.strip()
    ):
        raise ValueError("reference manifest company identity is invalid")
    references_by_id = {row.source_attachment_id: row for row in references}
    recovered_by_id = {row.source_attachment_id: row for row in recovered}
    dispositions_by_id = {
        str(row["source_attachment_id"]): row
        for row in dispositions
        if row.get("source_attachment_id")
    }
    expected_reference_count, expected_declared_bytes = _manifest_controls(
        reference_manifest
    )
    attachments: list[dict[str, object]] = []
    for source_id in sorted(references_by_id):
        reference = references_by_id[source_id]
        body = recovered_by_id.get(source_id)
        row: dict[str, object] = {
            "customer_id": reference.source_customer_id,
            "file_name": reference.original_file_name,
            "file_type": reference.content_type,
            "job_id": reference.source_job_id,
            "source_id": source_id,
            "source_updated_at": reference.source_updated_at,
        }
        if body is not None:
            row.update({
                "artifact": body.artifact_name,
                "content_sha256": body.content_sha256,
                "size_bytes": body.size_bytes,
                "status": "RECOVERED",
            })
        else:
            disposition = dispositions_by_id.get(source_id, {})
            row.update({
                "artifact": None,
                "content_sha256": None,
                "size_bytes": None,
                "status": "UNAVAILABLE",
                "unavailable_disposition": disposition.get("disposition"),
                "unavailable_reason": disposition.get("reason")
                or "BODY_CUSTODY_UNAVAILABLE",
            })
        attachments.append(row)
    recovered_bytes = sum(
        int(row["size_bytes"])
        for row in attachments
        if row["status"] == "RECOVERED"
    )
    custody_complete = (
        expected_reference_count is not None
        and expected_declared_bytes is not None
        and expected_reference_count == len(references) == len(recovered)
        and expected_declared_bytes == recovered_bytes
        and set(dispositions_by_id) == set(references_by_id)
        and all(row["disposition"] in {LOCALLY_REVERIFIED, DOWNLOADED} for row in dispositions)
    )
    canonical = {
        "attachments": attachments,
        "company_id": company_id,
        **{key: reference_manifest[key] for key in _SCOPE_FIELDS if key in reference_manifest},
        "conflicts": [],
        "contract": "hcp-attachment-custody-manifest/v1",
        "count": len(attachments),
        "custody_complete": custody_complete,
        "expected_declared_bytes": expected_declared_bytes,
        "expected_reference_count": expected_reference_count,
        "plan_digest": plan_digest,
        "reference_count": len(references),
        "recovered_count": len(recovered),
        "reference_manifest_sha256": reference_manifest_sha256,
        "total_bytes": recovered_bytes,
        "unavailable_count": len(references) - len(recovered),
    }
    canonical["digest"] = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return canonical


def _download(url: str, target: Path) -> RecoveredMedia:
    digest = hashlib.sha256()
    size = 0
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".partial", dir=target.parent
    )
    temporary = Path(temporary_name)
    request = Request(url, headers={"Accept": "*/*"}, method="GET")
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            with urlopen(request, timeout=90) as response:
                if response.geturl() != url:
                    raise ValueError("redirected media retrieval is not allowed")
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_MEDIA_BYTES:
                        raise ValueError("attachment exceeds recovery size limit")
                    stream.write(chunk)
                    digest.update(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(target)
    except BaseException:
        if descriptor >= 0:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise
    return RecoveredMedia("", digest.hexdigest(), size, target.name)


def _publish_receipt(output: Path, receipt: dict[str, object]) -> None:
    current = output / "recovery-receipt.json"
    if current.exists():
        if current.is_symlink() or not current.is_file():
            raise ValueError("current recovery receipt is unsafe")
        prior = current.read_bytes()
        history = output / "recovery-receipt-history"
        _ensure_output_directory(history)
        archived = history / f"{hashlib.sha256(prior).hexdigest()}.json"
        if not archived.exists():
            _write_private_bytes(archived, prior)
    _write_private(current, receipt)


def _publish_failure_receipt(
    output: Path, *, source_attachment_id: str, error: BaseException
) -> None:
    receipt: dict[str, object] = {
        "contract": "hcp-media-recovery-failure-receipt/v1",
        "protected_recovery_executed": True,
        "custody": {
            "custody_complete": False,
            "failed_source_attachment_id": source_attachment_id,
            "failure_type": type(error).__name__,
        },
    }
    receipt["receipt_digest"] = hashlib.sha256(
        json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    _publish_receipt(output, receipt)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--references", required=True, type=Path)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--recover", action="store_true")
    args = parser.parse_args()

    reference_manifest = _load(args.references)
    references = _references(reference_manifest)
    reference_digests = {
        row.source_attachment_id: _reference_digest(row) for row in references
    }
    expected_reference_count, expected_declared_bytes = _manifest_controls(
        reference_manifest
    )
    if args.checkpoint.is_symlink():
        raise ValueError("media checkpoint cannot be a symlink")
    checkpoint_value = _load(args.checkpoint) if args.checkpoint.exists() else None
    checkpoint_scope = _validate_checkpoint_scope(checkpoint_value, reference_manifest)
    checkpoint_metadata = _checkpoint(checkpoint_value) if checkpoint_value is not None else ()
    _ensure_output_directory(args.output)
    recovered, custody_dispositions = _reverify_checkpoint(
        args.output, checkpoint_metadata, reference_digests
    )
    plan = reconcile_media(references, recovered)
    downloaded_ids: set[str] = set()

    if args.recover:
        current = {row.source_attachment_id: row for row in checkpoint_metadata}
        for item in plan.items:
            if item.disposition != "RETRIEVE" or item.reference.signed_get_url is None:
                continue
            target = args.output / artifact_name(item.reference.source_attachment_id)
            try:
                result = _download(item.reference.signed_get_url, target)
            except BaseException as error:
                # Publish the current plan's held custody view before the failure
                # receipt.  A prior successful generation must never remain
                # eligible for display or serving after a changed source
                # reference fails recovery.
                failed_dispositions = [dict(row) for row in custody_dispositions]
                failed_by_id = {
                    str(row["source_attachment_id"]): row
                    for row in failed_dispositions
                }
                for planned in plan.items:
                    source_id = planned.reference.source_attachment_id
                    row = failed_by_id.get(source_id)
                    if row is None:
                        row = {
                            "source_attachment_id": source_id,
                            "disposition": UNAVAILABLE,
                            "reason": "RECOVERY_ATTEMPT_NOT_COMPLETED",
                        }
                        failed_dispositions.append(row)
                        failed_by_id[source_id] = row
                    if source_id == item.reference.source_attachment_id:
                        row["disposition"] = UNAVAILABLE
                        row["reason"] = "RECOVERY_ATTEMPT_FAILED"
                failed_manifest = _custody_manifest(
                    reference_manifest,
                    references,
                    recovered,
                    failed_dispositions,
                    plan_digest=plan.plan_digest,
                    reference_manifest_sha256=hashlib.sha256(
                        args.references.read_bytes()
                    ).hexdigest(),
                )
                _write_private(
                    args.output / "attachment-custody-manifest.json",
                    failed_manifest,
                )
                _publish_failure_receipt(
                    args.output,
                    source_attachment_id=item.reference.source_attachment_id,
                    error=error,
                )
                raise
            current[item.reference.source_attachment_id] = CheckpointMedia(
                item.reference.source_attachment_id,
                result.content_sha256,
                result.size_bytes,
                result.artifact_name,
                reference_digests[item.reference.source_attachment_id],
            )
            downloaded_ids.add(item.reference.source_attachment_id)
            checkpoint_payload: dict[str, object] = {
                "contract": "hcp-media-recovery-checkpoint/v1",
                "recovered": [
                    _checkpoint_dict(row)
                    for row in sorted(
                        current.values(),
                        key=lambda value: value.source_attachment_id,
                    )
                ],
            }
            checkpoint_payload.update(checkpoint_scope)
            _write_private(args.checkpoint, checkpoint_payload)
        recovered, final_dispositions = _reverify_checkpoint(
            args.output, tuple(current.values()), reference_digests
        )
        for row in final_dispositions:
            if row["source_attachment_id"] in downloaded_ids:
                row["disposition"] = DOWNLOADED
        custody_dispositions = final_dispositions
        plan = reconcile_media(references, recovered)

    disposition_by_id = {
        str(row["source_attachment_id"]): row for row in custody_dispositions
    }
    for item in plan.items:
        if item.reference.source_attachment_id in disposition_by_id:
            continue
        reason = (
            "APPROVED_GET_REFERENCE_REQUIRES_EXECUTION"
            if item.disposition == "RETRIEVE"
            else "NO_APPROVED_GET_REFERENCE"
        )
        row = {
            "source_attachment_id": item.reference.source_attachment_id,
            "disposition": UNAVAILABLE,
            "reason": reason,
        }
        custody_dispositions.append(row)
        disposition_by_id[item.reference.source_attachment_id] = row
    for orphan in plan.orphaned_media:
        row = disposition_by_id[orphan.source_attachment_id]
        row["disposition"] = ORPHANED_REVERIFIED
        row["reason"] = "CHECKPOINT_BODY_HAS_NO_REFERENCE"
    custody_dispositions.sort(key=lambda row: str(row["source_attachment_id"]))

    recovered_bytes = sum(row.size_bytes for row in recovered)
    reference_count_reconciled = (
        expected_reference_count is not None
        and expected_reference_count == len(references)
    )
    declared_bytes_reconciled = (
        expected_declared_bytes is not None
        and expected_declared_bytes == recovered_bytes
    )
    custody_complete = (
        reference_count_reconciled
        and declared_bytes_reconciled
        and not any(
            row["disposition"] in {METADATA_ONLY_UNAVAILABLE, UNAVAILABLE}
            for row in custody_dispositions
        )
        and plan.counts["recovered"] == len(references)
        and plan.counts["retrieve"] == 0
        and plan.counts["missing_body"] == 0
        and plan.counts["orphaned_media"] == 0
    )

    receipt = {
        "contract": "hcp-media-recovery-receipt/v1",
        "counts": plan.counts,
        "http_method_allowlist": list(plan.http_method_allowlist),
        "plan_digest": plan.plan_digest,
        "protected_recovery_executed": args.recover,
        "provider_writes_allowed": plan.provider_writes_allowed,
        "custody": {
            "metadata_checkpoint_entries": len(checkpoint_metadata),
            "locally_reverified_body_count": sum(
                row["disposition"] == LOCALLY_REVERIFIED for row in custody_dispositions
            ),
            "downloaded_body_count": sum(
                row["disposition"] == DOWNLOADED for row in custody_dispositions
            ),
            "metadata_only_unavailable_count": sum(
                row["disposition"] == METADATA_ONLY_UNAVAILABLE
                for row in custody_dispositions
            ),
            "unavailable_custody_count": sum(
                row["disposition"] in {METADATA_ONLY_UNAVAILABLE, UNAVAILABLE}
                for row in custody_dispositions
            ),
            "orphaned_reverified_body_count": sum(
                row["disposition"] == ORPHANED_REVERIFIED
                for row in custody_dispositions
            ),
            "recovered_body_bytes": recovered_bytes,
            "expected_reference_count": expected_reference_count,
            "expected_declared_bytes": expected_declared_bytes,
            "reference_count_reconciled": reference_count_reconciled,
            "declared_bytes_reconciled": declared_bytes_reconciled,
            "custody_complete": custody_complete,
            "items": custody_dispositions,
        },
    }
    receipt["receipt_digest"] = hashlib.sha256(
        json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    _publish_receipt(args.output, receipt)
    custody_manifest = _custody_manifest(
        reference_manifest,
        references,
        recovered,
        custody_dispositions,
        plan_digest=plan.plan_digest,
        reference_manifest_sha256=hashlib.sha256(args.references.read_bytes()).hexdigest(),
    )
    _write_private(
        args.output / "attachment-custody-manifest.json", custody_manifest
    )
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
