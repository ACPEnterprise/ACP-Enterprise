#!/usr/bin/env python3
"""Deterministic reference scenarios for owner-directed pricing architecture.

This is a planning model, not the production pricing engine. It uses only
explicit scenario inputs, performs no provider or database access, and never
publishes a price. The checked examples are synthetic and are not All County
financial facts or industry benchmarks.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

CENT = Decimal("0.01")
RATE = Decimal("0.000001")
CONTRACT_VERSION = "twelvehats.owner-pricing-objectives.reference.v1"


def decimal(value: str | int) -> Decimal:
    return Decimal(str(value))


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def rate(value: Decimal) -> Decimal:
    return value.quantize(RATE, rounding=ROUND_HALF_UP)


def canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            default=_json_default,
        ).encode("utf-8")
    ).hexdigest()


def _json_default(value: object) -> object:
    if isinstance(value, Decimal):
        return format(value, "f")
    raise TypeError(f"unsupported canonical value: {type(value).__name__}")


@dataclass(frozen=True)
class OwnerObjectives:
    desired_annual_salary: Decimal
    target_net_operating_margin: Decimal

    def __post_init__(self) -> None:
        if self.desired_annual_salary < 0:
            raise ValueError("desired owner salary cannot be negative")
        if not Decimal(0) <= self.target_net_operating_margin < Decimal(1):
            raise ValueError("target net operating margin must be in [0, 1)")


@dataclass(frozen=True)
class FinancialEvidence:
    non_owner_operating_overhead: Decimal
    owner_salary_burden_rate: Decimal
    direct_cost_ratio: Decimal
    price_dependent_cost_ratio: Decimal
    non_operating_cash_requirement: Decimal
    current_annual_revenue: Decimal
    evidence_digest: str
    owner_salary_excluded_from_overhead: bool = True
    distributions_excluded_from_operating_cost: bool = True

    def __post_init__(self) -> None:
        values = (
            self.non_owner_operating_overhead,
            self.non_operating_cash_requirement,
            self.current_annual_revenue,
        )
        if any(value < 0 for value in values):
            raise ValueError("financial evidence cannot contain negative amounts")
        rates = (
            self.owner_salary_burden_rate,
            self.direct_cost_ratio,
            self.price_dependent_cost_ratio,
        )
        if any(not Decimal(0) <= value < Decimal(1) for value in rates):
            raise ValueError("financial evidence ratios must be in [0, 1)")
        if not self.owner_salary_excluded_from_overhead:
            raise ValueError("owner salary must be removed from overhead before use")
        if not self.distributions_excluded_from_operating_cost:
            raise ValueError("owner distributions are not operating salary expense")
        if len(self.evidence_digest) != 64:
            raise ValueError("financial evidence requires a SHA-256 digest")


@dataclass(frozen=True)
class CapacityEvidence:
    annual_productive_hours: Decimal
    historical_revenue_per_productive_hour: Decimal
    evidence_digest: str

    def __post_init__(self) -> None:
        if self.annual_productive_hours <= 0:
            raise ValueError("productive capacity must be positive")
        if self.historical_revenue_per_productive_hour < 0:
            raise ValueError("historical revenue yield cannot be negative")
        if len(self.evidence_digest) != 64:
            raise ValueError("capacity evidence requires a SHA-256 digest")


@dataclass(frozen=True)
class ServiceCostEvidence:
    service_identity: str
    productive_labor_hours: Decimal
    burdened_labor_cost_per_hour: Decimal
    material_cost: Decimal
    equipment_and_other_direct_cost: Decimal
    upper_supported_spread: Decimal
    evidence_digest: str

    def __post_init__(self) -> None:
        if not self.service_identity.strip() or self.productive_labor_hours <= 0:
            raise ValueError("service identity and positive labor hours are required")
        amounts = (
            self.burdened_labor_cost_per_hour,
            self.material_cost,
            self.equipment_and_other_direct_cost,
        )
        if any(value < 0 for value in amounts):
            raise ValueError("service cost evidence cannot be negative")
        if not Decimal(0) <= self.upper_supported_spread < Decimal(1):
            raise ValueError("upper supported spread must be in [0, 1)")
        if len(self.evidence_digest) != 64:
            raise ValueError("service cost evidence requires a SHA-256 digest")


@dataclass(frozen=True)
class FinancialRequirements:
    desired_owner_salary: Decimal
    owner_salary_burden: Decimal
    fixed_operating_requirement: Decimal
    contribution_ratio_before_target_profit: Decimal
    break_even_revenue: Decimal
    required_annual_revenue: Decimal
    required_monthly_revenue: Decimal
    required_gross_profit: Decimal
    required_contribution: Decimal
    target_net_operating_profit: Decimal
    required_cash_revenue: Decimal
    required_productive_hour_revenue: Decimal
    calculation_digest: str


@dataclass(frozen=True)
class CapacityAssessment:
    capacity_revenue_at_historical_yield: Decimal
    revenue_gap: Decimal
    accounting_objective_feasible_at_historical_yield: bool
    cash_objective_feasible_at_historical_yield: bool
    limitations: tuple[str, ...]


@dataclass(frozen=True)
class ServicePriceBand:
    service_identity: str
    direct_labor_cost: Decimal
    direct_material_cost: Decimal
    equipment_and_other_direct_cost: Decimal
    allocated_operating_recovery: Decimal
    financial_minimum: Decimal
    recommended: Decimal
    upper_supported: Decimal
    methodology: str
    limitations: tuple[str, ...]


@dataclass(frozen=True)
class PricingScenarioResult:
    contract_version: str
    objectives: OwnerObjectives
    requirements: FinancialRequirements
    capacity: CapacityAssessment
    service_price: ServicePriceBand
    source_digests: tuple[str, ...]
    scenario_classification: str
    mutation_authority: str = "none"


def calculate_scenario(
    *,
    objectives: OwnerObjectives,
    financial: FinancialEvidence,
    capacity: CapacityEvidence,
    service: ServiceCostEvidence,
) -> PricingScenarioResult:
    """Calculate an explicit planning scenario without publishing a price."""
    contribution_ratio = (
        Decimal(1)
        - financial.direct_cost_ratio
        - financial.price_dependent_cost_ratio
    )
    target_denominator = contribution_ratio - objectives.target_net_operating_margin
    if contribution_ratio <= 0 or target_denominator <= 0:
        raise ValueError("cost ratios and target margin leave no feasible revenue base")

    salary_burden = money(
        objectives.desired_annual_salary * financial.owner_salary_burden_rate
    )
    fixed_requirement = money(
        financial.non_owner_operating_overhead
        + objectives.desired_annual_salary
        + salary_burden
    )
    break_even = money(fixed_requirement / contribution_ratio)
    required_annual = money(fixed_requirement / target_denominator)
    required_cash = money(
        (fixed_requirement + financial.non_operating_cash_requirement)
        / target_denominator
    )
    required_monthly = money(required_annual / Decimal(12))
    gross_profit = money(required_annual * (Decimal(1) - financial.direct_cost_ratio))
    contribution = money(required_annual * contribution_ratio)
    target_profit = money(
        required_annual * objectives.target_net_operating_margin
    )
    productive_hour_revenue = money(
        required_annual / capacity.annual_productive_hours
    )

    requirements_payload = {
        "objectives": asdict(objectives),
        "financial": asdict(financial),
        "capacity": asdict(capacity),
        "salary_burden": salary_burden,
        "fixed_requirement": fixed_requirement,
        "contribution_ratio": contribution_ratio,
        "break_even": break_even,
        "required_annual": required_annual,
        "required_cash": required_cash,
    }
    requirements = FinancialRequirements(
        desired_owner_salary=objectives.desired_annual_salary,
        owner_salary_burden=salary_burden,
        fixed_operating_requirement=fixed_requirement,
        contribution_ratio_before_target_profit=rate(contribution_ratio),
        break_even_revenue=break_even,
        required_annual_revenue=required_annual,
        required_monthly_revenue=required_monthly,
        required_gross_profit=gross_profit,
        required_contribution=contribution,
        target_net_operating_profit=target_profit,
        required_cash_revenue=required_cash,
        required_productive_hour_revenue=productive_hour_revenue,
        calculation_digest=canonical_digest(requirements_payload),
    )

    capacity_revenue = money(
        capacity.annual_productive_hours
        * capacity.historical_revenue_per_productive_hour
    )
    revenue_gap = money(required_annual - capacity_revenue)
    capacity_assessment = CapacityAssessment(
        capacity_revenue_at_historical_yield=capacity_revenue,
        revenue_gap=revenue_gap,
        accounting_objective_feasible_at_historical_yield=revenue_gap <= 0,
        cash_objective_feasible_at_historical_yield=required_cash <= capacity_revenue,
        limitations=(
            "Capacity at historical yield is not a forecast of customer response.",
            "No market benchmark or acceptance probability is inferred.",
        ),
    )

    direct_labor = money(
        service.productive_labor_hours * service.burdened_labor_cost_per_hour
    )
    recovery_per_hour = fixed_requirement / capacity.annual_productive_hours
    allocated_recovery = money(service.productive_labor_hours * recovery_per_hour)
    recoverable = money(
        direct_labor
        + service.material_cost
        + service.equipment_and_other_direct_cost
        + allocated_recovery
    )
    minimum_denominator = Decimal(1) - financial.price_dependent_cost_ratio
    minimum = money(recoverable / minimum_denominator)
    # Aggregate direct-cost ratio belongs to the Company revenue requirement.
    # The service vector already carries its direct costs, so subtracting the
    # aggregate ratio again would double count them.
    service_target_denominator = (
        Decimal(1)
        - financial.price_dependent_cost_ratio
        - objectives.target_net_operating_margin
    )
    if service_target_denominator <= 0:
        raise ValueError("service target margin leaves no feasible selling price")
    recommended = money(recoverable / service_target_denominator)
    upper = money(recommended * (Decimal(1) + service.upper_supported_spread))
    service_price = ServicePriceBand(
        service_identity=service.service_identity,
        direct_labor_cost=direct_labor,
        direct_material_cost=service.material_cost,
        equipment_and_other_direct_cost=service.equipment_and_other_direct_cost,
        allocated_operating_recovery=allocated_recovery,
        financial_minimum=minimum,
        recommended=recommended,
        upper_supported=upper,
        methodology="SYNTHETIC_TOTAL_COST_TARGET_MARGIN_REQUIRES_MANAGEMENT_APPROVAL",
        limitations=(
            "This vector does not claim workbook formula equivalence.",
            "Material markup, market support, tax, and customer response require separate approved evidence.",
            "The upper spread is an explicit scenario input, not an industry norm.",
        ),
    )

    classification = (
        "CAPACITY_CONFLICT_REQUIRES_MANAGEMENT_ALTERNATIVES"
        if revenue_gap > 0
        else "FINANCIALLY_AND_OPERATIONALLY_PLAUSIBLE_REQUIRES_MARKET_REVIEW"
    )
    return PricingScenarioResult(
        contract_version=CONTRACT_VERSION,
        objectives=objectives,
        requirements=requirements,
        capacity=capacity_assessment,
        service_price=service_price,
        source_digests=(
            financial.evidence_digest,
            capacity.evidence_digest,
            service.evidence_digest,
        ),
        scenario_classification=classification,
    )


@dataclass(frozen=True)
class PriceSensitivityInput:
    qualified_estimate_count: Decimal
    baseline_acceptance_rate: Decimal
    baseline_price: Decimal
    proposed_price: Decimal
    baseline_variable_cost: Decimal
    proposed_variable_cost: Decimal

    def __post_init__(self) -> None:
        if self.qualified_estimate_count <= 0:
            raise ValueError("qualified Estimate volume must be positive")
        if not Decimal(0) <= self.baseline_acceptance_rate <= Decimal(1):
            raise ValueError("baseline acceptance rate must be in [0, 1]")
        if self.baseline_price <= 0 or self.proposed_price <= 0:
            raise ValueError("prices must be positive")
        if (
            self.baseline_variable_cost < 0
            or self.proposed_variable_cost < 0
            or self.baseline_variable_cost >= self.baseline_price
            or self.proposed_variable_cost >= self.proposed_price
        ):
            raise ValueError("variable costs must be nonnegative and below price")


def sensitivity_thresholds(value: PriceSensitivityInput) -> dict[str, Decimal]:
    """Return thresholds only; never predict a customer's acceptance."""
    revenue_threshold = (
        value.baseline_acceptance_rate
        * value.baseline_price
        / value.proposed_price
    )
    contribution_threshold = (
        value.baseline_acceptance_rate
        * (value.baseline_price - value.baseline_variable_cost)
        / (value.proposed_price - value.proposed_variable_cost)
    )
    return {
        "revenue_preserving_acceptance_rate": rate(revenue_threshold),
        "contribution_preserving_acceptance_rate": rate(contribution_threshold),
    }


def sensitivity_case(
    value: PriceSensitivityInput, acceptance_rate: Decimal
) -> dict[str, Decimal]:
    if not Decimal(0) <= acceptance_rate <= Decimal(1):
        raise ValueError("scenario acceptance rate must be in [0, 1]")
    completed = value.qualified_estimate_count * acceptance_rate
    return {
        "acceptance_rate": rate(acceptance_rate),
        "completed_job_count": rate(completed),
        "revenue": money(completed * value.proposed_price),
        "contribution": money(
            completed * (value.proposed_price - value.proposed_variable_cost)
        ),
    }


def synthetic_demonstration() -> dict[str, Any]:
    financial = FinancialEvidence(
        non_owner_operating_overhead=decimal("600000"),
        owner_salary_burden_rate=decimal("0.10"),
        direct_cost_ratio=decimal("0.35"),
        price_dependent_cost_ratio=decimal("0.05"),
        non_operating_cash_requirement=decimal("100000"),
        current_annual_revenue=decimal("1300000"),
        evidence_digest="1" * 64,
    )
    capacity = CapacityEvidence(
        annual_productive_hours=decimal("8000"),
        historical_revenue_per_productive_hour=decimal("212.50"),
        evidence_digest="2" * 64,
    )
    service = ServiceCostEvidence(
        service_identity="synthetic-service-001",
        productive_labor_hours=decimal("2"),
        burdened_labor_cost_per_hour=decimal("50"),
        material_cost=decimal("150"),
        equipment_and_other_direct_cost=decimal("50"),
        upper_supported_spread=decimal("0.05"),
        evidence_digest="3" * 64,
    )
    scenarios = {
        "baseline_objective": calculate_scenario(
            objectives=OwnerObjectives(decimal("100000"), decimal("0.10")),
            financial=financial,
            capacity=capacity,
            service=service,
        ),
        "higher_objective": calculate_scenario(
            objectives=OwnerObjectives(decimal("240000"), decimal("0.20")),
            financial=financial,
            capacity=capacity,
            service=service,
        ),
    }
    sensitivity_input = PriceSensitivityInput(
        qualified_estimate_count=decimal("100"),
        baseline_acceptance_rate=decimal("0.60"),
        baseline_price=decimal("500"),
        proposed_price=decimal("600"),
        baseline_variable_cost=decimal("250"),
        proposed_variable_cost=decimal("250"),
    )
    return {
        "contract_version": CONTRACT_VERSION,
        "classification": "SYNTHETIC_ILLUSTRATION_NOT_ALL_COUNTY_FACT_OR_INDUSTRY_BENCHMARK",
        "mutation_authority": "none",
        "constant_inputs_digest": canonical_digest(
            {
                "financial": asdict(financial),
                "capacity": asdict(capacity),
                "service": asdict(service),
            }
        ),
        "only_changed_inputs": (
            "desired_annual_salary",
            "target_net_operating_margin",
        ),
        "scenarios": scenarios,
        "price_sensitivity": {
            "input": sensitivity_input,
            "thresholds": sensitivity_thresholds(sensitivity_input),
            "cases": {
                "conservative": sensitivity_case(
                    sensitivity_input, decimal("0.40")
                ),
                "expected_input_not_prediction": sensitivity_case(
                    sensitivity_input, decimal("0.50")
                ),
                "favorable": sensitivity_case(
                    sensitivity_input, decimal("0.60")
                ),
            },
            "limitation": "Scenario acceptance rates are explicit synthetic inputs, not predictions.",
        },
    }


def _serializable(value: object) -> object:
    if hasattr(value, "__dataclass_fields__"):
        return {key: _serializable(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {str(key): _serializable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_serializable(item) for item in value]
    if isinstance(value, Decimal):
        return format(value, "f")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    payload = json.dumps(
        _serializable(synthetic_demonstration()), indent=2, sort_keys=True
    ) + "\n"
    if args.output is None:
        print(payload, end="")
    else:
        args.output.write_text(payload, encoding="utf-8")


if __name__ == "__main__":
    main()
