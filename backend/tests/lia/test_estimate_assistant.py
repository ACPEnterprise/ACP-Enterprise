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


@pytest.mark.asyncio
async def test_approved_luminary_policy_prices_lia_lines(monkeypatch):
    branch_id = uuid4()
    monkeypatch.setattr(
        "app.lia.estimating.price_book_service.catalog",
        AsyncMock(return_value=SimpleNamespace(service_items=())),
    )
    monkeypatch.setattr(
        "app.lia.estimating.current_assessment",
        AsyncMock(
            return_value={
                "status": "approved",
                "assessment_id": str(uuid4()),
                "inputs": {
                    "labor_recovery_rate": "333",
                    "material_markup_percent": "50",
                    "standard_diagnostic_fee": "89",
                    "minimum_service_charge": None,
                    "rounding_method": "nearest_cent",
                },
            }
        ),
    )

    result = await build_estimate_assistance(
        AsyncMock(),
        context=_context(branch_id),
        request=EstimateAssistantRequest(
            branch_id=branch_id,
            job_description=(
                "Diagnose and rebuild an electric water heater with two new elements "
                "and an anode rod. Material cost is $130. Repair labor is two hours, plus the diagnostic."
            ),
        ),
    )

    assert [line.pricing_status for line in result.lines] == ["READY", "READY"]
    assert result.lines[0].recommended_selling_price == Decimal("89.00")
    assert result.lines[1].recommended_selling_price == Decimal("861.00")
    assert result.lines[1].material_selling_price == Decimal("195.00")
    assert result.lines[1].labor_recovery == Decimal("666.00")
    assert "approved company pricing policy" in result.interpretation


@pytest.mark.asyncio
async def test_incomplete_approved_policy_is_not_claimed_as_applied(monkeypatch):
    branch_id = uuid4()
    monkeypatch.setattr(
        "app.lia.estimating.price_book_service.catalog",
        AsyncMock(return_value=SimpleNamespace(service_items=())),
    )
    monkeypatch.setattr(
        "app.lia.estimating.current_assessment",
        AsyncMock(
            return_value={
                "status": "draft",
                "assessment_id": str(uuid4()),
                "inputs": {"labor_recovery_rate": "272", "material_markup_percent": "25"},
                "approved_policy": {
                    "assessment_id": str(uuid4()),
                    "inputs": {"labor_recovery_rate": None, "material_markup_percent": None},
                },
            }
        ),
    )

    result = await build_estimate_assistance(
        AsyncMock(),
        context=_context(branch_id),
        request=EstimateAssistantRequest(
            branch_id=branch_id,
            job_description="Rebuild a water heater with heating elements. Material cost is $130. Repair labor is two hours.",
        ),
    )

    assert result.pricing_policy_status == "incomplete"
    assert "incomplete" in result.pricing_policy_message.lower()
    assert "applied the active approved" not in result.interpretation.lower()
    assert all(line.pricing_status == "PENDING_PRICING" for line in result.lines)


@pytest.mark.asyncio
async def test_approved_material_override_is_carried_into_lia_pricing(monkeypatch):
    branch_id = uuid4()
    monkeypatch.setattr(
        "app.lia.estimating.price_book_service.catalog",
        AsyncMock(return_value=SimpleNamespace(service_items=())),
    )
    monkeypatch.setattr(
        "app.lia.estimating.current_assessment",
        AsyncMock(
            return_value={
                "status": "approved",
                "assessment_id": str(uuid4()),
                "inputs": {
                    "labor_recovery_rate": "272",
                    "material_markup_percent": "25",
                    "standard_diagnostic_fee": "89",
                    "material_category_markup_overrides": {"water-heater": "50"},
                },
            }
        ),
    )

    result = await build_estimate_assistance(
        AsyncMock(),
        context=_context(branch_id),
        request=EstimateAssistantRequest(
            branch_id=branch_id,
            job_description="Rebuild a water heater with heating elements. Material cost is $130. Repair labor is two hours.",
        ),
    )

    repair = result.lines[1]
    assert repair.material_category == "water-heater"
    assert repair.material_category_markup_percent == Decimal("50")
    assert repair.material_selling_price == Decimal("195.00")
    assert repair.recommended_selling_price == Decimal("739.00")


@pytest.mark.asyncio
async def test_material_code_override_survives_lia_estimate_proposal(monkeypatch):
    branch_id = uuid4()
    monkeypatch.setattr(
        "app.lia.estimating.price_book_service.catalog",
        AsyncMock(return_value=SimpleNamespace(service_items=())),
    )
    monkeypatch.setattr(
        "app.lia.estimating.current_assessment",
        AsyncMock(
            return_value={
                "status": "approved",
                "assessment_id": str(uuid4()),
                "inputs": {
                    "labor_recovery_rate": "272",
                    "material_markup_percent": "25",
                    "standard_diagnostic_fee": "89",
                    "material_specific_markup_overrides": {"WH-ELEMENT-ANODE": "100"},
                },
            }
        ),
    )

    result = await build_estimate_assistance(
        AsyncMock(),
        context=_context(branch_id),
        request=EstimateAssistantRequest(
            branch_id=branch_id,
            job_description=(
                "Rebuild a water heater, material code WH-ELEMENT-ANODE. "
                "Material cost is $130. Repair labor is two hours."
            ),
        ),
    )

    repair = result.lines[1]
    assert repair.material_key == "WH-ELEMENT-ANODE"
    assert repair.material_specific_markup_percent == Decimal("100")
    assert repair.material_selling_price == Decimal("260.00")
    assert repair.recommended_selling_price == Decimal("804.00")


@pytest.mark.asyncio
async def test_exact_material_lookup_uses_authorized_standard_cost_not_acquisition_cost(monkeypatch):
    branch_id = uuid4()
    context = _context(branch_id)
    context.has_permission = lambda _permission: True
    monkeypatch.setattr(
        "app.lia.estimating.price_book_service.catalog",
        AsyncMock(return_value=SimpleNamespace(service_items=())),
    )
    monkeypatch.setattr(
        "app.lia.estimating.material_candidate_review_page",
        AsyncMock(
            return_value={
                "items": [{
                    "vendor_sku": "WH-ELEMENT-ANODE",
                    "cost_evidence": {"amount": "99", "status": "VERIFIED_ACQUISITION_COST"},
                    "standard_cost_evidence": {"amount": "130", "status": "AUTHORIZED"},
                }],
            }
        ),
    )
    monkeypatch.setattr(
        "app.lia.estimating.current_assessment",
        AsyncMock(
            return_value={
                "status": "approved",
                "assessment_id": str(uuid4()),
                "inputs": {"labor_recovery_rate": "272", "material_markup_percent": "25", "standard_diagnostic_fee": "89"},
            }
        ),
    )

    result = await build_estimate_assistance(
        AsyncMock(),
        context=context,
        request=EstimateAssistantRequest(
            branch_id=branch_id,
            job_description="Rebuild a water heater, material code WH-ELEMENT-ANODE. Repair labor is two hours.",
        ),
    )

    assert result.lines[1].material_cost_total == Decimal("130")
    assert result.lines[1].material_selling_price == Decimal("162.50")
