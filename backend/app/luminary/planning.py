"""Assessment-first Luminary planning model.

This module deliberately keeps planning separate from accounting admission.  It
projects the best available protected QBO report, labels the result as
preliminary, and stores owner-approved planning decisions as effective-dated
finance policies.  It never posts to Accounting or changes source records.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.business_economics.models import CompanyFinancePolicyVersion
from app.core.config import settings
from app.platform.permissions.authorization import AuthorizationContext
from app.qbo_source.manual_archive import (
    QboEvidenceProjectionError,
    manual_archive_authorized_for_company,
    project_manual_aged_receivables,
    project_manual_debt_obligations,
    project_manual_profit_and_loss,
    project_manual_revenue_trace,
)
from app.price_book.pricing import MaterialMarkupTier, validate_material_markup_tiers

MONEY_QUANT = Decimal("0.01")
PLANNING_FAMILY = "luminary_planning"
CONTRACT_VERSION = "luminary.assessment-first-planning.v1"
_NUMBER_RE = re.compile(r"[^0-9.-]")


def _today() -> date:
    return datetime.now(timezone.utc).date()


class DebtObligationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lender: str = Field(default="", max_length=160)
    loan_type: str = Field(default="other", max_length=80)
    outstanding_balance: Decimal | None = Field(default=None, ge=0)
    fixed_monthly_payment: Decimal | None = Field(default=None, ge=0)
    revenue_based_repayment_percent: Decimal | None = Field(default=None, ge=0, le=100)
    payment_source: str = Field(default="general revenue", max_length=120)
    payment_source_share_percent: Decimal = Field(default=Decimal(100), ge=0, le=100)
    interest_and_financing_cost_annual: Decimal | None = Field(default=None, ge=0)
    expected_payoff_date: date | None = None

    @field_validator(
        "outstanding_balance",
        "fixed_monthly_payment",
        "revenue_based_repayment_percent",
        "interest_and_financing_cost_annual",
        "expected_payoff_date",
        mode="before",
    )
    @classmethod
    def blank_optional_values_are_missing(cls, value: object) -> object:
        return None if value == "" else value


class PlanningAssessmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    desired_annual_owner_compensation: Decimal = Field(default=Decimal(0), ge=0)
    desired_annual_net_profit: Decimal = Field(default=Decimal(0), ge=0)
    desired_annual_cash_surplus: Decimal = Field(default=Decimal(0), ge=0)
    planning_revenue_annual: Decimal = Field(default=Decimal(1100000), ge=0)
    technician_count: Decimal = Field(default=Decimal(3), gt=0)
    paid_hours_per_technician: Decimal = Field(default=Decimal(2080), gt=0)
    efficiency_percent: Decimal = Field(default=Decimal(70), ge=30, le=90)
    current_billing_rate: Decimal = Field(default=Decimal(225), ge=0)
    credit_card_payment_share_percent: Decimal = Field(default=Decimal(50), ge=0, le=100)
    credit_card_repayment_percent: Decimal = Field(default=Decimal("18.5"), ge=0, le=100)
    labor_recovery_rate: Decimal | None = Field(default=None, ge=0)
    material_markup_percent: Decimal | None = Field(default=None, ge=0)
    material_markup_method: str = Field(default="fixed_percentage", pattern="^(fixed_percentage|tiered_cost)$")
    material_markup_tiers: list[MaterialMarkupTier] = Field(default_factory=list, max_length=50)
    material_specific_markup_overrides: dict[str, Decimal] = Field(default_factory=dict)
    material_category_markup_overrides: dict[str, Decimal] = Field(default_factory=dict)
    minimum_material_selling_price: Decimal | None = Field(default=None, ge=0)
    standard_diagnostic_fee: Decimal | None = Field(default=None, ge=0)
    minimum_service_charge: Decimal | None = Field(default=None, ge=0)
    rounding_method: str = Field(default="nearest_cent", max_length=40)
    debt_obligations: list[DebtObligationRequest] = Field(default_factory=list, max_length=50)
    effective_start: date | None = None

    @field_validator("material_markup_tiers")
    @classmethod
    def validate_markup_tier_coverage(cls, value: list[MaterialMarkupTier]) -> list[MaterialMarkupTier]:
        if not value:
            return value
        return validate_material_markup_tiers(value)


def _money(value: Decimal | int | str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        text = str(value).strip().replace("$", "").replace(",", "")
        if not text:
            return None
        if text.startswith("(") and text.endswith(")"):
            text = "-" + text[1:-1]
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _rounded(value: Decimal) -> str:
    return str(value.quantize(MONEY_QUANT))


def _serialized_obligation(obligation: DebtObligationRequest) -> dict[str, Any]:
    return {
        "lender": obligation.lender,
        "loan_type": obligation.loan_type,
        "outstanding_balance": _rounded(obligation.outstanding_balance)
        if obligation.outstanding_balance is not None
        else None,
        "fixed_monthly_payment": _rounded(obligation.fixed_monthly_payment)
        if obligation.fixed_monthly_payment is not None
        else None,
        "revenue_based_repayment_percent": _rounded(
            obligation.revenue_based_repayment_percent
        )
        if obligation.revenue_based_repayment_percent is not None
        else None,
        "payment_source": obligation.payment_source,
        "payment_source_share_percent": _rounded(
            obligation.payment_source_share_percent
        ),
        "interest_and_financing_cost_annual": _rounded(
            obligation.interest_and_financing_cost_annual
        )
        if obligation.interest_and_financing_cost_annual is not None
        else None,
        "expected_payoff_date": obligation.expected_payoff_date.isoformat()
        if obligation.expected_payoff_date is not None
        else None,
    }


def _debt_totals(request: PlanningAssessmentRequest) -> dict[str, Decimal]:
    fixed_monthly = sum(
        (item.fixed_monthly_payment or Decimal(0) for item in request.debt_obligations),
        Decimal(0),
    )
    obligation_revenue_percent = sum(
        (
            (item.revenue_based_repayment_percent or Decimal(0))
            * item.payment_source_share_percent
            / Decimal(100)
            for item in request.debt_obligations
        ),
        Decimal(0),
    )
    credit_card_effective_percent = (
        request.credit_card_payment_share_percent
        * request.credit_card_repayment_percent
        / Decimal(100)
    )
    return {
        "fixed_monthly": fixed_monthly,
        "fixed_annual": fixed_monthly * Decimal(12),
        "interest_annual": sum(
            (
                item.interest_and_financing_cost_annual or Decimal(0)
                for item in request.debt_obligations
            ),
            Decimal(0),
        ),
        "credit_card_effective_percent": credit_card_effective_percent,
        "obligation_revenue_percent": obligation_revenue_percent,
        "total_revenue_deduction_percent": credit_card_effective_percent
        + obligation_revenue_percent,
    }


def _annualized(value: Decimal, factor: Decimal) -> Decimal:
    return value * factor


def _source_value(values: dict[str, Decimal], *names: str) -> Decimal | None:
    for name in names:
        if name in values:
            return values[name]
    return None


def _period_days(start: date, end: date) -> int:
    return max((end - start).days + 1, 1)


def _source_rows(
    *, company_id: UUID | None = None, company_code: str | None = None
) -> tuple[dict[str, Decimal], dict[str, Any] | None]:
    root_value = settings.qbo_manual_archive_root
    if not root_value:
        return {}, None
    if company_id is not None and not manual_archive_authorized_for_company(
        company_id=company_id,
        company_code=company_code,
        manual_archive_root=root_value,
        production_company_id=settings.qbo_production_acp_company_id,
        manual_archive_company_code=settings.qbo_manual_archive_company_code,
    ):
        return {}, None
    root = Path(root_value)
    if not root.exists():
        return {}, None
    try:
        report = project_manual_profit_and_loss(
            root=root,
            start_date="2026-01-01",
            end_date="2026-11-19",
            basis="accrual",
        )
    except (OSError, QboEvidenceProjectionError, ValueError):
        return {}, None
    values: dict[str, Decimal] = {}
    for row in report.get("rows", []):
        if not isinstance(row, dict):
            continue
        value = _money(
            row.get("values", ["", ""])[1]
            if len(row.get("values", [])) > 1
            else None
        )
        if value is not None:
            values[str(row.get("values", [""])[0])] = value
    return values, report


def _source_debt_obligations(
    *, company_id: UUID | None = None, company_code: str | None = None
) -> dict[str, Any] | None:
    root_value = settings.qbo_manual_archive_root
    if not root_value:
        return None
    if company_id is not None and not manual_archive_authorized_for_company(
        company_id=company_id,
        company_code=company_code,
        manual_archive_root=root_value,
        production_company_id=settings.qbo_production_acp_company_id,
        manual_archive_company_code=settings.qbo_manual_archive_company_code,
    ):
        return None
    try:
        return project_manual_debt_obligations(root=Path(root_value))
    except (OSError, QboEvidenceProjectionError, ValueError):
        return None


def _source_revenue_trace(
    *, company_id: UUID | None = None, company_code: str | None = None
) -> dict[str, Any] | None:
    root_value = settings.qbo_manual_archive_root
    if not root_value:
        return None
    if company_id is not None and not manual_archive_authorized_for_company(
        company_id=company_id,
        company_code=company_code,
        manual_archive_root=root_value,
        production_company_id=settings.qbo_production_acp_company_id,
        manual_archive_company_code=settings.qbo_manual_archive_company_code,
    ):
        return None
    try:
        return project_manual_revenue_trace(root=Path(root_value))
    except (OSError, QboEvidenceProjectionError, ValueError):
        return None


def _source_aged_receivables(
    *, company_id: UUID | None = None, company_code: str | None = None
) -> dict[str, Any] | None:
    root_value = settings.qbo_manual_archive_root
    if not root_value or not manual_archive_authorized_for_company(
        company_id=company_id,
        company_code=company_code,
        manual_archive_root=root_value,
        production_company_id=settings.qbo_production_acp_company_id,
        manual_archive_company_code=settings.qbo_manual_archive_company_code,
    ):
        return None
    try:
        return project_manual_aged_receivables(
            root=Path(root_value), report_date=_today().isoformat()
        )
    except (OSError, QboEvidenceProjectionError, ValueError):
        return None


def source_candidate(
    *, company_id: UUID | None = None, company_code: str | None = None
) -> dict[str, Any]:
    values, report = _source_rows(company_id=company_id, company_code=company_code)
    if report is None:
        return {
            "available": False,
            "classification": "UNAVAILABLE",
            "message": "No protected QuickBooks P&L archive is mounted in this runtime.",
        }
    debt_evidence = _source_debt_obligations(
        company_id=company_id,
        company_code=company_code,
    )
    revenue_trace = _source_revenue_trace(
        company_id=company_id,
        company_code=company_code,
    )
    aged_receivables = _source_aged_receivables(
        company_id=company_id,
        company_code=company_code,
    )
    return {
        "available": True,
        "classification": "SOURCE_BACKED_PRELIMINARY",
        "source": report["source"],
        "report_type": report["report_type"],
        "period": {"start": report["start_date"], "end": report["end_date"]},
        "basis": report["accounting_basis"],
        "as_of": report["source_as_of"],
        "source_digest": report["source_digest"],
        "reconciled_to_acp_accounting": bool(report["accepted_as_acp_accounting"]),
        "values": {key: _rounded(value) for key, value in values.items()},
        "debt_evidence": debt_evidence,
        "revenue_trace": revenue_trace,
        "aged_receivables": aged_receivables,
    }


def _default_inputs(
    *, company_id: UUID | None = None, company_code: str | None = None
) -> dict[str, Decimal | None]:
    values, _ = _source_rows(company_id=company_id, company_code=company_code)
    wages = _source_value(values, "Wages")
    salaries = _source_value(values, "Salaries and wages")
    payroll_wages = wages + salaries if wages is not None and salaries is not None else None
    payroll_taxes = _source_value(values, "Taxes")
    total_payroll = _source_value(
        values, "Total Payroll Expenses", "Total for Payroll Expenses"
    )
    if total_payroll is None and payroll_wages is not None and payroll_taxes is not None:
        total_payroll = payroll_wages + payroll_taxes
    total_cogs = _source_value(values, "Total COGS", "Total Cost of Goods Sold")
    material_cogs = _source_value(values, "Supplies & Material - COGS")
    other_cogs = total_cogs - material_cogs if total_cogs is not None and material_cogs is not None else None
    total_expenses = _source_value(values, "Total Expenses")
    other_overhead = total_expenses - total_payroll if total_expenses is not None and total_payroll is not None else None
    other_payroll_costs = (
        max(total_payroll - payroll_wages - payroll_taxes, Decimal(0))
        if total_payroll is not None and payroll_wages is not None and payroll_taxes is not None
        else None
    )
    return {
        "revenue": _source_value(values, "Total Income"),
        "total_cogs": total_cogs,
        "total_payroll": total_payroll,
        "total_expenses": total_expenses,
        "material_cogs": material_cogs,
        "other_direct_costs": other_cogs,
        "direct_labor_costs": payroll_wages,
        "employer_burden": payroll_taxes,
        "other_payroll_costs": other_payroll_costs,
        "other_overhead": other_overhead,
        "fleet_costs": _source_value(values, "Vehicle Expense"),
        "insurance": _source_value(values, "Insurance", "Insurance Expense"),
        "marketing": _source_value(values, "Advertising", "Advertising and Promotion"),
        "interest_expenses": _source_value(values, "Interest Expense"),
        "loan_fees": _source_value(values, "Loan Fees"),
        "merchant_fees": _source_value(values, "Merchant Fees"),
        "other_expenses": _source_value(
            values, "Ask My Accountant", "Total Other Expenses", "Other Expenses"
        ),
    }


def calculate_assessment(
    request: PlanningAssessmentRequest,
    *,
    company_id: UUID | None = None,
    company_code: str | None = None,
) -> dict[str, Any]:
    source = source_candidate(company_id=company_id, company_code=company_code)
    defaults = _default_inputs(company_id=company_id, company_code=company_code)
    start = date.fromisoformat(source["period"]["start"]) if source.get("available") else _today()
    end = date.fromisoformat(source["period"]["end"]) if source.get("available") else _today()
    days = _period_days(start, end)
    annualization_factor = Decimal(365) / Decimal(days)
    annual = {
        key: _annualized(value, annualization_factor) if value is not None else None
        for key, value in defaults.items()
    }
    # Aggregate source totals are the control pool. Components are displayed
    # when present but are never summed again into the break-even total.
    required_source_keys = ("revenue", "total_cogs", "total_expenses")
    complete_source = source.get("available") and all(
        defaults[key] is not None for key in required_source_keys
    )
    annual_costs = (
        sum(
            (annual["total_cogs"], annual["total_expenses"]),
            Decimal(0),
        )
        if complete_source
        else None
    )
    productive_hours = (
        request.technician_count
        * request.paid_hours_per_technician
        * request.efficiency_percent
        / Decimal(100)
    )
    debt = _debt_totals(request)
    revenue_deduction_rate = debt["total_revenue_deduction_percent"] / Decimal(100)
    economic_break_even = (
        annual_costs + request.desired_annual_owner_compensation
        if annual_costs is not None
        else None
    )
    target_revenue = (
        economic_break_even + request.desired_annual_net_profit
        if economic_break_even is not None
        else None
    )
    break_even_hourly = annual_costs / productive_hours if annual_costs is not None and productive_hours else None
    target_hourly = target_revenue / productive_hours if target_revenue is not None and productive_hours else None
    economic_hourly = economic_break_even / productive_hours if economic_break_even is not None and productive_hours else None
    material_cogs = annual["material_cogs"]
    financing_costs_in_operating_expenses = sum(
        (
            value or Decimal(0)
            for value in (
                annual["interest_expenses"],
                annual["loan_fees"],
                annual["merchant_fees"],
            )
        ),
        Decimal(0),
    )
    confirmed_interest_annual = debt["interest_annual"]
    debt_terms_confirmed = bool(request.debt_obligations) and all(
        item.fixed_monthly_payment is not None for item in request.debt_obligations
    )
    financing_costs_removed_for_cash = (
        financing_costs_in_operating_expenses
        if debt_terms_confirmed
        and confirmed_interest_annual >= financing_costs_in_operating_expenses.quantize(MONEY_QUANT)
        else Decimal(0)
    )
    cash_operating_costs = (
        max(annual_costs - financing_costs_removed_for_cash, Decimal(0))
        if annual_costs is not None
        else None
    )
    # Interest and fees already present in the P&L are removed only after the
    # owner supplies complete debt terms and explicit interest coverage. This
    # keeps full debt payments (including principal) in the cash model without
    # understating cash break-even when debt terms are still unknown.
    cash_break_even_base = (
        cash_operating_costs
        + request.desired_annual_owner_compensation
        + debt["fixed_annual"]
        if cash_operating_costs is not None
        else None
    )
    cash_break_even = (
        cash_break_even_base / (Decimal(1) - revenue_deduction_rate)
        if cash_break_even_base is not None and revenue_deduction_rate < Decimal(1)
        else None
    )
    cash_target_base = (
        cash_break_even_base + request.desired_annual_cash_surplus
        if cash_break_even_base is not None
        else None
    )
    cash_target_revenue = (
        cash_target_base / (Decimal(1) - revenue_deduction_rate)
        if cash_target_base is not None and revenue_deduction_rate < Decimal(1)
        else None
    )
    cash_hourly = cash_break_even / productive_hours if cash_break_even is not None and productive_hours else None
    labor_only_target = (
        annual_costs - material_cogs + request.desired_annual_owner_compensation + request.desired_annual_net_profit
        if annual_costs is not None and material_cogs is not None
        else None
    )
    labor_only_hourly = labor_only_target / productive_hours if labor_only_target is not None and productive_hours else None
    annualized_revenue = annual["revenue"]
    planning_revenue = request.planning_revenue_annual
    current_net_income = (
        annualized_revenue - annual_costs - annual["other_expenses"]
        if annualized_revenue is not None
        and annual_costs is not None
        and annual["other_expenses"] is not None
        else None
    )
    projected_net_income_at_planning_revenue = (
        planning_revenue - annual_costs - annual["other_expenses"]
        if planning_revenue is not None
        and annual_costs is not None
        and annual["other_expenses"] is not None
        else None
    )
    projected_cash_surplus = (
        planning_revenue * (Decimal(1) - revenue_deduction_rate) - cash_break_even_base
        if planning_revenue is not None and cash_break_even_base is not None
        else None
    )
    capacity_revenue = productive_hours * request.current_billing_rate
    projected_profit_at_current_rate = (
        capacity_revenue - economic_break_even if economic_break_even is not None else None
    )
    projected_cash_at_current_rate = (
        capacity_revenue * (Decimal(1) - revenue_deduction_rate) - cash_break_even_base
        if cash_break_even_base is not None
        else None
    )
    selected_labor_recovery_annual = (
        productive_hours * request.labor_recovery_rate
        if request.labor_recovery_rate is not None
        else None
    )
    selected_labor_recovery_surplus_or_shortfall = (
        selected_labor_recovery_annual - labor_only_target
        if selected_labor_recovery_annual is not None and labor_only_target is not None
        else None
    )
    optional_round = lambda value: _rounded(value) if value is not None else None
    result = {
        "revenue_annualized": optional_round(annualized_revenue),
        "operating_cost_annualized": optional_round(annual_costs),
        "operating_cost_monthly": optional_round(annual_costs / Decimal(12)) if annual_costs is not None else None,
        "break_even_revenue_annual": optional_round(annual_costs),
        "break_even_revenue_monthly": optional_round(annual_costs / Decimal(12)) if annual_costs is not None else None,
        "break_even_revenue_weekly": optional_round(annual_costs / Decimal(52)) if annual_costs is not None else None,
        "economic_break_even_revenue_annual": optional_round(economic_break_even),
        "economic_break_even_revenue_monthly": optional_round(economic_break_even / Decimal(12)) if economic_break_even is not None else None,
        "cash_flow_break_even_revenue_annual": optional_round(cash_break_even),
        "cash_flow_break_even_revenue_monthly": optional_round(cash_break_even / Decimal(12)) if cash_break_even is not None else None,
        "required_revenue_annual": optional_round(target_revenue),
        "required_revenue_monthly": optional_round(target_revenue / Decimal(12)) if target_revenue is not None else None,
        "required_cash_revenue_annual": optional_round(cash_target_revenue),
        "required_cash_revenue_monthly": optional_round(cash_target_revenue / Decimal(12)) if cash_target_revenue is not None else None,
        "productive_hours_annual": _rounded(productive_hours),
        "break_even_recovery_per_productive_hour": optional_round(break_even_hourly),
        "economic_break_even_recovery_per_productive_hour": optional_round(economic_hourly),
        "cash_flow_break_even_recovery_per_productive_hour": optional_round(cash_hourly),
        "required_recovery_per_productive_hour": optional_round(target_hourly),
        "required_labor_only_recovery_per_productive_hour": optional_round(labor_only_hourly),
        "recommended_labor_only_pricing_rate": optional_round(labor_only_hourly),
        "current_net_income_annualized": optional_round(current_net_income),
        "projected_net_income_at_planning_revenue": optional_round(
            projected_net_income_at_planning_revenue
        ),
        "projected_cash_surplus_annual": optional_round(projected_cash_surplus),
        "projected_revenue_at_current_billing_rate": optional_round(capacity_revenue),
        "planning_revenue_annual": optional_round(planning_revenue),
        "source_revenue_period_total": optional_round(defaults["revenue"]),
        "source_revenue_annualized": optional_round(annualized_revenue),
        "revenue_variance_planning_to_source_annualized": optional_round(
            planning_revenue - annualized_revenue
            if planning_revenue is not None and annualized_revenue is not None
            else None
        ),
        "projected_profit_at_current_billing_rate": optional_round(projected_profit_at_current_rate),
        "projected_cash_at_current_billing_rate": optional_round(projected_cash_at_current_rate),
        "selected_labor_recovery_annual": optional_round(selected_labor_recovery_annual),
        "selected_labor_recovery_surplus_or_shortfall": optional_round(
            selected_labor_recovery_surplus_or_shortfall
        ),
        "fixed_debt_service_annual": optional_round(debt["fixed_annual"]),
        "fixed_debt_service_monthly": optional_round(debt["fixed_monthly"]),
        "interest_and_financing_cost_annual": optional_round(debt["interest_annual"]),
        "financing_costs_in_operating_expenses": optional_round(financing_costs_in_operating_expenses),
        "financing_costs_removed_for_cash": optional_round(financing_costs_removed_for_cash),
        "credit_card_effective_deduction_percent": _rounded(debt["credit_card_effective_percent"]),
        "total_revenue_based_deduction_percent": _rounded(debt["total_revenue_deduction_percent"]),
        "pricing_policy": {
            "current_billing_rate": optional_round(request.current_billing_rate),
            "operating_break_even_rate": optional_round(break_even_hourly),
            "economic_break_even_rate": optional_round(economic_hourly),
            "target_profitability_rate": optional_round(target_hourly),
            "cash_flow_break_even_rate": optional_round(cash_hourly),
            "recommended_labor_only_rate": optional_round(labor_only_hourly),
            "selected_labor_rate": optional_round(request.labor_recovery_rate),
            "material_markup_percent": optional_round(request.material_markup_percent),
            "material_markup_method": request.material_markup_method,
            "material_markup_tiers": [tier.model_dump(mode="json") for tier in request.material_markup_tiers],
            "material_specific_markup_overrides": {key: optional_round(value) for key, value in request.material_specific_markup_overrides.items()},
            "material_category_markup_overrides": {key: optional_round(value) for key, value in request.material_category_markup_overrides.items()},
            "minimum_material_selling_price": optional_round(request.minimum_material_selling_price),
            "standard_diagnostic_fee": optional_round(request.standard_diagnostic_fee),
            "minimum_service_charge": optional_round(request.minimum_service_charge),
            "rounding_method": request.rounding_method,
            "material_costs_recovered_separately": True,
            "explanation": "Labor-only pricing recovers non-material costs and approved owner objectives; material selling price is calculated separately from material cost and markup.",
        },
        "material_cogs_annualized": optional_round(annual["material_cogs"]),
        "direct_labor_annualized": optional_round(annual["direct_labor_costs"]),
        "employer_burden_annualized": optional_round(annual["employer_burden"]),
        "fleet_annualized": optional_round(annual["fleet_costs"]),
        "insurance_annualized": optional_round(annual["insurance"]),
        "marketing_annualized": optional_round(annual["marketing"]),
        "other_expenses_annualized": optional_round(annual["other_expenses"]),
    }
    sensitivity = []
    for percent in range(30, 91, 10):
        hours = request.technician_count * request.paid_hours_per_technician * Decimal(percent) / Decimal(100)
        sensitivity.append(
            {
                "efficiency_percent": percent,
                "productive_hours": _rounded(hours),
                "required_revenue": optional_round(target_revenue),
                "required_recovery_per_productive_hour": optional_round(target_revenue / hours) if target_revenue is not None and hours else None,
                "operating_break_even_revenue": optional_round(annual_costs),
                "economic_break_even_revenue": optional_round(economic_break_even),
                "cash_flow_break_even_revenue": optional_round(cash_break_even),
                "cash_flow_recovery_per_productive_hour": optional_round(cash_break_even / hours) if cash_break_even is not None and hours else None,
                "projected_profit_at_current_billing_rate": optional_round(hours * request.current_billing_rate - economic_break_even) if economic_break_even is not None else None,
                "projected_cash_at_current_billing_rate": optional_round(hours * request.current_billing_rate * (Decimal(1) - revenue_deduction_rate) - cash_break_even_base) if cash_break_even_base is not None else None,
            }
        )
    source_label = "the protected QuickBooks P&L export" if source.get("available") else "no connected source report"
    source_period = source.get("period") or {}
    source_days = days
    calculation_explanations = {
        "revenue_annualized": [
            f"QuickBooks P&L Total Income for {source_period.get('start', start.isoformat())} through {source_period.get('end', end.isoformat())}: {optional_round(defaults['revenue']) or 'not available'}.",
            f"Annualized as reported revenue × 365 ÷ {source_days} inclusive days = {optional_round(annualized_revenue) or 'not available'}.",
            "Discounts given and Returns & Allowances remain in the P&L total as negative income; no other report period is combined.",
        ],
        "planning_revenue_annual": [
            f"Owner planning revenue: {optional_round(planning_revenue) or 'not available'}.",
            "This editable planning input does not alter the archived QuickBooks report or prior assessments.",
        ],
        "operating_cost_annualized": [
            "Annualized Total Cost of Goods Sold plus Total Expenses from the same QuickBooks P&L period.",
            "Component rows are displayed for context but are not added again to the control total.",
        ],
        "material_cogs_annualized": [
            "Supplies & Material - COGS from the QuickBooks P&L, annualized using the same report-day factor.",
        ],
        "direct_labor_annualized": [
            "Wages plus Salaries and wages from the QuickBooks P&L, annualized using the same report-day factor.",
        ],
        "employer_burden_annualized": [
            "Taxes from the QuickBooks P&L, shown separately from direct wages and annualized using the same factor.",
        ],
        "break_even_revenue_annual": [
            "Annualized Total Cost of Goods Sold plus Annualized Total Expenses.",
            "This is operating break-even before owner compensation, desired profit, or cash debt service.",
        ],
        "economic_break_even_revenue_annual": [
            "Operating break-even plus the owner-approved desired annual compensation.",
        ],
        "cash_flow_break_even_revenue_annual": [
            "Cash operating costs plus owner compensation and confirmed fixed debt service, divided by 1 minus revenue-based cash deductions.",
            "Unconfirmed debt terms do not become zero and are not silently removed from the model.",
        ],
        "required_recovery_per_productive_hour": [
            "Required annual revenue divided by technicians × paid annual hours × planning efficiency.",
        ],
        "pricing_policy": [
            "The labor-only recommendation subtracts annualized material COGS before dividing operating cost, owner compensation, and desired profit requirements by productive hours.",
            "Materials are recovered separately as material cost plus the approved markup, so material cost is not double-counted in the labor rate.",
            f"Selected labor rate: {optional_round(request.labor_recovery_rate) or 'not selected'}; the owner may approve a lower rate after reviewing the projected consequences.",
            f"At the selected rate, annual labor-only recovery is {optional_round(selected_labor_recovery_annual) or 'not available'}, compared with the required labor-only target of {optional_round(labor_only_target) or 'not available'}; the difference is {optional_round(selected_labor_recovery_surplus_or_shortfall) or 'not available'} before separately recovered material revenue.",
        ],
        "projected_cash_surplus_annual": [
            "Owner planning revenue × (1 − revenue-based cash deduction rate) minus cash-flow break-even base costs.",
            "This is a planning projection, not a bank-balance or collected-cash assertion.",
        ],
    }
    return {
        "results": result,
        "sensitivity": sensitivity,
        "source_candidate": source,
        "inputs": {
            key: _rounded(value) if isinstance(value, Decimal) else value
            for key, value in {
                **defaults,
                "desired_annual_owner_compensation": request.desired_annual_owner_compensation,
                "desired_annual_net_profit": request.desired_annual_net_profit,
                "desired_annual_cash_surplus": request.desired_annual_cash_surplus,
                "planning_revenue_annual": request.planning_revenue_annual,
                "technician_count": request.technician_count,
                "paid_hours_per_technician": request.paid_hours_per_technician,
                "efficiency_percent": request.efficiency_percent,
                "current_billing_rate": request.current_billing_rate,
                "credit_card_payment_share_percent": request.credit_card_payment_share_percent,
                "credit_card_repayment_percent": request.credit_card_repayment_percent,
                "labor_recovery_rate": request.labor_recovery_rate,
                "material_markup_percent": request.material_markup_percent,
                "material_markup_method": request.material_markup_method,
                "material_markup_tiers": [tier.model_dump(mode="json") for tier in request.material_markup_tiers],
                "material_specific_markup_overrides": request.material_specific_markup_overrides,
                "material_category_markup_overrides": request.material_category_markup_overrides,
                "minimum_material_selling_price": request.minimum_material_selling_price,
                "standard_diagnostic_fee": request.standard_diagnostic_fee,
                "minimum_service_charge": request.minimum_service_charge,
                "rounding_method": request.rounding_method,
                "debt_obligations": [
                    _serialized_obligation(item) for item in request.debt_obligations
                ],
            }.items()
        },
        "source_basis": {
            "reporting_period": {"start": start.isoformat(), "end": end.isoformat()},
            "annualization_factor": str(annualization_factor.quantize(Decimal("0.0001"))),
            "classification": "SOURCE_BACKED_PRELIMINARY" if complete_source else "PARTIAL_SOURCE_PLANNING",
            "explanation": f"Annualized {source_label}; this is planning evidence, not an ACP accounting posting.",
        },
        "calculation_explanations": calculation_explanations,
        "recommendations": [
            "Review the owner compensation and net profit objectives before approving a pricing policy.",
            "Separate field labor from office payroll and confirm technician capacity to improve the hourly recovery result.",
            "Reconcile the QuickBooks export to the current reporting period before treating the assessment as certified actual performance.",
            "Compare actual measured productive efficiency with the planning assumption; lower efficiency raises the recovery required from each productive hour.",
            "Review fixed debt service and revenue-based financing deductions separately from accounting expenses; principal repayments reduce cash without being operating expense.",
        ],
        "limitations": [
            "The protected report ends on 2026-11-19 and is annualized for planning." if source.get("available") else "A protected QuickBooks report is not available to this company context.",
            "The assessment remains conditional until revenue, COGS, payroll, and operating-expense control totals are present." if not complete_source else "Control totals are present for this preliminary planning calculation.",
            "Field-versus-office labor allocation is not supplied by the P&L and is therefore not inferred.",
            "Material cost is shown separately; no material markup is activated until an owner approves a pricing policy.",
            "Cash flow uses revenue as a collected-revenue planning proxy; bank deposits and receivables are not independently reconciled in this assessment.",
            "Source interest, loan fees, and merchant fees remain in the cash model until complete debt terms and explicit interest coverage are confirmed; only then are matching source financing costs removed before full debt service is added.",
        ],
        "missing_owner_inputs": [
            "Desired annual owner compensation",
            "Desired annual net profit after owner compensation",
            "Confirm the owner planning revenue, currently prefilled at $1,100,000, if a different planning basis is intended",
            "Confirm technician count and paid annual hours if the current three revenue-producing technicians differ",
        ],
    }


async def current_assessment(session: AsyncSession, context: AuthorizationContext) -> dict[str, Any]:
    rows = list(
        (
            await session.scalars(
                select(CompanyFinancePolicyVersion)
        .where(
            CompanyFinancePolicyVersion.company_id == context.company.id,
            CompanyFinancePolicyVersion.family_key == PLANNING_FAMILY,
            CompanyFinancePolicyVersion.lifecycle.in_(["draft", "approved"]),
        )
        .order_by(CompanyFinancePolicyVersion.policy_version.desc())
            )
        ).all()
    )
    row = rows[0] if rows else None
    if row is None:
        assessment = calculate_assessment(
            PlanningAssessmentRequest(),
            company_id=context.company.id,
            company_code=context.company.code,
        )
        assessment.update({"assessment_id": None, "status": "candidate"})
        return assessment
    stored = dict(row.parameters)
    try:
        raw_inputs = stored.get("inputs", {})
        request_fields = set(PlanningAssessmentRequest.model_fields)
        request = PlanningAssessmentRequest.model_validate(
            {
                key: value
                for key, value in raw_inputs.items()
                if key in request_fields
            }
        )
        payload = calculate_assessment(
            request,
            company_id=context.company.id,
            company_code=context.company.code,
        )
    except (TypeError, ValueError):
        payload = stored
    payload.update({"assessment_id": str(row.id), "status": row.lifecycle})
    approved = next((item for item in rows if item.lifecycle == "approved"), None)
    if approved is not None and approved.id != row.id:
        payload["approved_policy"] = {
            **dict(approved.parameters),
            "assessment_id": str(approved.id),
            "status": "approved",
        }
    return payload


async def save_assessment(
    session: AsyncSession,
    context: AuthorizationContext,
    request: PlanningAssessmentRequest,
) -> dict[str, Any]:
    assessment = calculate_assessment(
        request,
        company_id=context.company.id,
        company_code=context.company.code,
    )
    canonical = json.dumps(assessment, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    version = (
        await session.scalar(
            select(func.coalesce(func.max(CompanyFinancePolicyVersion.policy_version), 0)).where(
                CompanyFinancePolicyVersion.company_id == context.company.id,
                CompanyFinancePolicyVersion.family_key == PLANNING_FAMILY,
            )
        )
        or 0
    ) + 1
    row = CompanyFinancePolicyVersion(
        company_id=context.company.id,
        branch_id=None,
        family_key=PLANNING_FAMILY,
        policy_version=int(version),
        strategy_key="assessment_first_planning",
        disposition="deferred",
        parameters=assessment,
        evidence_acceptance_rule_refs=["QBO_SOURCE_BACKED", "PLANNING_ASSUMPTION"],
        effective_start=request.effective_start or _today(),
        lifecycle="draft",
        definition_version=CONTRACT_VERSION,
        decision_evidence_digest=assessment.get("source_candidate", {}).get("source_digest", digest),
        policy_digest=digest,
        drafted_by_user_id=context.user.id,
        audit_reason="Save preliminary Luminary assessment for owner review; no accounting mutation",
    )
    session.add(row)
    await session.flush()
    return {**assessment, "assessment_id": str(row.id), "status": row.lifecycle}


async def approve_assessment(
    session: AsyncSession, context: AuthorizationContext, assessment_id: UUID
) -> dict[str, Any]:
    row = await session.scalar(
        select(CompanyFinancePolicyVersion).where(
            CompanyFinancePolicyVersion.company_id == context.company.id,
            CompanyFinancePolicyVersion.id == assessment_id,
            CompanyFinancePolicyVersion.family_key == PLANNING_FAMILY,
        )
    )
    if row is None or row.lifecycle not in {"draft", "approved"}:
        raise ValueError("planning assessment not found")
    inputs = row.parameters.get("inputs", {}) if isinstance(row.parameters, dict) else {}
    missing_policy_inputs = [
        label
        for key, label in (("labor_recovery_rate", "hourly labor pricing basis"),)
        if inputs.get(key) in (None, "")
    ]
    markup_method = inputs.get("material_markup_method", "fixed_percentage")
    if markup_method == "tiered_cost":
        if not inputs.get("material_markup_tiers"):
            missing_policy_inputs.append("at least one material markup tier")
        else:
            try:
                tiers = [MaterialMarkupTier.model_validate(item) for item in inputs.get("material_markup_tiers", [])]
                validate_material_markup_tiers(tiers)
            except (TypeError, ValueError) as error:
                missing_policy_inputs.append(str(error))
    elif inputs.get("material_markup_percent") in (None, ""):
        missing_policy_inputs.append("material markup methodology")
    if missing_policy_inputs:
        raise ValueError(
            "Complete the company pricing policy before approval: "
            + ", ".join(missing_policy_inputs)
        )
    previous = await session.scalars(
        select(CompanyFinancePolicyVersion).where(
            CompanyFinancePolicyVersion.company_id == context.company.id,
            CompanyFinancePolicyVersion.family_key == PLANNING_FAMILY,
            CompanyFinancePolicyVersion.lifecycle == "approved",
            CompanyFinancePolicyVersion.id != row.id,
        )
    )
    for item in previous:
        item.lifecycle = "superseded"
        item.effective_end = row.effective_start
    row.lifecycle = "approved"
    row.disposition = "selected"
    row.approved_by_user_id = context.user.id
    row.approved_at = datetime.now(timezone.utc)
    row.audit_reason = "Owner-approved Luminary planning assessment; advisory pricing inputs only"
    await session.flush()
    return {**dict(row.parameters), "assessment_id": str(row.id), "status": row.lifecycle}
