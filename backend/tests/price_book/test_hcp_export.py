from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from app.price_book.errors import PriceBookValidation
from app.price_book.hcp_export import build_hcp_import_bundle, parse_hcp_export
from app.price_book.spreadsheet import parse_spreadsheet

SERVICE_CORE = """industry,industry_uuid,category,uuid,name,description,price,cost,taxable,unit_of_measure,task_code,online_booking_enabled
Plumbing,ind_1,Drain,svc_1,Drain clearing,Clear one drain,$299.00,$45.00,false,Each,DRAIN-1,true
"""
SERVICE_RICH = SERVICE_CORE.replace(
    "online_booking_enabled\n",
    "online_booking_enabled,material_1,labor_rate_1\n",
).replace(
    "DRAIN-1,true\n",
    "DRAIN-1,true,name: Cable | quantity: 1.0 | part_number: C-1,name: Journeyman | number_of_hours: 1.5\n",
)
MATERIAL = """category,uuid,name,description,part_number,price,cost,taxable,unit_of_measure,material_markup_enabled
Drain,mat_1,Cable,,C-1,$25.00,$10.00,true,,true
"""


def test_hcp_exports_normalize_exact_commercial_values_and_source_identity() -> None:
    bundle = build_hcp_import_bundle(
        services=SERVICE_RICH.encode(),
        corroborating_services=SERVICE_CORE.encode(),
        materials=MATERIAL.encode(),
        draft_effective_at=datetime(2026, 11, 28, 20, tzinfo=timezone.utc),
    )
    receipt = bundle.receipt
    assert receipt["counts"] == {
        "categories": 1,
        "services": 1,
        "materials": 1,
        "equipment": 0,
        "total_items": 2,
        "duplicate_source_uuids": 0,
        "normalized_item_code_duplicates": 0,
    }
    assert receipt["financial_reconciliation"] == {
        "currency": "USD",
        "service_price_total": "299.00",
        "service_cost_total": "45.00",
        "material_price_total": "25.00",
        "material_cost_total": "10.00",
        "service_zero_price_records": 0,
        "service_zero_cost_records": 0,
        "material_zero_price_records": 0,
        "material_zero_cost_records": 0,
    }
    assert receipt["sources"]["services_corroboration"][  # type: ignore[index]
        "commercial_fields_match"
    ]
    rows, issues = parse_spreadsheet(bundle.normalized_csv)
    assert issues == ()
    assert len(rows) == 2
    service, material = rows
    assert service.item_code == "HCP-SVC-SVC_1"
    assert service.unit_price == Decimal("299.00")
    assert service.aggregate_direct_cost == Decimal("45.00")
    assert service.material_cost is None
    assert material.item_code == "HCP-MAT-MAT_1"
    assert material.unit_price == Decimal("25.00")
    assert material.material_cost == Decimal("10.00")
    assert material.unit_of_measure == "unspecified"
    metadata = json.loads(material.internal_description or "{}")
    assert metadata["source_uuid"] == "mat_1"
    assert "description_missing_name_used_for_draft" in metadata["limitations"]
    assert "unit_of_measure_missing" in metadata["limitations"]


def test_hcp_export_rejects_duplicate_uuid_and_disagreeing_corroboration() -> None:
    duplicate = SERVICE_CORE + SERVICE_CORE.splitlines()[1] + "\n"
    with pytest.raises(PriceBookValidation, match="duplicated"):
        parse_hcp_export(duplicate.encode(), dataset="service")

    changed = SERVICE_CORE.replace("$299.00", "$300.00")
    with pytest.raises(PriceBookValidation, match="disagree"):
        build_hcp_import_bundle(
            services=SERVICE_CORE.encode(),
            corroborating_services=changed.encode(),
            materials=MATERIAL.encode(),
            draft_effective_at=datetime(2026, 11, 28, 20, tzinfo=timezone.utc),
        )


def test_normalized_csv_contains_no_duplicate_codes_or_implicit_activation() -> None:
    bundle = build_hcp_import_bundle(
        services=SERVICE_RICH.encode(),
        materials=MATERIAL.encode(),
        draft_effective_at=datetime(2026, 11, 28, 20, tzinfo=timezone.utc),
    )
    rows = list(csv.DictReader(io.StringIO(bundle.normalized_csv)))
    assert len({row["item_code"] for row in rows}) == len(rows)
    assert {row["item_status"] for row in rows} == {"draft"}
    assert {row["price_status"] for row in rows} == {"draft"}
    assert bundle.receipt["normalization"]["activation_authorized"] is False  # type: ignore[index]
