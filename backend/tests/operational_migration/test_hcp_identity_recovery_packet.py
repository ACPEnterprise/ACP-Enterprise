import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from app.operational_migration.hcp_current_overlay import (
    CurrentOverlayManifest,
    OverlayAssertion,
    OverlayKey,
    OverlayRecord,
)
from app.operational_migration.hcp_identity_recovery_packet import (
    CONFLICT,
    EXACT,
    EXPECTED_SCHEMA_HEAD,
    HELD,
    INCORRECT,
    MISSING,
    binding_evidence_digest,
    build_recovery_package,
    inventory_digest,
)
from scripts.build_hcp_identity_recovery_packet import (
    dependency_graph,
    main,
    verified_source_packet,
    verify_authority_binding,
)

AUTHORITY = {
    "protected_authority": "1" * 40,
    "candidate_sha": "1" * 40,
    "schema_head": EXPECTED_SCHEMA_HEAD,
    "tenant_id": "00000000-0000-0000-0000-000000000001",
    "company_id": "00000000-0000-0000-0000-000000000001",
    "branch_id": "00000000-0000-0000-0000-000000000002",
    "acquisition_cutoff": "2026-11-27T00:00:00Z",
    "base_source4_digest": "2" * 64,
    "overlay_manifest_digest": "3" * 64,
    "source_packet_digest": "3" * 64,
}


def _row(source: str, disposition: str, **values: object) -> dict[str, object]:
    def identity(value: object, prefix: str) -> object:
        if isinstance(value, str) and value.startswith(prefix):
            suffix = value.removeprefix(prefix)
            if suffix.isdigit():
                return str(UUID(int=int(suffix)))
        return value

    row: dict[str, object] = {
        "domain": values.pop("domain", "customer"),
        "source_id": source,
        "original_assertion": "update",
        "cohort": "SAFE_UPDATE",
        "disposition": disposition,
        "reason": "evidence",
        "native_id": identity(values.pop("native_id", None), "native-"),
        "legacy_identity_id": identity(
            values.pop("legacy_identity_id", None), "legacy-"
        ),
        "predecessor_source_digest": hashlib.sha256(
            f"predecessor:{source}".encode()
        ).hexdigest(),
        **values,
    }
    row["evidence_digest"] = binding_evidence_digest(row)
    return row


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
            legacy_identity_id="legacy-6",
            parent_native_ids=[{"domain": "customer", "native_id": str(UUID(int=2))}],
        ),
    ]
    inventory = _inventory(*rows)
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


def test_hold_propagation_is_topological_complete_and_order_independent() -> None:
    root = _row("root", "NATIVE_SUCCESSOR_MISSING")
    middle = _row("middle", "BINDING_ALREADY_PRESENT", native_id="native-2")
    child = _row(
        "child",
        "BINDING_ALREADY_PRESENT",
        native_id="native-3",
        parent_native_ids=[{"domain": "customer", "native_id": str(UUID(int=2))}],
    )
    inventory = _inventory(root, middle, child)
    first = {
        ("customer", "child"): (
            ("customer", "middle"),
            ("customer", "root"),
        ),
        ("customer", "middle"): (("customer", "root"),),
        ("customer", "root"): (),
    }
    second = {
        ("customer", "root"): (),
        ("customer", "middle"): (("customer", "root"),),
        ("customer", "child"): (
            ("customer", "root"),
            ("customer", "middle"),
        ),
    }

    first_result = build_recovery_package(inventory, first, expected_bindings=3)
    second_result = build_recovery_package(inventory, second, expected_bindings=3)

    assert first_result == second_result
    child_result = next(
        row for row in first_result["records"] if row["source_id"] == "child"
    )
    assert child_result["classification"] == HELD
    assert child_result["blocked_parent_count"] == 2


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
    inventory = _inventory(row)
    dependencies = {
        ("customer", "cus_1"): (("customer", "cus_missing"),),
    }

    with pytest.raises(ValueError, match="unknown parent"):
        build_recovery_package(inventory, dependencies, expected_bindings=1)


def test_rejects_unrecognized_runtime_cohort_after_resealing() -> None:
    row = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    row["cohort"] = "NOT_ASSIGNED"
    row["evidence_digest"] = binding_evidence_digest(row)
    inventory = _inventory(row)

    with pytest.raises(ValueError, match="cohort authority is invalid"):
        build_recovery_package(
            inventory,
            {("customer", "cus_1"): ()},
            expected_bindings=1,
        )


def test_rejects_nonadmissible_current_operational_disposition() -> None:
    row = _row("cus_1", "NATIVE_SUCCESSOR_MISSING", native_id="native-1")
    row["cohort"] = "CURRENT_OPERATIONAL"
    row["evidence_digest"] = binding_evidence_digest(row)
    inventory = _inventory(row)

    with pytest.raises(ValueError, match="CURRENT_OPERATIONAL disposition"):
        build_recovery_package(
            inventory,
            {("customer", "cus_1"): ()},
            expected_bindings=1,
        )


def test_other_held_cohort_cannot_become_independently_recoverable() -> None:
    row = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    row["cohort"] = "OTHER_HELD"
    row["evidence_digest"] = binding_evidence_digest(row)
    inventory = _inventory(row)

    result = build_recovery_package(
        inventory,
        {("customer", "cus_1"): ()},
        expected_bindings=1,
    )

    assert result["classification_counts"] == {HELD: 1}
    assert result["independent_recovery_count"] == 0


def _inventory(*rows: dict[str, object]) -> dict[str, object]:
    result: dict[str, object] = {
        "contract": "hcp-update-runtime-successor-inventory/v1",
        "mutation_authority": "none",
        **AUTHORITY,
        "update_count": len(rows),
        "records": list(rows),
    }
    result["inventory_digest"] = inventory_digest(result)
    return result


def _seal_inventory(value: dict[str, object]) -> dict[str, object]:
    value["inventory_digest"] = inventory_digest(value)
    return value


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


def _packet_record(
    row: dict[str, object], *, parents: list[dict[str, str]] | None = None
) -> dict[str, object]:
    return {
        "domain": row["domain"],
        "source_id": row["source_id"],
        "assertion": "update",
        "source_digest": row["predecessor_source_digest"],
        "prior_source_digest": row["predecessor_source_digest"],
        "parent_keys": parents or [],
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
    packet_row = _packet_record(row)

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
    packet_row = _packet_record(inventory_row)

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
    packet_row = _packet_record(
        inventory_row,
        parents=[{"domain": "customer", "source_id": "cus_missing"}],
    )

    with pytest.raises(ValueError, match="parent is absent from runtime inventory"):
        dependency_graph(
            {"records": [packet_row]},
            {"records": [inventory_row]},
        )


def test_dependency_graph_requires_exact_update_key_set_and_predecessor() -> None:
    update = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    extra = _row("cus_2", "BINDING_ALREADY_PRESENT", native_id="native-2")
    with pytest.raises(ValueError, match="exact source packet UPDATE key set"):
        dependency_graph(
            {"records": [_packet_record(update), _packet_record(extra)]},
            {"records": [update]},
        )

    wrong_predecessor = _packet_record(update)
    wrong_predecessor["prior_source_digest"] = "9" * 64
    with pytest.raises(ValueError, match="predecessor evidence mismatch"):
        dependency_graph(
            {"records": [wrong_predecessor]},
            {"records": [update]},
        )


def test_inventory_rejects_nonupdate_count_schema_digest_and_uuid_alias() -> None:
    row = _row("cus_1", "BINDING_ALREADY_PRESENT", native_id="native-1")
    dependencies = {("customer", "cus_1"): ()}

    create = dict(row, original_assertion="create")
    with pytest.raises(ValueError, match="exact UPDATE key set"):
        build_recovery_package(_inventory(create), dependencies, expected_bindings=1)

    wrong_count = _inventory(row)
    wrong_count["update_count"] = 2
    with pytest.raises(ValueError, match="UPDATE count mismatch"):
        build_recovery_package(wrong_count, dependencies, expected_bindings=1)

    stale_schema = _inventory(row)
    stale_schema["schema_head"] = "h9j1l3n5p7r9"
    with pytest.raises(ValueError, match="schema authority"):
        build_recovery_package(stale_schema, dependencies, expected_bindings=1)

    alias = dict(row)
    alias["native_id"] = str(row["native_id"]).replace("-", "")
    alias["evidence_digest"] = binding_evidence_digest(alias)
    with pytest.raises(ValueError, match="canonical UUID"):
        build_recovery_package(_inventory(alias), dependencies, expected_bindings=1)

    digest_replay = _inventory(row)
    digest_replay["records"][0]["reason"] = "changed"  # type: ignore[index]
    with pytest.raises(ValueError, match="inventory digest mismatch"):
        build_recovery_package(digest_replay, dependencies, expected_bindings=1)


def test_inventory_rejects_swapped_native_and_duplicate_legacy_identity() -> None:
    first = _row(
        "cus_1",
        "BINDING_ALREADY_PRESENT",
        native_id="native-1",
        legacy_identity_id="legacy-11",
    )
    second = _row(
        "cus_2",
        "BINDING_ALREADY_PRESENT",
        native_id="native-2",
        legacy_identity_id="legacy-12",
    )
    dependencies = {("customer", "cus_1"): (), ("customer", "cus_2"): ()}
    first_native, second_native = first["native_id"], second["native_id"]
    first["native_id"], second["native_id"] = second_native, first_native
    with pytest.raises(ValueError, match="binding evidence digest mismatch"):
        build_recovery_package(
            _inventory(first, second), dependencies, expected_bindings=2
        )

    duplicate_first = _row(
        "cus_1",
        "BINDING_ALREADY_PRESENT",
        native_id="native-1",
        legacy_identity_id="legacy-11",
    )
    duplicate_second = _row(
        "cus_2",
        "BINDING_ALREADY_PRESENT",
        native_id="native-2",
        legacy_identity_id="legacy-11",
    )
    with pytest.raises(ValueError, match="legacy identity is claimed"):
        build_recovery_package(
            _inventory(duplicate_first, duplicate_second),
            dependencies,
            expected_bindings=2,
        )


@pytest.mark.parametrize(
    ("legacy_identity_id", "accepted"),
    (
        (str(UUID(int=1000)), True),
        (None, False),
        ("", False),
    ),
    ids=("canonical-legacy", "null-legacy", "empty-legacy"),
)
def test_builder_end_to_end_requires_legacy_for_provable_417_update_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    legacy_identity_id: str | None,
    accepted: bool,
) -> None:
    records = tuple(
        OverlayRecord(
            domain="customer",
            source_id=f"cus_{index:03d}",
            assertion=OverlayAssertion.UPDATE,
            source_digest=hashlib.sha256(f"current:{index}".encode()).hexdigest(),
            acquired_at=str(AUTHORITY["acquisition_cutoff"]),
            payload={},
            prior_source_digest=hashlib.sha256(
                f"predecessor:cus_{index:03d}".encode()
            ).hexdigest(),
            parent_keys=(),
        )
        for index in range(416)
    ) + (
        OverlayRecord(
            domain="service_location",
            source_id="location_416",
            assertion=OverlayAssertion.UPDATE,
            source_digest=hashlib.sha256(b"current:location_416").hexdigest(),
            acquired_at=str(AUTHORITY["acquisition_cutoff"]),
            payload={},
            prior_source_digest=hashlib.sha256(b"predecessor:location_416").hexdigest(),
            parent_keys=(OverlayKey("customer", "cus_000"),),
        ),
        OverlayRecord(
            domain="customer",
            source_id="new_customer",
            assertion=OverlayAssertion.CREATE,
            source_digest="8" * 64,
            acquired_at=str(AUTHORITY["acquisition_cutoff"]),
            payload={},
            parent_keys=(),
        ),
    )
    manifest = CurrentOverlayManifest.build(
        base_source4_digest=str(AUTHORITY["base_source4_digest"]),
        delta_digest="4" * 64,
        company_id=str(AUTHORITY["company_id"]),
        branch_id=str(AUTHORITY["branch_id"]),
        acquired_at=str(AUTHORITY["acquisition_cutoff"]),
        records=records,
    )
    source_path = tmp_path / "source.json"
    source_path.write_text(json.dumps(manifest.private_payload()))
    source_path.chmod(0o600)

    inventory_rows = []
    for index, record in enumerate(records[:417], start=1):
        disposition = (
            "PROVABLE_NATIVE_SUCCESSOR_BINDING"
            if index == 1
            else "BINDING_ALREADY_PRESENT"
        )
        row = _row(
            record.source_id,
            disposition,
            domain=record.domain,
            native_id=str(UUID(int=index)),
            legacy_identity_id=legacy_identity_id if index == 1 else None,
        )
        row["predecessor_source_digest"] = record.prior_source_digest
        if record.domain == "service_location":
            row["parent_native_ids"] = [
                {"domain": "customer", "native_id": str(UUID(int=1))}
            ]
        row["evidence_digest"] = binding_evidence_digest(row)
        inventory_rows.append(row)
    inventory = _inventory(*inventory_rows)
    inventory["overlay_manifest_digest"] = manifest.digest
    inventory["source_packet_digest"] = manifest.digest
    _seal_inventory(inventory)
    inventory_path = tmp_path / "inventory.json"
    inventory_path.write_text(json.dumps(inventory))
    inventory_path.chmod(0o600)
    output = tmp_path / "package.json"

    monkeypatch.setattr(
        "scripts.build_hcp_identity_recovery_packet.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(stdout="1" * 40 + "\n"),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build_hcp_identity_recovery_packet.py",
            "--runtime-inventory",
            str(inventory_path),
            "--source-packet",
            str(source_path),
            "--output",
            str(output),
        ],
    )

    if not accepted:
        with pytest.raises(
            ValueError,
            match=(
                "provable native successor binding requires a canonical legacy identity"
            ),
        ):
            main()
        assert not output.exists()
        return

    assert main() == 0
    result = json.loads(output.read_text())
    assert result["binding_count"] == 417
    assert result["independent_recovery_count"] == 417
