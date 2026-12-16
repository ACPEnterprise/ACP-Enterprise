import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from app.operational_migration.hcp_identity_recovery_packet import EXPECTED_SCHEMA_HEAD
from app.operational_migration.hcp_update_runtime_successor_command import (
    _cohorts,
    _runtime_authority_binding,
)


def _write_private_json(tmp_path: Path, value: object) -> Path:
    path = tmp_path / "cohorts.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    path.chmod(0o600)
    return path


def test_cohorts_loads_a_valid_record_list(tmp_path: Path) -> None:
    path = _write_private_json(
        tmp_path,
        {
            "contract": "hcp-update-runtime-cohorts/v1",
            "records": [
                {
                    "domain": "customer",
                    "source_id": "cus_1",
                    "cohort": "CURRENT_OPERATIONAL",
                }
            ],
        },
    )

    assert _cohorts(path) == {("customer", "cus_1"): "CURRENT_OPERATIONAL"}


@pytest.mark.parametrize("records", [None, {}, ["not-an-object"]])
def test_cohorts_rejects_non_record_collections(
    tmp_path: Path, records: object
) -> None:
    path = _write_private_json(
        tmp_path,
        {"contract": "hcp-update-runtime-cohorts/v1", "records": records},
    )

    with pytest.raises(ValueError, match="list of objects"):
        _cohorts(path)


def test_runtime_authority_binding_carries_exact_candidate_scope_and_source() -> None:
    company_id = UUID("00000000-0000-0000-0000-000000000001")
    branch_id = UUID("00000000-0000-0000-0000-000000000002")
    authority = SimpleNamespace(
        expected_repository_sha="1" * 40,
        expected_schema_head=EXPECTED_SCHEMA_HEAD,
        company_id=company_id,
        branch_id=branch_id,
        expected_base_source4_digest="2" * 64,
        overlay_manifest_digest="3" * 64,
    )
    manifest = SimpleNamespace(
        company_id=str(company_id),
        branch_id=str(branch_id),
        base_source4_digest="2" * 64,
        digest="3" * 64,
        acquired_at="2026-11-27T00:00:00Z",
    )

    result = _runtime_authority_binding(authority, manifest, "1" * 40)  # type: ignore[arg-type]

    assert result == {
        "acquisition_cutoff": "2026-11-27T00:00:00Z",
        "base_source4_digest": "2" * 64,
        "branch_id": str(branch_id),
        "candidate_sha": "1" * 40,
        "company_id": str(company_id),
        "overlay_manifest_digest": "3" * 64,
        "source_packet_digest": "3" * 64,
        "tenant_id": str(company_id),
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("expected_repository_sha", "9" * 40),
        ("company_id", UUID("00000000-0000-0000-0000-000000000009")),
        ("branch_id", UUID("00000000-0000-0000-0000-000000000009")),
        ("expected_base_source4_digest", "9" * 64),
        ("overlay_manifest_digest", "9" * 64),
        ("expected_schema_head", "h9j1l3n5p7r9"),
    ],
)
def test_runtime_authority_binding_rejects_authority_replay(
    field: str, value: object
) -> None:
    authority = SimpleNamespace(
        expected_repository_sha="1" * 40,
        expected_schema_head=EXPECTED_SCHEMA_HEAD,
        company_id=UUID("00000000-0000-0000-0000-000000000001"),
        branch_id=UUID("00000000-0000-0000-0000-000000000002"),
        expected_base_source4_digest="2" * 64,
        overlay_manifest_digest="3" * 64,
    )
    setattr(authority, field, value)
    manifest = SimpleNamespace(
        company_id="00000000-0000-0000-0000-000000000001",
        branch_id="00000000-0000-0000-0000-000000000002",
        base_source4_digest="2" * 64,
        digest="3" * 64,
        acquired_at="2026-11-27T00:00:00Z",
    )

    with pytest.raises(ValueError, match="authority mismatch"):
        _runtime_authority_binding(authority, manifest, "1" * 40)  # type: ignore[arg-type]
