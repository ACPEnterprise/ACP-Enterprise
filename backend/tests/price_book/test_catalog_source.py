from pathlib import Path

from openpyxl import Workbook

from app.price_book.catalog_source import build_active_catalog_manifest, load_catalog_workbook


def _workbook(path: Path, *, kind: str) -> None:
    workbook = Workbook()
    sheet = workbook.active
    if kind == "service":
        sheet.title = "Services"
        sheet.append(["Title"])
        sheet.append(["Service list"])
        sheet.append(["Service ID", "Category", "Service", "What it usually covers", "Expected work time (hours)", "Do you offer it"])
        sheet.append(["SVC-001", "Diagnostics", "Diagnosis", "Evaluate the issue", 1.5, "Yes"])
        sheet.append(["SVC-002", "Repairs", "Repair", "Repair the issue", None, "Yes"])
    else:
        sheet.title = "Parts List"
        sheet.append(["Part ID", "Category", "Part", "Unit", "Your cost with tax", "Average price with tax"])
        sheet.append(["MAT-001", "Valves", "Valve", "each", 12.50, 18.00])
        sheet.append(["MAT-002", "Pipe", "Pipe", "foot", None, 4.00])
    workbook.save(path)


def test_catalog_adapter_uses_source_derived_counts_and_preserves_missing_cost(tmp_path: Path) -> None:
    services = tmp_path / "services.xlsx"
    materials = tmp_path / "materials.xlsx"
    _workbook(services, kind="service")
    _workbook(materials, kind="material")

    service_catalog = load_catalog_workbook(services, kind="service")
    material_catalog = load_catalog_workbook(materials, kind="material")
    assert service_catalog.manifest["row_count"] == 2
    assert material_catalog.manifest["row_count"] == 2
    assert material_catalog.manifest["acquisition_cost_unavailable_rows"] == 1
    assert material_catalog.manifest["reference_price_rows"] == 2
    assert material_catalog.rows[1].cost is None
    assert material_catalog.rows[1].cost_status == "unavailable"

    manifest = build_active_catalog_manifest(services=services, materials=materials)
    assert manifest["active_source_policy"] == "EXPLICIT_SOURCES_ONLY"
    assert manifest["historical_catalog_fallback"] is False
