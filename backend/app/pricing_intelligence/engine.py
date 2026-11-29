"""Deterministic pricing calculations.

No function in this module reads or publishes a selling price.  Inputs remain
explicit and Decimal arithmetic is used throughout so LIA can explain and
replay every draft recommendation.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal(0)
ONE = Decimal(1)
TWELVE = Decimal(12)
MONEY = Decimal("0.01")
RATE = Decimal("0.000001")


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


def _rate(value: Decimal) -> Decimal:
    return value.quantize(RATE, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class FinancialInputs:
    desired_owner_salary: Decimal
    target_net_operating_margin: Decimal
    annual_operating_overhead: Decimal | None
    owner_salary_burden_rate: Decimal | None
    direct_cost_ratio: Decimal | None
    payment_processing_ratio: Decimal | None
    annual_productive_hours: Decimal | None
    historical_revenue_per_productive_hour: Decimal | None
    non_operating_cash_requirement: Decimal | None
    overhead_excludes_owner_compensation: bool | None


@dataclass(frozen=True)
class FinancialResult:
    break_even_revenue: Decimal | None
    required_annual_revenue: Decimal | None
    required_monthly_revenue: Decimal | None
    cash_flow_required_revenue: Decimal | None
    fixed_accounting_requirement: Decimal | None
    required_contribution: Decimal | None
    required_revenue_per_productive_hour: Decimal | None
    supported_annual_revenue: Decimal | None
    capacity_gap: Decimal | None
    missing_inputs: tuple[str, ...]
    warnings: tuple[str, ...]
    management_alternatives: tuple[str, ...]


def calculate_financial_requirements(inputs: FinancialInputs) -> FinancialResult:
    """Calculate owner objectives without silently substituting zero.

    `annual_operating_overhead` must exclude owner compensation.  Direct costs
    and payment processing are ratios of revenue and are therefore included
    only in the denominator.  This makes the double-counting boundary explicit.
    """

    missing: list[str] = []
    warnings: list[str] = []
    alternatives: list[str] = []
    required = {
        "annual_operating_overhead": inputs.annual_operating_overhead,
        "owner_salary_burden_rate": inputs.owner_salary_burden_rate,
        "direct_cost_ratio": inputs.direct_cost_ratio,
        "payment_processing_ratio": inputs.payment_processing_ratio,
        "overhead_excludes_owner_compensation": (
            True if inputs.overhead_excludes_owner_compensation is True else None
        ),
    }
    missing.extend(key for key, value in required.items() if value is None)

    for label, value in (
        ("desired_owner_salary", inputs.desired_owner_salary),
        ("target_net_operating_margin", inputs.target_net_operating_margin),
        ("annual_operating_overhead", inputs.annual_operating_overhead),
        ("owner_salary_burden_rate", inputs.owner_salary_burden_rate),
        ("direct_cost_ratio", inputs.direct_cost_ratio),
        ("payment_processing_ratio", inputs.payment_processing_ratio),
        ("annual_productive_hours", inputs.annual_productive_hours),
        (
            "historical_revenue_per_productive_hour",
            inputs.historical_revenue_per_productive_hour,
        ),
        ("non_operating_cash_requirement", inputs.non_operating_cash_requirement),
    ):
        if value is not None and value < ZERO:
            raise ValueError(f"{label} cannot be negative")

    if inputs.overhead_excludes_owner_compensation is False:
        raise ValueError(
            "annual operating overhead must exclude owner compensation to prevent double counting"
        )
    if inputs.target_net_operating_margin >= ONE:
        raise ValueError("target net operating margin must be less than 1")

    break_even = required_annual = fixed = required_contribution = None
    monthly = cash_revenue = hourly = supported = gap = None
    if not missing:
        assert inputs.annual_operating_overhead is not None
        assert inputs.owner_salary_burden_rate is not None
        assert inputs.direct_cost_ratio is not None
        assert inputs.payment_processing_ratio is not None
        variable_ratio = inputs.direct_cost_ratio + inputs.payment_processing_ratio
        if variable_ratio >= ONE:
            raise ValueError("combined variable cost ratio must be less than 1")
        target_denominator = ONE - variable_ratio - inputs.target_net_operating_margin
        if target_denominator <= ZERO:
            raise ValueError(
                "variable costs and target margin leave no revenue available for fixed requirements"
            )
        fixed = _money(
            inputs.annual_operating_overhead
            + inputs.desired_owner_salary * (ONE + inputs.owner_salary_burden_rate)
        )
        break_even = _money(fixed / (ONE - variable_ratio))
        required_annual = _money(fixed / target_denominator)
        monthly = _money(required_annual / TWELVE)
        required_contribution = _money(
            fixed + required_annual * inputs.target_net_operating_margin
        )
        if inputs.non_operating_cash_requirement is not None:
            cash_revenue = _money(
                (fixed + inputs.non_operating_cash_requirement) / target_denominator
            )
        else:
            missing.append("non_operating_cash_requirement")

        if (
            inputs.annual_productive_hours is not None
            and inputs.annual_productive_hours > ZERO
        ):
            hourly = _money(required_annual / inputs.annual_productive_hours)
            if inputs.historical_revenue_per_productive_hour is not None:
                supported = _money(
                    inputs.annual_productive_hours
                    * inputs.historical_revenue_per_productive_hour
                )
                gap = _money(required_annual - supported)
                if gap > ZERO:
                    warnings.append(
                        "Owner objectives exceed revenue supported by current productive capacity and historical pace."
                    )
                    alternatives.extend(
                        (
                            "Evaluate selective evidence-supported price changes rather than a blanket increase.",
                            "Improve productive utilization or qualified estimate conversion where operations support it.",
                            "Reduce operating overhead or material acquisition costs without reducing required scope.",
                            "Add revenue-producing capacity or revise the objective after management review.",
                        )
                    )
        else:
            missing.append("annual_productive_hours")
        if inputs.historical_revenue_per_productive_hour is None:
            missing.append("historical_revenue_per_productive_hour")

    return FinancialResult(
        break_even,
        required_annual,
        monthly,
        cash_revenue,
        fixed,
        required_contribution,
        hourly,
        supported,
        gap,
        tuple(dict.fromkeys(missing)),
        tuple(warnings),
        tuple(alternatives),
    )


@dataclass(frozen=True)
class SensitivityScenario:
    name: str
    qualified_estimate_volume: Decimal
    acceptance_rate: Decimal


def calculate_price_sensitivity(
    *,
    baseline_price: Decimal,
    proposed_price: Decimal,
    variable_cost_per_job: Decimal,
    baseline_acceptance_rate: Decimal,
    scenarios: tuple[SensitivityScenario, ...],
) -> dict[str, object]:
    """Evaluate only caller-supplied conversion scenarios.

    The two thresholds are algebraic results, not forecasts.  No acceptance
    probability is synthesized by the engine.
    """

    if min(baseline_price, proposed_price, variable_cost_per_job) < ZERO:
        raise ValueError("price and cost inputs cannot be negative")
    if proposed_price <= variable_cost_per_job:
        raise ValueError("proposed price must exceed variable cost per job")
    if baseline_price <= variable_cost_per_job:
        raise ValueError("baseline price must exceed variable cost per job")
    for rate in (
        baseline_acceptance_rate,
        *(item.acceptance_rate for item in scenarios),
    ):
        if rate < ZERO or rate > ONE:
            raise ValueError("acceptance rates must be between 0 and 1")

    revenue_threshold = _rate(
        baseline_acceptance_rate * baseline_price / proposed_price
    )
    contribution_threshold = _rate(
        baseline_acceptance_rate
        * (baseline_price - variable_cost_per_job)
        / (proposed_price - variable_cost_per_job)
    )
    results: list[dict[str, object]] = []
    for scenario in scenarios:
        if scenario.qualified_estimate_volume < ZERO:
            raise ValueError("qualified estimate volume cannot be negative")
        accepted = scenario.qualified_estimate_volume * scenario.acceptance_rate
        results.append(
            {
                "name": scenario.name,
                "qualified_estimate_volume": scenario.qualified_estimate_volume,
                "acceptance_rate": scenario.acceptance_rate,
                "accepted_jobs": _rate(accepted),
                "revenue": _money(accepted * proposed_price),
                "contribution": _money(
                    accepted * (proposed_price - variable_cost_per_job)
                ),
            }
        )
    return {
        "revenue_preserving_acceptance_rate": revenue_threshold,
        "contribution_preserving_acceptance_rate": contribution_threshold,
        "scenarios": results,
        "probability_source": "management_or_verified_company_evidence_only",
    }


def calculate_service_price_band(
    *,
    explicit_direct_cost: Decimal | None,
    labor_hours: Decimal | None,
    annual_fixed_requirement: Decimal | None,
    annual_productive_hours: Decimal | None,
    payment_processing_ratio: Decimal | None,
    target_margin: Decimal,
    market_supported_upper_price: Decimal | None,
) -> dict[str, object]:
    """Create a draft-only service band from explicit costs and capacity."""

    values = {
        "explicit_direct_cost": explicit_direct_cost,
        "labor_hours": labor_hours,
        "annual_fixed_requirement": annual_fixed_requirement,
        "annual_productive_hours": annual_productive_hours,
        "payment_processing_ratio": payment_processing_ratio,
    }
    missing = [name for name, value in values.items() if value is None]
    if missing:
        return {
            "minimum_price": None,
            "recommended_price": None,
            "upper_supported_price": market_supported_upper_price,
            "management_strategies": [
                {
                    "key": key,
                    "name": name,
                    "price": None,
                    "achieved_service_margin": None,
                    "status": "incomplete_cost_evidence",
                    "consequence": "A strategy price cannot be calculated until labor and direct-cost evidence is complete.",
                }
                for key, name in (
                    ("market_competitive", "Market competitive"),
                    ("balanced_profitability", "Balanced profitability"),
                    ("target_profitability", "Target profitability"),
                )
            ],
            "missing_inputs": missing,
            "status": "incomplete",
        }
    assert explicit_direct_cost is not None
    assert labor_hours is not None
    assert annual_fixed_requirement is not None
    assert annual_productive_hours is not None
    assert payment_processing_ratio is not None
    if annual_productive_hours <= ZERO:
        raise ValueError("annual productive hours must be greater than zero")
    if min(explicit_direct_cost, labor_hours, annual_fixed_requirement) < ZERO:
        raise ValueError("service cost inputs cannot be negative")
    base = explicit_direct_cost + labor_hours * (
        annual_fixed_requirement / annual_productive_hours
    )
    minimum_denominator = ONE - payment_processing_ratio
    recommendation_denominator = minimum_denominator - target_margin
    if minimum_denominator <= ZERO or recommendation_denominator <= ZERO:
        raise ValueError("processing and margin assumptions do not support pricing")
    minimum = _money(base / minimum_denominator)
    recommended = _money(base / recommendation_denominator)
    balanced = _money((minimum + recommended) / Decimal(2))

    def achieved_margin(price: Decimal) -> Decimal | None:
        if price <= ZERO:
            return None
        return _rate((price * minimum_denominator - base) / price)

    warnings: list[str] = []
    if market_supported_upper_price is None:
        warnings.append("No governed market evidence supports an upper price.")
    elif market_supported_upper_price < recommended:
        warnings.append(
            "Recommended price exceeds the supplied market-supported upper price; management review is required."
        )
    market_strategy = {
        "key": "market_competitive",
        "name": "Market competitive",
        "price": market_supported_upper_price,
        "achieved_service_margin": (
            achieved_margin(market_supported_upper_price)
            if market_supported_upper_price is not None
            else None
        ),
        "status": (
            "missing_market_evidence"
            if market_supported_upper_price is None
            else (
                "below_financial_floor"
                if market_supported_upper_price < minimum
                else "evidence_bound_scenario"
            )
        ),
        "consequence": (
            "No governed comparable price is available; TwelveHats will not invent a market anchor."
            if market_supported_upper_price is None
            else (
                "The supplied market evidence is below the calculated financial floor and is not financially acceptable without changing cost or scope."
                if market_supported_upper_price < minimum
                else "Uses the governed market evidence as a scenario; conversion effects remain unknown until supported by company outcomes."
            )
        ),
    }
    return {
        "minimum_price": minimum,
        "recommended_price": recommended,
        "upper_supported_price": market_supported_upper_price,
        "overhead_recovery_per_productive_hour": _money(
            annual_fixed_requirement / annual_productive_hours
        ),
        "missing_inputs": [],
        "warnings": warnings,
        "management_strategies": [
            market_strategy,
            {
                "key": "balanced_profitability",
                "name": "Balanced profitability",
                "price": balanced,
                "achieved_service_margin": achieved_margin(balanced),
                "status": "modeled_management_scenario",
                "consequence": "Splits the difference between the financial floor and the full target; it recovers costs but does not achieve the complete target margin.",
            },
            {
                "key": "target_profitability",
                "name": "Target profitability",
                "price": recommended,
                "achieved_service_margin": achieved_margin(recommended),
                "status": "modeled_management_scenario",
                "consequence": "Meets the deterministic service-level target under the supplied inputs; market acceptance is not assumed.",
            },
        ],
        "status": "draft_only",
    }


@dataclass(frozen=True)
class MaterialMarkupTier:
    minimum_cost: Decimal
    multiplier: Decimal


def workbook_break_even_rate(
    *,
    annual_direct_labor_per_technician: Decimal | None,
    annual_truck_cost_per_technician: Decimal | None,
    annual_shared_overhead_excluding_owner_compensation: Decimal | None,
    desired_annual_owner_salary: Decimal,
    technician_count: Decimal | None,
    annual_billable_hours_per_technician: Decimal | None,
) -> dict[str, object]:
    """Replay the verified Break-Even Calculator dependency chain.

    This corresponds to Calculator D39, D49, D59, D64 and D66, except owner
    compensation is deliberately supplied by the owner's primary objective and
    is prohibited from the separate shared-overhead input.
    """

    values = {
        "annual_direct_labor_per_technician": annual_direct_labor_per_technician,
        "annual_truck_cost_per_technician": annual_truck_cost_per_technician,
        "annual_shared_overhead_excluding_owner_compensation": annual_shared_overhead_excluding_owner_compensation,
        "technician_count": technician_count,
        "annual_billable_hours_per_technician": annual_billable_hours_per_technician,
    }
    missing = [name for name, value in values.items() if value is None]
    if missing:
        return {"break_even_labor_rate": None, "missing_inputs": missing}
    assert annual_direct_labor_per_technician is not None
    assert annual_truck_cost_per_technician is not None
    assert annual_shared_overhead_excluding_owner_compensation is not None
    assert technician_count is not None
    assert annual_billable_hours_per_technician is not None
    if technician_count <= ZERO or annual_billable_hours_per_technician <= ZERO:
        raise ValueError(
            "technician count and billable hours must be greater than zero"
        )
    if (
        min(
            annual_direct_labor_per_technician,
            annual_truck_cost_per_technician,
            annual_shared_overhead_excluding_owner_compensation,
            desired_annual_owner_salary,
        )
        < ZERO
    ):
        raise ValueError("workbook break-even inputs cannot be negative")
    allocated_overhead = (
        annual_shared_overhead_excluding_owner_compensation
        + desired_annual_owner_salary
    ) / technician_count
    annual_cost = (
        annual_direct_labor_per_technician
        + annual_truck_cost_per_technician
        + allocated_overhead
    )
    return {
        "annual_allocated_overhead_per_technician": _money(allocated_overhead),
        "annual_cost_per_technician": _money(annual_cost),
        "break_even_labor_rate": _money(
            annual_cost / annual_billable_hours_per_technician
        ),
        "missing_inputs": [],
        "methodology": "verified_historical_workbook_dependency_chain",
    }


def workbook_flat_rate_candidate(
    *,
    labor_hours: Decimal,
    aggregate_material_cost: Decimal,
    break_even_labor_rate: Decimal,
    pricing_gross_margin: Decimal,
    markup_tiers: tuple[MaterialMarkupTier, ...],
    minimum_job_charge: Decimal,
    rounding_increment: Decimal = Decimal(5),
    explicit_override: Decimal | None = None,
    member_discount: Decimal | None = None,
    after_hours_multiplier: Decimal | None = None,
) -> dict[str, Decimal | str]:
    """Replay the verified flat-rate workbook formula without publishing it.

    `pricing_gross_margin` is the historical service-pricing assumption.  It is
    intentionally separate from the owner's company-wide net operating profit
    target and must not be populated from that target implicitly.
    """

    if (
        min(
            labor_hours,
            aggregate_material_cost,
            break_even_labor_rate,
            minimum_job_charge,
        )
        < ZERO
    ):
        raise ValueError("workbook flat-rate inputs cannot be negative")
    if pricing_gross_margin < ZERO or pricing_gross_margin >= ONE:
        raise ValueError("pricing gross margin must be between 0 and 1")
    if rounding_increment <= ZERO:
        raise ValueError("rounding increment must be greater than zero")
    tiers = sorted(markup_tiers, key=lambda item: item.minimum_cost)
    if not tiers:
        raise ValueError("at least one material markup tier is required")
    if any(item.minimum_cost < ZERO or item.multiplier < ZERO for item in tiers):
        raise ValueError("material markup tiers cannot be negative")
    eligible = [item for item in tiers if aggregate_material_cost >= item.minimum_cost]
    if aggregate_material_cost > ZERO and not eligible:
        raise ValueError("material cost is below the first governed markup tier")
    multiplier = eligible[-1].multiplier if aggregate_material_cost > ZERO else ZERO
    selling_labor_rate = break_even_labor_rate / (ONE - pricing_gross_margin)
    raw = labor_hours * selling_labor_rate + aggregate_material_cost * multiplier
    rounded = (raw / rounding_increment).quantize(
        Decimal(1), rounding=ROUND_HALF_UP
    ) * rounding_increment
    standard = (
        explicit_override
        if explicit_override is not None
        else max(rounded, minimum_job_charge)
    )
    result: dict[str, Decimal | str] = {
        "selling_labor_rate": _money(selling_labor_rate),
        "material_markup_multiplier": multiplier,
        "pre_floor_price": _money(rounded),
        "standard_candidate": _money(standard),
        "methodology": "verified_historical_workbook_formula",
    }
    if member_discount is not None:
        if member_discount < ZERO or member_discount >= ONE:
            raise ValueError("member discount must be between 0 and 1")
        member = (standard * (ONE - member_discount) / rounding_increment).quantize(
            Decimal(1), rounding=ROUND_HALF_UP
        ) * rounding_increment
        result["member_candidate"] = _money(member)
    if after_hours_multiplier is not None:
        if after_hours_multiplier < ZERO:
            raise ValueError("after-hours multiplier cannot be negative")
        after_hours = (standard * after_hours_multiplier / rounding_increment).quantize(
            Decimal(1), rounding=ROUND_HALF_UP
        ) * rounding_increment
        result["after_hours_candidate"] = _money(after_hours)
    return result
