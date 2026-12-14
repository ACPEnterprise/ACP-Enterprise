"""Fail-closed year-end payroll reconciliation for internal reporting.

This module produces a source-bound reporting result only.  It does not file
taxes, remit liabilities, or create accounting postings.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from uuid import UUID


class YearEndReportingError(ValueError):
    """Raised when year-end evidence is contradictory or out of scope."""


class YearEndState(StrEnum):
    AUTHORITATIVE = "authoritative"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    CONFLICTING = "conflicting"


@dataclass(frozen=True, slots=True)
class YearEndPayrollSource:
    source_id: str
    source_digest: str
    company_id: UUID
    employee_id: UUID
    effective_date: date
    currency: str
    gross_wages: Decimal
    federal_taxable_wages: Decimal
    federal_withholding: Decimal
    social_security_wages: Decimal
    social_security_employee_tax: Decimal
    social_security_employer_tax: Decimal
    medicare_wages: Decimal
    medicare_employee_tax: Decimal
    medicare_employer_tax: Decimal
    state_local_withholding: Decimal
    employee_deductions: Decimal
    net_wages: Decimal
    approved: bool
    active: bool = True

    def __post_init__(self) -> None:
        if not self.source_id or not _valid_digest(self.source_digest):
            raise YearEndReportingError("source identity and digest are required")
        if len(self.currency) != 3:
            raise YearEndReportingError("ISO currency is required")
        money = (
            self.gross_wages,
            self.federal_taxable_wages,
            self.federal_withholding,
            self.social_security_wages,
            self.social_security_employee_tax,
            self.social_security_employer_tax,
            self.medicare_wages,
            self.medicare_employee_tax,
            self.medicare_employer_tax,
            self.state_local_withholding,
            self.employee_deductions,
            self.net_wages,
        )
        if any(value < 0 for value in money):
            raise YearEndReportingError("year-end payroll amounts cannot be negative")
        if (
            self.gross_wages - self.federal_withholding - self.employee_deductions
            != self.net_wages
        ):
            raise YearEndReportingError("source wages do not reconcile to net wages")


@dataclass(frozen=True, slots=True)
class YearEndTotals:
    gross_wages: Decimal
    federal_taxable_wages: Decimal
    federal_withholding: Decimal
    social_security_wages: Decimal
    social_security_employee_tax: Decimal
    social_security_employer_tax: Decimal
    medicare_wages: Decimal
    medicare_employee_tax: Decimal
    medicare_employer_tax: Decimal
    state_local_withholding: Decimal
    employee_deductions: Decimal
    net_wages: Decimal


@dataclass(frozen=True, slots=True)
class YearEndPayrollReport:
    report_id: str
    report_digest: str
    company_id: UUID
    tax_year: int
    currency: str | None
    state: YearEndState
    totals: YearEndTotals | None
    employee_ids: tuple[UUID, ...]
    source_ids: tuple[str, ...]
    source_digests: tuple[str, ...]
    blockers: tuple[str, ...]
    tax_filing_ready: bool = False


class YearEndReportingEngine:
    """Compose independently auditable year-end totals without side effects."""

    def compose(
        self,
        *,
        company_id: UUID,
        tax_year: int,
        sources: tuple[YearEndPayrollSource, ...],
        expected_employee_ids: tuple[UUID, ...] = (),
        complete_coverage: bool,
        independently_approved: bool,
    ) -> YearEndPayrollReport:
        if tax_year < 2000 or tax_year > 2100:
            raise YearEndReportingError("tax year is outside supported range")
        relevant = tuple(
            sorted(
                (
                    item
                    for item in sources
                    if item.company_id == company_id
                    and item.effective_date.year == tax_year
                ),
                key=lambda item: item.source_id,
            )
        )
        if any(item.company_id != company_id for item in sources):
            raise YearEndReportingError("cross-company year-end source evidence")
        if len({item.source_id for item in relevant}) != len(relevant):
            raise YearEndReportingError("duplicate year-end source identity")

        blockers: list[str] = []
        if any(not item.approved for item in relevant):
            blockers.append("UNAPPROVED_SOURCE")
        if any(not item.active for item in relevant):
            blockers.append("SUPERSEDED_SOURCE")
        currencies = {item.currency for item in relevant}
        if len(currencies) > 1:
            blockers.append("CURRENCY_CONFLICT")
        covered = {item.employee_id for item in relevant}
        missing = set(expected_employee_ids) - covered
        if missing:
            blockers.append("EMPLOYEE_COVERAGE_INCOMPLETE")
        if not complete_coverage:
            blockers.append("HISTORY_INCOMPLETE")
        if not independently_approved:
            blockers.append("INDEPENDENT_APPROVAL_REQUIRED")
        if not relevant:
            blockers.append("NO_ACCEPTED_PAYROLL_RESULTS")

        if "CURRENCY_CONFLICT" in blockers or "SUPERSEDED_SOURCE" in blockers:
            state = YearEndState.CONFLICTING
        elif not relevant:
            state = YearEndState.UNAVAILABLE
        elif blockers:
            state = YearEndState.PARTIAL
        else:
            state = YearEndState.AUTHORITATIVE
        totals = _totals(relevant) if relevant else None
        canonical = {
            "company_id": str(company_id),
            "tax_year": tax_year,
            "currency": next(iter(currencies)) if len(currencies) == 1 else None,
            "state": state.value,
            "sources": [
                {"id": item.source_id, "digest": item.source_digest}
                for item in relevant
            ],
            "expected_employee_ids": sorted(
                str(item) for item in expected_employee_ids
            ),
            "blockers": sorted(set(blockers)),
        }
        digest = _digest(canonical)
        return YearEndPayrollReport(
            report_id=f"payroll-year-end:{digest}",
            report_digest=digest,
            company_id=company_id,
            tax_year=tax_year,
            currency=next(iter(currencies)) if len(currencies) == 1 else None,
            state=state,
            totals=totals,
            employee_ids=tuple(sorted(covered, key=str)),
            source_ids=tuple(item.source_id for item in relevant),
            source_digests=tuple(item.source_digest for item in relevant),
            blockers=tuple(sorted(set(blockers))),
            tax_filing_ready=False,
        )


def _totals(values: tuple[YearEndPayrollSource, ...]) -> YearEndTotals:
    fields = (
        "gross_wages",
        "federal_taxable_wages",
        "federal_withholding",
        "social_security_wages",
        "social_security_employee_tax",
        "social_security_employer_tax",
        "medicare_wages",
        "medicare_employee_tax",
        "medicare_employer_tax",
        "state_local_withholding",
        "employee_deductions",
        "net_wages",
    )
    return YearEndTotals(
        **{
            field: sum((getattr(item, field) for item in values), Decimal("0.00"))
            for field in fields
        }
    )


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _valid_digest(value: str) -> bool:
    return len(value) == 64 and all(char in "0123456789abcdef" for char in value)
