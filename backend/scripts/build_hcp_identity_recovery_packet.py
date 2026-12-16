#!/usr/bin/env python3
"""Build a private candidate-bound HCP identity recovery package."""

from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any

from app.operational_migration.hcp_current_overlay import CurrentOverlayManifest
from app.operational_migration.hcp_identity_recovery_packet import (
    build_recovery_package,
    recovery_authority,
)


def private_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"protected input is unavailable or a symlink: {path}")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError(f"protected input must have mode 0600: {path}")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise TypeError("protected input must contain an object")
    return value


def verified_source_packet(path: Path) -> dict[str, Any]:
    supplied = private_json(path)
    manifest = CurrentOverlayManifest.load(path)
    verified = manifest.private_payload()
    canonical = lambda value: json.dumps(value, sort_keys=True, separators=(",", ":"))
    if canonical(supplied) != canonical(verified):
        raise ValueError("source packet contains unbound fields")
    return verified


def dependency_graph(
    packet: dict[str, Any], inventory: dict[str, Any]
) -> dict[tuple[str, str], tuple[tuple[str, str], ...]]:
    records = packet.get("records")
    if not isinstance(records, list):
        raise TypeError("source packet records must be a list")
    inventory_records = inventory.get("records")
    if not isinstance(inventory_records, list):
        raise TypeError("runtime inventory records must be a list")

    def keyed_records(
        values: list[Any], *, label: str
    ) -> dict[tuple[str, str], dict[str, Any]]:
        result: dict[tuple[str, str], dict[str, Any]] = {}
        for item in values:
            if not isinstance(item, dict):
                raise TypeError(f"{label} records must contain objects")
            raw_key = (
                str(item.get("domain") or ""),
                str(item.get("source_id") or ""),
            )
            key = raw_key[0].strip(), raw_key[1].strip()
            if key != raw_key:
                raise ValueError(f"{label} source keys must be canonical")
            if not all(key):
                raise ValueError(f"{label} source keys must be complete")
            if key in result:
                raise ValueError(f"{label} contains duplicate source keys")
            result[key] = item
        return result

    inventory_by_key = keyed_records(inventory_records, label="runtime inventory")
    packet_by_key = keyed_records(records, label="source packet")
    inventory_keys = set(inventory_by_key)
    update_keys = {
        key for key, item in packet_by_key.items() if item.get("assertion") == "update"
    }
    if inventory_keys != update_keys:
        raise ValueError(
            "runtime inventory must match the exact source packet UPDATE key set"
        )
    if any(
        item.get("original_assertion") != "update" for item in inventory_by_key.values()
    ):
        raise ValueError("runtime inventory must classify only source packet UPDATEs")
    result: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {}
    for key in inventory_keys:
        item = packet_by_key[key]
        if inventory_by_key[key].get("predecessor_source_digest") != (
            item.get("prior_source_digest") or item.get("source_digest")
        ):
            raise ValueError("runtime inventory predecessor evidence mismatch")
        raw_parents = item.get("parent_keys", [])
        if not isinstance(raw_parents, (list, tuple)):
            raise TypeError("source packet parent_keys must be a list or tuple")
        parents: list[tuple[str, str]] = []
        for parent in raw_parents:
            if not isinstance(parent, dict):
                raise TypeError("source packet parent keys must be objects")
            raw_parent = (
                str(parent.get("domain") or ""),
                str(parent.get("source_id") or ""),
            )
            parent_key = raw_parent[0].strip(), raw_parent[1].strip()
            if parent_key != raw_parent or not all(parent_key):
                raise ValueError(
                    "source packet parent key must be canonical and complete"
                )
            if parent_key not in inventory_keys:
                raise ValueError(
                    "source packet parent is absent from runtime inventory"
                )
            if parent_key in parents:
                raise ValueError("source packet contains a duplicate parent key")
            parents.append(parent_key)
        result[key] = tuple(parents)
    return result


def verify_authority_binding(
    packet: dict[str, Any],
    inventory: dict[str, Any],
    *,
    expected_candidate_sha: str,
) -> dict[str, str]:
    authority = recovery_authority(inventory)
    if authority["candidate_sha"] != expected_candidate_sha:
        raise ValueError("runtime inventory candidate does not match this checkout")
    expected_packet = {
        "acquired_at": authority["acquisition_cutoff"],
        "base_source4_digest": authority["base_source4_digest"],
        "branch_id": authority["branch_id"],
        "company_id": authority["company_id"],
        "digest": authority["source_packet_digest"],
    }
    for field, expected in expected_packet.items():
        if packet.get(field) != expected:
            raise ValueError(f"source packet {field} authority mismatch")
    return authority


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-inventory", required=True, type=Path)
    parser.add_argument("--source-packet", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--expected-bindings", type=int, default=417)
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        raise FileExistsError("recovery package output already exists")
    inventory = private_json(args.runtime_inventory)
    source = verified_source_packet(args.source_packet)
    repository_sha = subprocess.run(
        ("git", "rev-parse", "HEAD"),
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    verify_authority_binding(
        source,
        inventory,
        expected_candidate_sha=repository_sha,
    )
    result = build_recovery_package(
        inventory,
        dependency_graph(source, inventory),
        expected_bindings=args.expected_bindings,
    )
    args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    os.chmod(args.output, 0o600)
    print(
        json.dumps(
            {
                "binding_count": result["binding_count"],
                "classification_counts": result["classification_counts"],
                "digest": result["digest"],
                "independent_recovery_count": result["independent_recovery_count"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
