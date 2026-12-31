from decimal import Decimal

from app.pricing_intelligence.catalog_contract import (
    LaborSellingRate,
    MarkupTier,
    MaterialMarkupPolicy,
    MaterialReference,
    MaterialRequirement,
    ServiceCatalogEntry,
    calculate_catalog_estimate,
)


def test_authoritative_catalog_contract_qualifies_ten_services_and_recalculates_inputs() -> None:
    policy = MaterialMarkupPolicy((MarkupTier(Decimal("0"), Decimal("2")),))
    results = []
    for index in range(1, 11):
        result = calculate_catalog_estimate(
            service=ServiceCatalogEntry(
                f"SVC-{index:03d}",
                f"Service {index}",
                "journeyman",
                Decimal("2"),
                (MaterialRequirement(f"MAT-{index:03d}", Decimal("1")),),
            ),
            labor_rates=(LaborSellingRate("journeyman", Decimal("125")),),
            materials=(
                MaterialReference(
                    f"MAT-{index:03d}", "Material", "each", Decimal("40")
                ),
            ),
            markup_policy=policy,
        )
        assert result.status == "draft"
        assert result.selling_price == Decimal("330.00")
        results.append(result)
    assert len(results) == 10

    changed = calculate_catalog_estimate(
        service=ServiceCatalogEntry(
            "SVC-001", "Service 1", "journeyman", Decimal("6"),
            (MaterialRequirement("MAT-001", Decimal("2")),),
        ),
        labor_rates=(LaborSellingRate("journeyman", Decimal("125")),),
        materials=(MaterialReference("MAT-001", "Material", "each", Decimal("40")),),
        markup_policy=MaterialMarkupPolicy((MarkupTier(Decimal("0"), Decimal("2.5")),)),
    )
    assert changed.selling_price == Decimal("950.00")
