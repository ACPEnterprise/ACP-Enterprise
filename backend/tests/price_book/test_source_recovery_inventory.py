import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).parents[3]
SPEC = importlib.util.spec_from_file_location(
    "pricebook_source_inventory",
    ROOT / "scripts/pricebook_source_inventory.py",
)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
build_inventory = MODULE.build_inventory


def test_preserved_source_inventory_accounts_for_every_available_row() -> None:
    configuration = json.loads(
        (
            ROOT / "docs/architecture/price-book/all-county-build-1.configuration.json"
        ).read_text()
    )
    readiness = json.loads(
        (
            ROOT / "docs/architecture/price-book/all-county-activation-readiness-1.json"
        ).read_text()
    )

    inventory = build_inventory(configuration, readiness)

    assert inventory["recovered"] == {
        "categories": 16,
        "services": 218,
        "service_codes": 218,
        "service_names": 218,
        "service_descriptions": 218,
        "service_standard_prices": 218,
        "service_labor_allowances": 218,
        "service_aggregate_material_costs": 218,
        "service_tax_classifications_certified": 0,
        "service_tax_reviews_required": 218,
        "services_safe_for_draft_admission": 179,
        "services_held_for_source_conflict": 39,
        "materials": 361,
        "material_unique_source_identities": 360,
        "material_names": 361,
        "material_descriptions": 361,
        "material_costs": 361,
        "material_customer_prices": 0,
        "material_tax_flags": 361,
        "material_units": 361,
        "material_duplicate_rows": 2,
        "equipment_records": 0,
        "photograph_references": 0,
        "hcp_native_active_inactive_statuses": 0,
    }
    assert inventory["boundaries"] == {
        "prices_invented": False,
        "costs_invented": False,
        "hcp_mutated": False,
        "protected_financial_records_mutated": False,
        "activation_authorized": False,
    }
    assert inventory["financial_evidence_totals"] == {
        "currency": "USD",
        "service_standard_prices": "260659.00",
        "service_essential_member_prices": "234630.00",
        "service_plus_member_prices": "221560.00",
        "service_premier_member_prices": "208545.00",
        "service_after_hours_prices": "391245.00",
        "configured_labor_hours": "502.95",
        "service_aggregate_material_costs": "37151.00",
        "service_nonzero_material_cost_records": 194,
        "vendor_material_costs": "27291.14940254799828953",
    }


def test_spreadsheet_receipts_force_company_tenant_rls() -> None:
    migration = (
        ROOT
        / "backend/alembic/versions/z5a7c9e1g3i6_expand_price_book_operational_items.py"
    ).read_text()
    assert (
        'ALTER TABLE "price_book_spreadsheet_imports" ENABLE ROW LEVEL SECURITY'
        in migration
    )
    assert (
        'ALTER TABLE "price_book_spreadsheet_imports" FORCE ROW LEVEL SECURITY'
        in migration
    )
    assert "USING (company_id = acp_rls_company_id())" in migration
    assert "WITH CHECK (company_id = acp_rls_company_id())" in migration
