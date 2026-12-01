from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class MetricValue(BaseModel):
    name: str
    value: Decimal | None = Decimal("0.00")
    event_count: int = 0
    observed_event_count: int = 0
    excluded_event_count: int = 0
    completeness: str = "NO_EVENTS"
    authority: str = "business_event_projection"


class CountMetric(BaseModel):
    name: str
    value: int = 0
    observed_event_count: int = 0
    completeness: str = "NO_EVENTS"
    authority: str = "business_event_projection"


class HistoricalAnalyticsResponse(BaseModel):
    available: bool = False
    authority: str = "historical_source_evidence"
    source_systems: list[str] = Field(default_factory=list)
    coverage_start: date | None = None
    coverage_end: date | None = None
    currency: str | None = None
    customer_count: int = 0
    job_count: int = 0
    completed_job_count: int = 0
    appointment_count: int = 0
    invoice_count: int = 0
    payment_count: int = 0
    booked_revenue: MetricValue
    cash_collected: MetricValue
    notes: list[str] = Field(default_factory=list)


class RecentActivityItem(BaseModel):
    event_type: str
    entity_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime


class AnalyticsSummaryResponse(BaseModel):
    period_start: datetime
    period_end: datetime
    timezone: str

    cash_collected: MetricValue
    booked_revenue: MetricValue
    new_customers: CountMetric
    appointments_booked: CountMetric
    total_events: CountMetric

    recent_activity: list[RecentActivityItem]
    historical: HistoricalAnalyticsResponse | None = None


AnalyticsMetricKey = Literal[
    "cash_collected",
    "booked_revenue",
    "new_customers",
    "appointments_booked",
    "total_events",
]


class AnalyticsDrilldownEvent(BaseModel):
    id: UUID
    event_type: str
    entity_type: str
    entity_id: UUID | None
    occurred_at: datetime
    amount: Decimal | None = None


class AnalyticsDrilldownResponse(BaseModel):
    metric: AnalyticsMetricKey
    metric_name: str
    company_id: UUID
    company_name: str
    period_start: datetime
    period_end: datetime
    timezone: str
    value: Decimal | None
    event_count: int
    observed_event_count: int
    excluded_event_count: int
    completeness: str
    authority: str = "business_event_projection"
    events: list[AnalyticsDrilldownEvent]


class RevenueTrendPoint(BaseModel):
    date: date
    booked_revenue: Decimal | None = Decimal("0.00")
    cash_collected: Decimal | None = Decimal("0.00")
    booked_event_count: int = 0
    payment_event_count: int = 0
    excluded_booked_event_count: int = 0
    excluded_payment_event_count: int = 0


class RevenueTrendResponse(BaseModel):
    period_start: datetime
    period_end: datetime
    timezone: str
    days: int
    authority: str = "business_event_projection"
    completeness: str = "NO_EVENTS"
    excluded_event_count: int = 0
    basis: str = "native_business_events"
    currency: str | None = None
    points: list[RevenueTrendPoint]
