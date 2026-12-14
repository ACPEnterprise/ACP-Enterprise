"""Non-mutating preview engine for historical Payroll workbook recovery.

The preview deliberately does not create Payroll runs, checks, liabilities, or
YTD balances. It turns a CSV/XLSX source into deterministic, reviewable rows
that a later governed commit can consume.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from app.customer_import.engine import _csv_rows, _xlsx_rows


class HistoricalPayrollImportError(ValueError):
    """A source workbook cannot be safely previewed."""


_ALIASES: dict[str, tuple[str, ...]] = {
    "employee": ("employee", "employee name", "employee_name", "name"),
    "employee_number": (
        "employee number",
        "employee_number",
        "employee id",
        "employee_id",
    ),
    "source_employee_reference": (
        "source employee",
        "source_employee",
        "source employee reference",
    ),
    "period_start": ("period start", "period_start", "pay period start"),
    "period_end": ("period end", "period_end", "pay period end"),
    "pay_date": ("pay date", "pay_date", "payment date", "check date"),
    "check_number": ("check number", "check_number", "check no", "check #"),
    "regular_hours": ("regular hours", "regular_hours", "hours"),
    "overtime_hours": ("overtime hours", "overtime_hours", "ot hours"),
    "salary": ("salary", "salary amount"),
    "commission": ("commission", "commissions"),
    "bonus": ("bonus", "bonuses"),
    "other_earnings": ("other earnings", "other_earnings"),
    "gross": ("gross", "gross pay", "gross wages", "gross_wages"),
    "federal_withholding": (
        "federal withholding",
        "federal_withholding",
        "federal tax",
    ),
    "state_withholding": ("state withholding", "state_withholding", "state tax"),
    "social_security": ("social security", "social_security", "social security tax"),
    "medicare": ("medicare", "medicare tax"),
    "employee_taxes": (
        "employee taxes",
        "employee_taxes",
        "employee tax",
        "employee tax total",
    ),
    "deductions": ("deductions", "other deductions", "deduction total"),
    "employer_taxes": ("employer taxes", "employer_taxes", "employer tax"),
    "federal_taxable_wages": ("federal taxable wages", "federal_taxable_wages"),
    "social_security_wages": ("social security wages", "social_security_wages"),
    "medicare_wages": ("medicare wages", "medicare_wages"),
    "state_taxable_wages": ("state taxable wages", "state_taxable_wages"),
    "net": ("net", "net pay", "net wages", "net_wages"),
    "payment_method": ("payment method", "payment_method", "method"),
    "source_reference": (
        "source reference",
        "source_reference",
        "document reference",
        "reference",
    ),
    "supporting_document": (
        "supporting document",
        "supporting_document",
        "document",
        "source document",
    ),
}

_REQUIRED = ("employee", "period_start", "period_end", "pay_date", "gross", "net")
_MONEY_FIELDS = (
    "salary",
    "commission",
    "bonus",
    "other_earnings",
    "gross",
    "federal_withholding",
    "state_withholding",
    "social_security",
    "medicare",
    "employee_taxes",
    "deductions",
    "employer_taxes",
    "net",
)
_TAXABLE_FIELDS = (
    "federal_taxable_wages",
    "social_security_wages",
    "medicare_wages",
    "state_taxable_wages",
)


def _header(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _name(value: object) -> str:
    text = (
        unicodedata.normalize("NFKD", str(value or ""))
        .encode("ascii", "ignore")
        .decode()
    )
    return " ".join(re.sub(r"[^a-zA-Z0-9]+", " ", text).casefold().split())


def _money(value: object) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return Decimal(str(value).replace(",", "").replace("$", "")).quantize(
            Decimal("0.01")
        )
    except (InvalidOperation, ValueError) as error:
        raise HistoricalPayrollImportError(
            f"invalid monetary value: {value!r}"
        ) from error


def _date(value: object) -> date | None:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        # Excel date-formatted cells are returned by the shared workbook
        # reader as serial days. Convert the source value deterministically.
        try:
            serial = Decimal(text)
            if serial == serial.to_integral_value() and Decimal(1) <= serial <= Decimal(
                2958465
            ):
                return (
                    datetime(1899, 12, 30, tzinfo=timezone.utc)
                    + timedelta(days=int(serial))
                ).date()
        except (InvalidOperation, ValueError, OverflowError):
            pass
        raise HistoricalPayrollImportError(f"invalid date: {value!r}") from error


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(frozen=True)
class HistoricalPayrollPreviewRow:
    row_number: int
    employee: str
    employee_id: str | None
    source_employee_reference: str | None
    period_start: date | None
    period_end: date | None
    pay_date: date | None
    check_number: str | None
    gross: Decimal | None
    net: Decimal | None
    employee_taxes: Decimal | None
    deductions: Decimal | None
    employer_taxes: Decimal | None
    status: str
    match_reason: str
    duplicate_of: str | None
    errors: tuple[str, ...]
    source_reference: str | None
    supporting_document: str | None
    source_payload: Mapping[str, object]
    row_digest: str


@dataclass(frozen=True)
class HistoricalPayrollPreview:
    source_sha256: str
    file_format: str
    mapped_columns: Mapping[str, str]
    rows: tuple[HistoricalPayrollPreviewRow, ...]
    period_totals: tuple[Mapping[str, object], ...]
    employee_totals: tuple[Mapping[str, object], ...]
    counts: Mapping[str, int]
    source_totals: Mapping[str, str | int]
    existing_overlap_count: int
    preview_digest: str


def _column_mapping(
    headers: Sequence[str], requested: Mapping[str, str] | None
) -> dict[str, str]:
    normalized = {_header(header): header for header in headers}
    result: dict[str, str] = {}
    if requested:
        for canonical, source in requested.items():
            if source not in headers:
                raise HistoricalPayrollImportError(f"mapped column is absent: {source}")
            result[canonical] = source
    for canonical, aliases in _ALIASES.items():
        if canonical in result:
            continue
        for alias in aliases:
            if _header(alias) in normalized:
                result[canonical] = normalized[_header(alias)]
                break
    return result


def _value(row: Mapping[str, str], mapping: Mapping[str, str], key: str) -> str | None:
    source = mapping.get(key)
    return row.get(source) if source else None


def preview_historical_payroll(
    content: bytes,
    *,
    filename: str,
    employees: Sequence[Mapping[str, object]] = (),
    existing_records: Sequence[Mapping[str, object]] = (),
    column_mapping: Mapping[str, str] | None = None,
) -> HistoricalPayrollPreview:
    """Parse and reconcile a workbook without writing any payroll record."""
    suffix = filename.casefold().rsplit(".", 1)[-1] if "." in filename else ""
    if suffix in {"xlsx", "xlsm"}:
        file_format, raw_rows = _xlsx_rows(content)
    elif suffix in {"csv", "tsv"}:
        file_format, raw_rows = _csv_rows(content)
    else:
        raise HistoricalPayrollImportError(
            "supported historical Payroll files are CSV, TSV, XLSX, or XLSM"
        )
    headers = tuple(raw_rows[0].keys()) if raw_rows else ()
    mapping = _column_mapping(headers, column_mapping)
    missing = [key for key in _REQUIRED if key not in mapping]
    if missing:
        raise HistoricalPayrollImportError(
            f"required columns need mapping: {', '.join(missing)}"
        )

    by_number: dict[str, list[Mapping[str, object]]] = defaultdict(list)
    by_name: dict[str, list[Mapping[str, object]]] = defaultdict(list)
    for employee_record in employees:
        number = str(employee_record.get("employee_number") or "").strip().casefold()
        name = _name(
            employee_record.get("display_name") or employee_record.get("name")
        )
        if number:
            by_number[number].append(employee_record)
        if name:
            by_name[name].append(employee_record)

    existing_keys = {
        (
            str(item.get("employee_key") or item.get("employee_id") or "").casefold(),
            str(item.get("pay_date") or ""),
            str(item.get("check_number") or "").casefold(),
            str(item.get("gross") or item.get("gross_wages") or ""),
            str(item.get("net") or item.get("net_wages") or ""),
        )
        for item in existing_records
    }
    seen: dict[tuple[str, str, str, str, str], int] = {}
    rows: list[HistoricalPayrollPreviewRow] = []
    for index, raw in enumerate(raw_rows, start=2):
        employee = (_value(raw, mapping, "employee") or "").strip()
        employee_number = (_value(raw, mapping, "employee_number") or "").strip()
        employee_ref = (
            _value(raw, mapping, "source_employee_reference") or ""
        ).strip() or None
        matches = (
            by_number.get(employee_number.casefold(), [])
            if employee_number
            else by_name.get(_name(employee), [])
        )
        matched_id = (
            str(matches[0].get("id"))
            if len(matches) == 1 and matches[0].get("id")
            else None
        )
        errors: list[str] = []
        if not employee:
            errors.append("employee_missing")
        if len(matches) > 1:
            errors.append("employee_match_ambiguous")
        if not matches:
            errors.append("employee_unmatched")
        parsed_dates: dict[str, date | None] = {}
        for field_name in ("period_start", "period_end", "pay_date"):
            try:
                parsed_dates[field_name] = _date(
                    _value(raw, mapping, field_name)
                )
            except HistoricalPayrollImportError:
                errors.append(f"{field_name}_invalid")
                parsed_dates[field_name] = None
        parsed_money: dict[str, Decimal | None] = {}
        for field_name in (*_MONEY_FIELDS, *_TAXABLE_FIELDS):
            try:
                parsed_money[field_name] = _money(
                    _value(raw, mapping, field_name)
                )
            except HistoricalPayrollImportError:
                errors.append(f"{field_name}_invalid")
                parsed_money[field_name] = None
        period_start = parsed_dates["period_start"]
        period_end = parsed_dates["period_end"]
        pay_date = parsed_dates["pay_date"]
        gross = parsed_money["gross"]
        net = parsed_money["net"]
        if period_start is None:
            errors.append("period_start_missing")
        if period_end is None:
            errors.append("period_end_missing")
        if pay_date is None:
            errors.append("pay_date_missing")
        if gross is None:
            errors.append("gross_missing")
        if net is None:
            errors.append("net_missing")
        if period_start is not None and period_end is not None and period_end < period_start:
            errors.append("period_reversed")
        if pay_date is not None and period_end is not None and pay_date < period_end:
            errors.append("pay_date_before_period_end")
        if gross is not None and net is not None and net > gross:
            errors.append("net_exceeds_gross")
        employee_key = (
            matched_id or employee_ref or employee_number or _name(employee)
        ).casefold()
        key = (
            employee_key,
            str(pay_date or ""),
            (_value(raw, mapping, "check_number") or "").casefold(),
            str(gross or ""),
            str(net or ""),
        )
        duplicate_of = None
        if key in seen:
            duplicate_of = f"row:{seen[key]}"
            errors.append("duplicate_within_import")
        elif key in existing_keys:
            errors.append("duplicate_existing_payroll")
            duplicate_of = "existing-payroll"
        else:
            seen[key] = index
        status = (
            "READY"
            if not errors
            else (
                "DUPLICATE"
                if any(item.startswith("duplicate") for item in errors)
                else "HELD"
            )
        )
        payload = {
            canonical: raw.get(source) for canonical, source in mapping.items()
        }
        tax_values = [
            parsed_money.get(field_name)
            for field_name in (
                "federal_withholding",
                "state_withholding",
                "social_security",
                "medicare",
            )
        ]
        component_taxes = (
            None
            if all(value is None for value in tax_values)
            else sum(
                (value or Decimal(0) for value in tax_values), Decimal(0)
            ).quantize(Decimal("0.01"))
        )
        supplied_taxes = parsed_money.get("employee_taxes")
        employee_taxes = (
            supplied_taxes if supplied_taxes is not None else component_taxes
        )
        if (
            supplied_taxes is not None
            and component_taxes is not None
            and supplied_taxes != component_taxes
        ):
            errors.append("employee_taxes_mismatch")
        rows.append(
            HistoricalPayrollPreviewRow(
                index,
                employee,
                matched_id,
                employee_ref,
                period_start,
                period_end,
                pay_date,
                (_value(raw, mapping, "check_number") or "").strip() or None,
                gross,
                net,
                employee_taxes,
                parsed_money["deductions"],
                parsed_money["employer_taxes"],
                status,
                "matched_employee" if matched_id else "unresolved_employee",
                duplicate_of,
                tuple(sorted(set(errors))),
                (_value(raw, mapping, "source_reference") or "").strip() or None,
                (_value(raw, mapping, "supporting_document") or "").strip() or None,
                payload,
                _digest(payload),
            )
        )

    def total(
        rows_for_total: Sequence[HistoricalPayrollPreviewRow], field: str
    ) -> tuple[str, int]:
        values = [getattr(row, field) for row in rows_for_total]
        unknown = sum(value is None for value in values)
        known_values = [value for value in values if value is not None]
        known = sum(known_values, Decimal(0)).quantize(Decimal("0.01"))
        return ("UNKNOWN" if unknown else str(known), unknown)

    period_groups: dict[
        tuple[date | None, date | None, date | None], list[HistoricalPayrollPreviewRow]
    ] = defaultdict(list)
    employee_groups: dict[str, list[HistoricalPayrollPreviewRow]] = defaultdict(list)
    for row in rows:
        period_groups[(row.period_start, row.period_end, row.pay_date)].append(row)
        employee_groups[row.employee].append(row)
    period_totals = tuple(
        {
            "period_start": start,
            "period_end": end,
            "pay_date": pay_date,
            "rows": len(group),
            "gross": total(group, "gross")[0],
            "gross_unknown_rows": total(group, "gross")[1],
            "net": total(group, "net")[0],
            "net_unknown_rows": total(group, "net")[1],
            "held": sum(row.status == "HELD" for row in group),
            "duplicates": sum(row.status == "DUPLICATE" for row in group),
        }
        for (start, end, pay_date), group in sorted(
            period_groups.items(), key=lambda item: str(item[0])
        )
    )
    employee_totals = tuple(
        {
            "employee": employee,
            "rows": len(group),
            "gross": total(group, "gross")[0],
            "gross_unknown_rows": total(group, "gross")[1],
            "net": total(group, "net")[0],
            "net_unknown_rows": total(group, "net")[1],
            "held": sum(row.status == "HELD" for row in group),
            "duplicates": sum(row.status == "DUPLICATE" for row in group),
        }
        for employee, group in sorted(employee_groups.items())
    )
    counts = Counter(row.status for row in rows)
    counts.update(
        {
            "source_rows": len(rows),
            "ready": counts.get("READY", 0),
            "held": counts.get("HELD", 0),
            "duplicates": counts.get("DUPLICATE", 0),
        }
    )
    return HistoricalPayrollPreview(
        source_sha256=hashlib.sha256(content).hexdigest(),
        file_format=file_format,
        mapped_columns=mapping,
        rows=tuple(rows),
        period_totals=period_totals,
        employee_totals=employee_totals,
        counts=dict(counts),
        source_totals={
            "gross": total(rows, "gross")[0],
            "gross_unknown_rows": total(rows, "gross")[1],
            "net": total(rows, "net")[0],
            "net_unknown_rows": total(rows, "net")[1],
        },
        existing_overlap_count=sum(
            row.status == "DUPLICATE" and row.duplicate_of == "existing-payroll"
            for row in rows
        ),
        preview_digest=_digest(
            {
                "source": hashlib.sha256(content).hexdigest(),
                "rows": [row.row_digest for row in rows],
            }
        ),
    )
