import importlib.util
import sys
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "pricing_objective_scenarios",
    ROOT / "scripts" / "pricing_objective_scenarios.py",
)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)

CapacityEvidence = MODULE.CapacityEvidence
FinancialEvidence = MODULE.FinancialEvidence
OwnerObjectives = MODULE.OwnerObjectives
PriceSensitivityInput = MODULE.PriceSensitivityInput
ServiceCostEvidence = MODULE.ServiceCostEvidence
calculate_scenario = MODULE.calculate_scenario
sensitivity_thresholds = MODULE.sensitivity_thresholds
synthetic_demonstration = MODULE.synthetic_demonstration


def test_owner_answers_propagate_without_changing_other_evidence() -> None:
    demonstration = synthetic_demonstration()
    baseline = demonstration["scenarios"]["baseline_objective"]
    higher = demonstration["scenarios"]["higher_objective"]

    assert demonstration["only_changed_inputs"] == (
        "desired_annual_salary",
        "target_net_operating_margin",
    )
    assert baseline.source_digests == higher.source_digests
    assert (
        baseline.requirements.required_annual_revenue
        < higher.requirements.required_annual_revenue
    )
    assert (
        baseline.requirements.required_monthly_revenue
        < higher.requirements.required_monthly_revenue
    )
    assert (
        baseline.requirements.required_productive_hour_revenue
        < higher.requirements.required_productive_hour_revenue
    )
    assert (
        baseline.service_price.financial_minimum
        < higher.service_price.financial_minimum
    )
    assert baseline.service_price.recommended < higher.service_price.recommended
    assert baseline.service_price.upper_supported < higher.service_price.upper_supported
    assert baseline.capacity.accounting_objective_feasible_at_historical_yield
    assert not higher.capacity.accounting_objective_feasible_at_historical_yield
    assert higher.scenario_classification == (
        "CAPACITY_CONFLICT_REQUIRES_MANAGEMENT_ALTERNATIVES"
    )


def test_synthetic_demonstration_has_expected_deterministic_values() -> None:
    demonstration = synthetic_demonstration()
    baseline = demonstration["scenarios"]["baseline_objective"]
    higher = demonstration["scenarios"]["higher_objective"]

    assert baseline.requirements.required_annual_revenue == Decimal("1420000.00")
    assert baseline.requirements.required_cash_revenue == Decimal("1620000.00")
    assert baseline.service_price.recommended == Decimal("561.76")
    assert higher.requirements.required_annual_revenue == Decimal("2160000.00")
    assert higher.requirements.required_cash_revenue == Decimal("2410000.00")
    assert higher.capacity.revenue_gap == Decimal("460000.00")
    assert higher.service_price.recommended == Decimal("688.00")


def test_salary_double_count_and_distribution_misclassification_fail_closed() -> None:
    common = {
        "non_owner_operating_overhead": Decimal("100"),
        "owner_salary_burden_rate": Decimal("0.10"),
        "direct_cost_ratio": Decimal("0.30"),
        "price_dependent_cost_ratio": Decimal("0.05"),
        "non_operating_cash_requirement": Decimal("0"),
        "current_annual_revenue": Decimal("1000"),
        "evidence_digest": "a" * 64,
    }
    with pytest.raises(ValueError, match="removed from overhead"):
        FinancialEvidence(**common, owner_salary_excluded_from_overhead=False)
    with pytest.raises(ValueError, match="distributions"):
        FinancialEvidence(**common, distributions_excluded_from_operating_cost=False)


def test_infeasible_rate_combination_fails_closed() -> None:
    demonstration = synthetic_demonstration()
    baseline = demonstration["scenarios"]["baseline_objective"]
    with pytest.raises(ValueError, match="no feasible revenue base"):
        calculate_scenario(
            objectives=OwnerObjectives(Decimal("100000"), Decimal("0.70")),
            financial=FinancialEvidence(
                non_owner_operating_overhead=Decimal("600000"),
                owner_salary_burden_rate=Decimal("0.10"),
                direct_cost_ratio=Decimal("0.25"),
                price_dependent_cost_ratio=Decimal("0.10"),
                non_operating_cash_requirement=Decimal("100000"),
                current_annual_revenue=Decimal("1300000"),
                evidence_digest="1" * 64,
            ),
            capacity=CapacityEvidence(
                Decimal("8000"), Decimal("212.50"), "2" * 64
            ),
            service=ServiceCostEvidence(
                "synthetic-service-001",
                Decimal("2"),
                Decimal("50"),
                Decimal("150"),
                Decimal("50"),
                Decimal("0.05"),
                "3" * 64,
            ),
        )
    assert baseline.mutation_authority == "none"


def test_sensitivity_returns_thresholds_not_probability_predictions() -> None:
    value = PriceSensitivityInput(
        qualified_estimate_count=Decimal("100"),
        baseline_acceptance_rate=Decimal("0.60"),
        baseline_price=Decimal("500"),
        proposed_price=Decimal("600"),
        baseline_variable_cost=Decimal("250"),
        proposed_variable_cost=Decimal("250"),
    )
    thresholds = sensitivity_thresholds(value)
    assert thresholds["revenue_preserving_acceptance_rate"] == Decimal("0.500000")
    assert thresholds["contribution_preserving_acceptance_rate"] == Decimal(
        "0.428571"
    )
