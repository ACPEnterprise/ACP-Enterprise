from app.operational_migration.hcp_historical_population_reconciliation import (
    PopulationSnapshot,
    SnapshotRecord,
    reconcile_historical_population,
)

DIGEST = "a" * 64


def row(
    domain: str,
    source_id: str,
    *,
    target: str | None = None,
    parents: tuple[str, ...] = (),
    disposition: str = "ADMITTED",
    merged_into: str | None = None,
) -> SnapshotRecord:
    return SnapshotRecord(
        domain,
        source_id,
        target,
        parents,
        DIGEST,
        disposition,
        merged_into,
    )


def snapshot(
    identifier: str, records: tuple[SnapshotRecord, ...], digest: str
) -> PopulationSnapshot:
    return PopulationSnapshot(
        identifier, f"2026-11-{identifier}T00:00:00Z", digest, records
    )


def test_reconciles_population_discrepancies_and_relationships() -> None:
    previous = snapshot(
        "25",
        (
            row("customer", "c-1", target="native-c1"),
            row("customer", "c-missing", target="native-old"),
            row("location", "l-missing", parents=("customer:c-missing",)),
            row(
                "job",
                "j-1",
                target="native-j1",
                parents=("customer:c-missing", "location:l-missing"),
            ),
            row("appointment", "a-1", parents=("job:j-1",)),
        ),
        "1" * 64,
    )
    current = snapshot(
        "27",
        (
            row("customer", "c-1", target="native-changed"),
            row("customer", "c-2", target="native-c2"),
            row("customer", "c-3", target="native-c2", merged_into="c-2"),
            row("location", "l-2", parents=("customer:c-2",)),
            row(
                "job",
                "j-1",
                target="native-j1",
                parents=("customer:c-1", "location:l-missing"),
            ),
            row("appointment", "a-2", parents=("job:j-missing",), disposition="HELD"),
        ),
        "2" * 64,
    )
    result = reconcile_historical_population(previous, current)

    assert result.previous_counts == {
        "customer": 2,
        "location": 1,
        "job": 1,
        "appointment": 1,
    }
    assert result.current_counts == {
        "customer": 3,
        "location": 1,
        "job": 1,
        "appointment": 1,
    }
    assert "customer:c-missing" in result.missing_identities
    assert result.missing_locations == ("location:l-missing",)
    assert result.duplicate_customer_targets == (("native-c2", ("c-2", "c-3")),)
    assert result.merged_customers == (("c-3", "c-2"),)
    assert result.orphaned_jobs == ("job:j-1",)
    assert result.orphaned_appointments == ("appointment:a-2",)
    assert "customer:c-1" in result.target_identity_mismatches
    assert result.excluded_records == ("appointment:a-2",)
    assert result.provenance_differences == (
        "provenance_digest_changed",
        "acquired_at_changed",
    )
    assert result.mutation_authority == "none"


def test_duplicate_source_rows_are_reported_as_provenance_differences() -> None:
    duplicate = row("customer", "c-1")
    result = reconcile_historical_population(
        snapshot("25", (duplicate,), "1" * 64),
        snapshot("27", (duplicate, duplicate), "1" * 64),
    )
    assert "current_duplicate:customer:c-1" in result.provenance_differences


def test_invalid_snapshot_fails_closed() -> None:
    try:
        reconcile_historical_population(
            snapshot("25", (row("unknown", "x"),), "1" * 64),
            snapshot("27", (), "1" * 64),
        )
    except ValueError as error:
        assert "record identity" in str(error)
    else:
        raise AssertionError("invalid snapshot was accepted")


def test_digest_binds_snapshot_seals_record_digests_and_parents() -> None:
    records = (
        row("customer", "c-1"),
        row("location", "l-1", parents=("customer:c-1",)),
        row("job", "j-1", parents=("customer:c-1", "location:l-1")),
        row("appointment", "a-1", parents=("job:j-1",)),
    )
    baseline = reconcile_historical_population(
        snapshot("25", records, "1" * 64),
        snapshot("27", records, "2" * 64),
    )
    changed_seal = reconcile_historical_population(
        snapshot("25", records, "3" * 64),
        snapshot("27", records, "2" * 64),
    )
    changed_record = list(records)
    changed_record[3] = SnapshotRecord(
        "appointment",
        "a-1",
        None,
        ("job:j-1",),
        "b" * 64,
        "ADMITTED",
    )
    changed_digest = reconcile_historical_population(
        snapshot("25", records, "1" * 64),
        snapshot("27", tuple(changed_record), "2" * 64),
    )

    assert changed_seal.digest != baseline.digest
    assert changed_digest.digest != baseline.digest


def test_required_parent_lists_and_digests_fail_closed() -> None:
    customer = row("customer", "c-1")
    location = row("location", "l-1", parents=("customer:c-1",))
    invalid_rows = (
        row("job", "j-1"),
        row("appointment", "a-1"),
        SnapshotRecord("job", "j-2", None, ("customer:c-1", "location:l-1"), "z" * 64, "ADMITTED"),
    )
    for invalid in invalid_rows:
        try:
            reconcile_historical_population(
                snapshot("25", (customer, location), "1" * 64),
                snapshot("27", (customer, location, invalid), "2" * 64),
            )
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid record was accepted: {invalid.source_id}")


def test_job_customer_must_match_location_customer() -> None:
    records = (
        row("customer", "c-a"),
        row("customer", "c-b"),
        row("location", "l-1", parents=("customer:c-a",)),
        row("job", "j-1", parents=("customer:c-b", "location:l-1")),
    )
    try:
        reconcile_historical_population(
            snapshot("25", records[:-1], "1" * 64),
            snapshot("27", records, "2" * 64),
        )
    except ValueError as error:
        assert "customer parents conflict" in str(error)
    else:
        raise AssertionError("conflicting job parent was accepted")


def test_acquisition_times_are_bound_and_chronological() -> None:
    records = (row("customer", "c-1"),)
    baseline = reconcile_historical_population(
        PopulationSnapshot("old", "2026-11-25T00:00:00-05:00", "1" * 64, records),
        PopulationSnapshot("new", "2026-11-27T00:00:00-05:00", "2" * 64, records),
    )
    changed_time = reconcile_historical_population(
        PopulationSnapshot("old", "2026-11-24T23:59:59-05:00", "1" * 64, records),
        PopulationSnapshot("new", "2026-11-27T00:00:00-05:00", "2" * 64, records),
    )
    assert changed_time.digest != baseline.digest

    invalid_pairs = (
        ("not-a-time", "2026-11-27T00:00:00Z"),
        ("2026-11-25T00:00:00", "2026-11-27T00:00:00Z"),
        ("2026-11-27T00:00:00Z", "2026-11-27T00:00:00Z"),
        ("2026-11-28T00:00:00Z", "2026-11-27T00:00:00Z"),
    )
    for previous_time, current_time in invalid_pairs:
        try:
            reconcile_historical_population(
                PopulationSnapshot("old", previous_time, "1" * 64, records),
                PopulationSnapshot("new", current_time, "2" * 64, records),
            )
        except ValueError as error:
            assert "acquisition" in str(error)
        else:
            raise AssertionError(f"invalid chronology accepted: {previous_time}")


def test_conflicting_duplicate_targets_are_order_independent_and_held() -> None:
    previous = snapshot("25", (row("customer", "c-1", target="native-old"),), "1" * 64)
    first = row("customer", "c-1", target="native-a")
    second = row("customer", "c-1", target="native-b")
    forward = reconcile_historical_population(
        previous, snapshot("27", (first, second), "2" * 64)
    )
    reverse = reconcile_historical_population(
        previous, snapshot("27", (second, first), "2" * 64)
    )

    assert forward == reverse
    assert forward.conflicting_duplicate_identities == ("customer:c-1",)
    assert "current_conflict:customer:c-1" in forward.provenance_differences


def test_unsafe_merge_edges_are_separate_from_valid_merges() -> None:
    records = (
        row("customer", "a", merged_into="b"),
        row("customer", "b", merged_into="a"),
        row("customer", "self", merged_into="self"),
        row("customer", "missing", merged_into="absent"),
        row("customer", "conflict", merged_into="d"),
        row("customer", "conflict", merged_into="e"),
        row("customer", "d"),
        row("customer", "e"),
        row("customer", "valid", merged_into="d"),
    )
    result = reconcile_historical_population(
        snapshot("25", (), "1" * 64), snapshot("27", records, "2" * 64)
    )

    assert result.merged_customers == (("valid", "d"),)
    assert result.unsafe_customer_merges == (
        ("a", "b", "MERGE_CYCLE"),
        ("b", "a", "MERGE_CYCLE"),
        ("conflict", "d", "CONFLICTING_DESTINATION"),
        ("conflict", "e", "CONFLICTING_DESTINATION"),
        ("missing", "absent", "DESTINATION_MISSING"),
        ("self", "self", "SELF_MERGE"),
    )
    assert result.conflicting_duplicate_identities == ("customer:conflict",)


def test_merge_requires_an_unambiguous_terminal_successor() -> None:
    records = (
        row("customer", "cycle-inbound", merged_into="cycle-a"),
        row("customer", "cycle-a", merged_into="cycle-b"),
        row("customer", "cycle-b", merged_into="cycle-a"),
        row("customer", "missing-inbound", merged_into="missing-hop"),
        row("customer", "missing-hop", merged_into="absent"),
        row("customer", "conflict-inbound", merged_into="conflict-hop"),
        row("customer", "conflict-hop", merged_into="terminal-a"),
        row("customer", "conflict-hop", merged_into="terminal-b"),
        row("customer", "terminal-a"),
        row("customer", "terminal-b"),
        row("customer", "valid-inbound", merged_into="valid-hop"),
        row("customer", "valid-hop", merged_into="terminal-a"),
    )
    result = reconcile_historical_population(
        snapshot("25", (), "1" * 64), snapshot("27", records, "2" * 64)
    )

    assert ("valid-inbound", "valid-hop") in result.merged_customers
    assert ("valid-hop", "terminal-a") in result.merged_customers
    assert (
        "cycle-inbound",
        "cycle-a",
        "DOWNSTREAM_MERGE_CYCLE",
    ) in result.unsafe_customer_merges
    assert (
        "missing-inbound",
        "missing-hop",
        "DOWNSTREAM_DESTINATION_MISSING",
    ) in result.unsafe_customer_merges
    assert (
        "conflict-inbound",
        "conflict-hop",
        "DOWNSTREAM_CONFLICTING_DESTINATION",
    ) in result.unsafe_customer_merges


def test_merge_holds_conflicting_duplicate_identities_across_entire_path() -> None:
    conflicting_destination = (
        row("customer", "a", merged_into="b"),
        row("customer", "b", target="native-b-1"),
        row("customer", "b", target="native-b-2"),
    )
    conflicting_source = (
        row("customer", "a", merged_into="b"),
        row("customer", "a"),
        row("customer", "b"),
    )

    for records, expected in (
        (
            conflicting_destination,
            ("a", "b", "DOWNSTREAM_CONFLICTING_IDENTITY"),
        ),
        (conflicting_source, ("a", "b", "CONFLICTING_SOURCE_IDENTITY")),
    ):
        forward = reconcile_historical_population(
            snapshot("25", (), "1" * 64), snapshot("27", records, "2" * 64)
        )
        reverse = reconcile_historical_population(
            snapshot("25", (), "1" * 64),
            snapshot("27", tuple(reversed(records)), "2" * 64),
        )

        assert forward == reverse
        assert forward.merged_customers == ()
        assert expected in forward.unsafe_customer_merges


def test_merge_preserves_identical_duplicate_evidence() -> None:
    duplicate = row("customer", "a", merged_into="b")
    result = reconcile_historical_population(
        snapshot("25", (), "1" * 64),
        snapshot("27", (duplicate, duplicate, row("customer", "b")), "2" * 64),
    )

    assert result.merged_customers == (("a", "b"),)
    assert result.unsafe_customer_merges == ()
    assert result.conflicting_duplicate_identities == ()
