"""Isolated qualification against the owner-supplied active catalog files."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree

from app.pricing_intelligence.catalog_contract import (
    LaborSellingRate,
    MarkupTier,
    MaterialMarkupPolicy,
    MaterialOverride,
    MaterialReference,
    MaterialRequirement,
    ServiceCatalogEntry,
    calculate_catalog_estimate,
)
from app.pricing_intelligence.estimate_contract import DynamicEstimateRequest, price_dynamic_estimate

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
PARTS = Path("/Users/michaelbfouse/Downloads/Plumbing Parts Price List.xlsx")
SERVICES = Path("/Users/michaelbfouse/Downloads/Plumbing Services List.xlsx")


def _rows(path: Path, sheet: int) -> list[dict[str, str]]:
    with ZipFile(path) as archive:
        root = ElementTree.fromstring(archive.read(f"xl/worksheets/sheet{sheet}.xml"))
    result: list[dict[str, str]] = []
    for row in root.findall(".//m:sheetData/m:row", NS):
        if int(row.attrib.get("r", "0")) < 5:
            continue
        values: dict[str, str] = {}
        for cell in row.findall("m:c", NS):
            reference = cell.attrib.get("r", "")
            column = "".join(character for character in reference if character.isalpha())
            value = cell.find("m:v", NS)
            inline = cell.find("m:is", NS)
            values[column] = (
                value.text
                if value is not None
                else "".join(text.text or "" for text in inline.findall(".//m:t", NS))
                if inline is not None
                else ""
            )
        if values.get("A"):
            result.append(values)
    return result


def _catalog() -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    materials = {row["A"]: row for row in _rows(PARTS, 2)}
    services = {row["A"]: row for row in _rows(SERVICES, 1)}
    return materials, services


def _estimate(
    service_id: str,
    material_ids: tuple[tuple[str, str], ...],
    materials: dict[str, dict[str, str]],
    services: dict[str, dict[str, str]],
):
    service_row = services[service_id]
    service = ServiceCatalogEntry(
        service_id,
        service_row["C"],
        "journeyman" if Decimal(service_row["F"] or "1") == 1 else "crew_lead",
        Decimal(service_row["G"]),
        tuple(MaterialRequirement(code, Decimal(quantity)) for code, quantity in material_ids),
    )
    references = tuple(
        MaterialReference(code, materials[code]["C"], materials[code]["F"], Decimal(materials[code]["G"]))
        for code, _ in material_ids
    )
    return calculate_catalog_estimate(
        service=service,
        labor_rates=(LaborSellingRate("journeyman", Decimal("125")), LaborSellingRate("crew_lead", Decimal("175"))),
        materials=references,
        markup_policy=MaterialMarkupPolicy(
            (MarkupTier(Decimal("0"), Decimal("2")), MarkupTier(Decimal("100"), Decimal("1.8")), MarkupTier(Decimal("500"), Decimal("1.6"))),
            Decimal("5"),
            Decimal("125"),
        ),
    )


def test_authoritative_catalog_counts_and_unresolved_ids() -> None:
    materials, services = _catalog()
    assert len(materials) == 849
    assert len(services) == 591
    unresolved = {code for code, row in materials.items() if row.get("L") == "Needs price"}
    assert len(unresolved) == 37
    assert len(materials) - len(unresolved) == 812


def test_ten_real_service_scenarios_use_actual_catalog_ids() -> None:
    materials, services = _catalog()
    scenarios = (
        ("SVC-247", (("WHT-001", "1"), ("SUP-016", "2"), ("WHT-027", "1"))),
        ("SVC-098", (("FIX-001", "1"), ("TOI-014", "1"), ("SUP-006", "1"))),
        ("SVC-130", (("FIX-009", "1"), ("SUP-001", "2"))),
        ("SVC-315", (("CEM-012", "1"),)),
        ("SVC-041", (("COP-001", "1"), ("COP-003", "2"), ("SLD-007", "1"))),
        ("SVC-089", (("TOI-007", "1"),)),
        ("SVC-167", (("FIX-006", "1"), ("SUP-001", "2"))),
        ("SVC-039", (("PIP-001", "1"), ("PVP-071", "2"))),
        ("SVC-318", (("SNK-033", "1"),)),
        ("SVC-249", (("WHT-011", "1"), ("SUP-016", "2"))),
    )
    for service_id, material_ids in scenarios:
        result = _estimate(service_id, material_ids, materials, services)
        assert result.status == "draft", service_id
        assert result.selling_price is not None and result.selling_price > 0
        assert result.labor_selling_total is not None
        assert result.material_selling_total is not None
        assert len(result.material_lines) == len(material_ids)


def test_markup_boundaries_override_and_quantity_are_deterministic() -> None:
    materials, services = _catalog()
    policy = MaterialMarkupPolicy(
        (MarkupTier(Decimal("0"), Decimal("2")), MarkupTier(Decimal("10"), Decimal("3"))),
        Decimal("0.01"),
    )
    service = ServiceCatalogEntry("SVC-247", services["SVC-247"]["C"], "tech", Decimal("1"), (MaterialRequirement("WHT-001", Decimal("2")),))
    reference = MaterialReference("WHT-001", materials["WHT-001"]["C"], "each", Decimal("10"))
    base = calculate_catalog_estimate(service=service, labor_rates=(LaborSellingRate("tech", Decimal("1")),), materials=(reference,), markup_policy=policy)
    override = calculate_catalog_estimate(service=service, labor_rates=(LaborSellingRate("tech", Decimal("1")),), materials=(reference,), markup_policy=policy, overrides=(MaterialOverride("WHT-001", unit_selling_price=Decimal("7")),))
    assert base.material_selling_total == Decimal("60.00")
    assert override.material_selling_total == Decimal("14.00")


def test_unresolved_cost_and_legacy_source_are_fail_closed() -> None:
    materials, services = _catalog()
    unresolved = next(code for code, row in materials.items() if row.get("L") == "Needs price")
    service = ServiceCatalogEntry("SVC-001", services["SVC-001"]["C"], "tech", Decimal("1"), (MaterialRequirement(unresolved, Decimal("1")),))
    missing = calculate_catalog_estimate(service=service, labor_rates=(LaborSellingRate("tech", Decimal("1")),), materials=(MaterialReference(unresolved, materials[unresolved]["C"], "each", None),), markup_policy=MaterialMarkupPolicy((MarkupTier(Decimal("0"), Decimal("2")),)))
    assert missing.status == "incomplete"
    assert f"material:{unresolved}:standard_reference_cost" in missing.missing_inputs
    legacy = MaterialReference("HCP-001", "legacy", "each", Decimal("10"), source="legacy_hcp")  # type: ignore[arg-type]
    blocked = calculate_catalog_estimate(service=ServiceCatalogEntry("SVC-001", "x", "tech", Decimal("1"), (MaterialRequirement("HCP-001", Decimal("1")),)), labor_rates=(LaborSellingRate("tech", Decimal("1")),), materials=(legacy,), markup_policy=MaterialMarkupPolicy((MarkupTier(Decimal("0"), Decimal("2")),)))
    assert blocked.status == "incomplete"
    assert "material:HCP-001:inactive_source" in blocked.missing_inputs


def test_ten_real_services_recalculate_through_shared_estimate_adapter() -> None:
    materials, services = _catalog()
    scenarios = (
        ("SVC-247", (("WHT-001", "1"), ("SUP-016", "2"), ("WHT-027", "1"))),
        ("SVC-098", (("FIX-001", "1"), ("TOI-014", "1"), ("SUP-006", "1"))),
        ("SVC-130", (("FIX-009", "1"), ("SUP-001", "2"))),
        ("SVC-315", (("CEM-012", "1"),)),
        ("SVC-041", (("COP-001", "1"), ("COP-003", "2"), ("SLD-007", "1"))),
        ("SVC-089", (("TOI-007", "1"),)),
        ("SVC-167", (("FIX-006", "1"), ("SUP-001", "2"))),
        ("SVC-039", (("PIP-001", "1"), ("PVP-071", "2"))),
        ("SVC-318", (("SNK-033", "1"),)),
        ("SVC-249", (("WHT-011", "1"), ("SUP-016", "2"))),
    )
    policy = MaterialMarkupPolicy(
        (MarkupTier(Decimal("0"), Decimal("2")), MarkupTier(Decimal("100"), Decimal("1.8"))),
        Decimal("0.01"),
    )
    for service_id, material_ids in scenarios:
        row = services[service_id]
        service = ServiceCatalogEntry(
            service_id,
            row["C"],
            "journeyman" if Decimal(row["F"] or "1") == 1 else "crew_lead",
            Decimal(row["G"]),
            tuple(MaterialRequirement(code, Decimal(quantity)) for code, quantity in material_ids),
        )
        references = tuple(
            MaterialReference(code, materials[code]["C"], materials[code]["F"], Decimal(materials[code]["G"]))
            for code, _ in material_ids
        )
        request = DynamicEstimateRequest(
            service=service,
            labor_rates=(LaborSellingRate("journeyman", Decimal("125")), LaborSellingRate("crew_lead", Decimal("175"))),
            materials=references,
            markup_policy=policy,
            tax_rate_basis_points=700,
            taxable=True,
        )
        baseline = price_dynamic_estimate(request)
        changed = price_dynamic_estimate(
            DynamicEstimateRequest(
                **{
                    field: getattr(request, field)
                    for field in request.__dataclass_fields__
                    if field not in {"service_quantity", "crew_size", "labor_duration_multiplier"}
                },
                service_quantity=Decimal("2"),
                crew_size=Decimal("2"),
                labor_duration_multiplier=Decimal("1.25"),
            )
        )
        assert baseline.pricing is not None and changed.pricing is not None
        assert baseline.pricing.total > 0
        assert changed.pricing.total > baseline.pricing.total
