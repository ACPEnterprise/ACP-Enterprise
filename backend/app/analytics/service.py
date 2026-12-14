from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, ClassVar, TypedDict
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.historical import (
    HistoricalMetric,
    historical_revenue_trend,
    load_historical_analytics,
)
from app.analytics.schemas import (
    AnalyticsDrilldownEvent,
    AnalyticsDrilldownResponse,
    AnalyticsMetricKey,
    AnalyticsSummaryResponse,
    CountMetric,
    HistoricalAnalyticsResponse,
    MetricValue,
    RecentActivityItem,
    RevenueTrendPoint,
    RevenueTrendResponse,
)
from app.core.config import settings
from app.events.models import BusinessEvent


class RevenueTrendDailyValues(TypedDict):
    booked_revenue: Decimal | None
    cash_collected: Decimal | None
    booked_event_count: int
    payment_event_count: int
    excluded_booked_event_count: int
    excluded_payment_event_count: int


class AnalyticsService:
    PAYMENT_RECEIVED = "payment.received"
    ESTIMATE_APPROVED = "estimate.approved"
    CUSTOMER_CREATED = "customer.created"
    APPOINTMENT_BOOKED = "appointment.booked"

    METRIC_DEFINITIONS: ClassVar[dict[AnalyticsMetricKey, tuple[str, str, bool]]] = {
        "cash_collected": ("Cash Collected", PAYMENT_RECEIVED, True),
        "booked_revenue": ("Booked Revenue", ESTIMATE_APPROVED, True),
        "new_customers": ("New Customers", CUSTOMER_CREATED, False),
        "appointments_booked": ("Appointments Booked", APPOINTMENT_BOOKED, False),
        "total_events": ("Business Events", "*", False),
    }

    @staticmethod
    def _decimal_from_payload(
        payload: dict[str, Any],
        field_names: tuple[str, ...],
    ) -> Decimal | None:
        for field_name in field_names:
            raw_value = payload.get(field_name)

            if raw_value is None:
                continue

            try:
                parsed = Decimal(str(raw_value))
                return parsed if parsed.is_finite() else None
            except (InvalidOperation, TypeError, ValueError):
                continue

        return None

    @staticmethod
    def _completeness(observed: int, excluded: int) -> str:
        if observed == 0:
            return "NO_EVENTS"
        return "PARTIAL" if excluded else "COMPLETE"

    @staticmethod
    def _business_zone() -> ZoneInfo:
        return ZoneInfo(settings.business_timezone)

    @staticmethod
    def _source_manifest_mtime(root: str | None) -> int:
        if not root:
            return 0
        base = Path(root)
        for name in (
            "bounded-manifest.json",
            "current-source-manifest.json",
            "acquisition-package-manifest.json",
        ):
            path = base / name
            if path.is_file():
                try:
                    return path.stat().st_mtime_ns
                except OSError:
                    return 0
        return 0

    @staticmethod
    def _historical(company_id: UUID) -> HistoricalAnalyticsResponse:
        qbo_root = (
            settings.qbo_production_evidence_root
            if settings.qbo_production_acp_company_id == company_id
            else None
        )
        value = load_historical_analytics(
            settings.hcp_source4_evidence_root,
            qbo_root,
            expected_company_id=str(company_id),
            hcp_manifest_mtime_ns=AnalyticsService._source_manifest_mtime(
                settings.hcp_source4_evidence_root
            ),
            qbo_manifest_mtime_ns=AnalyticsService._source_manifest_mtime(qbo_root),
        )

        def metric(name: str, historical: HistoricalMetric) -> MetricValue:
            return MetricValue(
                name=name,
                value=historical.value,
                event_count=(historical.observed_count - historical.excluded_count),
                observed_event_count=historical.observed_count,
                excluded_event_count=historical.excluded_count,
                completeness=historical.completeness,
                authority="sealed_source_evidence",
            )

        return HistoricalAnalyticsResponse(
            available=value.available,
            authority=value.authority,
            source_systems=list(value.source_systems),
            coverage_start=value.coverage_start,
            coverage_end=value.coverage_end,
            currency=value.currency,
            customer_count=value.customer_count,
            job_count=value.job_count,
            completed_job_count=value.completed_job_count,
            appointment_count=value.appointment_count,
            invoice_count=value.invoice_count,
            payment_count=value.payment_count,
            booked_revenue=metric("Historical Booked Revenue", value.booked_revenue),
            cash_collected=metric("Historical Cash Collected", value.cash_collected),
            notes=list(value.notes),
        )

    @classmethod
    def _today_utc_range(cls) -> tuple[datetime, datetime]:
        business_zone = cls._business_zone()
        now_local = datetime.now(business_zone)

        start_local = datetime.combine(
            now_local.date(),
            time.min,
            tzinfo=business_zone,
        )

        end_local = datetime.combine(
            now_local.date(),
            time.max,
            tzinfo=business_zone,
        )

        return (
            start_local.astimezone(timezone.utc),
            end_local.astimezone(timezone.utc),
        )

    @classmethod
    def _trend_utc_range(
        cls,
        days: int,
    ) -> tuple[datetime, datetime, date]:
        business_zone = cls._business_zone()
        today_local = datetime.now(business_zone).date()
        first_date = today_local - timedelta(days=days - 1)

        start_local = datetime.combine(
            first_date,
            time.min,
            tzinfo=business_zone,
        )

        end_local = datetime.combine(
            today_local,
            time.max,
            tzinfo=business_zone,
        )

        return (
            start_local.astimezone(timezone.utc),
            end_local.astimezone(timezone.utc),
            first_date,
        )

    @classmethod
    async def get_today_summary(
        cls,
        session: AsyncSession,
        company_id: UUID,
        recent_limit: int = 10,
    ) -> AnalyticsSummaryResponse:
        period_start, period_end = cls._today_utc_range()

        statement = (
            select(BusinessEvent)
            .where(
                BusinessEvent.company_id == company_id,
                BusinessEvent.occurred_at >= period_start,
                BusinessEvent.occurred_at <= period_end,
            )
            .order_by(
                BusinessEvent.occurred_at.desc(),
                BusinessEvent.created_at.desc(),
            )
        )

        result = await session.execute(statement)
        events = list(result.scalars().all())

        cash_collected = Decimal("0.00")
        booked_revenue = Decimal("0.00")

        payment_count = 0
        estimate_count = 0
        observed_payment_count = 0
        observed_estimate_count = 0
        excluded_payment_count = 0
        excluded_estimate_count = 0
        customer_count = 0
        appointment_count = 0

        for event in events:
            if event.event_type == cls.PAYMENT_RECEIVED:
                observed_payment_count += 1
                amount = cls._decimal_from_payload(
                    event.payload,
                    ("amount", "payment_amount", "total"),
                )
                if amount is None:
                    excluded_payment_count += 1
                else:
                    payment_count += 1
                    cash_collected += amount

            elif event.event_type == cls.ESTIMATE_APPROVED:
                observed_estimate_count += 1
                amount = cls._decimal_from_payload(
                    event.payload,
                    ("amount", "approved_amount", "estimate_total", "total"),
                )
                if amount is None:
                    excluded_estimate_count += 1
                else:
                    estimate_count += 1
                    booked_revenue += amount

            elif event.event_type == cls.CUSTOMER_CREATED:
                customer_count += 1

            elif event.event_type == cls.APPOINTMENT_BOOKED:
                appointment_count += 1

        recent_activity = [
            RecentActivityItem(
                event_type=event.event_type,
                entity_type=event.entity_type,
                payload=event.payload,
                occurred_at=event.occurred_at,
            )
            for event in events[:recent_limit]
        ]

        return AnalyticsSummaryResponse(
            period_start=period_start,
            period_end=period_end,
            timezone=settings.business_timezone,
            cash_collected=MetricValue(
                name="Cash Collected Today",
                value=None
                if (excluded_payment_count and not payment_count)
                or not observed_payment_count
                else cash_collected,
                event_count=payment_count,
                observed_event_count=observed_payment_count,
                excluded_event_count=excluded_payment_count,
                completeness=cls._completeness(
                    observed_payment_count, excluded_payment_count
                ),
            ),
            booked_revenue=MetricValue(
                name="Booked Revenue Today",
                value=None
                if (excluded_estimate_count and not estimate_count)
                or not observed_estimate_count
                else booked_revenue,
                event_count=estimate_count,
                observed_event_count=observed_estimate_count,
                excluded_event_count=excluded_estimate_count,
                completeness=cls._completeness(
                    observed_estimate_count, excluded_estimate_count
                ),
            ),
            new_customers=CountMetric(
                name="New Customers Today",
                value=customer_count,
                observed_event_count=customer_count,
                completeness=cls._completeness(customer_count, 0),
            ),
            appointments_booked=CountMetric(
                name="Appointments Booked Today",
                value=appointment_count,
                observed_event_count=appointment_count,
                completeness=cls._completeness(appointment_count, 0),
            ),
            total_events=CountMetric(
                name="Business Events Today",
                value=len(events),
                observed_event_count=len(events),
                completeness=cls._completeness(len(events), 0),
            ),
            recent_activity=recent_activity,
            historical=cls._historical(company_id),
        )

    @classmethod
    async def get_revenue_trend(
        cls,
        session: AsyncSession,
        company_id: UUID,
        days: int = 7,
        basis: str = "native_business_events",
    ) -> RevenueTrendResponse:
        if basis == "historical_source_evidence":
            qbo_root = (
                settings.qbo_production_evidence_root
                if settings.qbo_production_acp_company_id == company_id
                else None
            )
            historical = load_historical_analytics(
                settings.hcp_source4_evidence_root,
                qbo_root,
                expected_company_id=str(company_id),
                hcp_manifest_mtime_ns=cls._source_manifest_mtime(
                    settings.hcp_source4_evidence_root
                ),
                qbo_manifest_mtime_ns=cls._source_manifest_mtime(qbo_root),
            )
            start, end, source_points = historical_revenue_trend(historical, days)
            if start is None or end is None:
                return RevenueTrendResponse(
                    period_start=datetime.now(timezone.utc),
                    period_end=datetime.now(timezone.utc),
                    timezone=settings.business_timezone,
                    days=days,
                    authority="sealed_source_evidence",
                    completeness="NO_EVENTS",
                    basis="historical_source_evidence",
                    currency=historical.currency,
                    points=[],
                )
            points = [
                RevenueTrendPoint(
                    date=day,
                    booked_revenue=values[0],
                    cash_collected=values[1],
                    booked_event_count=int(values[2]),
                    payment_event_count=int(values[3]),
                    excluded_booked_event_count=int(values[4]),
                    excluded_payment_event_count=int(values[5]),
                )
                for day, values in source_points
            ]
            excluded = sum(
                point.excluded_booked_event_count + point.excluded_payment_event_count
                for point in points
            )
            observed = sum(
                point.booked_event_count
                + point.payment_event_count
                + point.excluded_booked_event_count
                + point.excluded_payment_event_count
                for point in points
            )
            return RevenueTrendResponse(
                period_start=datetime.combine(
                    start, time.min, tzinfo=cls._business_zone()
                ).astimezone(timezone.utc),
                period_end=datetime.combine(
                    end, time.max, tzinfo=cls._business_zone()
                ).astimezone(timezone.utc),
                timezone=settings.business_timezone,
                days=days,
                authority="sealed_source_evidence",
                completeness=cls._completeness(observed, excluded),
                excluded_event_count=excluded,
                basis="historical_source_evidence",
                currency=historical.currency,
                points=points,
            )

        period_start, period_end, first_date = cls._trend_utc_range(days)
        business_zone = cls._business_zone()

        statement = (
            select(BusinessEvent)
            .where(
                BusinessEvent.company_id == company_id,
                BusinessEvent.occurred_at >= period_start,
                BusinessEvent.occurred_at <= period_end,
                BusinessEvent.event_type.in_(
                    [cls.PAYMENT_RECEIVED, cls.ESTIMATE_APPROVED]
                ),
            )
            .order_by(BusinessEvent.occurred_at.asc())
        )

        result = await session.execute(statement)
        events = list(result.scalars().all())

        daily_values: dict[date, RevenueTrendDailyValues] = {}

        for offset in range(days):
            day = first_date + timedelta(days=offset)
            daily_values[day] = {
                "booked_revenue": Decimal("0.00"),
                "cash_collected": Decimal("0.00"),
                "booked_event_count": 0,
                "payment_event_count": 0,
                "excluded_booked_event_count": 0,
                "excluded_payment_event_count": 0,
            }

        for event in events:
            local_date = event.occurred_at.astimezone(business_zone).date()
            values = daily_values.get(local_date)

            if values is None:
                continue

            if event.event_type == cls.ESTIMATE_APPROVED:
                amount = cls._decimal_from_payload(
                    event.payload,
                    ("amount", "approved_amount", "estimate_total", "total"),
                )
                if amount is None:
                    values["excluded_booked_event_count"] += 1
                    if not values["booked_event_count"]:
                        values["booked_revenue"] = None
                else:
                    values["booked_revenue"] = (
                        values["booked_revenue"] or Decimal()
                    ) + amount
                    values["booked_event_count"] += 1

            elif event.event_type == cls.PAYMENT_RECEIVED:
                amount = cls._decimal_from_payload(
                    event.payload,
                    ("amount", "payment_amount", "total"),
                )
                if amount is None:
                    values["excluded_payment_event_count"] += 1
                    if not values["payment_event_count"]:
                        values["cash_collected"] = None
                else:
                    values["cash_collected"] = (
                        values["cash_collected"] or Decimal()
                    ) + amount
                    values["payment_event_count"] += 1

        points = [
            RevenueTrendPoint(
                date=day,
                booked_revenue=values["booked_revenue"],
                cash_collected=values["cash_collected"],
                booked_event_count=values["booked_event_count"],
                payment_event_count=values["payment_event_count"],
                excluded_booked_event_count=values["excluded_booked_event_count"],
                excluded_payment_event_count=values["excluded_payment_event_count"],
            )
            for day, values in daily_values.items()
        ]

        excluded_event_count = sum(
            value["excluded_booked_event_count"] + value["excluded_payment_event_count"]
            for value in daily_values.values()
        )
        observed_event_count = sum(
            value["booked_event_count"]
            + value["payment_event_count"]
            + value["excluded_booked_event_count"]
            + value["excluded_payment_event_count"]
            for value in daily_values.values()
        )
        return RevenueTrendResponse(
            period_start=period_start,
            period_end=period_end,
            timezone=settings.business_timezone,
            days=days,
            completeness=cls._completeness(observed_event_count, excluded_event_count),
            excluded_event_count=excluded_event_count,
            basis="native_business_events",
            currency="USD" if observed_event_count else None,
            points=points,
        )

    @classmethod
    async def get_metric_detail(
        cls,
        session: AsyncSession,
        *,
        company_id: UUID,
        company_name: str,
        metric: AnalyticsMetricKey,
        period_start: datetime | None = None,
        period_end: datetime | None = None,
    ) -> AnalyticsDrilldownResponse:
        definition = cls.METRIC_DEFINITIONS.get(metric)
        if definition is None:
            raise ValueError("Unsupported analytics metric.")
        if (period_start is None) != (period_end is None):
            raise ValueError("Both period_start and period_end are required together.")
        if period_start is None or period_end is None:
            period_start, period_end = cls._today_utc_range()
        if period_start >= period_end:
            raise ValueError("period_start must be before period_end.")

        metric_name, event_type, has_amount = definition
        statement = (
            select(BusinessEvent)
            .where(
                BusinessEvent.company_id == company_id,
                BusinessEvent.occurred_at >= period_start,
                BusinessEvent.occurred_at <= period_end,
            )
            .order_by(BusinessEvent.occurred_at.desc(), BusinessEvent.created_at.desc())
        )
        if event_type != "*":
            statement = statement.where(BusinessEvent.event_type == event_type)

        events = list((await session.execute(statement)).scalars().all())
        included = 0
        excluded = 0
        total = Decimal("0.00")
        detail_events: list[AnalyticsDrilldownEvent] = []
        for event in events:
            amount_fields = (
                ("amount", "payment_amount", "total")
                if metric == "cash_collected"
                else ("amount", "approved_amount", "estimate_total", "total")
            )
            amount = (
                cls._decimal_from_payload(event.payload, amount_fields)
                if has_amount
                else None
            )
            if has_amount:
                if amount is None:
                    excluded += 1
                else:
                    included += 1
                    total += amount
            else:
                included += 1
            detail_events.append(
                AnalyticsDrilldownEvent(
                    id=event.id,
                    event_type=event.event_type,
                    entity_type=event.entity_type,
                    entity_id=event.entity_id,
                    occurred_at=event.occurred_at,
                    amount=amount,
                )
            )

        value: Decimal | None = total if has_amount else Decimal(included)
        if has_amount and excluded and not included:
            value = None
        return AnalyticsDrilldownResponse(
            metric=metric,
            metric_name=metric_name,
            company_id=company_id,
            company_name=company_name,
            period_start=period_start,
            period_end=period_end,
            timezone=settings.business_timezone,
            value=value,
            event_count=included,
            observed_event_count=len(events),
            excluded_event_count=excluded,
            completeness=cls._completeness(len(events), excluded),
            events=detail_events,
        )
