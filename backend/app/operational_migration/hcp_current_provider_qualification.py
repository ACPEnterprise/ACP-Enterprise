"""Fail-closed qualification of a sealed current HCP provider package."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Final

CONTRACT: Final = "hcp-current-provider-qualification/v1"
ROW_FAMILIES: Final = ("appointments", "customers", "estimates", "invoices", "jobs")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_path(root: Path, relative: object) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError("manifest artifact path is not relative")
    unresolved = root / relative
    if unresolved.is_symlink():
        raise ValueError("manifest artifact is a symlink")
    candidate = unresolved.resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as error:
        raise ValueError("manifest artifact escapes package root") from error
    if candidate.is_symlink() or not candidate.is_file():
        raise ValueError("manifest artifact is unavailable or a symlink")
    return candidate


def _page_rows(path: Path, family: str) -> list[dict[str, Any]]:
    value = json.loads(path.read_bytes())
    rows = value.get(family) if isinstance(value, dict) else None
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"invalid_{family}_page")
    return rows


def _detail_shape(path: Path) -> tuple[str, str | None]:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("invalid_job_detail")
    if isinstance(value.get("id"), str) and value["id"]:
        return "detail", value["id"]
    if isinstance(value.get("appointments"), list):
        return "appointment_payload", None
    if isinstance(value.get("error"), dict):
        message = value["error"].get("message")
        return "provider_error", message if isinstance(message, str) else None
    raise ValueError("invalid_job_detail")


def qualify_current_provider_package(
    root: Path,
    *,
    expected_company_id: str | None = None,
    expected_source_provider: str = "housecall_pro",
) -> dict[str, object]:
    """Return a secret-free, read-only qualification receipt for ``root``."""

    package_root = root.expanduser().resolve()
    result: dict[str, object] = {
        "contract": CONTRACT,
        "state": "BLOCKED_SOURCE_INVALID",
        "evidence_root": str(package_root),
        "mutation_authority": "none",
        "external_mutations": 0,
    }
    errors: list[str] = []
    try:
        manifest_path = package_root / "current-source-manifest.json"
        manifest_bytes = manifest_path.read_bytes()
        manifest = json.loads(manifest_bytes)
        if not isinstance(manifest, dict):
            raise ValueError("current source manifest is not an object")
        result["manifest_sha256"] = hashlib.sha256(manifest_bytes).hexdigest()
        result["company_id"] = manifest.get("company_id")
        result["source_provider"] = manifest.get("source_provider")
        result["company_binding"] = manifest.get("company_binding")
        if manifest.get("contract") != "hcp-current-provider-acquisition/v1":
            errors.append("unsupported_source_package")
        if manifest.get("request_methods") != ["GET"]:
            errors.append("source_package_not_read_only")
        if manifest.get("policy") != "GET_ONLY":
            errors.append("source_package_policy_not_get_only")
        if manifest.get("source_provider") != expected_source_provider:
            errors.append("source_package_provider_mismatch")
        if not isinstance(manifest.get("company_binding"), str) or not str(
            manifest.get("company_binding")
        ).strip():
            errors.append("source_package_company_binding_missing")
        if expected_company_id is not None and str(manifest.get("company_id")) != str(
            expected_company_id
        ):
            errors.append("source_package_company_mismatch")
        entries = manifest.get("files")
        if not isinstance(entries, list):
            errors.append("source_manifest_files_missing")
            entries = []

        counts: Counter[str] = Counter()
        family_file_counts: Counter[str] = Counter()
        identity_counts: dict[str, int] = {}
        identities: dict[str, set[str]] = {family: set() for family in ROW_FAMILIES}
        job_detail_ids: set[str] = set()
        job_appointment_artifact_count = 0
        archived_appointment_error_count = 0
        job_detail_error_count = 0
        verified_file_count = 0
        for entry in entries:
            if not isinstance(entry, dict):
                errors.append("source_manifest_file_entry_invalid")
                continue
            family = entry.get("family")
            if not isinstance(family, str) or not family:
                errors.append("source_manifest_file_family_missing")
                continue
            try:
                path = _safe_path(package_root, entry.get("file"))
                if _sha256(path) != entry.get("sha256"):
                    raise ValueError("artifact_sha256_mismatch")
                verified_file_count += 1
                family_file_counts[family] += 1
                if family in ROW_FAMILIES:
                    rows = _page_rows(path, family)
                    counts[family] += len(rows)
                    for row in rows:
                        source_id = row.get("id")
                        if not isinstance(source_id, str) or not source_id:
                            raise ValueError(f"{family}_source_id_missing")
                        identities[family].add(source_id)
                elif family == "job-details":
                    shape, source_id = _detail_shape(path)
                    if shape == "detail" and source_id is not None:
                        job_detail_ids.add(source_id)
                    elif shape == "appointment_payload":
                        job_appointment_artifact_count += 1
                    elif shape == "provider_error":
                        if (
                            path.name.startswith("job-appointments-")
                            and source_id == "Archived job"
                        ):
                            archived_appointment_error_count += 1
                        else:
                            job_detail_error_count += 1
            except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
                errors.append(f"{family}:{error}")

        expected_counts = manifest.get("counts")
        if not isinstance(expected_counts, dict):
            errors.append("source_manifest_counts_missing")
            expected_counts = {}
        for family in ROW_FAMILIES:
            actual = counts[family]
            expected = expected_counts.get(family)
            if expected is None or int(expected) != actual:
                errors.append(f"{family}_count_mismatch")
            identity_counts[family] = len(identities[family])
            if identity_counts[family] != actual:
                errors.append(f"duplicate_{family}_identity")

        declared_detail_files = manifest.get("job_detail_files")
        if isinstance(declared_detail_files, int) and declared_detail_files != family_file_counts[
            "job-details"
        ]:
            errors.append("job_detail_file_count_mismatch")
        elif isinstance(declared_detail_files, list) and len(declared_detail_files) != len(
            job_detail_ids
        ):
            errors.append("job_detail_file_count_mismatch")
        if job_detail_error_count:
            errors.append("job_detail_provider_error_payloads")

        result.update(
            {
                "counts": dict(sorted(counts.items())),
                "identity_counts": dict(sorted(identity_counts.items())),
                "family_file_counts": dict(sorted(family_file_counts.items())),
                "file_count": len(entries),
                "verified_file_count": verified_file_count,
                "job_detail_count": len(job_detail_ids),
                "job_appointment_artifact_count": job_appointment_artifact_count,
                "archived_appointment_error_count": archived_appointment_error_count,
                "job_detail_error_count": job_detail_error_count,
                "resumed_detail_acquisition": manifest.get(
                    "resumed_detail_acquisition"
                ),
            }
        )
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
        errors.append(str(error))

    result["errors"] = tuple(sorted(set(errors)))
    if not errors:
        result["state"] = (
            "PASS_CURRENT_PROVIDER_PACKAGE_WITH_DISCLOSED_LIMITATIONS"
            if result.get("job_appointment_artifact_count")
            or result.get("archived_appointment_error_count")
            else "PASS_CURRENT_PROVIDER_PACKAGE"
        )
        result["limitations"] = tuple(
            limitation
            for limitation, present in (
                (
                    "appointment_artifacts_stored_in_job_detail_family",
                    bool(result.get("job_appointment_artifact_count")),
                ),
                (
                    "archived_job_appointments_unavailable",
                    bool(result.get("archived_appointment_error_count")),
                ),
            )
            if present
        )
    return result
