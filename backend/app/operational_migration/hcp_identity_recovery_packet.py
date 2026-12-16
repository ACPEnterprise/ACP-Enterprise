"""Fail-closed recovery packaging for protected HCP successor evidence."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime
from typing import Any
from uuid import UUID

CONTRACT = "hcp-identity-recovery-package/v1"
INVENTORY_CONTRACT = "hcp-update-runtime-successor-inventory/v1"
EXPECTED_BINDINGS = 417
EXPECTED_SCHEMA_HEAD = "n7r9t1v3x5z7"
BINDING_CONTRACT = "hcp-source4-native-successor-binding/v1"
AUTHORIZED_COHORTS = frozenset(
    {
        "CURRENT_OPERATIONAL",
        "SAFE_HISTORICAL",
        "SAFE_UPDATE",
        "OTHER_HELD",
    }
)
CURRENT_OPERATIONAL_DISPOSITIONS = frozenset(
    {
        "BINDING_ALREADY_PRESENT",
        "PROVABLE_NATIVE_SUCCESSOR_BINDING",
    }
)

EXACT = "EXACT_EXISTING_NATIVE_SUCCESSOR"
MISSING = "PROVEN_MISSING_NATIVE_RECORD"
INCORRECT = "INCORRECT_UPDATE_DISPOSITION"
CONFLICT = "DUPLICATE_OR_CONFLICTING_IDENTITY"
HELD = "UNRESOLVED_AND_HELD"


def canonical_sha256(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def inventory_digest(inventory: dict[str, Any]) -> str:
    payload = dict(inventory)
    payload.pop("inventory_digest", None)
    return canonical_sha256(payload)


def binding_evidence_digest(record: dict[str, Any]) -> str:
    return canonical_sha256(
        {
            "contract": BINDING_CONTRACT,
            "domain": record.get("domain"),
            "source_id": record.get("source_id"),
            "cohort": record.get("cohort"),
            "disposition": record.get("disposition"),
            "native_id": record.get("native_id"),
            "legacy_identity_id": record.get("legacy_identity_id"),
            "predecessor_source_digest": record.get("predecessor_source_digest"),
            "parent_native_ids": record.get("parent_native_ids", []),
            "reason": record.get("reason"),
        }
    )


def _is_sha256(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 64 or value != value.lower():
        return False
    try:
        decoded = bytes.fromhex(value)
    except ValueError:
        return False
    return len(decoded) == 32


def _is_git_sha(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 40 or value != value.lower():
        return False
    try:
        return len(bytes.fromhex(value)) == 20
    except ValueError:
        return False


def recovery_authority(inventory: dict[str, Any]) -> dict[str, str]:
    candidate_sha = inventory.get("candidate_sha")
    protected_authority = inventory.get("protected_authority")
    if not _is_git_sha(candidate_sha) or protected_authority != candidate_sha:
        raise ValueError("runtime inventory candidate authority is invalid")
    assert isinstance(candidate_sha, str)

    identifiers: dict[str, str] = {}
    for field in ("tenant_id", "company_id", "branch_id"):
        value = inventory.get(field)
        try:
            canonical = str(UUID(str(value)))
        except (TypeError, ValueError, AttributeError) as error:
            raise ValueError(f"runtime inventory {field} is invalid") from error
        if value != canonical:
            raise ValueError(f"runtime inventory {field} is not canonical")
        identifiers[field] = canonical
    if identifiers["tenant_id"] != identifiers["company_id"]:
        raise ValueError("runtime inventory tenant and Company authority mismatch")

    acquisition_cutoff = inventory.get("acquisition_cutoff")
    if not isinstance(acquisition_cutoff, str):
        raise TypeError("runtime inventory acquisition cutoff is invalid")
    try:
        observed = datetime.fromisoformat(acquisition_cutoff.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("runtime inventory acquisition cutoff is invalid") from error
    if observed.tzinfo is None:
        raise ValueError("runtime inventory acquisition cutoff must be timezone-aware")

    schema_head = inventory.get("schema_head")
    if schema_head != EXPECTED_SCHEMA_HEAD:
        raise ValueError("runtime inventory schema authority is invalid")

    digests: dict[str, str] = {}
    for field in (
        "base_source4_digest",
        "overlay_manifest_digest",
        "source_packet_digest",
    ):
        value = inventory.get(field)
        if not _is_sha256(value):
            raise ValueError(f"runtime inventory {field} is invalid")
        assert isinstance(value, str)
        digests[field] = value
    if digests["source_packet_digest"] != digests["overlay_manifest_digest"]:
        raise ValueError("runtime inventory source packet authority mismatch")

    return {
        "acquisition_cutoff": acquisition_cutoff,
        "base_source4_digest": digests["base_source4_digest"],
        "branch_id": identifiers["branch_id"],
        "candidate_sha": candidate_sha,
        "company_id": identifiers["company_id"],
        "overlay_manifest_digest": digests["overlay_manifest_digest"],
        "schema_head": schema_head,
        "source_packet_digest": digests["source_packet_digest"],
        "tenant_id": identifiers["tenant_id"],
    }


def _key(record: dict[str, Any]) -> tuple[str, str]:
    raw_domain = str(record.get("domain") or "")
    raw_source_id = str(record.get("source_id") or "")
    key = raw_domain.strip(), raw_source_id.strip()
    if key != (raw_domain, raw_source_id):
        raise ValueError("runtime inventory source keys must be canonical")
    return key


def _base_classification(record: dict[str, Any]) -> tuple[str, str]:
    disposition = str(record.get("disposition") or "")
    reason = str(record.get("reason") or "")
    if disposition in {"BINDING_ALREADY_PRESENT", "PROVABLE_NATIVE_SUCCESSOR_BINDING"}:
        return EXACT, "exact provider identity, native target, and parent graph"
    if (
        disposition == "NATIVE_SUCCESSOR_MISSING"
        and record.get("legacy_identity_id")
        and record.get("native_id")
    ):
        return MISSING, "exact legacy identity exists but its native target is absent"
    if disposition == "UNSUPPORTED":
        return INCORRECT, "UPDATE domain is unsupported by the native binding contract"
    if disposition in {
        "AMBIGUOUS_NATIVE_SUCCESSOR",
        "CONFLICTING_SOURCE4_BINDING",
        "CONFLICTING_BINDING",
        "PARENT_GRAPH_MISMATCH",
        "CROSS_SCOPE",
    }:
        return CONFLICT, reason or "native identity evidence conflicts"
    return HELD, reason or "authoritative native successor evidence is incomplete"


def build_recovery_package(
    inventory: dict[str, Any],
    dependencies: dict[tuple[str, str], tuple[tuple[str, str], ...]],
    *,
    expected_bindings: int = EXPECTED_BINDINGS,
) -> dict[str, Any]:
    if inventory.get("contract") != INVENTORY_CONTRACT:
        raise ValueError("runtime inventory contract mismatch")
    records = inventory.get("records")
    if not isinstance(records, list) or len(records) != expected_bindings:
        raise ValueError(
            f"runtime inventory must contain exactly {expected_bindings} rows"
        )
    if inventory.get("mutation_authority") != "none":
        raise ValueError("runtime inventory must be read-only")
    if inventory.get("update_count") != expected_bindings:
        raise ValueError("runtime inventory UPDATE count mismatch")
    authority = recovery_authority(inventory)
    supplied_inventory_digest = inventory.get("inventory_digest")
    if not _is_sha256(
        supplied_inventory_digest
    ) or supplied_inventory_digest != inventory_digest(inventory):
        raise ValueError("runtime inventory digest mismatch")

    seen: set[tuple[str, str]] = set()
    native_owners: dict[str, tuple[str, str]] = {}
    legacy_owners: dict[str, tuple[str, str]] = {}
    classified: dict[tuple[str, str], dict[str, Any]] = {}
    for item in records:
        if not isinstance(item, dict):
            raise TypeError("runtime inventory row must be an object")
        key = _key(item)
        if not all(key) or key in seen:
            raise ValueError("runtime inventory keys must be complete and unique")
        if item.get("original_assertion") != "update":
            raise ValueError("runtime inventory must contain the exact UPDATE key set")
        cohort = str(item.get("cohort") or "")
        disposition = str(item.get("disposition") or "")
        if cohort not in AUTHORIZED_COHORTS:
            raise ValueError("runtime inventory cohort authority is invalid")
        if (
            cohort == "CURRENT_OPERATIONAL"
            and disposition not in CURRENT_OPERATIONAL_DISPOSITIONS
        ):
            raise ValueError(
                "runtime inventory CURRENT_OPERATIONAL disposition is not admissible"
            )
        seen.add(key)
        if cohort == "OTHER_HELD":
            classification, explanation = (
                HELD,
                "cohort authority explicitly holds this source record",
            )
        else:
            classification, explanation = _base_classification(item)
        raw_native_id = str(item.get("native_id") or "")
        native_id = raw_native_id.strip()
        if native_id != raw_native_id:
            raise ValueError("native identity must be canonical")
        if native_id:
            try:
                canonical_native_id = str(UUID(native_id))
            except ValueError as error:
                raise ValueError("native identity must be a canonical UUID") from error
            if native_id != canonical_native_id:
                raise ValueError("native identity must be a canonical UUID")
        raw_legacy_id = str(item.get("legacy_identity_id") or "")
        if raw_legacy_id:
            try:
                canonical_legacy_id = str(UUID(raw_legacy_id))
            except ValueError as error:
                raise ValueError("legacy identity must be a canonical UUID") from error
            if raw_legacy_id != canonical_legacy_id:
                raise ValueError("legacy identity must be a canonical UUID")
            prior_legacy_owner = legacy_owners.get(raw_legacy_id)
            if prior_legacy_owner is not None and prior_legacy_owner != key:
                raise ValueError("legacy identity is claimed by multiple source rows")
            legacy_owners[raw_legacy_id] = key
        if (
            disposition == "PROVABLE_NATIVE_SUCCESSOR_BINDING"
            and not raw_legacy_id
        ):
            raise ValueError(
                "provable native successor binding requires a canonical legacy identity"
            )
        if classification == EXACT and not native_id:
            raise ValueError("exact binding requires an existing native target")
        if native_id:
            prior_owner = native_owners.get(native_id)
            if prior_owner is not None and prior_owner != key:
                raise ValueError("native identity is claimed by multiple source rows")
            native_owners[native_id] = key
        classified[key] = {
            "classification": classification,
            "cohort": cohort,
            "domain": key[0],
            "evidence_digest": str(item.get("evidence_digest") or ""),
            "explanation": explanation,
            "legacy_identity_id": item.get("legacy_identity_id"),
            "native_id": native_id or None,
            "source_id": key[1],
        }
        if not _is_sha256(classified[key]["evidence_digest"]):
            raise ValueError("runtime evidence digest must be a valid SHA-256")
        predecessor_digest = item.get("predecessor_source_digest")
        if not _is_sha256(predecessor_digest):
            raise ValueError("runtime predecessor digest must be a valid SHA-256")
        if classified[key]["evidence_digest"] != binding_evidence_digest(item):
            raise ValueError("runtime binding evidence digest mismatch")
        raw_parents = item.get("parent_native_ids", [])
        if not isinstance(raw_parents, list):
            raise TypeError("runtime parent binding evidence must be a list")
        parent_bindings: list[tuple[str, str]] = []
        for parent in raw_parents:
            if not isinstance(parent, dict) or set(parent) != {"domain", "native_id"}:
                raise ValueError("runtime parent binding evidence is invalid")
            domain = str(parent["domain"])
            raw_parent_id = str(parent["native_id"])
            try:
                parent_id = str(UUID(raw_parent_id))
            except ValueError as error:
                raise ValueError("runtime parent native identity is invalid") from error
            if parent_id != raw_parent_id:
                raise ValueError("runtime parent native identity is not canonical")
            parent_bindings.append((domain, parent_id))
        if parent_bindings != sorted(parent_bindings) or len(parent_bindings) != len(
            set(parent_bindings)
        ):
            raise ValueError("runtime parent binding evidence is not canonical")
        classified[key]["parent_native_ids"] = parent_bindings

    if set(dependencies) != seen:
        raise ValueError("dependency graph must classify every source key exactly once")
    for parents in dependencies.values():
        if any(parent not in seen for parent in parents):
            raise ValueError("dependency graph contains an unknown parent")
    visiting: set[tuple[str, str]] = set()
    visited: set[tuple[str, str]] = set()
    topological: list[tuple[str, str]] = []

    def visit(key: tuple[str, str]) -> None:
        if key in visiting:
            raise ValueError("dependency graph contains a cycle")
        if key in visited:
            return
        visiting.add(key)
        for parent in sorted(dependencies[key]):
            visit(parent)
        visiting.remove(key)
        visited.add(key)
        topological.append(key)

    for key in sorted(seen):
        visit(key)

    for key, parents in dependencies.items():
        row = classified[key]
        expected_parent_bindings = sorted(
            (parent[0], str(classified[parent]["native_id"]))
            for parent in parents
            if classified[parent]["native_id"] is not None
        )
        if (
            row["classification"] == EXACT
            and row["parent_native_ids"] != expected_parent_bindings
        ):
            raise ValueError(
                "runtime parent binding evidence conflicts with dependency graph"
            )

    for key in topological:
        parents = dependencies[key]
        row = classified[key]
        if row["classification"] != EXACT:
            continue
        blockers = [
            parent
            for parent in parents
            if classified[parent]["classification"] != EXACT
        ]
        if blockers:
            row["classification"] = HELD
            row["explanation"] = (
                "dependent native identity is not independently recoverable"
            )
            row["blocked_parent_count"] = len(blockers)

    ordered = [classified[key] for key in sorted(classified)]
    counts = Counter(row["classification"] for row in ordered)
    independent = [
        {"domain": row["domain"], "source_id": row["source_id"]}
        for row in ordered
        if row["classification"] == EXACT
    ]
    payload: dict[str, Any] = {
        "contract": CONTRACT,
        "source_inventory_digest": canonical_sha256(inventory),
        "authority_binding": authority,
        "protected_authority": authority["candidate_sha"],
        "schema_head": authority["schema_head"],
        "mutation_authority": "none",
        "binding_count": len(ordered),
        "classification_counts": dict(sorted(counts.items())),
        "dependency_complete": True,
        "independent_recovery_count": len(independent),
        "independent_recovery_keys": independent,
        "records": ordered,
    }
    payload["digest"] = canonical_sha256(payload)
    return payload
