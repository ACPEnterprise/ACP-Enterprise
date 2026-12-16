#!/usr/bin/env python3
"""Stage sealed legacy HCP attachment custody for offline media reconciliation.

This command performs no network activity.  It converts the original
``hcp-open-work-attachment-custody/v1`` evidence into the reference/checkpoint
contract consumed by ``hcp_media_recovery.py`` while keeping signed URLs and
protected authority material out of the staging directory.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

from app.source_history.hcp_media_recovery import AttachmentReference, artifact_name

SHA256 = re.compile(r"[0-9a-f]{64}")
GIT_SHA = re.compile(r"[0-9a-f]{40}")
LEGACY_CONTRACT = "hcp-open-work-attachment-custody/v1"
AUTHORITY_CONTRACT = "hcp-legacy-media-bridge-authority/v1"
PROTECTED_REFERENCE_COUNT = 621
PROTECTED_DECLARED_BYTES = 3_088_372_246


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _load(path: Path, *, private: bool = False) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"protected input is unavailable or a symlink: {path}")
    if private and stat.S_IMODE(path.stat().st_mode) != 0o600:
        raise ValueError("bridge authority must have mode 0600")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise TypeError(f"{path} must contain a JSON object")
    return value


def _required_string(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} is invalid")
    return value


def _sha(value: object, field: str) -> str:
    candidate = _required_string(value, field)
    if SHA256.fullmatch(candidate) is None:
        raise ValueError(f"{field} is invalid")
    return candidate


def _reference_digest(reference: AttachmentReference) -> str:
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


def _copy_verified_body(
    source: Path, target: Path, *, expected_digest: str, expected_size: int
) -> tuple[str, int]:
    if source.is_symlink() or Path(source.name).name != source.name:
        raise ValueError("legacy body path is unsafe")
    if not hasattr(os, "O_NOFOLLOW"):
        raise RuntimeError("body verification requires no-follow file support")
    try:
        descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise ValueError("legacy body is a symlink") from error
        raise
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("legacy body is not a regular file")
        if stat.S_IMODE(metadata.st_mode) != 0o600:
            raise ValueError("legacy body must have mode 0600")
        target_descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            digest = hashlib.sha256()
            size = 0
            while chunk := os.read(descriptor, 1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
                remaining = memoryview(chunk)
                while remaining:
                    written = os.write(target_descriptor, remaining)
                    if written <= 0:
                        raise OSError("staged body write did not make progress")
                    remaining = remaining[written:]
            os.fsync(target_descriptor)
            actual_digest = digest.hexdigest()
            if actual_digest != expected_digest or size != expected_size:
                raise ValueError("legacy attachment body evidence mismatch")
            return actual_digest, size
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        finally:
            os.close(target_descriptor)
    finally:
        os.close(descriptor)


def _verify_staged_body(path: Path, expected_digest: str, expected_size: int) -> None:
    if path.is_symlink() or not path.is_file():
        raise ValueError("staged body is unavailable or unsafe")
    actual_digest = _file_sha256(path)
    if actual_digest != expected_digest or path.stat().st_size != expected_size:
        raise ValueError("staged attachment body evidence mismatch")


def _write_private(path: Path, payload: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _write_json(path: Path, value: object) -> None:
    _write_private(
        path,
        json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False).encode()
        + b"\n",
    )


def _authority(path: Path) -> dict[str, Any]:
    value = _load(path, private=True)
    if value.get("contract") != AUTHORITY_CONTRACT:
        raise ValueError("unsupported bridge authority contract")
    for field in ("company_id", "branch_id", "provider_company_id"):
        _required_string(value.get(field), field)
    mode = value.get("mode")
    if mode not in {"SYNTHETIC_QUALIFICATION", "PROTECTED_ADMISSION"}:
        raise ValueError("bridge authority mode is invalid")
    application_sha = _required_string(value.get("application_sha"), "application_sha")
    if GIT_SHA.fullmatch(application_sha) is None:
        raise ValueError("application_sha is invalid")
    for field in (
        "legacy_custody_manifest_sha256",
        "artifact_addendum_manifest_sha256",
    ):
        _sha(value.get(field), field)
    for field in ("expected_reference_count", "expected_declared_bytes"):
        if not isinstance(value.get(field), int) or value[field] < 0:
            raise ValueError(f"{field} is invalid")
    if mode == "PROTECTED_ADMISSION" and (
        value["expected_reference_count"] != PROTECTED_REFERENCE_COUNT
        or value["expected_declared_bytes"] != PROTECTED_DECLARED_BYTES
    ):
        raise ValueError("protected attachment custody controls mismatch")
    return value


def _sealed_addendum(root: Path, expected_sha256: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    manifest_path = root / "open-work-artifact-addendum-manifest.json"
    manifest = _load(manifest_path)
    if _file_sha256(manifest_path) != expected_sha256:
        raise ValueError("artifact addendum manifest SHA-256 mismatch")
    expected = manifest.get("digest")
    if expected != _digest({key: value for key, value in manifest.items() if key != "digest"}):
        raise ValueError("artifact addendum digest mismatch")
    if manifest.get("contract") != "hcp-open-work-artifact-addendum/v1":
        raise ValueError("unsupported artifact addendum contract")
    if manifest.get("http_method_allowlist") != ["GET"]:
        raise ValueError("artifact addendum is not GET-only")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list):
        raise TypeError("artifact addendum artifacts are invalid")
    details: list[dict[str, Any]] = []
    seal_rows: list[dict[str, object]] = []
    seen_files: set[str] = set()
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise TypeError("artifact addendum entry is invalid")
        name = artifact.get("artifact")
        if not isinstance(name, str) or Path(name).name != name or name in seen_files:
            raise ValueError("artifact addendum membership is invalid")
        seen_files.add(name)
        path = root / name
        if not path.is_file() or path.is_symlink():
            raise ValueError("artifact addendum body is unavailable")
        body = path.read_bytes()
        if _sha(artifact.get("sha256"), "artifact sha256") != hashlib.sha256(body).hexdigest():
            raise ValueError("artifact addendum body digest mismatch")
        if artifact.get("size_bytes") != len(body):
            raise ValueError("artifact addendum body size mismatch")
        seal_rows.append(
            {
                "artifact": name,
                "sha256": artifact["sha256"],
                "size_bytes": artifact["size_bytes"],
            }
        )
        if name.startswith("open-job-expanded-") and name.endswith("-http-200.json"):
            value = json.loads(body)
            if not isinstance(value, dict):
                raise TypeError("expanded job artifact is invalid")
            job_id = _required_string(value.get("id"), "source job ID")
            if name != f"open-job-expanded-{hashlib.sha256(job_id.encode()).hexdigest()}-http-200.json":
                raise ValueError("expanded job artifact identity mismatch")
            details.append(value)
    if manifest.get("raw_page_seal") != _digest(seal_rows):
        raise ValueError("artifact addendum raw page seal mismatch")
    if manifest.get("open_jobs") != len(details):
        raise ValueError("artifact addendum open-job coverage mismatch")
    return manifest, details


def _expanded_references(
    details: list[dict[str, Any]], *, provider_company_id: str
) -> dict[str, AttachmentReference]:
    references: dict[str, AttachmentReference] = {}
    url_hashes: dict[str, str] = {}
    for detail in details:
        if detail.get("company_id") != provider_company_id:
            raise ValueError("expanded job provider company mismatch")
        job_id = _required_string(detail.get("id"), "source job ID")
        customer = detail.get("customer")
        customer_id = detail.get("customer_id")
        if isinstance(customer, dict):
            customer_id = customer.get("id", customer_id)
        customer_id = _required_string(customer_id, "source customer ID")
        rows = detail.get("attachments")
        if rows is None:
            continue
        if not isinstance(rows, list):
            raise TypeError("expanded job attachments are invalid")
        for row in rows:
            if not isinstance(row, dict):
                raise TypeError("expanded job attachment is invalid")
            source_id = _required_string(row.get("id"), "source attachment ID")
            if row.get("job_id") not in (None, job_id):
                raise ValueError("attachment source job mismatch")
            if row.get("customer_id") not in (None, customer_id):
                raise ValueError("attachment source customer mismatch")
            url = _required_string(row.get("url"), "source attachment URL")
            updated_at = row.get("updated_at")
            if updated_at is not None:
                updated_at = _required_string(updated_at, "source attachment version")
            reference = AttachmentReference(
                source_id,
                job_id,
                customer_id,
                updated_at,
                str(row["file_name"]) if row.get("file_name") is not None else None,
                str(row["file_type"]) if row.get("file_type") is not None else None,
                None,
            )
            url_hash = hashlib.sha256(url.encode()).hexdigest()
            if source_id in references and (
                references[source_id] != reference or url_hashes[source_id] != url_hash
            ):
                raise ValueError("conflicting expanded attachment identity")
            references[source_id] = reference
            url_hashes[source_id] = url_hash
    return references


def build(args: argparse.Namespace) -> dict[str, Any]:
    authority = _authority(args.authority)
    bridge_authority_digest = _digest(authority)
    legacy_path = args.legacy_custody / "attachment-custody-manifest.json"
    legacy = _load(legacy_path)
    if _file_sha256(legacy_path) != authority["legacy_custody_manifest_sha256"]:
        raise ValueError("legacy custody manifest SHA-256 mismatch")
    if legacy.get("contract") != LEGACY_CONTRACT or legacy.get("state") != "COMPLETE":
        raise ValueError("legacy custody manifest is not complete")
    if legacy.get("http_method_allowlist") != ["GET"]:
        raise ValueError("legacy custody manifest is not GET-only")
    if legacy.get("digest") != _digest({key: value for key, value in legacy.items() if key != "digest"}):
        raise ValueError("legacy custody manifest digest mismatch")
    addendum, details = _sealed_addendum(
        args.artifact_addendum, authority["artifact_addendum_manifest_sha256"]
    )
    if legacy.get("source_artifact_addendum_digest") != addendum.get("digest"):
        raise ValueError("legacy custody and artifact addendum are not bound")
    references = _expanded_references(
        details, provider_company_id=authority["provider_company_id"]
    )
    rows = legacy.get("attachments")
    if not isinstance(rows, list):
        raise TypeError("legacy custody attachments are invalid")
    custody_by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError("legacy custody attachment is invalid")
        source_id = _required_string(row.get("source_id"), "legacy source attachment ID")
        if source_id in custody_by_id:
            raise ValueError("duplicate legacy custody attachment")
        custody_by_id[source_id] = row
    if set(custody_by_id) != set(references):
        raise ValueError("legacy custody membership does not match expanded jobs")
    if legacy.get("count") != len(rows) or authority["expected_reference_count"] != len(rows):
        raise ValueError("attachment reference count control mismatch")

    if args.output.exists():
        raise FileExistsError("bridge staging directory already exists")
    args.output.mkdir(mode=0o700, parents=True)
    os.chmod(args.output, 0o700)
    media = args.output / "media"
    media.mkdir(mode=0o700)
    recovered: list[dict[str, object]] = []
    reference_rows: list[dict[str, object]] = []
    content_seal_rows: list[dict[str, object]] = []
    total_bytes = 0
    for source_id in sorted(references):
        row = custody_by_id[source_id]
        reference = references[source_id]
        if _sha(row.get("source_url_sha256"), "source URL SHA-256") != hashlib.sha256(
            _required_string(
                next(
                    attachment["url"]
                    for detail in details
                    for attachment in detail.get("attachments", [])
                    if isinstance(attachment, dict) and attachment.get("id") == source_id
                ),
                "source attachment URL",
            ).encode()
        ).hexdigest():
            raise ValueError("legacy custody URL evidence mismatch")
        legacy_artifact = _required_string(row.get("artifact"), "legacy artifact")
        if Path(legacy_artifact).name != legacy_artifact:
            raise ValueError("legacy artifact identity is unsafe")
        expected_body_digest = _sha(
            row.get("content_sha256"), "legacy content SHA-256"
        )
        expected_body_size = row.get("size_bytes")
        if not isinstance(expected_body_size, int) or expected_body_size < 0:
            raise ValueError("legacy attachment body size is invalid")
        target_name = artifact_name(source_id)
        source_body = args.legacy_custody / legacy_artifact
        digest, size = _copy_verified_body(
            source_body,
            media / target_name,
            expected_digest=expected_body_digest,
            expected_size=expected_body_size,
        )
        _verify_staged_body(media / target_name, digest, size)
        total_bytes += size
        reference_rows.append(
            {
                "source_attachment_id": reference.source_attachment_id,
                "source_job_id": reference.source_job_id,
                "source_customer_id": reference.source_customer_id,
                "source_updated_at": reference.source_updated_at,
                "original_file_name": reference.original_file_name,
                "content_type": reference.content_type,
                "signed_get_url": None,
            }
        )
        recovered.append(
            {
                "source_attachment_id": source_id,
                "content_sha256": digest,
                "size_bytes": size,
                "artifact_name": target_name,
                "reference_digest": _reference_digest(reference),
            }
        )
        content_seal_rows.append(
            {
                "artifact": legacy_artifact,
                "content_sha256": digest,
                "size_bytes": size,
                "source_id": source_id,
            }
        )
    if total_bytes != legacy.get("total_bytes") or total_bytes != authority["expected_declared_bytes"]:
        raise ValueError("attachment byte control mismatch")
    if legacy.get("raw_content_seal") != _digest(content_seal_rows):
        raise ValueError("legacy raw content seal mismatch")

    reference_manifest = {
        "contract": "hcp-approved-media-get-references/v1",
        "bridge_authority_digest": bridge_authority_digest,
        "company_id": authority["company_id"],
        "branch_id": authority["branch_id"],
        "provider_company_id": authority["provider_company_id"],
        "mode": authority["mode"],
        "application_sha": authority["application_sha"],
        "expected_reference_count": len(reference_rows),
        "expected_declared_bytes": total_bytes,
        "attachments": reference_rows,
    }
    checkpoint = {
        "contract": "hcp-media-recovery-checkpoint/v1",
        "bridge_authority_digest": bridge_authority_digest,
        "company_id": authority["company_id"],
        "branch_id": authority["branch_id"],
        "provider_company_id": authority["provider_company_id"],
        "application_sha": authority["application_sha"],
        "mode": authority["mode"],
        "recovered": recovered,
    }
    _write_json(args.output / "approved-media-get-references.json", reference_manifest)
    _write_json(args.output / "media-recovery-checkpoint.json", checkpoint)
    receipt: dict[str, Any] = {
        "contract": "hcp-legacy-media-bridge-receipt/v1",
        "application_sha": authority["application_sha"],
        "company_id": authority["company_id"],
        "branch_id": authority["branch_id"],
        "provider_company_id": authority["provider_company_id"],
        "mode": authority["mode"],
        "bridge_authority_digest": bridge_authority_digest,
        "legacy_custody_manifest_sha256": authority["legacy_custody_manifest_sha256"],
        "artifact_addendum_manifest_sha256": authority["artifact_addendum_manifest_sha256"],
        "reference_manifest_sha256": hashlib.sha256(
            (json.dumps(reference_manifest, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()
        ).hexdigest(),
        "checkpoint_sha256": hashlib.sha256(
            (json.dumps(checkpoint, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()
        ).hexdigest(),
        "reference_count": len(reference_rows),
        "declared_bytes": total_bytes,
        "provider_network_accessed": False,
        "provider_writes_allowed": False,
    }
    receipt["receipt_digest"] = _digest(receipt)
    _write_json(args.output / "bridge-receipt.json", receipt)
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--authority", required=True, type=Path)
    parser.add_argument("--legacy-custody", required=True, type=Path)
    parser.add_argument("--artifact-addendum", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
