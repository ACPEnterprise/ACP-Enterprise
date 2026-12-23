"""Fail-closed admission of sealed All County paycheck history."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import cast
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.employees.models import Employee
from app.qbo_source.historical_archive import (
    historical_2026_wage_control,
    historical_archive_catalog,
    historical_employee_evidence,
    historical_payroll_detail_evidence,
    historical_payroll_records,
)

from .models import HistoricalPaycheck, HistoricalPayrollIdentity

EXPECTED_PAYCHECKS = 709
EXPECTED_IDENTITIES = 30
NAMESPACE = UUID("d4eddfb5-4798-4da7-9ea3-883685845f7c")
LIMITATIONS = [
    "historical_source_evidence_only",
    "no_payroll_execution_authority",
    "no_employee_tax_detail_in_source",
    "no_employer_tax_detail_in_source",
    "no_deduction_detail_in_source",
    "no_compensation_basis_or_rate_in_source",
    "no_timecard_or_commission_detail_in_source",
    "no_authoritative_ytd_detail_in_source",
    "payroll_summary_and_paycheck_history_coverage_conflict_preserved",
]


def _is_synthetic_employee(employee: object) -> bool:
    """Exclude identified acceptance fixtures from real-company matching."""
    employee_number = str(getattr(employee, "employee_number", "") or "")
    display_name = str(getattr(employee, "display_name", "") or "")
    return (
        employee_number.startswith("DEMO-")
        or employee_number == "DEMO0001"
        or (
            employee_number == "EMP-0005" and display_name.startswith("Disposable Beta")
        )
    )


def _normalized_name(value: object) -> str:
    """Canonicalize QuickBooks ``Last, First`` and native ``First Last`` names.

    Punctuation and accents are normalized for comparison only. The source display
    name remains untouched in admitted evidence.
    """
    text = " ".join(str(value or "").strip().split())
    if text.count(",") == 1:
        last, first = (part.strip() for part in text.split(",", 1))
        if first and last:
            text = f"{first} {last}"
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", " ", text).casefold()
    return " ".join(text.split())


def normalized_employee_name(value: object) -> str:
    """Public, side-effect-free name normalization used by qualification."""
    return _normalized_name(value)


def _name_without_middle_initials(value: object) -> str:
    """Return a conservative first/last-name key for unique middle initials.

    QBO employee reports often include a middle initial while the native
    Employee record does not. The key is used only alongside uniqueness and
    employment checks; it never resolves two same-name Employees implicitly.
    """
    parts = _normalized_name(value).split()
    if len(parts) < 3:
        return " ".join(parts)
    first = parts[0]
    last = parts[-1]
    middle = parts[1:-1]
    if all(len(item) == 1 for item in middle):
        return f"{first} {last}"
    return " ".join(parts)


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _money(value: object) -> Decimal | None:
    if value in {None, ""}:
        return None
    try:
        return Decimal(str(value).replace(",", "").replace("$", "")).quantize(
            Decimal("0.01")
        )
    except (InvalidOperation, ValueError) as error:
        raise ValueError("historical_paycheck_money_invalid") from error


def _date(value: object) -> date | None:
    if value in {None, ""}:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as error:
        raise ValueError("historical_paycheck_date_invalid") from error


def _identifier(kind: str, value: object) -> str | None:
    text = str(value or "").strip().casefold()
    if not text:
        return None
    if kind == "phone":
        text = "".join(character for character in text if character.isdigit())
        if len(text) == 11 and text.startswith("1"):
            text = text[1:]
        if len(text) != 10:
            return None
    return f"{kind}:{text}"


def _detail_total(
    detail_rows: Sequence[Mapping[str, object]],
    metric: str,
    datasets: tuple[str, ...],
) -> Decimal | None:
    for dataset in datasets:
        values = [
            _money(cast(Mapping[str, object], row.get("metrics")).get(metric))
            for row in detail_rows
            if row.get("dataset") == dataset
            and isinstance(row.get("metrics"), Mapping)
            and cast(Mapping[str, object], row["metrics"]).get(metric) not in {None, ""}
        ]
        if values:
            return sum((value or Decimal(0) for value in values), Decimal(0))
    return None


@dataclass(frozen=True)
class IdentityPlan:
    source_identity: str
    display_name: str
    normalized_name: str
    native_employee_id: UUID | None
    resolution_state: str
    resolution_reason: str
    evidence_digest: str
    paycheck_count: int
    aggregate_gross_wages: Decimal
    aggregate_net_wages: Decimal
    gross_wages_2026: Decimal
    net_wages_2026: Decimal
    employee_taxes: Decimal | None
    employer_taxes: Decimal | None
    deductions: Decimal | None
    ytd_totals: dict[str, str] | None
    reconciliation_evidence: list[dict[str, object]]


@dataclass(frozen=True)
class PaycheckPlan:
    source_identity: str
    identity_source: str
    native_employee_id: UUID | None
    source_file_sha256: str
    row_sha256: str
    source_row_number: int
    pay_date: date | None
    gross_wages: Decimal | None
    net_wages: Decimal | None
    payment_method: str | None
    reference: str | None
    source_status: str | None
    migration_digest: str


@dataclass(frozen=True)
class MigrationPlan:
    identities: tuple[IdentityPlan, ...]
    paychecks: tuple[PaycheckPlan, ...]
    aggregate_gross: Decimal
    aggregate_net: Decimal
    gross_2026: Decimal
    net_2026: Decimal
    source_manifest_sha256: str
    wage_control_2026: Mapping[str, object]
    detail_control_totals: Mapping[str, str]


def build_plan(
    *,
    archive_root: Path,
    employees: Sequence[Employee],
    native_identifiers: Mapping[UUID, Sequence[str]] | None = None,
) -> MigrationPlan:
    catalog = historical_archive_catalog(root=archive_root)
    wage_control = historical_2026_wage_control(root=archive_root)
    result = historical_payroll_records(
        root=archive_root, query=None, offset=0, limit=EXPECTED_PAYCHECKS + 1
    )
    records = result.get("records")
    if result.get("total") != EXPECTED_PAYCHECKS or not isinstance(records, list):
        raise ValueError("historical_paycheck_count_mismatch")

    source_employee_rows = historical_employee_evidence(root=archive_root)
    detail_rows = historical_payroll_detail_evidence(root=archive_root)
    source_by_name: dict[str, set[str]] = {}
    for row in source_employee_rows:
        source_name = _normalized_name(row.get("name"))
        identifiers = {
            item
            for item in (
                _identifier("email", row.get("email")),
                _identifier("phone", row.get("phone")),
                _identifier("employee_number", row.get("employee_number")),
            )
            if item is not None
        }
        source_by_name.setdefault(source_name, set()).update(identifiers)

    by_name: dict[str, list[Employee]] = {}
    by_name_without_middle_initials: dict[str, list[Employee]] = {}
    by_identifier: dict[str, list[Employee]] = {}
    for employee in employees:
        if _is_synthetic_employee(employee):
            continue
        normalized_employee = _normalized_name(employee.display_name)
        by_name.setdefault(normalized_employee, []).append(employee)
        by_name_without_middle_initials.setdefault(
            _name_without_middle_initials(normalized_employee), []
        ).append(employee)
        identifiers = {
            item
            for item in (
                _identifier("phone", getattr(employee, "phone", None)),
                _identifier(
                    "employee_number", getattr(employee, "employee_number", None)
                ),
            )
            if item is not None
        }
        identifiers.update((native_identifiers or {}).get(employee.id, ()))
        for identifier in identifiers:
            by_identifier.setdefault(identifier, []).append(employee)

    grouped: dict[str, list[Mapping[str, object]]] = {}
    display_names: dict[str, str] = {}
    for raw in records:
        if not isinstance(raw, Mapping):
            raise TypeError("historical_paycheck_record_invalid")
        normalized = _normalized_name(raw.get("name"))
        if not normalized:
            raise ValueError("historical_paycheck_identity_missing")
        grouped.setdefault(normalized, []).append(raw)
        display_names.setdefault(normalized, str(raw.get("name")))
    if len(grouped) != EXPECTED_IDENTITIES:
        raise ValueError("historical_payroll_identity_count_mismatch")

    identities: list[IdentityPlan] = []
    identity_by_name: dict[str, IdentityPlan] = {}
    for normalized, rows in sorted(grouped.items()):
        candidates = by_name.get(normalized, [])
        if not candidates:
            candidates = by_name_without_middle_initials.get(
                _name_without_middle_initials(normalized), []
            )
        identifier_candidates = {
            candidate.id: candidate
            for identifier in source_by_name.get(normalized, set())
            for candidate in by_identifier.get(identifier, [])
        }
        if len(identifier_candidates) == 1:
            candidates = list(identifier_candidates.values())
            match_reason = "unique_supporting_identifier"
        else:
            match_reason = "canonical_name_unique_native_employee"
        pay_dates = [
            parsed
            for row in rows
            if (parsed := _date(row.get("transaction_date"))) is not None
        ]
        if len(candidates) > 1 and pay_dates:
            first_pay_date = min(pay_dates)
            last_pay_date = max(pay_dates)

            def employment_overlaps(
                item: Employee,
                *,
                first_pay_date: date = first_pay_date,
                last_pay_date: date = last_pay_date,
            ) -> bool:
                hire_date = cast(date | None, getattr(item, "hire_date", None))
                termination_date = cast(
                    date | None, getattr(item, "termination_date", None)
                )
                return (hire_date is None or hire_date <= last_pay_date) and (
                    termination_date is None or termination_date >= first_pay_date
                )

            employment_candidates = [
                item for item in candidates if employment_overlaps(item)
            ]
            if len(employment_candidates) == 1:
                candidates = employment_candidates
                match_reason = "canonical_name_and_unique_employment_period"
        active_candidates = [item for item in candidates if item.status == "active"]
        if len(candidates) > 1 and len(active_candidates) == 1:
            candidates = active_candidates
            match_reason = "canonical_name_and_unique_active_employment"
        if len(candidates) == 1:
            employee_id = candidates[0].id
            state = "MATCHED"
            reason = match_reason
        elif not candidates:
            employee_id = None
            state = "UNRESOLVED"
            reason = "no_exact_native_employee"
        else:
            employee_id = None
            state = "QUARANTINED"
            reason = "multiple_exact_native_employees"
        source_identity = _digest(
            {"source_system": "QBO_MANUAL_PAYCHECK_HISTORY", "name": normalized}
        )
        paycheck_gross = sum(
            (_money(row.get("amount")) or Decimal(0) for row in rows), Decimal(0)
        )
        paycheck_net = sum(
            (_money(row.get("net_amount")) or Decimal(0) for row in rows),
            Decimal(0),
        )
        paycheck_gross_2026 = sum(
            (
                _money(row.get("amount")) or Decimal(0)
                for row in rows
                if (_date(row.get("transaction_date")) or date.min).year == 2026
            ),
            Decimal(0),
        )
        paycheck_net_2026 = sum(
            (
                _money(row.get("net_amount")) or Decimal(0)
                for row in rows
                if (_date(row.get("transaction_date")) or date.min).year == 2026
            ),
            Decimal(0),
        )
        identity_detail = [
            dict(row)
            for row in detail_rows
            if _normalized_name(row.get("name")) == normalized
        ]

        ytd = {
            metric: str(value)
            for metric in (
                "ytd_gross",
                "ytd_net",
                "ytd_employee_taxes",
                "ytd_employer_taxes",
                "ytd_deductions",
            )
            if (
                value := _detail_total(
                    identity_detail,
                    metric,
                    ("payroll_summary", "payroll_deductions"),
                )
            )
            is not None
        }
        identity = IdentityPlan(
            source_identity=source_identity,
            display_name=display_names[normalized],
            normalized_name=normalized,
            native_employee_id=employee_id,
            resolution_state=state,
            resolution_reason=reason,
            evidence_digest=_digest(
                sorted(str(item.get("row_sha256")) for item in rows)
            ),
            paycheck_count=len(rows),
            aggregate_gross_wages=paycheck_gross,
            aggregate_net_wages=paycheck_net,
            gross_wages_2026=paycheck_gross_2026,
            net_wages_2026=paycheck_net_2026,
            employee_taxes=_detail_total(
                identity_detail, "employee_taxes", ("payroll_summary",)
            ),
            employer_taxes=_detail_total(
                identity_detail, "employer_taxes", ("payroll_summary",)
            ),
            deductions=_detail_total(
                identity_detail, "deductions", ("payroll_deductions", "payroll_summary")
            ),
            ytd_totals=ytd or None,
            reconciliation_evidence=identity_detail,
        )
        identities.append(identity)
        identity_by_name[normalized] = identity

    paychecks: list[PaycheckPlan] = []
    for raw in records:
        identity = identity_by_name[_normalized_name(raw.get("name"))]
        material = {
            "source_identity": raw.get("source_identity"),
            "identity_source": identity.source_identity,
            "source_file_sha256": raw.get("source_file_sha256"),
            "row_sha256": raw.get("row_sha256"),
            "source_row_number": raw.get("source_row_number"),
            "pay_date": raw.get("transaction_date"),
            "gross_wages": raw.get("amount"),
            "net_wages": raw.get("net_amount"),
            "payment_method": raw.get("payment_method"),
            "reference": raw.get("reference"),
            "source_status": raw.get("status"),
        }
        paychecks.append(
            PaycheckPlan(
                source_identity=str(raw["source_identity"]),
                identity_source=identity.source_identity,
                native_employee_id=identity.native_employee_id,
                source_file_sha256=str(raw["source_file_sha256"]),
                row_sha256=str(raw["row_sha256"]),
                source_row_number=int(str(raw["source_row_number"])),
                pay_date=_date(raw.get("transaction_date")),
                gross_wages=_money(raw.get("amount")),
                net_wages=_money(raw.get("net_amount")),
                payment_method=str(raw["payment_method"])
                if raw.get("payment_method") not in {None, ""}
                else None,
                reference=str(raw["reference"])
                if raw.get("reference") not in {None, ""}
                else None,
                source_status=str(raw["status"])
                if raw.get("status") not in {None, ""}
                else None,
                migration_digest=_digest(material),
            )
        )
    gross = sum((item.gross_wages or Decimal(0) for item in paychecks), Decimal(0))
    net = sum((item.net_wages or Decimal(0) for item in paychecks), Decimal(0))
    gross_2026 = sum(
        (
            item.gross_wages or Decimal(0)
            for item in paychecks
            if item.pay_date and item.pay_date.year == 2026
        ),
        Decimal(0),
    )
    net_2026 = sum(
        (
            item.net_wages or Decimal(0)
            for item in paychecks
            if item.pay_date and item.pay_date.year == 2026
        ),
        Decimal(0),
    )
    detail_control_totals: dict[str, str] = {}
    identity_names = {item.normalized_name for item in identities}
    for metric, datasets in {
        "payroll_summary_gross": ("gross_wages", ("payroll_summary",)),
        "payroll_summary_net": ("net_wages", ("payroll_summary",)),
        "employee_taxes": ("employee_taxes", ("payroll_summary",)),
        "employer_taxes": ("employer_taxes", ("payroll_summary",)),
        "deductions": ("deductions", ("payroll_deductions", "payroll_summary")),
    }.items():
        source_metric, source_datasets = datasets
        total = Decimal(0)
        supported = False
        for identity_name in identity_names:
            value = _detail_total(
                [
                    row
                    for row in detail_rows
                    if _normalized_name(row.get("name")) == identity_name
                ],
                source_metric,
                source_datasets,
            )
            if value is not None:
                supported = True
                total += value
        if supported:
            detail_control_totals[metric] = str(total)
    return MigrationPlan(
        identities=tuple(identities),
        paychecks=tuple(paychecks),
        aggregate_gross=gross,
        aggregate_net=net,
        gross_2026=gross_2026,
        net_2026=net_2026,
        source_manifest_sha256=str(catalog["custody_manifest_sha256"]),
        wage_control_2026=wage_control,
        detail_control_totals=detail_control_totals,
    )


async def apply_plan(
    *, session: AsyncSession, company_id: UUID, plan: MigrationPlan
) -> dict[str, object]:
    identity_ids: dict[str, UUID] = {}
    created_identities = created_paychecks = 0
    for identity_plan in plan.identities:
        identity_row = await session.scalar(
            select(HistoricalPayrollIdentity).where(
                HistoricalPayrollIdentity.company_id == company_id,
                HistoricalPayrollIdentity.source_system
                == "QBO_MANUAL_PAYCHECK_HISTORY",
                HistoricalPayrollIdentity.source_identity
                == identity_plan.source_identity,
            )
        )
        if identity_row is None:
            identity_row = HistoricalPayrollIdentity(
                id=uuid5(
                    NAMESPACE, f"{company_id}:identity:{identity_plan.source_identity}"
                ),
                company_id=company_id,
                source_system="QBO_MANUAL_PAYCHECK_HISTORY",
                **identity_plan.__dict__,
            )
            session.add(identity_row)
            created_identities += 1
        elif identity_row.evidence_digest != identity_plan.evidence_digest:
            raise ValueError("historical_payroll_identity_evidence_drift")
        else:
            identity_row.native_employee_id = identity_plan.native_employee_id
            identity_row.resolution_state = identity_plan.resolution_state
            identity_row.resolution_reason = identity_plan.resolution_reason
            identity_row.paycheck_count = identity_plan.paycheck_count
            identity_row.aggregate_gross_wages = identity_plan.aggregate_gross_wages
            identity_row.aggregate_net_wages = identity_plan.aggregate_net_wages
            identity_row.gross_wages_2026 = identity_plan.gross_wages_2026
            identity_row.net_wages_2026 = identity_plan.net_wages_2026
            identity_row.employee_taxes = identity_plan.employee_taxes
            identity_row.employer_taxes = identity_plan.employer_taxes
            identity_row.deductions = identity_plan.deductions
            identity_row.ytd_totals = cast(
                dict[str, object] | None, identity_plan.ytd_totals
            )
            identity_row.reconciliation_evidence = identity_plan.reconciliation_evidence
        identity_ids[identity_plan.source_identity] = identity_row.id

    for paycheck_plan in plan.paychecks:
        paycheck_row = await session.scalar(
            select(HistoricalPaycheck).where(
                HistoricalPaycheck.company_id == company_id,
                HistoricalPaycheck.source_identity == paycheck_plan.source_identity,
            )
        )
        if paycheck_row is None:
            paycheck_row = HistoricalPaycheck(
                id=uuid5(
                    NAMESPACE, f"{company_id}:paycheck:{paycheck_plan.source_identity}"
                ),
                company_id=company_id,
                historical_identity_id=identity_ids[paycheck_plan.identity_source],
                limitations=LIMITATIONS,
                **{
                    key: value
                    for key, value in paycheck_plan.__dict__.items()
                    if key != "identity_source"
                },
            )
            session.add(paycheck_row)
            created_paychecks += 1
        elif paycheck_row.migration_digest != paycheck_plan.migration_digest:
            raise ValueError("historical_paycheck_evidence_drift")
        else:
            paycheck_row.historical_identity_id = identity_ids[
                paycheck_plan.identity_source
            ]
            paycheck_row.native_employee_id = paycheck_plan.native_employee_id
    await session.flush()
    return {
        "identities": len(plan.identities),
        "paychecks": len(plan.paychecks),
        "created_identities": created_identities,
        "created_paychecks": created_paychecks,
        "matched_identities": sum(
            item.resolution_state == "MATCHED" for item in plan.identities
        ),
        "unresolved_identities": sum(
            item.resolution_state != "MATCHED" for item in plan.identities
        ),
        "aggregate_gross": str(plan.aggregate_gross),
        "aggregate_net": str(plan.aggregate_net),
        "gross_2026": str(plan.gross_2026),
        "net_2026": str(plan.net_2026),
        "source_manifest_sha256": plan.source_manifest_sha256,
        "wage_control_2026": dict(plan.wage_control_2026),
        "detail_control_totals": dict(plan.detail_control_totals),
        "paycheck_gross_matches_2026_wage_control": (
            plan.gross_2026 == Decimal("302958.77")
            and bool(plan.wage_control_2026.get("verified_unique"))
        ),
    }
