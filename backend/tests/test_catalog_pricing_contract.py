from decimal import Decimal

from app.pricing_intelligence.catalog_contract import (
    LaborSellingRate,
    MarkupTier,
    MaterialMarkupPolicy,
    MaterialOverride,
    MaterialReference,
    MaterialRequirement,
    ServiceCatalogEntry,
    calculate_catalog_estimate,
    can_activate_pricing_policy,
)


def test_active_catalog_estimate_is_deterministic_and_draft_only() -> None:
    service = ServiceCatalogEntry(
        "SVC-001", "Leak repair", "journeyman", Decimal("2"),
        (MaterialRequirement("PIP-001", Decimal("3")),),
    )
    result = calculate_catalog_estimate(
        service=service,
        labor_rates=(LaborSellingRate("journeyman", Decimal("125")),),
        materials=(MaterialReference("PIP-001", "PVC pipe", "each", Decimal("6.15")),),
        markup_policy=MaterialMarkupPolicy((MarkupTier(Decimal("0"), Decimal("2")),), Decimal("5")),
    )
    assert result.status == "draft"
    assert result.selling_price == Decimal("285.00")
    assert result.missing_inputs == ()


def test_missing_material_cost_is_incomplete_not_zero() -> None:
    result = calculate_catalog_estimate(
        service=ServiceCatalogEntry("SVC-002", "Repair", "tech", Decimal("1"), (MaterialRequirement("SLD-011", Decimal("1")),)),
        labor_rates=(LaborSellingRate("tech", Decimal("100")),),
        materials=(MaterialReference("SLD-011", "Sealant", "each", None),),
        markup_policy=MaterialMarkupPolicy((MarkupTier(Decimal("0"), Decimal("2")),)),
    )
    assert result.status == "incomplete"
    assert result.selling_price is None
    assert "material:SLD-011:standard_reference_cost" in result.missing_inputs


def test_material_specific_fixed_price_override_is_supported() -> None:
    result = calculate_catalog_estimate(
        service=ServiceCatalogEntry("SVC-003", "Valve", "tech", Decimal("1"), (MaterialRequirement("VLV-001", Decimal("2")),)),
        labor_rates=(LaborSellingRate("tech", Decimal("100")),),
        materials=(MaterialReference("VLV-001", "Valve", "each", Decimal("10")),),
        markup_policy=MaterialMarkupPolicy((MarkupTier(Decimal("0"), Decimal("2")),)),
        overrides=(MaterialOverride("VLV-001", unit_selling_price=Decimal("31.50")),),
    )
    assert result.selling_price == Decimal("163.00")


def test_activation_requires_approval_identity_and_effective_date() -> None:
    assert not can_activate_pricing_policy(status="draft", approved_by=None, effective_date=None)
    assert can_activate_pricing_policy(status="approved", approved_by="owner", effective_date="2026-12-30")


def test_channels_diagnostic_and_minimum_material_charge_are_deterministic() -> None:
    result = calculate_catalog_estimate(
        service=ServiceCatalogEntry("SVC-004", "Diagnostic repair", "tech", Decimal("1"), (MaterialRequirement("PIP-001", Decimal("1")),)),
        labor_rates=(LaborSellingRate("tech", Decimal("100")),),
        materials=(MaterialReference("PIP-001", "Pipe", "each", Decimal("2")),),
        markup_policy=MaterialMarkupPolicy(
            (MarkupTier(Decimal("0"), Decimal("2")),),
            Decimal("1"),
            minimum_material_charge=Decimal("25"),
        ),
        diagnostic_charge=Decimal("35"),
        discount_rate=Decimal("0.10"),
        wholesale_discount_rate=Decimal("0.20"),
    )
    assert result.material_selling_total == Decimal("25.00")
    assert result.diagnostic_charge == Decimal("35.00")
    assert result.retail_price == Decimal("160.00")
    assert result.discounted_price == Decimal("144.00")
    assert result.wholesale_price == Decimal("128.00")
