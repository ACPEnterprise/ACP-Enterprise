from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.lia.estimate_generation import prepare_estimate_draft


@pytest.mark.asyncio
async def test_water_heater_request_selects_active_native_price_book_service(monkeypatch):
    branch_id = uuid4()
    item_id = uuid4()
    version_id = uuid4()
    component = SimpleNamespace(component_type="material", label="50-gallon electric tank", quantity="1")
    item = SimpleNamespace(
        id=item_id,
        name="Electric Water Heater Replacement",
        code="WH-ELECTRIC-50",
        customer_description="Replace a 50-gallon electric water heater.",
        current_version_id=version_id,
    )
    version = SimpleNamespace(
        id=version_id,
        status="active",
        currency="USD",
        unit_price="1250.00",
        components=(component,),
    )
    catalog = SimpleNamespace(service_items=(item,), versions=(version,))

    async def fake_catalog(*args, **kwargs):
        return catalog

    monkeypatch.setattr("app.lia.estimate_generation.price_book_service.catalog", fake_catalog)
    context = SimpleNamespace(
        active_branch=SimpleNamespace(id=branch_id),
        has_permission=lambda permission: True,
    )
    result = await prepare_estimate_draft(
        None, context=context, question="Prepare an estimate to replace a 50-gallon electric water heater."
    )

    assert result["state"] == "READY_FOR_ESTIMATE_WORKFLOW"
    assert result["service_item_id"] == str(item_id)
    assert result["lines"][0]["unit_price"] == "1250.00"
    assert result["lines"][0]["components"][0]["label"] == "50-gallon electric tank"
    assert result["policy"]["historical_hcp_prices_used"] is False


@pytest.mark.asyncio
async def test_unknown_service_fails_closed_without_fabricating_price(monkeypatch):
    async def fake_catalog(*args, **kwargs):
        return SimpleNamespace(service_items=(), versions=())

    monkeypatch.setattr("app.lia.estimate_generation.price_book_service.catalog", fake_catalog)
    context = SimpleNamespace(
        active_branch=SimpleNamespace(id=uuid4()),
        has_permission=lambda permission: True,
    )
    result = await prepare_estimate_draft(None, context=context, question="Prepare an estimate to replace a water heater.")

    assert result["state"] == "NEEDS_CLARIFICATION"
    assert result["lines"] == []


@pytest.mark.asyncio
async def test_estimate_uses_dynamic_component_inputs_for_crew_duration_and_policy(monkeypatch):
    branch_id = uuid4()
    item_id = uuid4()
    version_id = uuid4()
    item = SimpleNamespace(
        id=item_id,
        name="Drain service",
        code="DRAIN-001",
        customer_description="Drain service",
        current_version_id=version_id,
    )
    version = SimpleNamespace(
        id=version_id,
        status="active",
        currency="USD",
        unit_price="9999.00",
        components=(
            SimpleNamespace(component_type="labor", label="labor", code="LAB", quantity="2", unit_cost="125"),
            SimpleNamespace(component_type="material", label="snake", code="MAT", quantity="1", unit_cost="40"),
        ),
    )

    async def fake_catalog(*args, **kwargs):
        return SimpleNamespace(service_items=(item,), versions=(version,))

    monkeypatch.setattr("app.lia.estimate_generation.price_book_service.catalog", fake_catalog)
    context = SimpleNamespace(
        active_branch=SimpleNamespace(id=branch_id),
        has_permission=lambda permission: True,
    )
    result = await prepare_estimate_draft(
        None,
        context=context,
        question="Prepare an estimate for drain service for 2 hours, crew size 2, markup of 2.5, tax of 10%.",
    )
    assert result["policy"]["calculation_mode"] == "authoritative-pricing-engine"
    assert result["lines"][0]["unit_price"] == "1210.00"
    assert result["policy"]["dynamic_calculation"]["crew_size"] == "2"
