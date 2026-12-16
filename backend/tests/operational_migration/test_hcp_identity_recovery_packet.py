import hashlib

import pytest
from app.operational_migration.hcp_identity_recovery_packet import (
    CONFLICT,
    EXACT,
    HELD,
    INCORRECT,
    MISSING,
    build_recovery_package,
)
from scripts.build_hcp_identity_recovery_packet import dependency_graph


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
        "protected_authority": "a" * 40,
        "schema_head": "head",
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


def test_rejects_incomplete_protected_inventory() -> None:
    inventory = {
        "contract": "hcp-update-runtime-successor-inventory/v1",
        "mutation_authority": "none",
        "records": [],
    }

    with pytest.raises(ValueError, match="exactly 417 rows"):
        build_recovery_package(inventory, {})


def test_rejects_unknown_dependency_parent() -> None:
    row = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    inventory = {
        "contract": "hcp-update-runtime-successor-inventory/v1",
        "mutation_authority": "none",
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
        "records": list(rows),
    }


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
