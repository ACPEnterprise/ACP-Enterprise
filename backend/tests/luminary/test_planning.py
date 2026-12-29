from decimal import Decimal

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
