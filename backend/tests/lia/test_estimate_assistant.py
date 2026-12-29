from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.lia.estimating import EstimateAssistantRequest, build_estimate_assistance


def _context(branch_id):
    return SimpleNamespace(
        company=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        authorized_branch_ids=frozenset({branch_id}),
    )


@pytest.mark.asyncio
async def test_water_heater_request_returns_reviewable_structured_lines(monkeypatch):
    branch_id = uuid4()
    monkeypatch.setattr(
        "app.lia.estimating.price_book_service.catalog",
        AsyncMock(return_value=SimpleNamespace(service_items=())),
    )

    result = await build_estimate_assistance(
        AsyncMock(),
        context=_context(branch_id),
        request=EstimateAssistantRequest(
            branch_id=branch_id,
            job_description=(
                "I need to rebuild a water heater with two elements and a new anode. "
                "Total material cost: $130. Estimated repair labor: two hours."
            ),
        ),
    )

    assert len(result.lines) == 2
    repair = result.lines[1]
    assert repair.material_cost_total == Decimal(130)
    assert repair.estimated_labor_hours == Decimal(2)
    assert repair.pricing_status == "PENDING_PRICING"
    assert all("evidence" not in line.customer_description.lower() for line in result.lines)
    assert all("approved estimate" not in line.customer_description.lower() for line in result.lines)
    assert all(line.customer_description != result.interpretation for line in result.lines)


@pytest.mark.asyncio
async def test_unknown_work_is_pending_and_never_zero_priced(monkeypatch):
    branch_id = uuid4()
    monkeypatch.setattr(
        "app.lia.estimating.price_book_service.catalog",
        AsyncMock(return_value=SimpleNamespace(service_items=())),
    )

    result = await build_estimate_assistance(
        AsyncMock(),
        context=_context(branch_id),
        request=EstimateAssistantRequest(
            branch_id=branch_id,
            job_description="Repair an unusual commercial fixture assembly",
        ),
    )

    assert result.lines[0].pricing_status == "PENDING_PRICING"
    assert result.lines[0].material_cost_total is None
    assert result.lines[0].missing_inputs
