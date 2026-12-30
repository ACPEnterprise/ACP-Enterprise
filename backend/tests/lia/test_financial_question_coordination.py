from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.lia.contracts import LiaRequest, TruthClassification
from app.lia.service import LiaService


def _context() -> SimpleNamespace:
    branch_id = uuid4()
    return SimpleNamespace(
        user=SimpleNamespace(id=uuid4()),
        company=SimpleNamespace(id=uuid4(), timezone="America/New_York"),
        active_branch=SimpleNamespace(id=branch_id),
        authorized_branch_ids=frozenset({branch_id}),
        authorization_version=1,
        has_permission=lambda _permission: True,
        can_access_branch=lambda candidate: candidate == branch_id,
    )


@pytest.mark.asyncio
async def test_financial_question_uses_luminary_revenue_and_ar_evidence(monkeypatch):
    monkeypatch.setattr(
        "app.luminary.planning.current_assessment",
        AsyncMock(
            return_value={
                "assessment_id": str(uuid4()),
                "results": {
                    "revenue_annualized": "1531240.34",
                    "planning_revenue_annual": "1100000.00",
                    "operating_cost_annualized": "900000.00",
                    "direct_labor_annualized": "300000.00",
                    "employer_burden_annualized": "45000.00",
                    "material_cogs_annualized": "200000.00",
                    "cash_flow_break_even_revenue_monthly": "85000.00",
                },
                "source_candidate": {
                    "available": True,
                    "basis": "accrual",
                    "source_digest": "a" * 64,
                    "revenue_trace": {
                        "original_recorded_revenue": "1355000.00",
                        "reporting_period": {"start": "2026-01-01", "end": "2026-11-19"},
                        "limitations": ["historical archive cutoff"],
                    },
                    "aged_receivables": {
                        "net_open_ar": "42000.00",
                        "open_invoice_count": 4,
                        "source_as_of": "2026-11-19",
                        "largest_customer_balances": [{"customer": "Example Customer", "open_balance": "12000.00"}],
                        "limitations": ["unapplied payments not reconciled"],
                    },
                    "values": {
                        "Small expense": "9.00",
                        "Large expense": "100.00",
                        "Medium expense": "80.00",
                        "Gross Profit": "900.00",
                        "Sales of Product Income": "1000.00",
                    },
                },
            }
        ),
    )
    service = LiaService(retrieval=AsyncMock())

    revenue = await service.ask(
        AsyncMock(), context=_context(), request=LiaRequest(question="How much revenue did we generate?")
    )
    receivables = await service.ask(
        AsyncMock(), context=_context(), request=LiaRequest(question="Which customers have the largest outstanding balances?")
    )

    assert revenue.classification is TruthClassification.DERIVED
    assert "1531240.34" in revenue.answer
    assert "1355000.00" in revenue.answer
    assert receivables.classification is TruthClassification.DERIVED
    assert "42000.00" in receivables.answer
    assert "Example Customer" in receivables.answer
    assert any("unapplied payments" in item for item in receivables.limitations)

    expenses = await service.ask(
        AsyncMock(), context=_context(), request=LiaRequest(question="What are our largest operating expenses?")
    )
    assert expenses.answer.index("Large expense") < expenses.answer.index("Medium expense")
    assert expenses.answer.index("Medium expense") < expenses.answer.index("Small expense")
    assert "Gross Profit" not in expenses.answer
    assert "Sales of Product Income" not in expenses.answer

    collections = await service.ask(
        AsyncMock(), context=_context(), request=LiaRequest(question="How much cash did we actually collect?")
    )
    assert collections.classification is TruthClassification.DERIVED
    assert "Collected-cash history is not independently available" in collections.answer

    missing = await service.ask(
        AsyncMock(), context=_context(), request=LiaRequest(question="What financial information is missing?")
    )
    assert "bank balance" in missing.answer


@pytest.mark.asyncio
async def test_financial_question_does_not_read_luminary_without_permission(monkeypatch):
    planning = AsyncMock()
    monkeypatch.setattr("app.luminary.planning.current_assessment", planning)
    context = _context()
    context.has_permission = lambda _permission: False

    response = await LiaService()._financial_question_response(
        session=AsyncMock(),
        context=context,
        request=LiaRequest(question="Give me a financial assessment"),
        request_id=uuid4(),
        conversation_id=uuid4(),
    )

    assert response is None
    planning.assert_not_awaited()


@pytest.mark.asyncio
async def test_financial_dispatch_does_not_intercept_payroll_action(monkeypatch):
    planning = AsyncMock()
    monkeypatch.setattr("app.luminary.planning.current_assessment", planning)

    response = await LiaService().ask(
        AsyncMock(),
        context=_context(),
        request=LiaRequest(question="Can you run payroll?"),
    )

    assert response.classification is not TruthClassification.DERIVED
    assert "Luminary currently reports" not in response.answer
    planning.assert_not_awaited()
