"""Read-only historical analytics projections from sealed HCP and QBO evidence.

Historical source evidence is deliberately kept separate from native business
events.  This module never creates events, posts accounting entries, or merges
HCP and QBO monetary records.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any, TypeAlias

from app.qbo_source.bounded_evidence import (
    latest_bounded_evidence,
    load_bounded_envelopes,
)


@dataclass(frozen=True)
class HistoricalMetric:
    value: Decimal | None
    observed_count: int
    excluded_count: int

    @property
    def completeness(self) -> str:
        if self.observed_count == 0:
            return "NO_EVENTS"
        return "PARTIAL" if self.excluded_count else "COMPLETE"


HistoricalRevenuePoint: TypeAlias = tuple[
    Decimal | None,
    Decimal | None,
    int,
    int,
    int,
    int,
]
HcpProjection: TypeAlias = tuple[int, int, int, int, date | None, date | None]
QboProjection: TypeAlias = tuple[
    int,
    int,
    HistoricalMetric,
    HistoricalMetric,
    date | None,
    date | None,
    dict[date, HistoricalRevenuePoint],
]


@dataclass
class _RevenuePointAccumulator:
    booked_revenue: Decimal = Decimal(0)
    cash_collected: Decimal = Decimal(0)
    booked_event_count: int = 0
    payment_event_count: int = 0
    excluded_booked_event_count: int = 0
    excluded_payment_event_count: int = 0

    def as_point(self) -> HistoricalRevenuePoint:
        return (
            self.booked_revenue,
            self.cash_collected,
            self.booked_event_count,
            self.payment_event_count,
            self.excluded_booked_event_count,
            self.excluded_payment_event_count,
        )


@dataclass(frozen=True)
class HistoricalAnalytics:
    available: bool
    authority: str
    source_systems: tuple[str, ...]
    coverage_start: date | None
    coverage_end: date | None
    currency: str | None
    customer_count: int
    job_count: int
    completed_job_count: int
    appointment_count: int
    invoice_count: int
    payment_count: int
    booked_revenue: HistoricalMetric
    cash_collected: HistoricalMetric
    notes: tuple[str, ...]
    revenue_points: Mapping[date, HistoricalRevenuePoint]


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def _date(value: object) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None


def _page_rows(root: Path, family: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted((root / "raw" / family).glob("*.json")):
        try:
            value = json.loads(path.read_bytes())
        except (OSError, ValueError):
            continue
        page = value.get(family)
        if isinstance(page, list):
            rows.extend(item for item in page if isinstance(item, dict))
    return rows


def _job_details(root: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for path in sorted((root / "raw" / "job-details").glob("*.json")):
        try:
            value = json.loads(path.read_bytes())
        except (OSError, ValueError):
            continue
        if isinstance(value, dict) and isinstance(value.get("id"), str):
            result[value["id"]] = value
    return result


def _hcp_projection(root: Path) -> tuple[int, int, int, int, date | None, date | None]:
    customers = _page_rows(root, "customers")
    jobs = _page_rows(root, "jobs")
    details = _job_details(root)
    merged_jobs = [{**job, **details.get(str(job.get("id")), {})} for job in jobs]
    completed = 0
    dates: list[date] = []
    for job in merged_jobs:
        status = str(job.get("work_status") or job.get("status") or "").casefold()
        if status in {
            "completed",
            "complete",
            "complete rated",
            "complete unrated",
            "closed",
            "finished",
        }:
            completed += 1
        schedule = job.get("schedule")
        scheduled = (
            schedule.get("scheduled_start") if isinstance(schedule, Mapping) else None
        )
        scheduled = scheduled or job.get("start_time") or job.get("service_date")
        parsed = _date(scheduled)
        if parsed:
            dates.append(parsed)

    appointment_count = 0
    for path in sorted((root / "raw" / "appointments").glob("*.json")):
        try:
            value = json.loads(path.read_bytes())
        except (OSError, ValueError):
            continue
        appointments = value.get("appointments")
        if isinstance(appointments, list):
            appointment_count += sum(
                1 for item in appointments if isinstance(item, dict)
            )

    return (
        len(customers),
        len(merged_jobs),
        completed,
        appointment_count,
        min(dates) if dates else None,
        max(dates) if dates else None,
    )


def _qbo_projection(
    root: Path,
) -> QboProjection:
    packet = latest_bounded_evidence(root)
    if packet is None:
        empty = HistoricalMetric(None, 0, 0)
        return 0, 0, empty, empty, None, None, {}

    invoice_total = Decimal(0)
    payment_total = Decimal(0)
    invoice_count = payment_count = 0
    invoice_excluded = payment_excluded = 0
    dates: list[date] = []
    points: defaultdict[date, _RevenuePointAccumulator] = defaultdict(
        _RevenuePointAccumulator
    )
    for _, envelope in load_bounded_envelopes(packet):
        family = envelope.native_entity_type.casefold()
        meaning = envelope.source_accounting_meaning
        record_date = _date(
            meaning.get("TxnDate")
            or meaning.get("PaymentDate")
            or envelope.source_created_at
            or envelope.source_updated_at
        )
        amount = _decimal(
            meaning.get("TotalAmt") or meaning.get("Amount") or meaning.get("Balance")
        )
        if family not in {"invoice", "payment"}:
            continue
        if record_date:
            dates.append(record_date)
        if family == "invoice":
            if amount is None or record_date is None:
                invoice_excluded += 1
            else:
                invoice_count += 1
                invoice_total += amount
                values = points[record_date]
                values.booked_revenue += amount
                values.booked_event_count += 1
        else:
            if amount is None or record_date is None:
                payment_excluded += 1
            else:
                payment_count += 1
                payment_total += amount
                values = points[record_date]
                values.cash_collected += amount
                values.payment_event_count += 1

    return (
        invoice_count,
        payment_count,
        HistoricalMetric(
            invoice_total if invoice_count else None,
            invoice_count + invoice_excluded,
            invoice_excluded,
        ),
        HistoricalMetric(
            payment_total if payment_count else None,
            payment_count + payment_excluded,
            payment_excluded,
        ),
        min(dates) if dates else None,
        max(dates) if dates else None,
        {day: values.as_point() for day, values in points.items()},
    )


@lru_cache(maxsize=4)
def load_historical_analytics(
    hcp_root_text: str | None,
    qbo_root_text: str | None,
    expected_company_id: str | None = None,
    hcp_manifest_mtime_ns: int = 0,
    qbo_manifest_mtime_ns: int = 0,
) -> HistoricalAnalytics:
    del hcp_manifest_mtime_ns, qbo_manifest_mtime_ns
    hcp_values: HcpProjection = (0, 0, 0, 0, None, None)
    if hcp_root_text:
        root = Path(hcp_root_text)
        if root.is_dir():
            manifest_path = root / "acquisition-package-manifest.json"
            if not manifest_path.is_file():
                manifest_path = root / "current-source-manifest.json"
            try:
                manifest = json.loads(manifest_path.read_bytes())
                if expected_company_id is None or str(
                    manifest.get("company_id") or ""
                ) == str(expected_company_id):
                    hcp_values = _hcp_projection(root)
            except (OSError, ValueError, TypeError):
                pass

    qbo_values: QboProjection = (
        0,
        0,
        HistoricalMetric(None, 0, 0),
        HistoricalMetric(None, 0, 0),
        None,
        None,
        {},
    )
    if qbo_root_text:
        root = Path(qbo_root_text)
        if root.is_dir():
            try:
                qbo_values = _qbo_projection(root)
            except (OSError, ValueError, KeyError):
                pass

    coverage = [
        value
        for value in (*hcp_values[4:], *qbo_values[4:6])
        if isinstance(value, date)
    ]
    available = (
        any(value > 0 for value in hcp_values[:4])
        or qbo_values[2].observed_count > 0
        or qbo_values[3].observed_count > 0
    )
    notes = (
        "HCP counts are source-backed operational history and are not native business events.",
        "QBO invoices and payments are the sole monetary source for this projection; HCP invoice/payment evidence is not added to the totals.",
        "Historical source evidence remains read-only and may contain unresolved reconciliation exceptions.",
    )
    return HistoricalAnalytics(
        available=available,
        authority="HCP_SOURCE_BACKED_OPERATIONAL_HISTORY_AND_QBO_SOURCE_EVIDENCE",
        source_systems=("housecall_pro", "quickbooks_online"),
        coverage_start=min(coverage) if coverage else None,
        coverage_end=max(coverage) if coverage else None,
        currency="USD"
        if qbo_values[2].observed_count or qbo_values[3].observed_count
        else None,
        customer_count=hcp_values[0],
        job_count=hcp_values[1],
        completed_job_count=hcp_values[2],
        appointment_count=hcp_values[3],
        invoice_count=qbo_values[0],
        payment_count=qbo_values[1],
        booked_revenue=qbo_values[2],
        cash_collected=qbo_values[3],
        notes=notes,
        revenue_points=qbo_values[6],
    )


def historical_revenue_trend(
    data: HistoricalAnalytics, days: int
) -> tuple[date | None, date | None, list[tuple[date, HistoricalRevenuePoint]]]:
    if not data.revenue_points or data.coverage_end is None:
        return None, None, []
    end = data.coverage_end
    start = end - timedelta(days=days - 1)
    points: list[tuple[date, HistoricalRevenuePoint]] = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        values = data.revenue_points.get(day, (None, None, 0, 0, 0, 0))
        points.append((day, values))
    return start, end, points
