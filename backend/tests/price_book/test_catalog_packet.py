from pathlib import Path

from openpyxl import Workbook, load_workbook

from app.price_book.catalog_source import (
    build_candidate_packet_from_workbooks,
    build_active_catalog_manifest,
)
from app.price_book.candidate_admission import classify_packet
from app.price_book.errors import PriceBookValidation


def _catalogs(root: Path) -> tuple[Path, Path]:
    services = root / "services.xlsx"
    materials = root / "materials.xlsx"
    service_book = Workbook()
    service_sheet = service_book.active
    service_sheet.title = "Services"
    service_sheet.append(["Service ID", "Category", "Service", "What it usually covers", "Expected work time (hours)", "Do you offer it"])
    service_sheet.append(["SVC-001", "Diagnostics", "Diagnosis", "Evaluate the issue", 1.5, "Yes"])
    service_sheet.append(["SVC-002", "Repairs", "Repair", "Repair the issue", 2, "Yes"])
    service_book.save(services)
    material_book = Workbook()
    material_sheet = material_book.active
    material_sheet.title = "Parts List"
    material_sheet.append(["Part ID", "Category", "Part", "Unit", "Your cost with tax", "Average price with tax"])
    material_sheet.append(["MAT-001", "Valves", "Valve", "each", None, 18])
    material_sheet.append(["MAT-002", "Pipe", "Pipe", "foot", None, 4])
    material_book.save(materials)
    return services, materials


def test_workbook_adapter_builds_source_bound_admission_packet(tmp_path: Path) -> None:
    services, materials = _catalogs(tmp_path)

    configuration, readiness = build_candidate_packet_from_workbooks(
        services=services,
        materials=materials,
    )
    plan = classify_packet(configuration, readiness)

    assert plan.counts["candidate_services"] == 2
    assert plan.counts["material_candidates"] == 2
    assert [
        item["review_state"]
        for item in configuration["vendor_material_import"]["candidates"]
    ] == ["AUTHORIZED_STANDARD_COST", "AUTHORIZED_STANDARD_COST"]
    assert configuration["catalog_source_manifest"]["active_source_policy"] == "EXPLICIT_SOURCES_ONLY"
    assert (
        configuration["catalog_source_manifest"]["materials"]["standard_cost_status"]
        == "AUTHORIZED_WORKBOOK_REFERENCE"
    )
    first_material = configuration["vendor_material_import"]["candidates"][0]
    assert first_material["cost_evidence"]["status"] == "AUTHORIZED_STANDARD_COST"
    assert first_material["customer_price"] is None
    assert first_material["cost_evidence"]["tax_inclusive"] is True
    assert [
        row["source_key"] for row in configuration["source_registrations"]
    ] == ["active_catalog_service", "active_catalog_material"]

    second_configuration, _ = build_candidate_packet_from_workbooks(
        services=services,
        materials=materials,
    )
    assert (
        second_configuration["candidate_configuration_version"]
        == configuration["candidate_configuration_version"]
    )
    second_plan = classify_packet(
        second_configuration,
        build_candidate_packet_from_workbooks(
            services=services, materials=materials
        )[1],
    )
    assert second_plan.packet_digest == plan.packet_digest


def test_active_workbooks_reject_historical_sheet_substitution(tmp_path: Path) -> None:
    services, materials = _catalogs(tmp_path)
    wrong_services = tmp_path / "wrong-services.xlsx"
    workbook = load_workbook(services)
    workbook.active.title = "Historical Services"
    workbook.save(wrong_services)
    try:
        build_active_catalog_manifest(
            services=wrong_services,
            materials=materials,
        )
    except PriceBookValidation as error:
        assert "Services" in str(error)
    else:
        raise AssertionError("Active catalog accepted an unbound worksheet")
