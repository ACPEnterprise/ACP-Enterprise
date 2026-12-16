"""Non-destructive reconciliation of two HCP historical population snapshots."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime

DOMAINS = ("customer", "location", "job", "appointment")
EXCLUDED_DISPOSITIONS = frozenset({"EXCLUDED", "HELD", "QUARANTINED"})
HEX_DIGITS = frozenset("0123456789abcdef")


@dataclass(frozen=True, slots=True)
class SnapshotRecord:
    domain: str
    source_id: str
    target_id: str | None
    parent_source_keys: tuple[str, ...]
    source_digest: str
    admission_disposition: str
    merged_into_source_id: str | None = None


@dataclass(frozen=True, slots=True)
class PopulationSnapshot:
    snapshot_id: str
    acquired_at: str
    provenance_digest: str
    records: tuple[SnapshotRecord, ...]


@dataclass(frozen=True, slots=True)
class HistoricalPopulationReconciliation:
    previous_snapshot_id: str
    current_snapshot_id: str
    previous_counts: dict[str, int]
    current_counts: dict[str, int]
    missing_identities: tuple[str, ...]
    added_identities: tuple[str, ...]
    duplicate_customer_targets: tuple[tuple[str, tuple[str, ...]], ...]
    merged_customers: tuple[tuple[str, str], ...]
    unsafe_customer_merges: tuple[tuple[str, str, str], ...]
    conflicting_duplicate_identities: tuple[str, ...]
    missing_locations: tuple[str, ...]
    orphaned_jobs: tuple[str, ...]
    orphaned_appointments: tuple[str, ...]
    target_identity_mismatches: tuple[str, ...]
    excluded_records: tuple[str, ...]
    provenance_differences: tuple[str, ...]
    digest: str
    mutation_authority: str = "none"


def _validate(snapshot: PopulationSnapshot) -> None:
    if not snapshot.snapshot_id or not snapshot.acquired_at:
        raise ValueError("snapshot identity and acquisition time are required")
    if not _is_sha256(snapshot.provenance_digest):
        raise ValueError("snapshot provenance digest is invalid")
    _acquisition_time(snapshot.acquired_at)
    for row in snapshot.records:
        if row.domain not in DOMAINS or not row.source_id:
            raise ValueError("snapshot record identity is invalid")
        if not _is_sha256(row.source_digest):
            raise ValueError("snapshot record digest is invalid")
        if len(set(row.parent_source_keys)) != len(row.parent_source_keys):
            raise ValueError("snapshot record parents are duplicated")
        if any(not _valid_parent_key(parent) for parent in row.parent_source_keys):
            raise ValueError("snapshot record parent identity is invalid")
        _validate_required_parents(row)
    grouped: dict[str, list[SnapshotRecord]] = defaultdict(list)
    for row in snapshot.records:
        grouped[f"{row.domain}:{row.source_id}"].append(row)
    records_by_key = {
        key: min(rows, key=_record_sort_key) for key, rows in grouped.items()
    }
    _validate_relationship_graph(records_by_key)


def _is_sha256(value: str) -> bool:
    return len(value) == 64 and all(character in HEX_DIGITS for character in value)


def _valid_parent_key(value: str) -> bool:
    domain, separator, source_id = value.partition(":")
    return bool(separator and domain in DOMAINS and source_id.strip())


def _parents(row: SnapshotRecord, domain: str) -> tuple[str, ...]:
    prefix = f"{domain}:"
    return tuple(parent for parent in row.parent_source_keys if parent.startswith(prefix))


def _validate_required_parents(row: SnapshotRecord) -> None:
    required = {
        "customer": (),
        "location": ("customer",),
        "job": ("customer", "location"),
        "appointment": ("job",),
    }[row.domain]
    for domain in required:
        if len(_parents(row, domain)) != 1:
            raise ValueError(
                f"{row.domain} record requires exactly one {domain} parent"
            )


def _validate_relationship_graph(records: dict[str, SnapshotRecord]) -> None:
    for row in records.values():
        if row.domain == "job":
            customer_parent = _parents(row, "customer")[0]
            location = records.get(_parents(row, "location")[0])
            if location is not None and _parents(location, "customer")[0] != customer_parent:
                raise ValueError("job and location customer parents conflict")
        elif row.domain == "appointment":
            job = records.get(_parents(row, "job")[0])
            if job is None:
                continue
            for domain in ("customer", "location"):
                appointment_parents = _parents(row, domain)
                if appointment_parents and appointment_parents != _parents(job, domain):
                    raise ValueError(f"appointment and job {domain} parents conflict")


def _record_commitment(snapshot: PopulationSnapshot) -> str:
    records = [
        {
            "domain": row.domain,
            "source_id": row.source_id,
            "target_id": row.target_id,
            "parent_source_keys": sorted(row.parent_source_keys),
            "source_digest": row.source_digest,
            "admission_disposition": row.admission_disposition,
            "merged_into_source_id": row.merged_into_source_id,
        }
        for row in snapshot.records
    ]
    records.sort(
        key=lambda row: (
            str(row["domain"]),
            str(row["source_id"]),
            json.dumps(row, sort_keys=True, separators=(",", ":")),
        )
    )
    return hashlib.sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _acquisition_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("snapshot acquisition time is invalid") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("snapshot acquisition time must be timezone-aware")
    return parsed


def _record_sort_key(row: SnapshotRecord) -> str:
    return json.dumps(
        {
            "domain": row.domain,
            "source_id": row.source_id,
            "target_id": row.target_id,
            "parent_source_keys": sorted(row.parent_source_keys),
            "source_digest": row.source_digest,
            "admission_disposition": row.admission_disposition,
            "merged_into_source_id": row.merged_into_source_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _index(
    snapshot: PopulationSnapshot,
) -> tuple[dict[str, SnapshotRecord], tuple[str, ...], tuple[str, ...]]:
    grouped: dict[str, list[SnapshotRecord]] = defaultdict(list)
    for row in snapshot.records:
        grouped[f"{row.domain}:{row.source_id}"].append(row)
    duplicates = tuple(sorted(key for key, rows in grouped.items() if len(rows) > 1))
    conflicts = tuple(
        sorted(
            key
            for key, rows in grouped.items()
            if len({_record_sort_key(row) for row in rows}) > 1
        )
    )
    # Canonical selection is used only to keep the aggregate report deterministic;
    # every conflicting identity remains explicitly held in ``conflicts``.
    return (
        {key: min(rows, key=_record_sort_key) for key, rows in grouped.items()},
        duplicates,
        conflicts,
    )


def _customer_merges(
    rows: tuple[SnapshotRecord, ...],
    *,
    conflicting_customer_ids: set[str],
) -> tuple[tuple[tuple[str, str], ...], tuple[tuple[str, str, str], ...]]:
    customer_ids = {row.source_id for row in rows if row.domain == "customer"}
    destinations: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        if row.domain == "customer" and row.merged_into_source_id:
            destinations[row.source_id].add(row.merged_into_source_id)

    cycle_nodes: set[str] = set()
    for start in destinations:
        path: list[str] = []
        positions: dict[str, int] = {}
        current = start
        while len(destinations.get(current, ())) == 1:
            if current in positions:
                cycle_nodes.update(path[positions[current] :])
                break
            positions[current] = len(path)
            path.append(current)
            current = next(iter(destinations[current]))

    valid: list[tuple[str, str]] = []
    unsafe: list[tuple[str, str, str]] = []
    for source_id, target_ids in sorted(destinations.items()):
        for target_id in sorted(target_ids):
            if len(target_ids) > 1:
                reason = "CONFLICTING_DESTINATION"
            elif source_id in conflicting_customer_ids:
                reason = "CONFLICTING_SOURCE_IDENTITY"
            elif source_id == target_id:
                reason = "SELF_MERGE"
            elif source_id in cycle_nodes:
                reason = "MERGE_CYCLE"
            elif target_id not in customer_ids:
                reason = "DESTINATION_MISSING"
            else:
                downstream = target_id
                reason = ""
                visited = {source_id}
                while True:
                    if downstream not in customer_ids:
                        reason = "DOWNSTREAM_DESTINATION_MISSING"
                        break
                    if downstream in visited or downstream in cycle_nodes:
                        reason = "DOWNSTREAM_MERGE_CYCLE"
                        break
                    visited.add(downstream)
                    downstream_targets = destinations.get(downstream, set())
                    if len(downstream_targets) > 1:
                        reason = "DOWNSTREAM_CONFLICTING_DESTINATION"
                        break
                    if downstream in conflicting_customer_ids:
                        reason = "DOWNSTREAM_CONFLICTING_IDENTITY"
                        break
                    if not downstream_targets:
                        valid.append((source_id, target_id))
                        break
                    downstream = next(iter(downstream_targets))
                if not reason:
                    continue
            unsafe.append((source_id, target_id, reason))
    return tuple(valid), tuple(unsafe)


def reconcile_historical_population(
    previous: PopulationSnapshot, current: PopulationSnapshot
) -> HistoricalPopulationReconciliation:
    _validate(previous)
    _validate(current)
    previous_time = _acquisition_time(previous.acquired_at)
    current_time = _acquisition_time(current.acquired_at)
    if previous_time >= current_time:
        raise ValueError("snapshot acquisition chronology is invalid")
    previous_index, previous_duplicates, previous_conflicts = _index(previous)
    current_index, current_duplicates, current_conflicts = _index(current)

    previous_keys = set(previous_index)
    current_keys = set(current_index)
    missing = tuple(sorted(previous_keys - current_keys))
    added = tuple(sorted(current_keys - previous_keys))

    customer_targets: dict[str, set[str]] = defaultdict(set)
    for row in current.records:
        if row.domain != "customer":
            continue
        if row.target_id:
            customer_targets[row.target_id].add(row.source_id)
    current_customer_conflicts = {
        key.removeprefix("customer:")
        for key in current_conflicts
        if key.startswith("customer:")
    }
    merged, unsafe_merges = _customer_merges(
        current.records,
        conflicting_customer_ids=current_customer_conflicts,
    )
    duplicate_targets = tuple(
        sorted(
            (target, tuple(sorted(source_ids)))
            for target, source_ids in customer_targets.items()
            if len(source_ids) > 1
        )
    )

    target_mismatches = tuple(
        sorted(
            key
            for key in previous_keys & current_keys
            if previous_index[key].target_id != current_index[key].target_id
        )
    )
    referenced_missing_locations = {
        parent
        for row in current.records
        for parent in row.parent_source_keys
        if parent.startswith("location:") and parent not in current_keys
    }
    missing_locations = tuple(
        sorted(
            {key for key in missing if key.startswith("location:")}
            | referenced_missing_locations
        )
    )
    current_customers = {key for key in current_keys if key.startswith("customer:")}
    current_locations = {key for key in current_keys if key.startswith("location:")}
    current_jobs = {key for key in current_keys if key.startswith("job:")}
    orphaned_jobs = tuple(
        sorted(
            f"job:{row.source_id}"
            for row in current.records
            if row.domain == "job"
            and any(
                (parent.startswith("location:") and parent not in current_locations)
                or (parent.startswith("customer:") and parent not in current_customers)
                for parent in row.parent_source_keys
            )
        )
    )
    orphaned_appointments = tuple(
        sorted(
            f"appointment:{row.source_id}"
            for row in current.records
            if row.domain == "appointment"
            and any(
                parent.startswith("job:") and parent not in current_jobs
                for parent in row.parent_source_keys
            )
        )
    )
    excluded = tuple(
        sorted(
            f"{row.domain}:{row.source_id}"
            for row in current.records
            if row.admission_disposition in EXCLUDED_DISPOSITIONS
        )
    )
    provenance = []
    if previous.provenance_digest != current.provenance_digest:
        provenance.append("provenance_digest_changed")
    if previous.acquired_at != current.acquired_at:
        provenance.append("acquired_at_changed")
    provenance.extend(f"previous_duplicate:{key}" for key in previous_duplicates)
    provenance.extend(f"current_duplicate:{key}" for key in current_duplicates)
    provenance.extend(f"previous_conflict:{key}" for key in previous_conflicts)
    provenance.extend(f"current_conflict:{key}" for key in current_conflicts)
    conflicting_duplicates = tuple(
        sorted(set(previous_conflicts) | set(current_conflicts))
    )

    previous_counts = dict(Counter(row.domain for row in previous.records))
    current_counts = dict(Counter(row.domain for row in current.records))
    evidence = {
        "previous_snapshot_id": previous.snapshot_id,
        "current_snapshot_id": current.snapshot_id,
        "previous_acquired_at": previous.acquired_at,
        "current_acquired_at": current.acquired_at,
        "previous_provenance_digest": previous.provenance_digest,
        "current_provenance_digest": current.provenance_digest,
        "previous_record_commitment": _record_commitment(previous),
        "current_record_commitment": _record_commitment(current),
        "previous_counts": previous_counts,
        "current_counts": current_counts,
        "missing_identities": missing,
        "added_identities": added,
        "duplicate_customer_targets": duplicate_targets,
        "merged_customers": merged,
        "unsafe_customer_merges": unsafe_merges,
        "conflicting_duplicate_identities": conflicting_duplicates,
        "missing_locations": missing_locations,
        "orphaned_jobs": orphaned_jobs,
        "orphaned_appointments": orphaned_appointments,
        "target_identity_mismatches": target_mismatches,
        "excluded_records": excluded,
        "provenance_differences": provenance,
    }
    digest = hashlib.sha256(
        json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return HistoricalPopulationReconciliation(
        previous.snapshot_id,
        current.snapshot_id,
        previous_counts,
        current_counts,
        missing,
        added,
        duplicate_targets,
        merged,
        unsafe_merges,
        conflicting_duplicates,
        missing_locations,
        orphaned_jobs,
        orphaned_appointments,
        target_mismatches,
        excluded,
        tuple(provenance),
        digest,
    )
