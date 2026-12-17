"""Build the protected-host All County accounting admission package."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

from app.qbo_source.accounting_admission_package import (
    build_accountant_register,
    build_family_admission_plan,
    validate_population_reconciliation,
)
from app.qbo_source.bounded_evidence import (
    latest_bounded_evidence,
    load_bounded_envelopes,
)
from app.qbo_source.population_authority import (
    assert_population_scope,
    load_population_authority,
)


def _read(path: Path) -> Mapping[str, object]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"source evidence must be a regular file: {path.name}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, Mapping):
        raise TypeError(f"expected JSON object: {path.name}")
    return value


def _discrepancy_index(discrepancies: list[object]) -> dict[str, Mapping[str, object]]:
    result: dict[str, Mapping[str, object]] = {}
    for item in discrepancies:
        if not isinstance(item, Mapping) or not isinstance(item.get("id"), str):
            continue
        identity = str(item["id"])
        if identity in result:
            raise ValueError(f"duplicate_reconciliation_discrepancy_id:{identity}")
        result[identity] = item
    return result


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{label} is missing")
    return value


def _decimal(value: object, label: str) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception as error:
        raise ValueError(f"{label} is invalid") from error


def _canonical(value: object) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str) + "\n"
    ).encode()


def _write_idempotent(path: Path, value: object) -> str:
    payload = _canonical(value)
    digest = hashlib.sha256(payload).hexdigest()
    if path.exists():
        if path.is_symlink() or path.read_bytes() != payload:
            raise ValueError(f"existing package artifact conflicts: {path.name}")
        return digest
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return digest


def build_package(
    *,
    evidence_root: Path,
    archive_root: Path,
    output_dir: Path,
    expected_manifest_sha256: str,
    expected_company_id: str,
    population_authority_path: Path,
    expected_population_authority_digest: str,
) -> dict[str, object]:
    population_authority = load_population_authority(
        population_authority_path,
        expected_digest=expected_population_authority_digest,
    )
    packet = latest_bounded_evidence(evidence_root)
    if packet is None:
        raise ValueError("corrected bounded QBO evidence is unavailable")
    if packet.manifest_sha256 != expected_manifest_sha256:
        raise ValueError("corrected QBO manifest digest mismatch")
    envelopes = load_bounded_envelopes(packet)
    if len(envelopes) != population_authority.counts.bounded:
        raise ValueError("corrected QBO record count mismatch")

    snapshot = _mapping(packet.manifest.get("snapshot"), "bounded snapshot identity")
    source_run_id = packet.manifest.get("run_id")
    realm_id = snapshot.get("realm_id")
    accounting_date_cutoff = snapshot.get("accounting_date_cutoff")
    bounded_snapshot_sha256 = packet.manifest.get("bounded_snapshot_sha256")
    if not all(
        isinstance(value, str) and value
        for value in (
            expected_company_id,
            source_run_id,
            realm_id,
            accounting_date_cutoff,
            bounded_snapshot_sha256,
        )
    ):
        raise ValueError("QBO population scope is incomplete")
    assert_population_scope(
        population_authority,
        company_id=expected_company_id,
        realm_id=realm_id,
        source_run_id=source_run_id,
        accounting_date_cutoff=accounting_date_cutoff,
        source_manifest_sha256=packet.manifest_sha256,
        bounded_snapshot_sha256=bounded_snapshot_sha256,
    )

    population_path = archive_root / "population-reconciliation.json"
    population = _read(population_path)
    population_sha256 = hashlib.sha256(_canonical(population)).hexdigest()
    population_scope = _mapping(population.get("scope"), "population scope")
    if population_scope.get("company_id") != expected_company_id:
        raise ValueError("qbo population company mismatch")
    validate_population_reconciliation(
        envelopes,
        population,
        source_run_id=source_run_id,
        realm_id=realm_id,
        accounting_date_cutoff=accounting_date_cutoff,
        source_manifest_sha256=packet.manifest_sha256,
        bounded_snapshot_sha256=bounded_snapshot_sha256,
        expected_archive_records=population_authority.counts.archive,
        expected_bounded_records=population_authority.counts.bounded,
    )

    reconciliation_register_path = archive_root / "reconciliation-register.json"
    register = _read(reconciliation_register_path)
    reconciliation_register_sha256 = hashlib.sha256(_canonical(register)).hexdigest()
    custody_path = archive_root / "archive-custody-manifest.json"
    custody = _read(custody_path)
    if custody.get("contract") != "all-county-qbo-archive-custody/v1":
        raise ValueError("qbo archive custody contract invalid")
    if any(
        custody.get(field) != expected
        for field, expected in {
            "company_id": expected_company_id,
            "realm_id": realm_id,
            "accounting_date_cutoff": accounting_date_cutoff,
            "source_run_id": source_run_id,
            "archive_record_count": population_authority.counts.archive,
            "population_reconciliation_sha256": population_sha256,
            "reconciliation_register_sha256": reconciliation_register_sha256,
        }.items()
    ):
        raise ValueError("qbo archive custody scope mismatch")
    custody_sha256 = hashlib.sha256(_canonical(custody)).hexdigest()
    discrepancies = register.get("discrepancies")
    if not isinstance(discrepancies, list):
        raise TypeError("reconciliation discrepancies are missing")
    by_id = _discrepancy_index(discrepancies)
    ar = _mapping(by_id.get("D-002"), "D-002 A/R bridge")
    unapplied = _mapping(by_id.get("D-003"), "D-003 unapplied payments")
    archive_controls = {
        "contract": "all-county-qbo-archive-controls/v1",
        "company_id": expected_company_id,
        "realm_id": realm_id,
        "accounting_date_cutoff": accounting_date_cutoff,
        "D-002": dict(ar),
        "D-003": dict(unapplied),
    }
    archive_controls_sha256 = hashlib.sha256(_canonical(archive_controls)).hexdigest()
    decision_register = build_accountant_register(
        envelopes,
        invoice_open_balance=_decimal(
            ar.get("invoice_open_balance"), "invoice open balance"
        ),
        balance_sheet_ar=_decimal(
            ar.get("balance_sheet_accounts_receivable"), "balance sheet A/R"
        ),
        provider_unapplied_amount=_decimal(
            unapplied.get("provider_unapplied_amount"), "provider unapplied amount"
        ),
        authority=population_authority,
    )
    plan = build_family_admission_plan(envelopes)
    family_plan_digest = str(plan.pop("plan_digest"))
    plan.update(
        {
            "family_plan_digest": family_plan_digest,
            "source_run_id": packet.manifest.get("run_id"),
            "company_id": expected_company_id,
            "source_manifest_sha256": packet.manifest_sha256,
            "bounded_snapshot_sha256": packet.manifest.get("bounded_snapshot_sha256"),
            "reconciliation_register_sha256": reconciliation_register_sha256,
            "archive_controls_sha256": archive_controls_sha256,
            "population_reconciliation_sha256": population_sha256,
            "archive_custody_manifest_sha256": custody_sha256,
            "accountant_register_digest": decision_register["register_digest"],
            "population_authority_version": population_authority.population_version,
            "population_authority_digest": population_authority.authority_digest,
            "execution": {
                "application_endpoint": (
                    "POST /api/v1/accounting/source-evidence/qbo/native-application"
                ),
                "required_permission": "company.accounting.reconcile",
                "required_environment": "authorized isolated accounting recovery copy",
                "replay_behavior": "idempotent by provider identity and source digest",
                "report_verification": [
                    "trial_balance_difference=0.00",
                    "balance_sheet_equation_difference=0.00",
                    "profit_and_loss_provider_difference=0.00",
                    "general_ledger_amount_difference=0.00",
                    "journal_export_difference=0.00",
                ],
            },
        }
    )
    plan["plan_digest"] = hashlib.sha256(_canonical(plan)).hexdigest()

    output_dir = output_dir.expanduser().resolve()
    if not output_dir.is_dir() or output_dir.is_symlink():
        raise ValueError("output directory must be an existing real directory")
    if stat.S_IMODE(output_dir.stat().st_mode) & 0o077:
        raise ValueError("output directory must be owner-only")
    plan_sha = _write_idempotent(output_dir / "accounting-admission-plan.json", plan)
    register_sha = _write_idempotent(
        output_dir / "accountant-decision-register.json", decision_register
    )
    package_population_sha = _write_idempotent(
        output_dir / "population-reconciliation.json", dict(population)
    )
    package_custody_sha = _write_idempotent(
        output_dir / "archive-custody-manifest.json", dict(custody)
    )
    package_reconciliation_sha = _write_idempotent(
        output_dir / "source-reconciliation-register.json", dict(register)
    )
    package_archive_controls_sha = _write_idempotent(
        output_dir / "archive-controls.json", archive_controls
    )
    population_authority_value = _read(population_authority_path)
    package_population_authority_sha = _write_idempotent(
        output_dir / "population-authority.json", population_authority_value
    )
    if package_population_sha != population_sha256 or package_custody_sha != custody_sha256:
        raise ValueError("QBO custody artifact canonical encoding mismatch")
    if (
        package_reconciliation_sha != reconciliation_register_sha256
        or package_archive_controls_sha != archive_controls_sha256
    ):
        raise ValueError("QBO source control artifact canonical encoding mismatch")
    receipt: dict[str, object] = {
        "contract": "all-county-accounting-admission-package-receipt/v1",
        # This package is safe to execute phase-by-phase; it does not prove
        # that native admission or source-to-native reconciliation occurred.
        "state": "DISPOSITION_PACKAGE_READY",
        "source_record_count": len(envelopes),
        "source_manifest_sha256": packet.manifest_sha256,
        "bounded_snapshot_sha256": packet.manifest.get("bounded_snapshot_sha256"),
        "reconciliation_register_sha256": reconciliation_register_sha256,
        "admission_plan_digest": plan["plan_digest"],
        "family_plan_digest": plan["family_plan_digest"],
        "admission_plan_sha256": plan_sha,
        "accountant_register_sha256": register_sha,
        "accountant_register_digest": decision_register["register_digest"],
        "archive_controls_sha256": plan["archive_controls_sha256"],
        "population_reconciliation_sha256": package_population_sha,
        "archive_custody_manifest_sha256": package_custody_sha,
        "population_authority_version": population_authority.population_version,
        "population_authority_digest": population_authority.authority_digest,
        "population_authority_sha256": package_population_authority_sha,
        "company_id": expected_company_id,
        "accountant_decisions_required": decision_register["decision_count"],
        "external_mutation": False,
        "qbo_write_authority": "none",
    }
    receipt_sha = _write_idempotent(
        output_dir / "accounting-admission-package-receipt.json", receipt
    )
    return {**receipt, "receipt_sha256": receipt_sha, "output": str(output_dir)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--expected-manifest-sha256", required=True)
    parser.add_argument("--expected-company-id", required=True)
    parser.add_argument("--population-authority", type=Path, required=True)
    parser.add_argument("--expected-population-authority-digest", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            build_package(
                evidence_root=args.evidence_root,
                archive_root=args.archive_root,
                output_dir=args.output_dir,
                expected_manifest_sha256=args.expected_manifest_sha256,
                expected_company_id=args.expected_company_id,
                population_authority_path=args.population_authority,
                expected_population_authority_digest=(
                    args.expected_population_authority_digest
                ),
            ),
            sort_keys=True,
            separators=(",", ":"),
        )
    )


if __name__ == "__main__":
    main()
