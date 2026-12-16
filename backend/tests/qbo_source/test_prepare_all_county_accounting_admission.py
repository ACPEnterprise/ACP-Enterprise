from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.qbo_source.admission_authority import load_qbo_admission_authority

from scripts import prepare_all_county_accounting_admission as command


def _discrepancy(identity: str, *, conflict: bool = False) -> dict[str, object]:
    if identity == "D-002":
        return {
            "id": identity,
            "invoice_open_balance": "0.00" if conflict else "500584.34",
            "balance_sheet_accounts_receivable": "399782.43",
        }
    return {
        "id": identity,
        "provider_unapplied_amount": "0.00" if conflict else "87544.91",
    }


def _roots(tmp_path: Path, discrepancies: list[dict[str, object]]) -> tuple[Path, Path]:
    archive = tmp_path / "archive"
    output = tmp_path / "output"
    archive.mkdir()
    output.mkdir(mode=0o700)
    (archive / "reconciliation-register.json").write_text(
        json.dumps({"discrepancies": discrepancies}), encoding="utf-8"
    )
    return archive, output


def _patch_source(monkeypatch: pytest.MonkeyPatch) -> None:
    packet = SimpleNamespace(
        manifest_sha256="a" * 64,
        manifest={"run_id": "run-1", "bounded_snapshot_sha256": "b" * 64},
    )
    monkeypatch.setattr(command, "latest_bounded_evidence", lambda _root: packet)
    monkeypatch.setattr(
        command, "load_bounded_envelopes", lambda _packet: (("e", object()),)
    )
    monkeypatch.setattr(command, "EXPECTED_RECORDS", 1)
    aggregate: dict[str, object] = {
        "decision_id": "QBO-AR-BRIDGE-2026-11-19",
        "family": "accounts_receivable_control",
    }
    aggregate["decision_digest"] = hashlib.sha256(
        json.dumps(aggregate, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    register: dict[str, object] = {
        "contract": "all-county-qbo-accountant-decision-register/v1",
        "state": "ACCOUNTANT_DECISIONS_REQUIRED",
        "aggregate_ar_bridge": aggregate,
        "payment_decisions": [],
        "decision_count": 1,
    }
    register["register_digest"] = hashlib.sha256(
        json.dumps(register, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    monkeypatch.setattr(
        command, "build_accountant_register", lambda *_args, **_kwargs: register
    )
    monkeypatch.setattr(
        command,
        "build_family_admission_plan",
        lambda _envelopes: {
            "contract": "all-county-qbo-accounting-admission-plan/v1",
            "source_record_count": 1,
            "families": [],
            "safe_admission_definition": "exact",
            "posting_authority": "none",
            "qbo_write_authority": "none",
            "plan_digest": "stale-base-only-digest",
        },
    )


@pytest.mark.parametrize("identity", ["D-002", "D-003"])
@pytest.mark.parametrize("conflict_first", [True, False])
def test_rejects_duplicate_required_discrepancy_regardless_of_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    identity: str,
    conflict_first: bool,
) -> None:
    _patch_source(monkeypatch)
    duplicate = [
        _discrepancy(identity, conflict=conflict_first),
        _discrepancy(identity, conflict=not conflict_first),
    ]
    other = _discrepancy("D-003" if identity == "D-002" else "D-002")
    archive, output = _roots(tmp_path, [duplicate[0], other, duplicate[1]])

    with pytest.raises(
        ValueError, match="duplicate required reconciliation discrepancies"
    ):
        command.build_package(
            evidence_root=tmp_path / "evidence",
            archive_root=archive,
            output_dir=output,
            expected_manifest_sha256="a" * 64,
        )


def test_rejects_identical_duplicate_required_discrepancy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_source(monkeypatch)
    ar = _discrepancy("D-002")
    archive, output = _roots(tmp_path, [ar, dict(ar), _discrepancy("D-003")])

    with pytest.raises(ValueError, match="D-002"):
        command.build_package(
            evidence_root=tmp_path / "evidence",
            archive_root=archive,
            output_dir=output,
            expected_manifest_sha256="a" * 64,
        )


def test_plan_digest_binds_source_archive_register_and_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_source(monkeypatch)
    archive, output = _roots(tmp_path, [_discrepancy("D-002"), _discrepancy("D-003")])

    first = command.build_package(
        evidence_root=tmp_path / "evidence",
        archive_root=archive,
        output_dir=output,
        expected_manifest_sha256="a" * 64,
    )
    plan = json.loads((output / "accounting-admission-plan.json").read_text())
    digest = plan.pop("plan_digest")

    assert digest == command._digest(plan)
    assert plan["source_manifest_sha256"] == "a" * 64
    assert plan["bounded_snapshot_sha256"] == "b" * 64
    assert plan["reconciliation_register_sha256"]
    assert plan["archive_controls_sha256"]
    assert plan["family_plan_digest"] == command._compact_digest(
        {
            key: plan.get(key)
            for key in (
                "contract",
                "source_record_count",
                "families",
                "safe_admission_definition",
                "posting_authority",
                "qbo_write_authority",
            )
        }
    )
    assert plan["execution"]["required_permission"] == "company.accounting.reconcile"
    assert first["admission_plan_digest"] == digest
    assert first["family_plan_digest"] == plan["family_plan_digest"]
    assert first["accountant_register_digest"] == plan["accountant_register_digest"]
    assert first["reconciliation_register_sha256"] == plan[
        "reconciliation_register_sha256"
    ]
    assert first["archive_controls_sha256"] == plan["archive_controls_sha256"]
    assert (
        command.build_package(
            evidence_root=tmp_path / "evidence",
            archive_root=archive,
            output_dir=output,
            expected_manifest_sha256="a" * 64,
        )
        == first
    )
    authority = load_qbo_admission_authority(
        output,
        expected_receipt_sha256=str(first["receipt_sha256"]),
        expected_source_manifest_sha256="a" * 64,
        expected_bounded_snapshot_sha256="b" * 64,
    )
    assert authority.package_receipt_sha256 == first["receipt_sha256"]
    assert authority.family_plan_digest == plan["family_plan_digest"]


def test_family_plan_digest_matches_compatibility_authority_compact_bytes() -> None:
    family_plan = {
        "contract": "all-county-qbo-accounting-admission-plan/v1",
        "source_record_count": 20_748,
        "families": [],
        "safe_admission_definition": "exact",
        "posting_authority": "none",
        "qbo_write_authority": "none",
    }
    compact = json.dumps(
        family_plan, sort_keys=True, separators=(",", ":")
    ).encode()

    assert command._compact_digest(family_plan) == (
        "5e2ac9aaf176e2d92fc60edf1db159d0123d7a7bf770071bc8451c063b480560"
    )
    assert command._compact_digest(family_plan) == hashlib.sha256(compact).hexdigest()
    assert command._compact_digest(family_plan) != hashlib.sha256(
        compact + b"\n"
    ).hexdigest()
