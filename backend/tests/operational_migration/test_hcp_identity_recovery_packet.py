import hashlib
import json
from pathlib import Path

import pytest
from app.operational_migration.hcp_current_overlay import (
    CurrentOverlayManifest,
    OverlayAssertion,
    OverlayRecord,
)
from app.operational_migration.hcp_identity_recovery_packet import (
    CONFLICT,
    EXACT,
    HELD,
    INCORRECT,
    MISSING,
    build_recovery_package,
)
from scripts.build_hcp_identity_recovery_packet import (
    dependency_graph,
    verified_source_packet,
    verify_authority_binding,
)

AUTHORITY = {
    "protected_authority": "1" * 40,
    "candidate_sha": "1" * 40,
    "schema_head": "head",
    "tenant_id": "00000000-0000-0000-0000-000000000001",
    "company_id": "00000000-0000-0000-0000-000000000001",
    "branch_id": "00000000-0000-0000-0000-000000000002",
    "acquisition_cutoff": "2026-11-27T00:00:00Z",
    "base_source4_digest": "2" * 64,
    "overlay_manifest_digest": "3" * 64,
    "source_packet_digest": "3" * 64,
}


def _row(source: str, disposition: str, **values: object) -> dict[str, object]:
    return {
        "domain": values.pop("domain", "customer"),
        "source_id": source,
        "cohort": "SAFE_UPDATE",
        "disposition": disposition,
        "reason": "evidence",
        "evidence_digest": hashlib.sha256(source.encode()).hexdigest(),
        "native_id": values.pop("native_id", None),
        "legacy_identity_id": values.pop("legacy_identity_id", None),
        **values,
    }


def test_builds_complete_candidate_bound_package_and_propagates_holds() -> None:
    rows = [
        _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1"),
        _row(
            "cus_2",
            "NATIVE_SUCCESSOR_MISSING",
            native_id="native-2",
            legacy_identity_id="legacy-2",
        ),
        _row("cus_3", "UNSUPPORTED"),
        _row("cus_4", "CONFLICTING_SOURCE4_BINDING"),
        _row("cus_5", "NATIVE_SUCCESSOR_MISSING"),
        _row(
            "job_6",
            "PROVABLE_NATIVE_SUCCESSOR_BINDING",
            domain="job",
            native_id="native-6",
        ),
    ]
    inventory = {
        "contract": "hcp-update-runtime-successor-inventory/v1",
        "mutation_authority": "none",
        **AUTHORITY,
        "records": rows,
    }
    dependencies = {
        (row["domain"], row["source_id"]): ()
        for row in rows  # type: ignore[index]
    }
    dependencies[("job", "job_6")] = (("customer", "cus_2"),)

    result = build_recovery_package(inventory, dependencies, expected_bindings=6)

    assert result["binding_count"] == 6
    assert result["independent_recovery_count"] == 1
    assert result["classification_counts"] == {
        CONFLICT: 1,
        EXACT: 1,
        HELD: 2,
        INCORRECT: 1,
        MISSING: 1,
    }
    assert len(result["digest"]) == 64
    assert result["authority_binding"] == {
        key: AUTHORITY[key]
        for key in (
            "acquisition_cutoff",
            "base_source4_digest",
            "branch_id",
            "candidate_sha",
            "company_id",
            "overlay_manifest_digest",
            "schema_head",
            "source_packet_digest",
            "tenant_id",
        )
    }


def test_rejects_incomplete_protected_inventory() -> None:
    inventory = {
        "contract": "hcp-update-runtime-successor-inventory/v1",
        "mutation_authority": "none",
        **AUTHORITY,
        "records": [],
    }

    with pytest.raises(ValueError, match="exactly 417 rows"):
        build_recovery_package(inventory, {})


def test_rejects_unknown_dependency_parent() -> None:
    row = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    inventory = {
        "contract": "hcp-update-runtime-successor-inventory/v1",
        "mutation_authority": "none",
        **AUTHORITY,
        "records": [row],
    }
    dependencies = {
        ("customer", "cus_1"): (("customer", "cus_missing"),),
    }

    with pytest.raises(ValueError, match="unknown parent"):
        build_recovery_package(inventory, dependencies, expected_bindings=1)


def _inventory(*rows: dict[str, object]) -> dict[str, object]:
    return {
        "contract": "hcp-update-runtime-successor-inventory/v1",
        "mutation_authority": "none",
        **AUTHORITY,
        "records": list(rows),
    }


def _source_packet(*records: dict[str, object]) -> dict[str, object]:
    return {
        "contract": "hcp-current-overlay/v1",
        "acquired_at": AUTHORITY["acquisition_cutoff"],
        "base_source4_digest": AUTHORITY["base_source4_digest"],
        "branch_id": AUTHORITY["branch_id"],
        "company_id": AUTHORITY["company_id"],
        "digest": AUTHORITY["source_packet_digest"],
        "records": list(records),
    }


def _write_overlay_packet(tmp_path: Path) -> tuple[Path, dict[str, object]]:
    manifest = CurrentOverlayManifest.build(
        base_source4_digest=str(AUTHORITY["base_source4_digest"]),
        delta_digest="4" * 64,
        company_id=str(AUTHORITY["company_id"]),
        branch_id=str(AUTHORITY["branch_id"]),
        acquired_at=str(AUTHORITY["acquisition_cutoff"]),
        records=(
            OverlayRecord(
                domain="customer",
                source_id="cus_1",
                assertion=OverlayAssertion.UPDATE,
                source_digest="5" * 64,
                acquired_at=str(AUTHORITY["acquisition_cutoff"]),
                payload={},
                prior_source_digest="6" * 64,
                parent_keys=(),
            ),
        ),
    )
    value = manifest.private_payload()
    path = tmp_path / "source-packet.json"
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    return path, value


def test_source_packet_is_cryptographically_reverified(tmp_path: Path) -> None:
    path, value = _write_overlay_packet(tmp_path)
    assert verified_source_packet(path) == value

    value["unbound"] = "replay"
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="unbound fields"):
        verified_source_packet(path)

    value.pop("unbound")
    records = value["records"]
    assert isinstance(records, list)
    records[0]["source_id"] = "cus_replayed"  # type: ignore[index]
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="digest mismatch"):
        verified_source_packet(path)


def test_authority_binding_matches_exact_checkout_and_source_packet() -> None:
    row = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    packet_row = {"domain": "customer", "source_id": "cus_1", "parent_keys": []}

    authority = verify_authority_binding(
        _source_packet(packet_row),
        _inventory(row),
        expected_candidate_sha=str(AUTHORITY["candidate_sha"]),
    )

    assert authority["company_id"] == AUTHORITY["company_id"]
    assert authority["source_packet_digest"] == AUTHORITY["source_packet_digest"]


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("company_id", "00000000-0000-0000-0000-000000000009", "company_id"),
        ("branch_id", "00000000-0000-0000-0000-000000000009", "branch_id"),
        ("acquired_at", "2026-11-28T00:00:00Z", "acquired_at"),
        ("base_source4_digest", "9" * 64, "base_source4_digest"),
        ("digest", "9" * 64, "digest"),
    ],
)
def test_authority_binding_rejects_replayed_source_packet(
    field: str, value: str, message: str
) -> None:
    packet = _source_packet()
    packet[field] = value

    with pytest.raises(ValueError, match=message):
        verify_authority_binding(
            packet,
            _inventory(),
            expected_candidate_sha=str(AUTHORITY["candidate_sha"]),
        )


def test_authority_binding_rejects_candidate_tenant_and_digest_replay() -> None:
    with pytest.raises(ValueError, match="does not match this checkout"):
        verify_authority_binding(
            _source_packet(),
            _inventory(),
            expected_candidate_sha="9" * 40,
        )

    tenant_mismatch = _inventory()
    tenant_mismatch["tenant_id"] = "00000000-0000-0000-0000-000000000009"
    with pytest.raises(ValueError, match="tenant and Company"):
        build_recovery_package(tenant_mismatch, {}, expected_bindings=0)

    digest_mismatch = _inventory()
    digest_mismatch["source_packet_digest"] = "9" * 64
    with pytest.raises(ValueError, match="source packet authority"):
        build_recovery_package(digest_mismatch, {}, expected_bindings=0)

    candidate_mismatch = _inventory()
    candidate_mismatch["candidate_sha"] = "9" * 40
    with pytest.raises(ValueError, match="candidate authority"):
        build_recovery_package(candidate_mismatch, {}, expected_bindings=0)


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("candidate_sha", "candidate authority"),
        ("tenant_id", "tenant_id"),
        ("company_id", "company_id"),
        ("branch_id", "branch_id"),
        ("acquisition_cutoff", "acquisition cutoff"),
        ("base_source4_digest", "base_source4_digest"),
        ("overlay_manifest_digest", "overlay_manifest_digest"),
        ("source_packet_digest", "source_packet_digest"),
        ("schema_head", "schema authority"),
    ],
)
def test_recovery_package_requires_complete_authority_binding(
    field: str, message: str
) -> None:
    inventory = _inventory()
    inventory.pop(field)

    with pytest.raises((TypeError, ValueError), match=message):
        build_recovery_package(inventory, {}, expected_bindings=0)


def test_recovery_package_rejects_naive_cutoff_and_noncanonical_digest() -> None:
    naive = _inventory()
    naive["acquisition_cutoff"] = "2026-11-27T00:00:00"
    with pytest.raises(ValueError, match="timezone-aware"):
        build_recovery_package(naive, {}, expected_bindings=0)

    uppercase = _inventory()
    uppercase["base_source4_digest"] = "A" * 64
    with pytest.raises(ValueError, match="base_source4_digest"):
        build_recovery_package(uppercase, {}, expected_bindings=0)


def test_rejects_invalid_digest_and_exact_binding_without_native_target() -> None:
    invalid_digest = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    invalid_digest["evidence_digest"] = "g" * 64
    with pytest.raises(ValueError, match="valid SHA-256"):
        build_recovery_package(
            _inventory(invalid_digest), {("customer", "cus_1"): ()}, expected_bindings=1
        )

    whitespace_digest = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    whitespace_digest["evidence_digest"] = " " * 64
    with pytest.raises(ValueError, match="valid SHA-256"):
        build_recovery_package(
            _inventory(whitespace_digest),
            {("customer", "cus_1"): ()},
            expected_bindings=1,
        )

    missing_target = _row("cus_1", "BINDING_ALREADY_PRESENT")
    with pytest.raises(ValueError, match="existing native target"):
        build_recovery_package(
            _inventory(missing_target), {("customer", "cus_1"): ()}, expected_bindings=1
        )

    whitespace_target = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="   ")
    with pytest.raises(ValueError, match="native identity must be canonical"):
        build_recovery_package(
            _inventory(whitespace_target),
            {("customer", "cus_1"): ()},
            expected_bindings=1,
        )

    padded_target = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id=" native-1 ")
    with pytest.raises(ValueError, match="native identity must be canonical"):
        build_recovery_package(
            _inventory(padded_target),
            {("customer", "cus_1"): ()},
            expected_bindings=1,
        )


def test_rejects_duplicate_source_and_native_identities() -> None:
    first = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    duplicate_source = dict(first)
    duplicate_source["evidence_digest"] = "f" * 64
    with pytest.raises(ValueError, match="complete and unique"):
        build_recovery_package(
            _inventory(first, duplicate_source),
            {("customer", "cus_1"): ()},
            expected_bindings=2,
        )

    second = _row("cus_2", "BINDING_ALREADY_PRESENT", native_id="native-1")
    with pytest.raises(ValueError, match="multiple source rows"):
        build_recovery_package(
            _inventory(first, second),
            {("customer", "cus_1"): (), ("customer", "cus_2"): ()},
            expected_bindings=2,
        )


def test_rejects_dependency_cycles_and_incomplete_source_keys() -> None:
    first = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    second = _row("cus_2", "BINDING_ALREADY_PRESENT", native_id="native-2")
    inventory = _inventory(first, second)
    with pytest.raises(ValueError, match="contains a cycle"):
        build_recovery_package(
            inventory,
            {
                ("customer", "cus_1"): (("customer", "cus_2"),),
                ("customer", "cus_2"): (("customer", "cus_1"),),
            },
            expected_bindings=2,
        )

    with pytest.raises(ValueError, match="every source key exactly once"):
        build_recovery_package(
            inventory, {("customer", "cus_1"): ()}, expected_bindings=2
        )


def test_dependency_graph_rejects_duplicate_packet_source_keys() -> None:
    inventory_row = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    packet_row = {
        "domain": "customer",
        "source_id": "cus_1",
        "parent_keys": [],
    }

    with pytest.raises(
        ValueError, match="source packet contains duplicate source keys"
    ):
        dependency_graph(
            {"records": [packet_row, dict(packet_row)]},
            {"records": [inventory_row]},
        )


def test_rejects_whitespace_only_and_noncanonical_source_keys() -> None:
    whitespace = _row("   ", "BINDING_ALREADY_PRESENT", native_id="native-1")
    with pytest.raises(ValueError, match="source keys must be canonical"):
        build_recovery_package(
            _inventory(whitespace), {("customer", ""): ()}, expected_bindings=1
        )

    padded = _row(" cus_1 ", "BINDING_ALREADY_PRESENT", native_id="native-1")
    with pytest.raises(ValueError, match="source keys must be canonical"):
        build_recovery_package(
            _inventory(padded), {("customer", "cus_1"): ()}, expected_bindings=1
        )


def test_dependency_graph_rejects_parent_absent_from_packet_and_inventory() -> None:
    inventory_row = _row(
        "job_1", "BINDING_ALREADY_PRESENT", domain="job", native_id="native-1"
    )
    packet_row = {
        "domain": "job",
        "source_id": "job_1",
        "parent_keys": [{"domain": "customer", "source_id": "cus_missing"}],
    }

    with pytest.raises(ValueError, match="parent is absent from runtime inventory"):
        dependency_graph(
            {"records": [packet_row]},
            {"records": [inventory_row]},
        )
