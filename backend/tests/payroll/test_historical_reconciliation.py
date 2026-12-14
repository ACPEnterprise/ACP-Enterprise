"""Fictional representative qualification for historical payroll reconciliation."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from app.payroll.historical_reconciliation import (
    AccountingPeriodEvidence,
    EmployeeIdentityCandidate,
    OpeningAuthorityError,
    OpeningYtdEvidence,
    SourcePayrollRow,
    detect_duplicates,
    match_employee_identity,
    reconcile_period,
    reconcile_source_to_accounting,
    verify_opening_authority,
)

FIXTURE = (
    Path(__file__).parents[1]
    / "fixtures"
    / "payroll"
    / "historical_reconciliation_representative.json"
)
PERIOD = (date(2026, 11, 28), date(2026, 12, 4), date(2026, 12, 11))


def _fixture() -> tuple[
    list[EmployeeIdentityCandidate], list[SourcePayrollRow], AccountingPeriodEvidence
]:
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    employees = [EmployeeIdentityCandidate(**item) for item in raw["employees"]]
    rows = [
        SourcePayrollRow(
            source_system=item["source_system"],
            source_record_id=item["source_record_id"],
            source_employee_reference=item["source_employee_reference"],
            employee_name=item["employee_name"],
            employee_number=item["employee_number"],
            email=item["email"],
            phone=item["phone"],
            period_start=date.fromisoformat(raw["period"]["period_start"]),
            period_end=date.fromisoformat(raw["period"]["period_end"]),
            pay_date=date.fromisoformat(raw["period"]["pay_date"]),
            check_number=item["check_number"],
            gross=Decimal(item["gross"]),
            net=Decimal(item["net"]),
            employee_taxes=Decimal(item["employee_taxes"]),
            deductions=Decimal(item["deductions"]),
            employer_taxes=Decimal(item["employer_taxes"]),
            taxable_wages={
                key: Decimal(value) for key, value in item["taxable_wages"].items()
            },
        )
        for item in raw["rows"]
    ]
    accounting = AccountingPeriodEvidence(
        accounting_record_id=raw["accounting"]["accounting_record_id"],
        period_key=PERIOD,
        gross=Decimal(raw["accounting"]["gross"]),
        net=Decimal(raw["accounting"]["net"]),
        employee_taxes=Decimal(raw["accounting"]["employee_taxes"]),
        deductions=Decimal(raw["accounting"]["deductions"]),
        employer_taxes=Decimal(raw["accounting"]["employer_taxes"]),
    )
    return employees, rows, accounting


def test_fictional_period_reconciles_source_to_accounting_without_writes() -> None:
    employees, rows, accounting = _fixture()
    result = reconcile_period(rows, employees, accounting=(accounting,))

    assert result.exceptions == ()
    assert result.ready_for_opening_authority is True
    assert result.source_totals.gross.value == Decimal("2000.00")
    assert result.source_totals.net.value == Decimal("1570.00")
    assert result.source_totals.taxable_wages["federal"].value == Decimal("2000.00")
    assert all(item.state == "MATCHED" for item in result.accounting_findings)
    assert [item.state for item in result.duplicate_decisions] == ["UNIQUE", "UNIQUE"]


def test_identity_matching_requires_strong_identifier_and_preserves_exceptions() -> (
    None
):
    employees, rows, _ = _fixture()
    name_only = SourcePayrollRow(
        **{**rows[0].__dict__, "employee_number": None, "email": None, "phone": None}
    )
    unmatched = SourcePayrollRow(
        **{
            **rows[0].__dict__,
            "employee_name": "Unknown Example",
            "employee_number": None,
            "email": None,
            "phone": None,
        }
    )

    assert match_employee_identity(name_only, employees).state == "NAME_ONLY_REVIEW"
    unresolved = match_employee_identity(unmatched, employees)
    assert unresolved.state == "UNMATCHED"
    assert unresolved.exception_code == "IDENTITY_UNMATCHED"


def test_duplicate_detection_distinguishes_replay_from_conflicting_source_reuse() -> (
    None
):
    employees, rows, _ = _fixture()
    matches = [
        match_employee_identity(row, employees, row_index=index)
        for index, row in enumerate(rows)
    ]
    replay = SourcePayrollRow(**rows[0].__dict__)
    conflict = SourcePayrollRow(**{**rows[0].__dict__, "gross": Decimal("1250.00")})

    decisions = detect_duplicates(
        [rows[0], replay, conflict], [matches[0], matches[0], matches[0]]
    )
    assert [item.state for item in decisions] == ["UNIQUE", "DUPLICATE", "CONFLICT"]
    assert decisions[1].exception_code == "DUPLICATE_SOURCE_ROW"
    assert decisions[2].exception_code == "DUPLICATE_KEY_CONFLICT"


def test_unknown_totals_and_accounting_values_never_become_zero() -> None:
    employees, rows, _ = _fixture()
    unknown = SourcePayrollRow(**{**rows[1].__dict__, "employer_taxes": None})
    totals = reconcile_period([rows[0], unknown], employees).source_totals
    assert totals.employer_taxes.value is None
    assert totals.employer_taxes.unknown_count == 1

    accounting = AccountingPeriodEvidence(
        accounting_record_id="fictional-journal-unknown",
        period_key=PERIOD,
        gross=Decimal("2000.00"),
        employee_taxes=Decimal("330.00"),
        deductions=Decimal("100.00"),
        employer_taxes=None,
        net=Decimal("1570.00"),
    )
    findings = reconcile_source_to_accounting(totals, (accounting,))
    employer = next(item for item in findings if item.category == "employer_taxes")
    assert employer.state == "UNKNOWN"
    assert employer.difference is None


def test_opening_authority_requires_digest_certification_and_all_components() -> None:
    values = {
        key: Decimal("100.00")
        for key in (
            "gross_ytd",
            "federal_taxable_wages_ytd",
            "federal_withholding_ytd",
            "social_security_wages_ytd",
            "social_security_tax_ytd",
            "medicare_wages_ytd",
            "medicare_tax_ytd",
            "state_local_taxable_wages_ytd",
            "state_local_withholding_ytd",
            "deductions_ytd",
            "employer_taxes_ytd",
            "net_ytd",
        )
    }
    evidence = OpeningYtdEvidence.create(
        employee_id="fictional-employee-001",
        effective_date=date(2026, 11, 27),
        values=values,
        source_reference="fictional-register-cutoff-2026-11-27",
        accountant_certification_reference="fictional-review-001",
    )
    verified = verify_opening_authority(evidence, payroll_period_start=PERIOD[0])
    assert verified.authority_digest == evidence.evidence_digest
    assert verified.values["gross_ytd"] == Decimal("100.00")

    tampered = OpeningYtdEvidence(
        evidence.employee_id,
        evidence.effective_date,
        {**evidence.values, "gross_ytd": Decimal("101.00")},
        evidence.source_reference,
        evidence.accountant_certification_reference,
        evidence.evidence_digest,
    )
    with pytest.raises(OpeningAuthorityError, match="digest conflicts"):
        verify_opening_authority(tampered, payroll_period_start=PERIOD[0])

    incomplete = OpeningYtdEvidence.create(
        employee_id="fictional-employee-001",
        effective_date=date(2026, 11, 27),
        values={"gross_ytd": Decimal("100.00")},
        source_reference="fictional-register-cutoff-2026-11-27",
        accountant_certification_reference="fictional-review-001",
    )
    with pytest.raises(OpeningAuthorityError, match="unknown components"):
        verify_opening_authority(incomplete, payroll_period_start=PERIOD[0])


def test_period_reconciliation_holds_identity_and_accounting_exceptions() -> None:
    employees, rows, _ = _fixture()
    held = SourcePayrollRow(
        **{**rows[1].__dict__, "employee_number": None, "email": None, "phone": None}
    )
    mismatch = AccountingPeriodEvidence(
        accounting_record_id="fictional-journal-mismatch",
        period_key=PERIOD,
        gross=Decimal("1999.00"),
        employee_taxes=Decimal("330.00"),
        deductions=Decimal("100.00"),
        employer_taxes=Decimal("160.00"),
        net=Decimal("1570.00"),
    )
    result = reconcile_period([rows[0], held], employees, accounting=(mismatch,))
    assert any("IDENTITY_NAME_ONLY" in item for item in result.exceptions)
    assert "accounting:gross:ACCOUNTING_AMOUNT_MISMATCH" in result.exceptions
    assert result.eligible_totals is not None
    assert result.eligible_totals.gross.value == Decimal("1200.00")
