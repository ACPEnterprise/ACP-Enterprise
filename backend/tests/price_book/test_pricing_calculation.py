from decimal import Decimal

import pytest

from app.price_book.pricing import (
    MaterialMarkupTier,
    PricingCalculationRequest,
    calculate_pricing,
    validate_material_markup_tiers,
)


def test_calculate_pricing_matches_controlled_water_heater_inputs() -> None:
    result = calculate_pricing(
        PricingCalculationRequest(
            pricing_method="calculate",
            material_cost_total=Decimal(130),
            material_markup_percent=Decimal(50),
            estimated_labor_hours=Decimal(2),
            labor_recovery_rate=Decimal(333),
            other_direct_cost=Decimal(89),
        )
    )

    assert result.material_selling_price == Decimal("195.00")
    assert result.labor_recovery == Decimal("666.00")
    assert result.recommended_selling_price == Decimal("950.00")
    assert result.estimated_direct_cost == Decimal("219.00")
    assert result.gross_profit_before_unentered_labor_burden == Decimal("731.00")
    assert result.net_profit is None


def test_entered_price_is_preserved_without_inventing_policy() -> None:
    result = calculate_pricing(
        PricingCalculationRequest(
            pricing_method="enter",
            selling_price=Decimal(425),
            material_cost_total=Decimal(100),
        )
    )

    assert result.recommended_selling_price == Decimal("425.00")
    assert result.pricing_status == "ENTERED"


def test_entered_price_requires_a_value() -> None:
    with pytest.raises(ValueError, match="Enter a selling price"):
        calculate_pricing(PricingCalculationRequest(pricing_method="enter"))


def test_calculated_price_rejects_absent_cost_inputs() -> None:
    with pytest.raises(ValueError, match="verified material, labor"):
        calculate_pricing(PricingCalculationRequest(pricing_method="calculate"))


def test_calculated_price_applies_minimum_and_rounding_policy() -> None:
    result = calculate_pricing(
        PricingCalculationRequest(
            pricing_method="calculate",
            material_cost_total=Decimal(10),
            material_markup_percent=Decimal(50),
            estimated_labor_hours=Decimal("0.1"),
            labor_recovery_rate=Decimal(10),
            minimum_service_charge=Decimal(100),
            rounding_method="nearest_five_dollars",
        )
    )

    assert result.recommended_selling_price == Decimal("100.00")
    assert result.rounding_method == "nearest_five_dollars"


def test_calculate_pricing_uses_recovered_tier_multiplier() -> None:
    result = calculate_pricing(
        PricingCalculationRequest(
            pricing_method="calculate",
            material_cost_total=Decimal("130"),
            material_markup_method="tiered_cost",
            material_markup_tiers=[
                {"cost_from": "100.01", "cost_to": "250", "multiplier": "3"},
            ],
            estimated_labor_hours=Decimal("2"),
            labor_recovery_rate=Decimal("272"),
        )
    )

    assert result.material_selling_price == Decimal("390.00")
    assert result.applied_material_multiplier == Decimal("3")
    assert result.applied_material_markup_percent == Decimal("200")
    assert result.recommended_selling_price == Decimal("934.00")


def test_markup_tiers_require_complete_nonoverlapping_coverage() -> None:
    with pytest.raises(ValueError, match="uncovered"):
        validate_material_markup_tiers(
            [
                MaterialMarkupTier(cost_from=Decimal("0.01"), cost_to=Decimal("1"), multiplier=Decimal("10")),
                MaterialMarkupTier(cost_from=Decimal("3"), cost_to=None, multiplier=Decimal("2")),
            ]
        )

    with pytest.raises(ValueError, match="final"):
        validate_material_markup_tiers(
            [MaterialMarkupTier(cost_from=Decimal("0.01"), cost_to=Decimal("250"), multiplier=Decimal("3"))]
        )
