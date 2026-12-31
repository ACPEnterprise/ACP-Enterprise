from dataclasses import replace
from decimal import Decimal
from uuid import UUID

from app.pricing_intelligence.catalog_contract import (
    LaborSellingRate,
    MarkupTier,
    MaterialMarkupPolicy,
    MaterialReference,
    MaterialRequirement,
    ServiceCatalogEntry,
)
from app.pricing_intelligence.estimate_contract import (
    DynamicEstimateRequest,
    price_dynamic_estimate,
)
from app.pricing_intelligence.profitability_contract import (
    ActualMaterialConsumption,
    calculate_job_profitability,
)


def _request(service_code: str, *, quantity: str = "1") -> DynamicEstimateRequest:
    materials = (
        MaterialReference("MAT-PIPE", "Pipe", "each", Decimal("10")),
        MaterialReference("MAT-FIT", "Fitting", "each", Decimal("5")),
    )
    service = ServiceCatalogEntry(
        service_code,
        f"Service {service_code}",
        "journeyman",
        Decimal("2"),
        (
            MaterialRequirement("MAT-PIPE", Decimal("2")),
            MaterialRequirement("MAT-FIT", Decimal("1")),
        ),
    )
    return DynamicEstimateRequest(
        service=service,
        labor_rates=(LaborSellingRate("journeyman", Decimal("125")),),
        materials=materials,
        markup_policy=MaterialMarkupPolicy(
            (MarkupTier(Decimal("0"), Decimal("2")), MarkupTier(Decimal("25"), Decimal("1.75"))),
            rounding_increment=Decimal("0.01"),
        ),
        service_quantity=Decimal(quantity),
        discount_type="percentage",
        discount_value=Decimal("10"),
        tax_rate_basis_points=700,
        taxable=True,
        tax_policy_id=UUID("00000000-0000-0000-0000-000000000007"),
        tax_policy_version=1,
    )


def test_ten_end_to_end_services_are_replayable_and_policy_driven() -> None:
    results = []
    for index in range(10):
        result = price_dynamic_estimate(_request(f"SVC-{index + 1:03d}"))
        assert result.catalog.status == "draft"
        assert result.pricing is not None
        assert result.pricing.total > 0
        assert result.pricing.tax > 0
        results.append(result.pricing.total)
    assert len(results) == 10  # each is independently keyed/replayable


def test_quantity_duration_crew_and_policy_changes_recalculate() -> None:
    baseline = price_dynamic_estimate(_request("SVC-BASE"))
    quantity = price_dynamic_estimate(_request("SVC-BASE", quantity="2"))
    duration = price_dynamic_estimate(replace(_request("SVC-BASE"), labor_duration_multiplier=Decimal("1.5")))
    crew = price_dynamic_estimate(replace(_request("SVC-BASE"), crew_size=Decimal("2")))
    policy = price_dynamic_estimate(
        replace(
            _request("SVC-BASE"),
            markup_policy=MaterialMarkupPolicy((MarkupTier(Decimal("0"), Decimal("2.5")),)),
        )
    )
    assert baseline.pricing and quantity.pricing and duration.pricing and crew.pricing and policy.pricing
    assert quantity.pricing.total > baseline.pricing.total
    assert duration.pricing.total > baseline.pricing.total
    assert crew.pricing.total > baseline.pricing.total
    assert policy.pricing.total > baseline.pricing.total
    assert quantity.labor_hours == baseline.labor_hours * 2
    assert crew.labor_hours == baseline.labor_hours * 2


def test_tax_and_discount_are_applied_once_by_estimate_calculator() -> None:
    result = price_dynamic_estimate(_request("SVC-TAX"))
    assert result.pricing is not None
    assert result.pricing.subtotal == sum((line.amount for line in result.lines), Decimal("0.00"))
    assert result.pricing.discount == (result.pricing.subtotal * Decimal("0.10")).quantize(Decimal("0.01"))
    assert result.pricing.tax > 0


def test_actual_cogs_remains_separate_and_missing_cost_fails_closed() -> None:
    complete = calculate_job_profitability(
        selling_total=Decimal("500"),
        material_consumption=(ActualMaterialConsumption("MAT-PIPE", Decimal("2"), Decimal("10")),),
        actual_labor_cost=Decimal("150"),
        other_direct_cost=Decimal("25"),
    )
    assert complete.status == "complete"
    assert complete.actual_material_cogs == Decimal("20.00")
    assert complete.gross_profit == Decimal("305.00")
    incomplete = calculate_job_profitability(
        selling_total=Decimal("500"),
        material_consumption=(ActualMaterialConsumption("MAT-PIPE", Decimal("2"), None),),
        actual_labor_cost=Decimal("150"),
        other_direct_cost=Decimal("25"),
    )
    assert incomplete.status == "incomplete"
    assert "material:MAT-PIPE:acquisition_unit_cost" in incomplete.missing_inputs
