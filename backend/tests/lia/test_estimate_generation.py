from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.lia.estimate_generation import prepare_estimate_draft


def _context(branch_id):
    return SimpleNamespace(
        active_branch=SimpleNamespace(id=branch_id),
        has_permission=lambda _permission: True,
    )


def _catalog(*, unit_cost=Decimal(40), selling_price=Decimal(9999)):
    item_id = uuid4()
    version_id = uuid4()
    item = SimpleNamespace(
        id=item_id,
        name="Water Heater Service",
        code="WATER-HEATER",
        customer_description="Service an electric water heater.",
        current_version_id=version_id,
        unit_of_measure="each",
    )
    version = SimpleNamespace(
        id=version_id,
        status="active",
        currency="USD",
        unit_price=selling_price,
        components=(
            SimpleNamespace(
                component_type="labor",
                code="journeyman",
                label="Journeyman labor",
                quantity=Decimal(2),
                unit_cost=None,
            ),
            SimpleNamespace(
                component_type="material",
                code="WHT-001",
                label="Water heater material",
                quantity=Decimal(1),
                unit_cost=unit_cost,
            ),
        ),
    )
    return SimpleNamespace(service_items=(item,), versions=(version,)), selling_price


@pytest.mark.asyncio
async def test_estimate_generation_uses_authoritative_catalog_calculation(monkeypatch):
    catalog, legacy_selling_price = _catalog()

    async def fake_catalog(*args, **kwargs):
        return catalog

    monkeypatch.setattr(
        "app.lia.estimate_generation.price_book_service.catalog", fake_catalog
    )

    async def fake_assessment(*args, **kwargs):
        return {
            "status": "approved",
            "assessment_id": str(uuid4()),
            "inputs": {
                "labor_recovery_rate": "125",
                "material_markup_percent": "100",
            },
        }

    monkeypatch.setattr(
        "app.lia.estimate_generation.current_assessment", fake_assessment
    )
    result = await prepare_estimate_draft(
        None,
        context=_context(uuid4()),
        question="Prepare an estimate for a water heater service.",
    )

    assert result["state"] == "READY_FOR_ESTIMATE_WORKFLOW"
    assert result["policy"]["calculation_mode"] == "calculate_catalog_estimate"
    assert result["lines"][0]["unit_price"] == "330.00"
    assert result["lines"][0]["unit_price"] != str(legacy_selling_price)


@pytest.mark.asyncio
async def test_estimate_generation_reports_unresolved_material_without_zero_or_legacy_fallback(
    monkeypatch,
):
    catalog, legacy_selling_price = _catalog(unit_cost=None)

    async def fake_catalog(*args, **kwargs):
        return catalog

    monkeypatch.setattr(
        "app.lia.estimate_generation.price_book_service.catalog", fake_catalog
    )

    async def fake_assessment(*args, **kwargs):
        return {
            "status": "approved",
            "assessment_id": str(uuid4()),
            "inputs": {
                "labor_recovery_rate": "125",
                "material_markup_percent": "100",
            },
        }

    monkeypatch.setattr(
        "app.lia.estimate_generation.current_assessment", fake_assessment
    )
    result = await prepare_estimate_draft(
        None,
        context=_context(uuid4()),
        question="Prepare an estimate for a water heater service.",
    )

    assert result["state"] == "NEEDS_CLARIFICATION"
    assert result["lines"][0]["unit_price"] is None
    assert (
        "material:WHT-001:standard_reference_cost" in result["policy"]["missing_inputs"]
    )
    assert str(legacy_selling_price) not in str(result)


@pytest.mark.asyncio
async def test_estimate_generation_reports_missing_approved_policy(monkeypatch):
    catalog, _ = _catalog()

    async def fake_catalog(*args, **kwargs):
        return catalog

    monkeypatch.setattr(
        "app.lia.estimate_generation.price_book_service.catalog", fake_catalog
    )

    async def fake_assessment(*args, **kwargs):
        return {"status": "draft", "approved_policy": None}

    monkeypatch.setattr(
        "app.lia.estimate_generation.current_assessment", fake_assessment
    )
    result = await prepare_estimate_draft(
        None,
        context=_context(uuid4()),
        question="Prepare an estimate for a water heater service.",
    )

    assert result["state"] == "NEEDS_CLARIFICATION"
    assert "approved_pricing_policy" in result["policy"]["missing_inputs"]
    assert result["lines"][0]["unit_price"] is None
