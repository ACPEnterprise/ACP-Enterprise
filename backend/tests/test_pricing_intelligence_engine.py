from decimal import Decimal

import pytest
from app.pricing_intelligence.engine import (
    FinancialInputs,
    MaterialMarkupTier,
    SensitivityScenario,
    calculate_financial_requirements,
    calculate_price_sensitivity,
    calculate_service_price_band,
    workbook_break_even_rate,
    workbook_flat_rate_candidate,
)


def complete_inputs(**overrides: object) -> FinancialInputs:
    values: dict[str, object] = {
        "desired_owner_salary": Decimal(100000),
        "target_net_operating_margin": Decimal("0.10"),
        "annual_operating_overhead": Decimal(300000),
        "owner_salary_burden_rate": Decimal("0.10"),
        "direct_cost_ratio": Decimal("0.35"),
        "payment_processing_ratio": Decimal("0.03"),
        "annual_productive_hours": Decimal(4000),
        "historical_revenue_per_productive_hour": Decimal(175),
        "non_operating_cash_requirement": Decimal(25000),
        "overhead_excludes_owner_compensation": True,
    }
    values.update(overrides)
    return FinancialInputs(**values)  # type: ignore[arg-type]


def test_owner_salary_and_net_margin_flow_to_all_financial_outputs() -> None:
    baseline = calculate_financial_requirements(complete_inputs())
    changed = calculate_financial_requirements(
        complete_inputs(
            desired_owner_salary=Decimal(150000),
            target_net_operating_margin=Decimal("0.15"),
        )
    )
    assert baseline.required_annual_revenue == Decimal("788461.54")
    assert baseline.required_monthly_revenue == Decimal("65705.13")
    assert baseline.required_revenue_per_productive_hour == Decimal("197.12")
    assert changed.required_annual_revenue is not None
    assert changed.required_annual_revenue > baseline.required_annual_revenue
    assert changed.required_revenue_per_productive_hour is not None
    assert (
        changed.required_revenue_per_productive_hour
        > baseline.required_revenue_per_productive_hour
    )


def test_two_owner_objectives_change_downstream_draft_service_price() -> None:
    baseline = calculate_financial_requirements(complete_inputs())
    changed = calculate_financial_requirements(
        complete_inputs(
            desired_owner_salary=Decimal(150000),
            target_net_operating_margin=Decimal("0.15"),
        )
    )
    assert baseline.fixed_accounting_requirement is not None
    assert changed.fixed_accounting_requirement is not None
    baseline_band = calculate_service_price_band(
        explicit_direct_cost=Decimal(250),
        labor_hours=Decimal(3),
        annual_fixed_requirement=baseline.fixed_accounting_requirement,
        annual_productive_hours=Decimal(4000),
        payment_processing_ratio=Decimal("0.03"),
        target_margin=Decimal("0.10"),
        market_supported_upper_price=None,
    )
    changed_band = calculate_service_price_band(
        explicit_direct_cost=Decimal(250),
        labor_hours=Decimal(3),
        annual_fixed_requirement=changed.fixed_accounting_requirement,
        annual_productive_hours=Decimal(4000),
        payment_processing_ratio=Decimal("0.03"),
        target_margin=Decimal("0.15"),
        market_supported_upper_price=None,
    )
    assert changed_band["recommended_price"] > baseline_band["recommended_price"]


def test_missing_inputs_are_unknown_not_zero() -> None:
    result = calculate_financial_requirements(
        complete_inputs(annual_operating_overhead=None)
    )
    assert result.required_annual_revenue is None
    assert "annual_operating_overhead" in result.missing_inputs


def test_owner_salary_cannot_be_counted_in_overhead_twice() -> None:
    with pytest.raises(ValueError, match="exclude owner compensation"):
        calculate_financial_requirements(
            complete_inputs(overhead_excludes_owner_compensation=False)
        )


def test_capacity_warning_is_evidence_driven() -> None:
    result = calculate_financial_requirements(complete_inputs())
    assert result.supported_annual_revenue == Decimal("700000.00")
    assert result.capacity_gap == Decimal("88461.54")
    assert result.warnings


def test_price_sensitivity_uses_only_supplied_rates() -> None:
    result = calculate_price_sensitivity(
        baseline_price=Decimal(1000),
        proposed_price=Decimal(1100),
        variable_cost_per_job=Decimal(300),
        baseline_acceptance_rate=Decimal("0.60"),
        scenarios=(
            SensitivityScenario("management case", Decimal(100), Decimal("0.55")),
        ),
    )
    assert result["revenue_preserving_acceptance_rate"] == Decimal("0.545455")
    assert result["contribution_preserving_acceptance_rate"] == Decimal("0.525000")
    assert (
        result["probability_source"] == "management_or_verified_company_evidence_only"
    )


def test_service_band_fails_closed_when_cost_is_missing() -> None:
    result = calculate_service_price_band(
        explicit_direct_cost=None,
        labor_hours=Decimal(2),
        annual_fixed_requirement=Decimal(400000),
        annual_productive_hours=Decimal(4000),
        payment_processing_ratio=Decimal("0.03"),
        target_margin=Decimal("0.10"),
        market_supported_upper_price=None,
    )
    assert result["recommended_price"] is None
    assert result["status"] == "incomplete"
    assert all(
        item["status"] == "incomplete_cost_evidence"
        for item in result["management_strategies"]
    )


def test_management_strategies_are_distinct_and_do_not_invent_market_evidence() -> None:
    result = calculate_service_price_band(
        explicit_direct_cost=Decimal(250),
        labor_hours=Decimal(3),
        annual_fixed_requirement=Decimal(400000),
        annual_productive_hours=Decimal(4000),
        payment_processing_ratio=Decimal("0.03"),
        target_margin=Decimal("0.10"),
        market_supported_upper_price=None,
    )
    strategies = {item["key"]: item for item in result["management_strategies"]}
    assert strategies["market_competitive"]["price"] is None
    assert strategies["market_competitive"]["status"] == "missing_market_evidence"
    assert strategies["balanced_profitability"]["price"] == Decimal("599.60")
    assert strategies["target_profitability"]["price"] == Decimal("632.18")
    assert (
        strategies["balanced_profitability"]["achieved_service_margin"]
        < strategies["target_profitability"]["achieved_service_margin"]
    )


def test_market_strategy_discloses_when_evidence_is_below_financial_floor() -> None:
    result = calculate_service_price_band(
        explicit_direct_cost=Decimal(250),
        labor_hours=Decimal(3),
        annual_fixed_requirement=Decimal(400000),
        annual_productive_hours=Decimal(4000),
        payment_processing_ratio=Decimal("0.03"),
        target_margin=Decimal("0.10"),
        market_supported_upper_price=Decimal(500),
    )
    market = result["management_strategies"][0]
    assert market["status"] == "below_financial_floor"
    assert market["price"] == Decimal(500)


def test_recovered_break_even_workbook_dependency_chain_parity() -> None:
    result = workbook_break_even_rate(
        annual_direct_labor_per_technician=Decimal(98760),
        annual_truck_cost_per_technician=Decimal(24620),
        annual_shared_overhead_excluding_owner_compensation=Decimal(162300),
        desired_annual_owner_salary=Decimal(100000),
        technician_count=Decimal(2),
        annual_billable_hours_per_technician=Decimal(1406),
    )
    assert result["annual_allocated_overhead_per_technician"] == Decimal("131150.00")
    assert result["annual_cost_per_technician"] == Decimal("254530.00")
    assert result["break_even_labor_rate"] == Decimal("181.03")


def test_recovered_flat_rate_formula_parity_and_policy_order() -> None:
    tiers = (
        MaterialMarkupTier(Decimal("0.01"), Decimal(10)),
        MaterialMarkupTier(Decimal("100.01"), Decimal(3)),
        MaterialMarkupTier(Decimal("500.01"), Decimal("2.2")),
    )
    result = workbook_flat_rate_candidate(
        labor_hours=Decimal(5),
        aggregate_material_cost=Decimal(695),
        break_even_labor_rate=Decimal("233.12"),
        pricing_gross_margin=Decimal("0.30"),
        markup_tiers=tiers,
        minimum_job_charge=Decimal(129),
        rounding_increment=Decimal(5),
        member_discount=Decimal("0.15"),
        after_hours_multiplier=Decimal("1.5"),
    )
    assert result["selling_labor_rate"] == Decimal("333.03")
    assert result["standard_candidate"] == Decimal("3195.00")
    assert result["member_candidate"] == Decimal("2715.00")
    assert result["after_hours_candidate"] == Decimal("4795.00")


def test_company_net_margin_is_not_implicitly_used_as_workbook_pricing_margin() -> None:
    low = workbook_flat_rate_candidate(
        labor_hours=Decimal(1),
        aggregate_material_cost=Decimal(0),
        break_even_labor_rate=Decimal(200),
        pricing_gross_margin=Decimal("0.20"),
        markup_tiers=(MaterialMarkupTier(Decimal("0.01"), Decimal(10)),),
        minimum_job_charge=Decimal(0),
    )
    high = workbook_flat_rate_candidate(
        labor_hours=Decimal(1),
        aggregate_material_cost=Decimal(0),
        break_even_labor_rate=Decimal(200),
        pricing_gross_margin=Decimal("0.30"),
        markup_tiers=(MaterialMarkupTier(Decimal("0.01"), Decimal(10)),),
        minimum_job_charge=Decimal(0),
    )
    assert low["standard_candidate"] == Decimal("250.00")
    assert high["standard_candidate"] == Decimal("285.00")
