"""Pure domain contracts for previously-paid payroll reconciliation.

This module intentionally has no database, provider, or payment dependencies.  It
turns fictional or custody-verified source rows into explicit reconciliation
decisions that a governed application workflow can persist or approve later.

Unknown monetary values remain unknown.  Name-only identity matches remain held
for review; they are never silently promoted to an employee identity.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

IdentityState = Literal["MATCHED", "UNMATCHED", "AMBIGUOUS", "NAME_ONLY_REVIEW"]
DuplicateState = Literal["UNIQUE", "DUPLICATE", "CONFLICT"]
AccountingState = Literal[
    "MATCHED",
    "SOURCE_ONLY",
    "ACCOUNTING_ONLY",
    "AMOUNT_MISMATCH",
    "UNKNOWN",
]

REQUIRED_OPENING_COMPONENTS = (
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

_IDENTIFIER_RE = re.compile(r"[^a-z0-9]+")


class HistoricalReconciliationError(ValueError):
    """Base error for invalid or unsafe reconciliation input."""


class OpeningAuthorityError(HistoricalReconciliationError):
    """Opening/YTD evidence is absent, incomplete, or tampered with."""


def normalize_text(value: object) -> str:
    text = (
        unicodedata.normalize("NFKD", str(value or ""))
        .encode("ascii", "ignore")
        .decode()
    )
    return " ".join(_IDENTIFIER_RE.sub(" ", text.casefold()).split())


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def digest(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _amount(value: Decimal | int | str | None) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value)).quantize(Decimal("0.01"))


@dataclass(frozen=True)
class EmployeeIdentityCandidate:
    employee_id: str
    employee_number: str | None
    display_name: str
    email: str | None = None
    phone: str | None = None
    source_employee_references: tuple[str, ...] = ()

    def identifiers(self) -> frozenset[str]:
        values: set[str] = set()
        if self.employee_number:
            values.add(f"employee_number:{normalize_text(self.employee_number)}")
        if self.email:
            values.add(f"email:{normalize_text(self.email)}")
        if self.phone:
            values.add(f"phone:{normalize_text(self.phone)}")
        values.update(
            f"source_employee_reference:{normalize_text(value)}"
            for value in self.source_employee_references
            if normalize_text(value)
        )
        return frozenset(values)


@dataclass(frozen=True)
class SourcePayrollRow:
    source_system: str
    source_record_id: str
    source_employee_reference: str | None
    employee_name: str
    employee_number: str | None
    email: str | None
    phone: str | None
    period_start: date
    period_end: date
    pay_date: date
    check_number: str | None
    gross: Decimal | None
    net: Decimal | None
    employee_taxes: Decimal | None
    deductions: Decimal | None
    employer_taxes: Decimal | None
    taxable_wages: Mapping[str, Decimal | None] = field(default_factory=dict)
    source_digest: str = ""

    def __post_init__(self) -> None:
        if not self.source_system.strip() or not self.source_record_id.strip():
            raise HistoricalReconciliationError(
                "source system and source record ID are required"
            )
        if self.period_end < self.period_start:
            raise HistoricalReconciliationError("pay period is reversed")
        if self.pay_date < self.period_end:
            raise HistoricalReconciliationError("pay date precedes pay-period end")
        for name in ("gross", "net", "employee_taxes", "deductions", "employer_taxes"):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise HistoricalReconciliationError(f"{name} cannot be negative")
        if self.net is not None and self.gross is not None and self.net > self.gross:
            raise HistoricalReconciliationError("net pay exceeds gross pay")

    @property
    def period_key(self) -> tuple[date, date, date]:
        return (self.period_start, self.period_end, self.pay_date)

    @property
    def stable_source_key(self) -> str:
        return f"{normalize_text(self.source_system)}:{normalize_text(self.source_record_id)}"


@dataclass(frozen=True)
class IdentityMatch:
    row_index: int
    state: IdentityState
    employee_id: str | None
    method: str | None
    candidate_ids: tuple[str, ...] = ()
    exception_code: str | None = None
    explanation: str | None = None


def match_employee_identity(
    row: SourcePayrollRow,
    candidates: Sequence[EmployeeIdentityCandidate],
    *,
    row_index: int = 0,
) -> IdentityMatch:
    """Match only on a unique strong identifier; retain all other cases held."""
    row_identifiers = {
        f"employee_number:{normalize_text(row.employee_number)}"
        for _ in [0]
        if normalize_text(row.employee_number)
    }
    if row.email:
        row_identifiers.add(f"email:{normalize_text(row.email)}")
    if row.phone:
        row_identifiers.add(f"phone:{normalize_text(row.phone)}")
    if row.source_employee_reference:
        row_identifiers.add(
            f"source_employee_reference:{normalize_text(row.source_employee_reference)}"
        )

    identifier_hits = {
        candidate.employee_id
        for candidate in candidates
        if row_identifiers.intersection(candidate.identifiers())
    }
    if len(identifier_hits) == 1:
        candidate_id = next(iter(identifier_hits))
        methods = sorted(
            identifier
            for identifier in row_identifiers
            if any(
                candidate.employee_id == candidate_id
                and identifier in candidate.identifiers()
                for candidate in candidates
            )
        )
        return IdentityMatch(row_index, "MATCHED", candidate_id, "+".join(methods))
    if len(identifier_hits) > 1:
        return IdentityMatch(
            row_index,
            "AMBIGUOUS",
            None,
            None,
            tuple(sorted(identifier_hits)),
            "IDENTITY_IDENTIFIER_CONFLICT",
            "Strong source identifiers resolve to different employees.",
        )

    name_hits = [
        candidate.employee_id
        for candidate in candidates
        if normalize_text(candidate.display_name) == normalize_text(row.employee_name)
    ]
    if len(name_hits) == 1:
        return IdentityMatch(
            row_index,
            "NAME_ONLY_REVIEW",
            None,
            None,
            tuple(name_hits),
            "IDENTITY_NAME_ONLY",
            "A unique name match exists, but a strong source identifier is required for automatic admission.",
        )
    if len(name_hits) > 1:
        return IdentityMatch(
            row_index,
            "AMBIGUOUS",
            None,
            None,
            tuple(sorted(name_hits)),
            "IDENTITY_NAME_AMBIGUOUS",
            "The source name matches more than one employee.",
        )
    return IdentityMatch(
        row_index,
        "UNMATCHED",
        None,
        None,
        (),
        "IDENTITY_UNMATCHED",
        "No supported employee identity match exists.",
    )


@dataclass(frozen=True)
class DuplicateDecision:
    row_index: int
    state: DuplicateState
    key: str
    duplicate_of_row: int | None = None
    exception_code: str | None = None


def duplicate_key(row: SourcePayrollRow, employee_id: str | None) -> str:
    """Return a stable source key, falling back to a conservative payment key."""
    if row.source_system.strip() and row.source_record_id.strip():
        return f"source:{row.stable_source_key}"
    return "payment:" + digest(
        {
            "employee_id": employee_id,
            "source_employee_reference": normalize_text(row.source_employee_reference),
            "period_start": row.period_start,
            "period_end": row.period_end,
            "pay_date": row.pay_date,
            "check_number": normalize_text(row.check_number),
            "gross": row.gross,
            "net": row.net,
        }
    )


def detect_duplicates(
    rows: Sequence[SourcePayrollRow],
    identity_matches: Sequence[IdentityMatch],
    *,
    existing_keys: Sequence[str] = (),
) -> tuple[DuplicateDecision, ...]:
    """Detect exact replays and conflicting reuse without treating conflicts as duplicates."""
    matches = {item.row_index: item for item in identity_matches}
    seen: dict[str, tuple[int, str]] = {}
    decisions: list[DuplicateDecision] = []
    existing = set(existing_keys)
    for row_index, row in enumerate(rows):
        identity_match = matches.get(row_index)
        employee_id = identity_match.employee_id if identity_match else None
        key = duplicate_key(row, employee_id)
        fingerprint = digest(
            {
                "key": key,
                "gross": row.gross,
                "net": row.net,
                "employee_taxes": row.employee_taxes,
                "deductions": row.deductions,
                "employer_taxes": row.employer_taxes,
            }
        )
        if key in seen:
            previous_index, previous_fingerprint = seen[key]
            if previous_fingerprint == fingerprint:
                decisions.append(
                    DuplicateDecision(
                        row_index,
                        "DUPLICATE",
                        key,
                        previous_index,
                        "DUPLICATE_SOURCE_ROW",
                    )
                )
            else:
                decisions.append(
                    DuplicateDecision(
                        row_index,
                        "CONFLICT",
                        key,
                        previous_index,
                        "DUPLICATE_KEY_CONFLICT",
                    )
                )
        elif key in existing:
            decisions.append(
                DuplicateDecision(
                    row_index, "DUPLICATE", key, None, "DUPLICATE_EXISTING_RECORD"
                )
            )
        else:
            decisions.append(DuplicateDecision(row_index, "UNIQUE", key))
        seen.setdefault(key, (row_index, fingerprint))
    return tuple(decisions)


@dataclass(frozen=True)
class SafeTotal:
    value: Decimal | None
    unknown_count: int

    @property
    def status(self) -> Literal["KNOWN", "UNKNOWN"]:
        return "UNKNOWN" if self.unknown_count else "KNOWN"


def safe_total(values: Sequence[Decimal | None]) -> SafeTotal:
    unknown_count = sum(value is None for value in values)
    if unknown_count:
        return SafeTotal(None, unknown_count)
    known_values = [value for value in values if value is not None]
    return SafeTotal(sum(known_values, Decimal(0)).quantize(Decimal("0.01")), 0)


@dataclass(frozen=True)
class PeriodTotals:
    period_key: tuple[date, date, date]
    row_count: int
    gross: SafeTotal
    employee_taxes: SafeTotal
    deductions: SafeTotal
    employer_taxes: SafeTotal
    net: SafeTotal
    taxable_wages: Mapping[str, SafeTotal]

    def as_dict(self) -> dict[str, object]:
        def render(value: SafeTotal) -> dict[str, object]:
            return {
                "value": str(value.value) if value.value is not None else None,
                "status": value.status,
                "unknown_count": value.unknown_count,
            }

        return {
            "period_start": self.period_key[0].isoformat(),
            "period_end": self.period_key[1].isoformat(),
            "pay_date": self.period_key[2].isoformat(),
            "row_count": self.row_count,
            "gross": render(self.gross),
            "employee_taxes": render(self.employee_taxes),
            "deductions": render(self.deductions),
            "employer_taxes": render(self.employer_taxes),
            "net": render(self.net),
            "taxable_wages": {
                key: render(value) for key, value in sorted(self.taxable_wages.items())
            },
        }


def _period_totals(rows: Sequence[SourcePayrollRow]) -> PeriodTotals:
    if not rows:
        raise HistoricalReconciliationError(
            "at least one payroll source row is required"
        )
    period_keys = {row.period_key for row in rows}
    if len(period_keys) != 1:
        raise HistoricalReconciliationError(
            "period reconciliation requires exactly one pay period"
        )
    categories = sorted({key for row in rows for key in row.taxable_wages})
    return PeriodTotals(
        next(iter(period_keys)),
        len(rows),
        safe_total([row.gross for row in rows]),
        safe_total([row.employee_taxes for row in rows]),
        safe_total([row.deductions for row in rows]),
        safe_total([row.employer_taxes for row in rows]),
        safe_total([row.net for row in rows]),
        {
            category: safe_total([row.taxable_wages.get(category) for row in rows])
            for category in categories
        },
    )


@dataclass(frozen=True)
class AccountingPeriodEvidence:
    accounting_record_id: str
    period_key: tuple[date, date, date]
    gross: Decimal | None
    employee_taxes: Decimal | None
    deductions: Decimal | None
    employer_taxes: Decimal | None
    net: Decimal | None


@dataclass(frozen=True)
class AccountingFinding:
    category: str
    state: AccountingState
    source_amount: Decimal | None
    accounting_amount: Decimal | None
    difference: Decimal | None
    exception_code: str | None = None


def reconcile_source_to_accounting(
    source: PeriodTotals,
    accounting: Sequence[AccountingPeriodEvidence],
) -> tuple[AccountingFinding, ...]:
    """Compare one period's source totals with accounting evidence, preserving unknowns."""
    if any(item.period_key != source.period_key for item in accounting):
        raise HistoricalReconciliationError(
            "accounting evidence contains a different pay period"
        )
    amounts = {
        "gross": source.gross,
        "employee_taxes": source.employee_taxes,
        "deductions": source.deductions,
        "employer_taxes": source.employer_taxes,
        "net": source.net,
    }
    accounting_values = {
        category: safe_total([getattr(item, category) for item in accounting])
        for category in amounts
    }
    findings: list[AccountingFinding] = []
    for category, source_total in amounts.items():
        accounting_total = accounting_values[category]
        source_value = source_total.value
        accounting_value = accounting_total.value
        if source_total.unknown_count or accounting_total.unknown_count:
            findings.append(
                AccountingFinding(
                    category,
                    "UNKNOWN",
                    source_total.value,
                    accounting_total.value,
                    None,
                    "ACCOUNTING_RECONCILIATION_UNKNOWN",
                )
            )
        elif source_value is None:
            findings.append(
                AccountingFinding(
                    category,
                    "ACCOUNTING_ONLY",
                    None,
                    accounting_total.value,
                    None,
                    "SOURCE_AMOUNT_UNAVAILABLE",
                )
            )
        elif accounting_value is None:
            findings.append(
                AccountingFinding(
                    category,
                    "SOURCE_ONLY",
                    source_total.value,
                    None,
                    None,
                    "ACCOUNTING_AMOUNT_UNAVAILABLE",
                )
            )
        elif source_value != accounting_value:
            findings.append(
                AccountingFinding(
                    category,
                    "AMOUNT_MISMATCH",
                    source_total.value,
                    accounting_total.value,
                    accounting_value - source_value,
                    "ACCOUNTING_AMOUNT_MISMATCH",
                )
            )
        else:
            findings.append(
                AccountingFinding(
                    category,
                    "MATCHED",
                    source_total.value,
                    accounting_total.value,
                    Decimal("0.00"),
                )
            )
    return tuple(findings)


@dataclass(frozen=True)
class OpeningYtdEvidence:
    employee_id: str
    effective_date: date
    values: Mapping[str, Decimal | None]
    source_reference: str
    accountant_certification_reference: str
    evidence_digest: str

    @classmethod
    def create(
        cls,
        *,
        employee_id: str,
        effective_date: date,
        values: Mapping[str, Decimal | None],
        source_reference: str,
        accountant_certification_reference: str,
    ) -> OpeningYtdEvidence:
        payload = {
            "employee_id": employee_id,
            "effective_date": effective_date.isoformat(),
            "values": {
                key: (str(value) if value is not None else None)
                for key, value in sorted(values.items())
            },
            "source_reference": source_reference,
            "accountant_certification_reference": accountant_certification_reference,
        }
        return cls(
            employee_id,
            effective_date,
            dict(values),
            source_reference,
            accountant_certification_reference,
            digest(payload),
        )


@dataclass(frozen=True)
class VerifiedOpeningAuthority:
    employee_id: str
    effective_date: date
    values: Mapping[str, Decimal]
    source_reference: str
    accountant_certification_reference: str
    authority_digest: str


def verify_opening_authority(
    evidence: OpeningYtdEvidence,
    *,
    payroll_period_start: date,
) -> VerifiedOpeningAuthority:
    if not evidence.employee_id.strip():
        raise OpeningAuthorityError("opening employee identity is required")
    if evidence.effective_date > payroll_period_start:
        raise OpeningAuthorityError(
            "opening authority is after the payroll period start"
        )
    if (
        not evidence.source_reference.strip()
        or not evidence.accountant_certification_reference.strip()
    ):
        raise OpeningAuthorityError(
            "source and accountant certification references are required"
        )
    expected = OpeningYtdEvidence.create(
        employee_id=evidence.employee_id,
        effective_date=evidence.effective_date,
        values=evidence.values,
        source_reference=evidence.source_reference,
        accountant_certification_reference=evidence.accountant_certification_reference,
    ).evidence_digest
    if expected != evidence.evidence_digest:
        raise OpeningAuthorityError("opening authority digest conflicts")
    missing = [
        key
        for key in REQUIRED_OPENING_COMPONENTS
        if key not in evidence.values or evidence.values[key] is None
    ]
    if missing:
        raise OpeningAuthorityError(
            f"opening authority has unknown components: {', '.join(missing)}"
        )
    negative = [
        key for key, value in evidence.values.items() if value is not None and value < 0
    ]
    if negative:
        raise OpeningAuthorityError(
            f"opening authority contains negative components: {', '.join(sorted(negative))}"
        )
    return VerifiedOpeningAuthority(
        evidence.employee_id,
        evidence.effective_date,
        {key: value for key, value in evidence.values.items() if value is not None},
        evidence.source_reference,
        evidence.accountant_certification_reference,
        evidence.evidence_digest,
    )


@dataclass(frozen=True)
class PeriodReconciliation:
    period_key: tuple[date, date, date]
    identity_matches: tuple[IdentityMatch, ...]
    duplicate_decisions: tuple[DuplicateDecision, ...]
    source_totals: PeriodTotals
    eligible_totals: PeriodTotals | None
    accounting_findings: tuple[AccountingFinding, ...]
    exceptions: tuple[str, ...]

    @property
    def ready_for_opening_authority(self) -> bool:
        return not self.exceptions and all(
            item.state == "MATCHED" for item in self.accounting_findings
        )


def reconcile_period(
    rows: Sequence[SourcePayrollRow],
    candidates: Sequence[EmployeeIdentityCandidate],
    *,
    existing_duplicate_keys: Sequence[str] = (),
    accounting: Sequence[AccountingPeriodEvidence] = (),
) -> PeriodReconciliation:
    source_totals = _period_totals(rows)
    matches = tuple(
        match_employee_identity(row, candidates, row_index=index)
        for index, row in enumerate(rows)
    )
    duplicates = detect_duplicates(rows, matches, existing_keys=existing_duplicate_keys)
    exceptions: list[str] = []
    for match in matches:
        if match.state != "MATCHED":
            exceptions.append(f"row:{match.row_index}:{match.exception_code}")
    for duplicate in duplicates:
        if duplicate.state != "UNIQUE":
            exceptions.append(f"row:{duplicate.row_index}:{duplicate.exception_code}")
    eligible_rows = [
        row
        for index, row in enumerate(rows)
        if matches[index].state == "MATCHED" and duplicates[index].state == "UNIQUE"
    ]
    eligible_totals = _period_totals(eligible_rows) if eligible_rows else None
    accounting_findings = (
        reconcile_source_to_accounting(source_totals, accounting) if accounting else ()
    )
    for finding in accounting_findings:
        if finding.state != "MATCHED":
            exceptions.append(f"accounting:{finding.category}:{finding.exception_code}")
    return PeriodReconciliation(
        source_totals.period_key,
        matches,
        duplicates,
        source_totals,
        eligible_totals,
        accounting_findings,
        tuple(exceptions),
    )
