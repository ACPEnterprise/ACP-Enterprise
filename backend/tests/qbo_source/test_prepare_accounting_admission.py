import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.scripts import (
    prepare_all_county_accounting_admission as admission,
)

MANIFEST_SHA = "a" * 64


def _configure_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    packet = SimpleNamespace(
        manifest_sha256=MANIFEST_SHA,
        manifest={"run_id": "run-1", "bounded_snapshot_sha256": "b" * 64},
    )
    monkeypatch.setattr(admission, "latest_bounded_evidence", lambda _: packet)
    monkeypatch.setattr(
        admission,
        "load_bounded_envelopes",
        lambda _: (None,) * admission.EXPECTED_RECORDS,
    )


def _write_register(path: Path, discrepancies: list[object]) -> None:
    path.mkdir()
    (path / "reconciliation-register.json").write_text(
        json.dumps({"discrepancies": discrepancies}) + "\n",
        encoding="utf-8",
    )


def _output(path: Path) -> Path:
    path.mkdir(mode=0o700)
    return path


@pytest.mark.parametrize(
    "discrepancies",
    [
        [{"id": "D-002"}, {"id": "D-002"}, {"id": "D-003"}],
        [{"id": "D-003"}, {"id": "D-002"}, {"id": "D-003"}],
    ],
)
def test_package_rejects_duplicate_required_discrepancy_ids_regardless_of_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    discrepancies: list[object],
) -> None:
    _configure_sources(monkeypatch)
    archive = tmp_path / "archive"
    _write_register(archive, discrepancies)

    with pytest.raises(ValueError, match="duplicate_reconciliation_discrepancy_id"):
        admission.build_package(
            evidence_root=tmp_path / "evidence",
            archive_root=archive,
            output_dir=_output(tmp_path / "output"),
            expected_manifest_sha256=MANIFEST_SHA,
        )


def test_package_binds_reconciliation_register_and_complete_plan(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _configure_sources(monkeypatch)
    monkeypatch.setattr(
        admission,
        "build_accountant_register",
        lambda *_args, **_kwargs: {
            "register_digest": "c" * 64,
            "decision_count": 74,
        },
    )
    monkeypatch.setattr(
        admission,
        "build_family_admission_plan",
        lambda _envelopes: {
            "contract": "all-county-qbo-accounting-admission-plan/v1",
            "families": [],
            "plan_digest": "d" * 64,
        },
    )
    archive = tmp_path / "archive"
    _write_register(
        archive,
        [
            {
                "id": "D-002",
                "invoice_open_balance": "500584.34",
                "balance_sheet_accounts_receivable": "399782.43",
            },
            {"id": "D-003", "provider_unapplied_amount": "87544.91"},
        ],
    )
    output = _output(tmp_path / "output")

    receipt = admission.build_package(
        evidence_root=tmp_path / "evidence",
        archive_root=archive,
        output_dir=output,
        expected_manifest_sha256=MANIFEST_SHA,
    )

    source_bytes = (archive / "reconciliation-register.json").read_bytes()
    source_digest = hashlib.sha256(source_bytes).hexdigest()
    plan = json.loads((output / "accounting-admission-plan.json").read_text())
    plan_digest = plan.pop("plan_digest")
    assert plan["family_plan_digest"] == "d" * 64
    assert plan["bounded_snapshot_sha256"] == "b" * 64
    assert len(plan["archive_controls_sha256"]) == 64
    assert plan["reconciliation_register_sha256"] == source_digest
    assert receipt["reconciliation_register_sha256"] == source_digest
    assert receipt["bounded_snapshot_sha256"] == "b" * 64
    assert receipt["family_plan_digest"] == "d" * 64
    assert receipt["accountant_register_digest"] == "c" * 64
    assert receipt["archive_controls_sha256"] == plan["archive_controls_sha256"]
    assert plan_digest == hashlib.sha256(admission._canonical(plan)).hexdigest()
    assert receipt["admission_plan_digest"] == plan_digest
