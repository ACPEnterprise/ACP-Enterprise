from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from app.payroll.year_end_reporting import (
    YearEndPayrollSource,
    YearEndReportingEngine,
    YearEndReportingError,
    YearEndState,
)


def _source(
    company_id, employee_id, source_id="check-1", *, approved=True, active=True
):
    return YearEndPayrollSource(
        source_id=source_id,
        source_digest="a" * 64,
        company_id=company_id,
        employee_id=employee_id,
        effective_date=date(2026, 12, 11),
        currency="USD",
        gross_wages=Decimal("1000.00"),
        federal_taxable_wages=Decimal("1000.00"),
        federal_withholding=Decimal("120.00"),
        social_security_wages=Decimal("1000.00"),
        social_security_employee_tax=Decimal("62.00"),
        social_security_employer_tax=Decimal("62.00"),
        medicare_wages=Decimal("1000.00"),
        medicare_employee_tax=Decimal("14.50"),
        medicare_employer_tax=Decimal("14.50"),
        state_local_withholding=Decimal("0.00"),
        employee_deductions=Decimal("0.00"),
        net_wages=Decimal("880.00"),
        approved=approved,
        active=active,
    )


def test_authoritative_year_end_totals_are_source_bound_and_nonfiling() -> None:
    company_id, employee_id = uuid4(), uuid4()
    report = YearEndReportingEngine().compose(
        company_id=company_id,
        tax_year=2026,
        sources=(_source(company_id, employee_id),),
        expected_employee_ids=(employee_id,),
        complete_coverage=True,
        independently_approved=True,
    )

    assert report.state is YearEndState.AUTHORITATIVE
    assert report.totals is not None
    assert report.totals.net_wages == Decimal("880.00")
    assert report.tax_filing_ready is False
    assert report.blockers == ()


def test_incomplete_coverage_never_looks_like_zero_or_filing_ready() -> None:
    company_id, employee_id = uuid4(), uuid4()
    report = YearEndReportingEngine().compose(
        company_id=company_id,
        tax_year=2026,
        sources=(_source(company_id, employee_id),),
        expected_employee_ids=(employee_id, uuid4()),
        complete_coverage=False,
        independently_approved=False,
    )

    assert report.state is YearEndState.PARTIAL
    assert "EMPLOYEE_COVERAGE_INCOMPLETE" in report.blockers
    assert "HISTORY_INCOMPLETE" in report.blockers
    assert "INDEPENDENT_APPROVAL_REQUIRED" in report.blockers
    assert report.tax_filing_ready is False


def test_cross_company_and_duplicate_source_evidence_fail_closed() -> None:
    company_id, other_company, employee_id = uuid4(), uuid4(), uuid4()
    with pytest.raises(YearEndReportingError, match="cross-company"):
        YearEndReportingEngine().compose(
            company_id=company_id,
            tax_year=2026,
            sources=(_source(other_company, employee_id),),
            complete_coverage=True,
            independently_approved=True,
        )
    first = _source(company_id, employee_id)
    duplicate = _source(company_id, employee_id, source_id=first.source_id)
    with pytest.raises(YearEndReportingError, match="duplicate"):
        YearEndReportingEngine().compose(
            company_id=company_id,
            tax_year=2026,
            sources=(first, duplicate),
            complete_coverage=True,
            independently_approved=True,
        )
