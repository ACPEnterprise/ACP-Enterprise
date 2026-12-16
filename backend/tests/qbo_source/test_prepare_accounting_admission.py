import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.scripts import (
    prepare_all_county_accounting_admission as admission,
)

MANIFEST_SHA = "a" * 64
EXPECTED_RECORDS = 20_748
EXPECTED_ARCHIVE_RECORDS = 20_702


def _configure_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    packet = SimpleNamespace(
        manifest_sha256=MANIFEST_SHA,
        manifest={
            "run_id": "run-1",
            "bounded_snapshot_sha256": "b" * 64,
            "snapshot": {
                "realm_id": "realm-1",
                "accounting_date_cutoff": "2026-11-19",
            },
        },
    )
    monkeypatch.setattr(admission, "latest_bounded_evidence", lambda _: packet)
    monkeypatch.setattr(
        admission,
        "load_bounded_envelopes",
        lambda _: (None,) * EXPECTED_RECORDS,
    )
    monkeypatch.setattr(
        admission,
        "validate_population_reconciliation",
        lambda *_args, **_kwargs: {},
    )


def _write_register(path: Path, discrepancies: list[object]) -> None:
    path.mkdir()
    register = {"discrepancies": discrepancies}
    (path / "reconciliation-register.json").write_text(
        json.dumps(register) + "\n",
        encoding="utf-8",
    )
    population = {
        "contract": "all-county-qbo-population-reconciliation/v1",
        "scope": {
            "company_id": "company-1",
            "source_run_id": "run-1",
            "realm_id": "realm-1",
            "accounting_date_cutoff": "2026-11-19",
            "source_manifest_sha256": MANIFEST_SHA,
            "bounded_snapshot_sha256": "b" * 64,
        },
        "family_counts": {},
        "records": [],
        "reconciliation_digest": "a" * 64,
    }
    (path / "population-reconciliation.json").write_bytes(
        admission._canonical(population)
    )
    population_sha = hashlib.sha256(admission._canonical(population)).hexdigest()
    register_sha = hashlib.sha256(admission._canonical(register)).hexdigest()
    custody = {
        "contract": "all-county-qbo-archive-custody/v1",
        "company_id": "company-1",
        "realm_id": "realm-1",
        "accounting_date_cutoff": "2026-11-19",
        "source_run_id": "run-1",
        "archive_record_count": EXPECTED_ARCHIVE_RECORDS,
        "population_reconciliation_sha256": population_sha,
        "reconciliation_register_sha256": register_sha,
    }
    (path / "archive-custody-manifest.json").write_bytes(
        admission._canonical(custody)
    )


def _output(path: Path) -> Path:
    path.mkdir(mode=0o700)
    return path


def _authority(path: Path) -> tuple[Path, str]:
    value: dict[str, object] = {
        "contract": "twelvehats.qbo-population-authority.v1",
        "state": "APPROVED",
        "authority_id": "all-county-qbo-population",
        "version": 1,
        "scope": {
            "company_id": "company-1",
            "realm_id": "realm-1",
            "source_run_id": "run-1",
            "accounting_date_cutoff": "2026-11-19",
            "currency": "USD",
            "accounting_basis": "accrual",
        },
        "source_authorities": {
            "source_manifest_sha256": MANIFEST_SHA,
            "bounded_snapshot_sha256": "b" * 64,
        },
        "populations": {
            "archive": EXPECTED_ARCHIVE_RECORDS,
            "bounded": EXPECTED_RECORDS,
            "bounded_only": EXPECTED_RECORDS - EXPECTED_ARCHIVE_RECORDS,
        },
        "financial_controls": {
            "invoice_open_balance": "500584.34",
            "balance_sheet_accounts_receivable": "399782.43",
            "ar_bridge": "100801.91",
            "provider_unapplied_amount": "87544.91",
            "unlinked_payment_count": 73,
            "unlinked_payment_total": "85414.91",
        },
        "approval": {
            "approved_by": "independent-test-reviewer",
            "approved_at": "2026-12-16T00:00:00Z",
        },
    }
    value["authority_digest"] = hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    authority_path = path / "population-authority.json"
    authority_path.write_text(json.dumps(value) + "\n", encoding="utf-8")
    return authority_path, str(value["authority_digest"])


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
    authority_path, authority_digest = _authority(tmp_path)

    with pytest.raises(ValueError, match="duplicate_reconciliation_discrepancy_id"):
        admission.build_package(
            evidence_root=tmp_path / "evidence",
            archive_root=archive,
            output_dir=_output(tmp_path / "output"),
            expected_manifest_sha256=MANIFEST_SHA,
            expected_company_id="company-1",
            population_authority_path=authority_path,
            expected_population_authority_digest=authority_digest,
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
    authority_path, authority_digest = _authority(tmp_path)

    receipt = admission.build_package(
        evidence_root=tmp_path / "evidence",
        archive_root=archive,
        output_dir=output,
        expected_manifest_sha256=MANIFEST_SHA,
        expected_company_id="company-1",
        population_authority_path=authority_path,
        expected_population_authority_digest=authority_digest,
    )

    source_value = json.loads((archive / "reconciliation-register.json").read_text())
    source_digest = hashlib.sha256(admission._canonical(source_value)).hexdigest()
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
