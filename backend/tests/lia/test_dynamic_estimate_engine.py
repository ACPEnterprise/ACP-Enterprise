from decimal import Decimal

from app.pricing_intelligence.catalog_contract import (
    CatalogLine,
    PricingPolicy,
    calculate_dynamic_estimate,
)


def test_dynamic_inputs_recalculate_without_reading_selling_price() -> None:
    services = tuple(
        CatalogLine(f"SVC-{index:03d}", f"Service {index}", "labor", Decimal("125"), Decimal("2"))
        for index in range(1, 11)
    )
    materials = tuple(
        CatalogLine(f"MAT-{index:03d}", f"Material {index}", "material", Decimal("40"), Decimal("1"))
        for index in range(1, 11)
    )
    results = [
        calculate_dynamic_estimate(
            (service, materials[index]),
            policy=PricingPolicy(material_markup=Decimal("2")),
        )
        for index, service in enumerate(services)
    ]
    baseline = results[0]
    changed = calculate_dynamic_estimate(
        (services[0], materials[0]),
        policy=PricingPolicy(material_markup=Decimal("2.5")),
        crew_size=Decimal("2"),
        labor_duration_multiplier=Decimal("1.5"),
    )
    assert baseline.total == Decimal("330.00")
    assert changed.labor_total == Decimal("750.00")
    assert changed.material_total == Decimal("100.00")
    assert changed.total == Decimal("850.00")
    assert len(results) == 10
    assert all(result.total == Decimal("330.00") for result in results)
    assert len(services) == len(materials) == 10
