from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PricingSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class MarkupTierInput(PricingSchema):
    minimum_cost: Decimal = Field(ge=0)
    multiplier: Decimal = Field(ge=0)


class AdvancedAssumptions(PricingSchema):
    annual_operating_overhead: Decimal | None = Field(default=None, ge=0)
    owner_salary_burden_rate: Decimal | None = Field(default=None, ge=0, lt=1)
    direct_cost_ratio: Decimal | None = Field(default=None, ge=0, lt=1)
    payment_processing_ratio: Decimal | None = Field(default=None, ge=0, lt=1)
    annual_productive_hours: Decimal | None = Field(default=None, gt=0)
    historical_revenue_per_productive_hour: Decimal | None = Field(default=None, ge=0)
    non_operating_cash_requirement: Decimal | None = Field(default=None, ge=0)
    overhead_excludes_owner_compensation: bool | None = None
    annual_direct_labor_per_technician: Decimal | None = Field(default=None, ge=0)
    annual_truck_cost_per_technician: Decimal | None = Field(default=None, ge=0)
    annual_shared_overhead_excluding_owner_compensation: Decimal | None = Field(
        default=None, ge=0
    )
    technician_count: Decimal | None = Field(default=None, gt=0)
    annual_billable_hours_per_technician: Decimal | None = Field(default=None, gt=0)
    historical_pricing_gross_margin: Decimal | None = Field(default=None, ge=0, lt=1)
    minimum_job_charge: Decimal | None = Field(default=None, ge=0)
    rounding_increment: Decimal | None = Field(default=None, gt=0)
    material_markup_tiers: tuple[MarkupTierInput, ...] = ()
    evidence: dict[str, str] = Field(default_factory=dict)


class ObjectiveCreate(PricingSchema):
    desired_owner_salary: Decimal = Field(ge=0)
    target_net_operating_margin: Decimal = Field(ge=0, lt=1)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    advanced_assumptions: AdvancedAssumptions | None = None
    methodology_classification: str = Field(
        default="newly_designed",
        pattern=r"^(verified_historical|reconstructed|newly_designed)$",
    )
    methodology_notes: str = Field(min_length=10, max_length=2000)


class ObjectiveItem(PricingSchema):
    id: UUID
    revision: int
    desired_owner_salary: Decimal
    target_net_operating_margin: Decimal
    currency: str
    advanced_assumptions: dict[str, object]
    methodology_classification: str
    methodology_notes: str
    status: str
    version: int
    supersedes_objective_id: UUID | None
    created_by_user_id: UUID
    approved_by_user_id: UUID | None
    approved_at: datetime | None
    approval_reason: str | None
    created_at: datetime


class ApprovalRequest(PricingSchema):
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=10, max_length=500)


class BenchmarkCreate(PricingSchema):
    metric_key: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9_]+$")
    value: Decimal = Field(ge=0)
    unit: str = Field(min_length=1, max_length=60)
    source_title: str = Field(min_length=3, max_length=300)
    publisher: str = Field(min_length=2, max_length=200)
    source_uri: str | None = Field(default=None, max_length=1000)
    source_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    published_on: date
    retrieved_on: date
    definition: str = Field(min_length=10, max_length=4000)
    methodology: str = Field(min_length=10, max_length=4000)
    trade: str = Field(min_length=2, max_length=100)
    geography: str = Field(min_length=2, max_length=200)
    company_size: str = Field(min_length=2, max_length=100)
    business_segment: str = Field(min_length=2, max_length=100)
    service_mix: str = Field(min_length=2, max_length=300)

    @model_validator(mode="after")
    def dates_are_defensible(self) -> "BenchmarkCreate":
        if self.retrieved_on < self.published_on:
            raise ValueError("retrieval date cannot precede publication date")
        return self


class BenchmarkItem(PricingSchema):
    id: UUID
    metric_key: str
    value: Decimal
    unit: str
    source_title: str
    publisher: str
    source_uri: str | None
    source_digest: str
    published_on: date
    retrieved_on: date
    definition: str
    methodology: str
    applicability: dict[str, object]
    status: str
    created_at: datetime


class SensitivityScenarioInput(PricingSchema):
    name: str = Field(min_length=1, max_length=80)
    qualified_estimate_volume: Decimal = Field(ge=0)
    acceptance_rate: Decimal = Field(ge=0, le=1)


class SensitivityInput(PricingSchema):
    baseline_price: Decimal = Field(gt=0)
    proposed_price: Decimal = Field(gt=0)
    variable_cost_per_job: Decimal = Field(ge=0)
    baseline_acceptance_rate: Decimal = Field(ge=0, le=1)
    scenarios: tuple[SensitivityScenarioInput, ...] = ()
    evidence_reference: str = Field(min_length=3, max_length=500)


class PreviewRequest(PricingSchema):
    objective_id: UUID
    service_item_id: UUID | None = None
    market_supported_upper_price: Decimal | None = Field(default=None, ge=0)
    market_evidence_reference: str | None = Field(default=None, max_length=500)
    sensitivity: SensitivityInput | None = None

    @model_validator(mode="after")
    def market_price_requires_evidence(self) -> "PreviewRequest":
        if (self.market_supported_upper_price is None) != (
            self.market_evidence_reference is None
        ):
            raise ValueError(
                "market upper price and evidence reference must be provided together"
            )
        return self


class CalculationRunItem(PricingSchema):
    id: UUID
    objective_id: UUID
    service_item_id: UUID | None
    input_snapshot: dict[str, object]
    result_snapshot: dict[str, object]
    input_digest: str
    result_digest: str
    status: str
    created_at: datetime
