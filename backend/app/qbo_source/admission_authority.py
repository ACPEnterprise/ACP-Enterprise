"""Fail-closed authority for an exact protected QBO admission package."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .population_authority import (
    QboPopulationAuthority,
    QboPopulationAuthorityError,
    assert_population_scope,
    load_population_authority,
)


class QboAdmissionAuthorityError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class QboAdmissionAuthority:
    source_manifest_sha256: str
    bounded_snapshot_sha256: str
    admission_plan_sha256: str
    admission_plan_digest: str
    family_plan_digest: str
    accountant_register_sha256: str
    accountant_register_digest: str
    reconciliation_register_sha256: str
    archive_controls_sha256: str
    population_reconciliation_sha256: str
    archive_custody_manifest_sha256: str
    package_receipt_sha256: str
    source_record_count: int
    family_authorities: tuple[QboFamilyAuthority, ...]
    chart_currency: str | None
    accounting_basis: str
    # Empty only on isolated synthetic service fixtures that construct the
    # dataclass directly. Runtime authority is always loaded from the sealed
    # package and therefore carries all three exact values.
    population_authority_version: str = ""
    population_authority_digest: str = ""
    population_authority_sha256: str = ""


@dataclass(frozen=True, slots=True)
class QboFamilyAuthority:
    family: str
    source_count: int
    disposition: str
    integrity_rule: str
    readiness_state: str = "HOLD"
    native_application_authority: str = "none"


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _digest(value: object, *, newline: bool = False) -> str:
    payload = json.dumps(
        value, sort_keys=True, separators=(",", ":"), default=str
    ).encode()
    if newline:
        payload += b"\n"
    return _sha256(payload)


def _hex_digest(value: object, label: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise QboAdmissionAuthorityError(f"{label}_invalid")
    return value


def _read_object(path: Path) -> tuple[dict[str, object], str]:
    if path.is_symlink() or not path.is_file():
        raise QboAdmissionAuthorityError(f"package_artifact_invalid:{path.name}")
    payload = path.read_bytes()
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QboAdmissionAuthorityError(
            f"package_artifact_invalid:{path.name}"
        ) from error
    if not isinstance(value, dict):
        raise QboAdmissionAuthorityError(f"package_artifact_invalid:{path.name}")
    return value, _sha256(payload)


def _verify_embedded_digest(
    value: Mapping[str, object], field: str, *, newline: bool = False
) -> str:
    expected = _hex_digest(value.get(field), field)
    unsigned = dict(value)
    unsigned.pop(field, None)
    if _digest(unsigned, newline=newline) != expected:
        raise QboAdmissionAuthorityError(f"{field}_mismatch")
    return expected


def _verify_register(register: Mapping[str, object]) -> str:
    if register.get("contract") != "all-county-qbo-accountant-decision-register/v1":
        raise QboAdmissionAuthorityError("accountant_register_contract_invalid")
    if register.get("state") != "ACCOUNTANT_DECISIONS_REQUIRED":
        raise QboAdmissionAuthorityError("accountant_register_state_invalid")
    digest = _verify_embedded_digest(register, "register_digest")
    aggregate = register.get("aggregate_ar_bridge")
    payments = register.get("payment_decisions")
    if not isinstance(aggregate, Mapping) or not isinstance(payments, list):
        raise QboAdmissionAuthorityError("accountant_register_content_invalid")
    decisions = [aggregate, *payments]
    identities: set[str] = set()
    for decision in decisions:
        if not isinstance(decision, Mapping):
            raise QboAdmissionAuthorityError("accountant_decision_invalid")
        identity = decision.get("decision_id")
        if not isinstance(identity, str) or not identity or identity in identities:
            raise QboAdmissionAuthorityError("accountant_decision_identity_invalid")
        identities.add(identity)
        _verify_embedded_digest(decision, "decision_digest")
    if register.get("decision_count") != len(decisions):
        raise QboAdmissionAuthorityError("accountant_decision_count_mismatch")
    return digest


def _verify_plan(
    plan: Mapping[str, object],
) -> tuple[str, str, tuple[QboFamilyAuthority, ...]]:
    if plan.get("contract") != "all-county-qbo-accounting-admission-plan/v1":
        raise QboAdmissionAuthorityError("admission_plan_contract_invalid")
    if (
        plan.get("posting_authority") != "none"
        or plan.get("qbo_write_authority") != "none"
    ):
        raise QboAdmissionAuthorityError("admission_plan_authority_invalid")
    digest = _verify_embedded_digest(plan, "plan_digest", newline=True)
    family_digest = _hex_digest(plan.get("family_plan_digest"), "family_plan_digest")
    family_keys = [
        "contract",
        "source_record_count",
        "families",
        "safe_admission_definition",
        "posting_authority",
        "qbo_write_authority",
    ]
    family_keys.extend(
        key for key in ("chart_currency", "accounting_basis") if key in plan
    )
    family_plan = {key: plan.get(key) for key in family_keys}
    if _digest(family_plan) != family_digest:
        raise QboAdmissionAuthorityError("family_plan_digest_mismatch")
    chart_currency = plan.get("chart_currency")
    if chart_currency is not None and (
        not isinstance(chart_currency, str)
        or re.fullmatch(r"[A-Z]{3}", chart_currency) is None
    ):
        raise QboAdmissionAuthorityError("chart_currency_invalid")
    if "accounting_basis" in plan and plan.get("accounting_basis") != "accrual":
        raise QboAdmissionAuthorityError("accounting_basis_invalid")
    raw_families = plan.get("families")
    if not isinstance(raw_families, list):
        raise QboAdmissionAuthorityError("family_plan_content_invalid")
    families: list[QboFamilyAuthority] = []
    identities: set[str] = set()
    for value in raw_families:
        if not isinstance(value, Mapping):
            raise QboAdmissionAuthorityError("family_plan_content_invalid")
        family = value.get("family")
        source_count = value.get("source_count")
        disposition = value.get("disposition")
        integrity_rule = value.get("integrity_rule")
        readiness_state = value.get("readiness_state", "HOLD")
        native_application_authority = value.get(
            "native_application_authority", "none"
        )
        if (
            not isinstance(family, str)
            or not family
            or family in identities
            or not isinstance(source_count, int)
            or isinstance(source_count, bool)
            or source_count < 0
            or not isinstance(disposition, str)
            or not disposition
            or not isinstance(integrity_rule, str)
            or not integrity_rule
            or readiness_state != "HOLD"
            or native_application_authority != "none"
        ):
            raise QboAdmissionAuthorityError("family_plan_content_invalid")
        identities.add(family)
        families.append(
            QboFamilyAuthority(
                family=family,
                source_count=source_count,
                disposition=disposition,
                integrity_rule=integrity_rule,
                readiness_state="HOLD",
                native_application_authority="none",
            )
        )
    if sum(item.source_count for item in families) != plan.get("source_record_count"):
        raise QboAdmissionAuthorityError("family_plan_count_mismatch")
    return digest, family_digest, tuple(families)


def _verify_population(
    value: Mapping[str, object], *, expected_count: int, expected_archive_count: int
) -> None:
    if value.get("contract") != "all-county-qbo-population-reconciliation/v1":
        raise QboAdmissionAuthorityError("population_contract_invalid")
    _verify_embedded_digest(value, "reconciliation_digest")
    records = value.get("records")
    family_counts = value.get("family_counts")
    if not isinstance(records, list) or not isinstance(family_counts, Mapping):
        raise QboAdmissionAuthorityError("population_content_invalid")
    identities: set[tuple[str, str]] = set()
    observed: dict[str, int] = {}
    archive_count = 0
    archive_identities: set[str] = set()
    bounded_only_count = 0
    for row in records:
        if not isinstance(row, Mapping):
            raise QboAdmissionAuthorityError("population_record_invalid")
        family, provider_id = row.get("family"), row.get("provider_id")
        if not isinstance(family, str) or not isinstance(provider_id, str):
            raise QboAdmissionAuthorityError("population_record_invalid")
        identity = family, provider_id
        if identity in identities:
            raise QboAdmissionAuthorityError("population_identity_duplicate")
        identities.add(identity)
        observed[family] = observed.get(family, 0) + 1
        if row.get("disposition") == "MATCHED_ARCHIVE":
            if not isinstance(row.get("archive_identity"), str) or not row.get(
                "archive_identity"
            ):
                raise QboAdmissionAuthorityError("population_archive_identity_invalid")
            archive_identity = str(row["archive_identity"])
            if archive_identity in archive_identities:
                raise QboAdmissionAuthorityError(
                    "population_archive_identity_duplicate"
                )
            archive_identities.add(archive_identity)
            archive_count += 1
        elif row.get("disposition") == "BOUNDED_ONLY_EXPLAINED":
            if (
                not isinstance(row.get("reason"), str)
                or not str(row.get("reason")).strip()
            ):
                raise QboAdmissionAuthorityError("population_bounded_reason_invalid")
            bounded_only_count += 1
        else:
            raise QboAdmissionAuthorityError("population_disposition_invalid")
    try:
        declared = {str(key): int(count) for key, count in family_counts.items()}
    except (TypeError, ValueError) as error:
        raise QboAdmissionAuthorityError("population_family_counts_invalid") from error
    if (
        len(records) != expected_count
        or archive_count != expected_archive_count
        or bounded_only_count != expected_count - expected_archive_count
        or declared != observed
    ):
        raise QboAdmissionAuthorityError("population_count_mismatch")


def _verify_custody(
    value: Mapping[str, object],
    *,
    population_sha256: str,
    register_sha256: str,
    population_scope: Mapping[str, object],
    expected_archive_count: int,
) -> None:
    if value.get("contract") != "all-county-qbo-archive-custody/v1":
        raise QboAdmissionAuthorityError("archive_custody_contract_invalid")
    if (
        value.get("population_reconciliation_sha256") != population_sha256
        or value.get("reconciliation_register_sha256") != register_sha256
        or any(
            value.get(field) != population_scope.get(field)
            for field in (
                "company_id",
                "realm_id",
                "accounting_date_cutoff",
                "source_run_id",
            )
        )
        or value.get("archive_record_count") != expected_archive_count
    ):
        raise QboAdmissionAuthorityError("archive_custody_digest_mismatch")


def load_qbo_admission_authority(
    root: Path,
    *,
    expected_receipt_sha256: str,
    expected_source_manifest_sha256: str,
    expected_bounded_snapshot_sha256: str,
    expected_source_record_count: int | None = None,
    expected_archive_record_count: int | None = None,
) -> QboAdmissionAuthority:
    """Validate the complete package before any application-ledger mutation."""

    expected_receipt_sha256 = _hex_digest(
        expected_receipt_sha256, "expected_package_receipt_sha256"
    )
    expected_source_manifest_sha256 = _hex_digest(
        expected_source_manifest_sha256, "expected_source_manifest_sha256"
    )
    expected_bounded_snapshot_sha256 = _hex_digest(
        expected_bounded_snapshot_sha256, "expected_bounded_snapshot_sha256"
    )
    root = root.expanduser()
    if root.is_symlink() or not root.is_dir():
        raise QboAdmissionAuthorityError("admission_package_root_invalid")
    root = root.resolve()
    plan, plan_sha = _read_object(root / "accounting-admission-plan.json")
    register, register_sha = _read_object(root / "accountant-decision-register.json")
    receipt, receipt_sha = _read_object(
        root / "accounting-admission-package-receipt.json"
    )
    population, population_sha = _read_object(root / "population-reconciliation.json")
    custody, custody_sha = _read_object(root / "archive-custody-manifest.json")
    source_register, source_register_sha = _read_object(
        root / "source-reconciliation-register.json"
    )
    archive_controls, archive_controls_sha = _read_object(
        root / "archive-controls.json"
    )
    population_authority: QboPopulationAuthority | None = None
    population_authority_sha = "0" * 64
    authority_path = root / "population-authority.json"
    if authority_path.exists():
        population_authority_sha = _sha256(authority_path.read_bytes())
        try:
            population_authority = load_population_authority(
                authority_path,
                expected_digest=_hex_digest(
                    receipt.get("population_authority_digest"),
                    "population_authority_digest",
                ),
            )
        except QboPopulationAuthorityError as error:
            raise QboAdmissionAuthorityError(str(error)) from error
        if receipt.get("population_authority_sha256") != population_authority_sha:
            raise QboAdmissionAuthorityError("population_authority_sha256_mismatch")
        if (
            receipt.get("population_authority_version")
            != population_authority.population_version
        ):
            raise QboAdmissionAuthorityError("population_authority_version_mismatch")
        expected_source_record_count = population_authority.counts.bounded
        expected_archive_record_count = population_authority.counts.archive
    elif expected_source_record_count is None or expected_archive_record_count is None:
        # Runtime admission never guesses which source population is authorized.
        # Explicit counts remain accepted only for isolated legacy package tests.
        raise QboAdmissionAuthorityError("population_authority_artifact_required")
    if receipt_sha != expected_receipt_sha256:
        raise QboAdmissionAuthorityError("package_receipt_sha256_mismatch")
    if receipt.get("contract") != "all-county-accounting-admission-package-receipt/v1":
        raise QboAdmissionAuthorityError("package_receipt_contract_invalid")
    if receipt.get("state") != "DISPOSITION_PACKAGE_READY":
        raise QboAdmissionAuthorityError("package_receipt_state_invalid")
    if receipt.get("external_mutation") is not False:
        raise QboAdmissionAuthorityError("package_external_mutation_invalid")
    if receipt.get("qbo_write_authority") != "none":
        raise QboAdmissionAuthorityError("package_qbo_authority_invalid")
    plan_digest, family_digest, family_authorities = _verify_plan(plan)
    register_digest = _verify_register(register)
    _verify_population(
        population,
        expected_count=expected_source_record_count,
        expected_archive_count=expected_archive_record_count,
    )
    population_scope = population.get("scope")
    if not isinstance(population_scope, Mapping):
        raise QboAdmissionAuthorityError("population_scope_invalid")
    if population_authority is not None:
        try:
            assert_population_scope(
                population_authority,
                company_id=population_scope.get("company_id"),
                realm_id=population_scope.get("realm_id"),
                source_run_id=population_scope.get("source_run_id"),
                accounting_date_cutoff=population_scope.get(
                    "accounting_date_cutoff"
                ),
                source_manifest_sha256=population_scope.get(
                    "source_manifest_sha256"
                ),
                bounded_snapshot_sha256=population_scope.get(
                    "bounded_snapshot_sha256"
                ),
            )
        except QboPopulationAuthorityError as error:
            raise QboAdmissionAuthorityError(str(error)) from error
    _verify_custody(
        custody,
        population_sha256=population_sha,
        register_sha256=source_register_sha,
        population_scope=population_scope,
        expected_archive_count=expected_archive_record_count,
    )
    if any(
        plan.get(plan_field) != population_scope.get(scope_field)
        for plan_field, scope_field in (
            ("company_id", "company_id"),
            ("source_run_id", "source_run_id"),
            ("source_manifest_sha256", "source_manifest_sha256"),
            ("bounded_snapshot_sha256", "bounded_snapshot_sha256"),
        )
    ):
        raise QboAdmissionAuthorityError("plan_population_scope_mismatch")
    if archive_controls.get("contract") != "all-county-qbo-archive-controls/v1":
        raise QboAdmissionAuthorityError("archive_controls_contract_invalid")
    if any(
        archive_controls.get(field) != population_scope.get(field)
        for field in ("company_id", "realm_id", "accounting_date_cutoff")
    ):
        raise QboAdmissionAuthorityError("archive_controls_scope_mismatch")
    if not isinstance(source_register.get("discrepancies"), list):
        raise QboAdmissionAuthorityError("reconciliation_register_content_invalid")
    if population_authority is not None:
        controls = population_authority.controls
        d002 = archive_controls.get("D-002")
        d003 = archive_controls.get("D-003")
        if not isinstance(d002, Mapping) or not isinstance(d003, Mapping):
            raise QboAdmissionAuthorityError("archive_financial_controls_missing")
        if any(
            str(observed) != format(expected, "f")
            for observed, expected in (
                (d002.get("invoice_open_balance"), controls.invoice_open_balance),
                (
                    d002.get("balance_sheet_accounts_receivable"),
                    controls.balance_sheet_accounts_receivable,
                ),
                (d003.get("provider_unapplied_amount"), controls.provider_unapplied_amount),
            )
        ):
            raise QboAdmissionAuthorityError("archive_financial_controls_mismatch")
    exact: dict[str, object] = {
        "source_manifest_sha256": expected_source_manifest_sha256,
        "bounded_snapshot_sha256": expected_bounded_snapshot_sha256,
        "admission_plan_sha256": plan_sha,
        "admission_plan_digest": plan_digest,
        "family_plan_digest": family_digest,
        "accountant_register_sha256": register_sha,
        "accountant_register_digest": register_digest,
        "reconciliation_register_sha256": source_register_sha,
        "archive_controls_sha256": archive_controls_sha,
        "population_reconciliation_sha256": population_sha,
        "archive_custody_manifest_sha256": custody_sha,
    }
    if population_authority is not None:
        exact.update(
            {
                "population_authority_digest": (
                    population_authority.authority_digest
                ),
                "population_authority_sha256": population_authority_sha,
            }
        )
    for field, expected in exact.items():
        if field.endswith(("sha256", "digest")):
            expected = _hex_digest(expected, field)
        if plan.get(field) != expected and field in {
            "source_manifest_sha256",
            "bounded_snapshot_sha256",
            "accountant_register_digest",
            "reconciliation_register_sha256",
            "archive_controls_sha256",
            "population_reconciliation_sha256",
            "archive_custody_manifest_sha256",
            "population_authority_digest",
        }:
            raise QboAdmissionAuthorityError(f"plan_{field}_mismatch")
        if receipt.get(field) != expected:
            raise QboAdmissionAuthorityError(f"package_{field}_mismatch")
    count = receipt.get("source_record_count")
    if (
        not isinstance(count, int)
        or isinstance(count, bool)
        or count != expected_source_record_count
    ):
        raise QboAdmissionAuthorityError("package_source_record_count_invalid")
    if plan.get("source_record_count") != count:
        raise QboAdmissionAuthorityError("plan_source_record_count_mismatch")
    if receipt.get("accountant_decisions_required") != register.get("decision_count"):
        raise QboAdmissionAuthorityError("package_accountant_decision_count_mismatch")

    return QboAdmissionAuthority(
        source_manifest_sha256=expected_source_manifest_sha256,
        bounded_snapshot_sha256=expected_bounded_snapshot_sha256,
        admission_plan_sha256=plan_sha,
        admission_plan_digest=plan_digest,
        family_plan_digest=family_digest,
        accountant_register_sha256=register_sha,
        accountant_register_digest=register_digest,
        reconciliation_register_sha256=_hex_digest(
            plan.get("reconciliation_register_sha256"),
            "reconciliation_register_sha256",
        ),
        archive_controls_sha256=_hex_digest(
            plan.get("archive_controls_sha256"), "archive_controls_sha256"
        ),
        population_reconciliation_sha256=population_sha,
        archive_custody_manifest_sha256=custody_sha,
        package_receipt_sha256=receipt_sha,
        source_record_count=count,
        family_authorities=family_authorities,
        chart_currency=(
            str(plan["chart_currency"])
            if plan.get("chart_currency") is not None
            else None
        ),
        accounting_basis=str(plan.get("accounting_basis", "accrual")),
        population_authority_version=(
            population_authority.population_version
            if population_authority is not None
            else "legacy-explicit-test/v1"
        ),
        population_authority_digest=(
            population_authority.authority_digest
            if population_authority is not None
            else "0" * 64
        ),
        population_authority_sha256=population_authority_sha,
    )
