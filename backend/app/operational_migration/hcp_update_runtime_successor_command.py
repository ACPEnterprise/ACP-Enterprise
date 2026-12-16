"""Read-only runtime eligibility inventory for every current-overlay UPDATE."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import stat
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

from app.core.config import settings
from app.database.session import AsyncSessionFactory
from app.operational_migration.hcp_current_overlay import CurrentOverlayManifest
from app.operational_migration.hcp_current_overlay_command import (
    CurrentOverlayExecutionAuthority,
)
from app.operational_migration.hcp_identity_recovery_packet import (
    EXPECTED_SCHEMA_HEAD,
    inventory_digest,
)
from app.operational_migration.hcp_source4_native_binding import (
    BindingDisposition,
    HcpSource4NativeBindingBootstrap,
)

CONTRACT = "hcp-update-runtime-successor-inventory/v1"
COHORT_CONTRACT = "hcp-update-runtime-cohorts/v1"
COHORTS = {"CURRENT_OPERATIONAL", "SAFE_HISTORICAL", "SAFE_UPDATE", "OTHER_HELD"}
ADMISSIBLE = {
    BindingDisposition.BINDING_ALREADY_PRESENT,
    BindingDisposition.PROVABLE_NATIVE_SUCCESSOR_BINDING,
}


def _runtime_authority_binding(
    authority: CurrentOverlayExecutionAuthority,
    manifest: CurrentOverlayManifest,
    repository_sha: str,
) -> dict[str, str]:
    if authority.expected_schema_head != EXPECTED_SCHEMA_HEAD:
        raise ValueError("runtime inventory schema authority mismatch")
    if repository_sha != authority.expected_repository_sha:
        raise ValueError("runtime inventory protected authority mismatch")
    if (
        manifest.company_id != str(authority.company_id)
        or manifest.branch_id != str(authority.branch_id)
        or manifest.base_source4_digest != authority.expected_base_source4_digest
        or manifest.digest != authority.overlay_manifest_digest
    ):
        raise ValueError("runtime inventory source packet authority mismatch")
    return {
        "acquisition_cutoff": manifest.acquired_at,
        "base_source4_digest": manifest.base_source4_digest,
        "branch_id": manifest.branch_id,
        "candidate_sha": repository_sha,
        "company_id": manifest.company_id,
        "overlay_manifest_digest": manifest.digest,
        "source_packet_digest": manifest.digest,
        "tenant_id": manifest.company_id,
    }


def _private_json(path: Path) -> dict[str, object]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path.name} must be a regular private file")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError(f"{path.name} permissions must be 0600")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise TypeError(f"{path.name} must contain an object")
    return value


def _cohorts(path: Path) -> dict[tuple[str, str], str]:
    value = _private_json(path)
    if value.get("contract") != COHORT_CONTRACT:
        raise ValueError("runtime cohort contract mismatch")
    records = value.get("records")
    if not isinstance(records, list) or not all(
        isinstance(item, dict) for item in records
    ):
        raise ValueError("runtime cohort records must be a list of objects")
    result: dict[tuple[str, str], str] = {}
    for item in records:
        key = (str(item["domain"]), str(item["source_id"]))
        cohort = str(item["cohort"])
        if key in result or cohort not in COHORTS:
            raise ValueError("runtime cohort evidence is invalid")
        result[key] = cohort
    return result


async def run(authority_path: Path, cohort_path: Path) -> dict[str, object]:
    if authority_path.is_symlink() or not authority_path.is_file():
        raise ValueError("runtime authority must be a regular private file")
    authority = CurrentOverlayExecutionAuthority.load(authority_path)
    manifest: CurrentOverlayManifest = authority.verify_artifacts()
    repository_sha = subprocess.run(  # noqa: ASYNC221
        ("git", "rev-parse", "HEAD"), check=True, capture_output=True, text=True
    ).stdout.strip()
    authority_binding = _runtime_authority_binding(authority, manifest, repository_sha)
    if (
        os.getenv("TARGET_ENVIRONMENT") != "preview"
        or os.getenv("PREVIEW_ACCESS_ENABLED") != "true"
        or os.getenv("PRODUCTION_ACCESS_ENABLED", "false") != "false"
    ):
        raise ValueError("runtime inventory requires the sanctioned Preview boundary")
    cohorts = _cohorts(cohort_path)
    updates = tuple(
        record for record in manifest.records if record.assertion.value == "update"
    )
    update_keys = {(record.domain, record.source_id) for record in updates}
    if set(cohorts) != update_keys:
        raise ValueError("runtime cohorts must classify every UPDATE exactly once")
    service = HcpSource4NativeBindingBootstrap(
        company_id=authority.company_id,
        branch_id=authority.branch_id,
        master_run_id=UUID(int=0),
        customer_run_id=UUID(int=0),
        operational_run_id=UUID(int=0),
        package_digest=authority.expected_base_source4_digest,
    )
    async with AsyncSessionFactory() as session:
        await session.execute(text("SET TRANSACTION READ ONLY"))
        schemas = tuple(
            (
                await session.scalars(text("SELECT version_num FROM alembic_version"))
            ).all()
        )
        if schemas != (authority.expected_schema_head,):
            raise ValueError("runtime inventory schema authority mismatch")
        candidates = await service.classify_inventory(session, manifest.records)
        await session.rollback()
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    cohort_counts: dict[str, Counter[str]] = defaultdict(Counter)
    records: list[dict[str, object]] = []
    current_blockers = 0
    for candidate in candidates:
        cohort = cohorts[(candidate.key.domain, candidate.key.source_id)]
        counts[candidate.key.domain][candidate.disposition.value] += 1
        cohort_counts[cohort][candidate.disposition.value] += 1
        if cohort == "CURRENT_OPERATIONAL" and candidate.disposition not in ADMISSIBLE:
            current_blockers += 1
        records.append(
            {
                "domain": candidate.key.domain,
                "source_id": candidate.key.source_id,
                "original_assertion": "update",
                "cohort": cohort,
                "disposition": candidate.disposition.value,
                "native_id": str(candidate.native_id) if candidate.native_id else None,
                "legacy_identity_id": (
                    str(candidate.legacy_identity_id)
                    if candidate.legacy_identity_id
                    else None
                ),
                "reason": candidate.reason,
                "predecessor_source_digest": candidate.predecessor_source_digest,
                "parent_native_ids": [
                    {"domain": domain, "native_id": str(native_id)}
                    for domain, native_id in candidate.parent_native_ids
                ],
                "evidence_digest": candidate.digest,
            }
        )
    result: dict[str, object] = {
        "contract": CONTRACT,
        "mutation_authority": "none",
        "protected_authority": repository_sha,
        "schema_head": authority.expected_schema_head,
        **authority_binding,
        "database": settings.database_url.rsplit("/", 1)[-1],
        "update_count": len(candidates),
        "counts_by_domain": {key: dict(value) for key, value in sorted(counts.items())},
        "counts_by_cohort": {
            key: dict(value) for key, value in sorted(cohort_counts.items())
        },
        "current_operational_graph_admittable": current_blockers == 0,
        "current_operational_blocker_count": current_blockers,
        "runtime_hold_contract": "not_authorized",
        "records": records,
    }
    result["inventory_digest"] = inventory_digest(result)
    return result


def _write_exclusive_private_output(path: Path, value: object) -> None:
    payload = (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb", closefd=False) as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
    finally:
        os.close(descriptor)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--authority-file", required=True, type=Path)
    parser.add_argument("--cohort-file", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = asyncio.run(run(args.authority_file, args.cohort_file))
    _write_exclusive_private_output(args.output, result)
    print(json.dumps({"status": "classified", "updates": result["update_count"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
