from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from app.scheduling import models as scheduling_models

from app.luminary import planning


def _report() -> dict[str, object]:
    return {
        "source": "QuickBooks Online manual archive",
        "report_type": "profit_and_loss",
        "start_date": "2026-01-01",
        "end_date": "2026-11-19",
        "accounting_basis": "accrual",
        "source_as_of": "2026-11-19",
        "source_digest": "a" * 64,
        "accepted_as_acp_accounting": False,
        "rows": [],
    }


def test_assessment_uses_each_cost_pool_once(monkeypatch) -> None:
    monkeypatch.setattr(
        planning,
        "_source_rows",
        lambda **_: (
            {
                "Total Income": Decimal("1000"),
                "Total COGS": Decimal("150"),
                "Supplies & Material - COGS": Decimal("100"),
                "Wages": Decimal("200"),
                "Taxes": Decimal("30"),
                "Total Payroll Expenses": Decimal("230"),
                "Total Expenses": Decimal("550"),
            },
            _report(),
        ),
    )

    result = planning.calculate_assessment(
        planning.PlanningAssessmentRequest(
            desired_annual_owner_compensation=Decimal("50"),
            desired_annual_net_profit=Decimal("50"),
            technician_count=Decimal("1"),
            paid_hours_per_technician=Decimal("1000"),
            efficiency_percent=Decimal("70"),
        )
    )

    # The single cost pool is 700 for the 323-day source period and is
    # annualized once. It is not added again as a separate revenue target.
    assert result["results"]["break_even_revenue_annual"] == "791.02"
    assert result["results"]["required_revenue_annual"] == "891.02"
    assert result["results"]["required_recovery_per_productive_hour"] == "1.27"
    assert result["sensitivity"][0]["efficiency_percent"] == 30
    assert result["sensitivity"][-1]["efficiency_percent"] == 90


def test_missing_source_is_not_reported_as_zero(monkeypatch) -> None:
    monkeypatch.setattr(planning, "_source_rows", lambda **_: ({}, None))

    result = planning.calculate_assessment(planning.PlanningAssessmentRequest())

    assert result["source_candidate"]["available"] is False
    assert result["results"]["break_even_revenue_annual"] is None
    assert result["results"]["current_net_income_annualized"] is None


def test_owner_planning_revenue_is_separate_from_source_annualization(monkeypatch) -> None:
    monkeypatch.setattr(
        planning,
        "_source_rows",
        lambda **_: (
            {
                "Total Income": Decimal("1355042.82"),
                "Total COGS": Decimal("268755.76"),
                "Total Expenses": Decimal("684651.35"),
            },
            _report(),
        ),
    )
    monkeypatch.setattr(planning, "_source_revenue_trace", lambda **_: None)

    result = planning.calculate_assessment(
        planning.PlanningAssessmentRequest(
            planning_revenue_annual=Decimal("1100000"),
            technician_count=Decimal("3"),
        )
    )

    assert result["results"]["source_revenue_period_total"] == "1355042.82"
    assert result["results"]["source_revenue_annualized"] == "1531240.34"
    assert result["results"]["planning_revenue_annual"] == "1100000.00"
    assert result["results"]["revenue_variance_planning_to_source_annualized"] == "-431240.34"
    assert result["inputs"]["planning_revenue_annual"] == "1100000.00"
    assert "QuickBooks P&L Total Income" in result["calculation_explanations"]["revenue_annualized"][0]


def test_default_planning_context_uses_owner_confirmed_workforce() -> None:
    request = planning.PlanningAssessmentRequest()

    assert request.planning_revenue_annual == Decimal("1100000")
    assert request.technician_count == Decimal("3")


@pytest.mark.asyncio
async def test_save_and_current_assessment_preserve_planning_revenue(monkeypatch) -> None:
    _ = scheduling_models.Appointment
    monkeypatch.setattr(
        planning,
        "_source_rows",
        lambda **_: (
            {
                "Total Income": Decimal("1000"),
                "Total COGS": Decimal("100"),
                "Total Expenses": Decimal("300"),
            },
            _report(),
        ),
    )
    monkeypatch.setattr(planning, "_source_revenue_trace", lambda **_: None)
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=0),
        scalars=AsyncMock(),
        add=MagicMock(),
        flush=AsyncMock(),
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=uuid4(), code="ACP"),
        user=SimpleNamespace(id=uuid4()),
    )
    request = planning.PlanningAssessmentRequest(
        planning_revenue_annual=Decimal("1100000"),
        technician_count=Decimal("3"),
    )

    saved = await planning.save_assessment(session, context, request)
    row = session.add.call_args.args[0]
    session.scalars.return_value = SimpleNamespace(all=lambda: [row])

    reloaded = await planning.current_assessment(session, context)

    assert saved["inputs"]["planning_revenue_annual"] == "1100000.00"
    assert reloaded["inputs"]["planning_revenue_annual"] == "1100000.00"
    assert reloaded["results"]["planning_revenue_annual"] == "1100000.00"


def test_partial_source_control_totals_remain_conditional(monkeypatch) -> None:
    monkeypatch.setattr(
        planning,
        "_source_rows",
        lambda **_: ({"Total Income": Decimal("1000")}, _report()),
    )

    result = planning.calculate_assessment(planning.PlanningAssessmentRequest())

    assert result["source_basis"]["classification"] == "PARTIAL_SOURCE_PLANNING"
    assert result["results"]["operating_cost_annualized"] is None
    assert all("unavailable" not in item.lower() for item in result["limitations"])


def test_missing_other_expenses_does_not_become_zero_net_income(monkeypatch) -> None:
    monkeypatch.setattr(
        planning,
        "_source_rows",
        lambda **_: (
            {
                "Total Income": Decimal("1000"),
                "Total Cost of Goods Sold": Decimal("100"),
                "Total for Payroll Expenses": Decimal("200"),
                "Total Expenses": Decimal("300"),
            },
            _report(),
        ),
    )

    result = planning.calculate_assessment(planning.PlanningAssessmentRequest())

    assert result["results"]["break_even_revenue_annual"] == "452.01"
    assert result["results"]["current_net_income_annualized"] is None


def test_cash_flow_break_even_separates_owner_compensation_debt_and_card_deduction(monkeypatch) -> None:
    monkeypatch.setattr(
        planning,
        "_source_rows",
        lambda **_: (
            {
                "Total Income": Decimal("100000"),
                "Total COGS": Decimal("10000"),
                "Total Expenses": Decimal("20000"),
                "Supplies & Material - COGS": Decimal("10000"),
            },
            _report(),
        ),
    )

    result = planning.calculate_assessment(
        planning.PlanningAssessmentRequest(
            desired_annual_owner_compensation=Decimal("10000"),
            desired_annual_net_profit=Decimal("5000"),
            desired_annual_cash_surplus=Decimal("3000"),
            technician_count=Decimal("1"),
            paid_hours_per_technician=Decimal("1000"),
            efficiency_percent=Decimal("50"),
            credit_card_payment_share_percent=Decimal("50"),
            credit_card_repayment_percent=Decimal("18.5"),
            current_billing_rate=Decimal("225"),
            debt_obligations=[
                planning.DebtObligationRequest(
                    lender="Equipment lender",
                    fixed_monthly_payment=Decimal("100"),
                )
            ],
        )
    )

    assert result["results"]["break_even_revenue_annual"] == "33900.93"
    assert result["results"]["economic_break_even_revenue_annual"] == "43900.93"
    assert result["results"]["fixed_debt_service_annual"] == "1200.00"
    assert result["results"]["credit_card_effective_deduction_percent"] == "9.25"
    assert result["results"]["cash_flow_break_even_revenue_annual"] == "49697.99"
    assert result["results"]["required_cash_revenue_annual"] == "53003.78"


def test_debt_obligation_repayment_percentage_uses_payment_source_share(monkeypatch) -> None:
    monkeypatch.setattr(
        planning,
        "_source_rows",
        lambda **_: ({}, None),
    )
    request = planning.PlanningAssessmentRequest(
        debt_obligations=[
            planning.DebtObligationRequest(
                revenue_based_repayment_percent=Decimal("10"),
                payment_source_share_percent=Decimal("50"),
            )
        ]
    )
    assert planning._debt_totals(request)["obligation_revenue_percent"] == Decimal("5")


def test_source_financing_cost_is_retained_until_debt_terms_are_confirmed(monkeypatch) -> None:
    monkeypatch.setattr(
        planning,
        "_source_rows",
        lambda **_: (
            {
                "Total Income": Decimal("1000"),
                "Total COGS": Decimal("100"),
                "Total Expenses": Decimal("300"),
                "Interest Expense": Decimal("50"),
            },
            _report(),
        ),
    )

    result = planning.calculate_assessment(planning.PlanningAssessmentRequest())

    assert result["results"]["financing_costs_in_operating_expenses"] == "56.50"
    assert result["results"]["financing_costs_removed_for_cash"] == "0.00"


def test_source_financing_cost_is_removed_only_with_explicit_interest_coverage(monkeypatch) -> None:
    monkeypatch.setattr(
        planning,
        "_source_rows",
        lambda **_: (
            {
                "Total Income": Decimal("1000"),
                "Total COGS": Decimal("100"),
                "Total Expenses": Decimal("300"),
                "Interest Expense": Decimal("50"),
            },
            _report(),
        ),
    )

    result = planning.calculate_assessment(
        planning.PlanningAssessmentRequest(
            debt_obligations=[
                planning.DebtObligationRequest(
                    lender="Confirmed lender",
                    fixed_monthly_payment=Decimal("100"),
                    interest_and_financing_cost_annual=Decimal("56.50"),
                )
            ]
        )
    )

    assert result["results"]["financing_costs_removed_for_cash"] == "56.50"
