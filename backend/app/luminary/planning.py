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

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.business_economics.models import CompanyFinancePolicyVersion
from app.core.config import settings
from app.platform.permissions.authorization import AuthorizationContext
from app.qbo_source.manual_archive import (
    QboEvidenceProjectionError,
    manual_archive_authorized_for_company,
    project_manual_profit_and_loss,
)

MONEY_QUANT = Decimal("0.01")
PLANNING_FAMILY = "luminary_planning"
CONTRACT_VERSION = "luminary.assessment-first-planning.v1"
_NUMBER_RE = re.compile(r"[^0-9.-]")


def _today() -> date:
    return datetime.now(timezone.utc).date()


class PlanningAssessmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    desired_annual_owner_compensation: Decimal = Field(default=Decimal(0), ge=0)
    desired_annual_net_profit: Decimal = Field(default=Decimal(0), ge=0)
    technician_count: Decimal = Field(default=Decimal(1), gt=0)
    paid_hours_per_technician: Decimal = Field(default=Decimal(2080), gt=0)
    efficiency_percent: Decimal = Field(default=Decimal(70), ge=30, le=90)
    labor_recovery_rate: Decimal | None = Field(default=None, ge=0)
    material_markup_percent: Decimal | None = Field(default=None, ge=0)
    effective_start: date | None = None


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
    target_revenue = (
        annual_costs + request.desired_annual_owner_compensation + request.desired_annual_net_profit
        if annual_costs is not None
        else None
    )
    break_even_hourly = annual_costs / productive_hours if annual_costs is not None and productive_hours else None
    target_hourly = target_revenue / productive_hours if target_revenue is not None and productive_hours else None
    annualized_revenue = annual["revenue"]
    current_net_income = (
        annualized_revenue - annual_costs - annual["other_expenses"]
        if annualized_revenue is not None
        and annual_costs is not None
        and annual["other_expenses"] is not None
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
        "required_revenue_annual": optional_round(target_revenue),
        "required_revenue_monthly": optional_round(target_revenue / Decimal(12)) if target_revenue is not None else None,
        "productive_hours_annual": _rounded(productive_hours),
        "break_even_recovery_per_productive_hour": optional_round(break_even_hourly),
        "required_recovery_per_productive_hour": optional_round(target_hourly),
        "current_net_income_annualized": optional_round(current_net_income),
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
            }
        )
    source_label = "the protected QuickBooks P&L export" if source.get("available") else "no connected source report"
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
                "technician_count": request.technician_count,
                "paid_hours_per_technician": request.paid_hours_per_technician,
                "efficiency_percent": request.efficiency_percent,
                "labor_recovery_rate": request.labor_recovery_rate,
                "material_markup_percent": request.material_markup_percent,
            }.items()
        },
        "source_basis": {
            "reporting_period": {"start": start.isoformat(), "end": end.isoformat()},
            "annualization_factor": str(annualization_factor.quantize(Decimal("0.0001"))),
            "classification": "SOURCE_BACKED_PRELIMINARY" if complete_source else "PARTIAL_SOURCE_PLANNING",
            "explanation": f"Annualized {source_label}; this is planning evidence, not an ACP accounting posting.",
        },
        "recommendations": [
            "Review the owner compensation and net profit objectives before approving a pricing policy.",
            "Separate field labor from office payroll and confirm technician capacity to improve the hourly recovery result.",
            "Reconcile the QuickBooks export to the current reporting period before treating the assessment as certified actual performance.",
        ],
        "limitations": [
            "The protected report ends on 2026-11-19 and is annualized for planning." if source.get("available") else "A protected QuickBooks report is not available to this company context.",
            "The assessment remains conditional until revenue, COGS, payroll, and operating-expense control totals are present." if not complete_source else "Control totals are present for this preliminary planning calculation.",
            "Field-versus-office labor allocation is not supplied by the P&L and is therefore not inferred.",
            "Material cost is shown separately; no material markup is activated until an owner approves a pricing policy.",
        ],
        "missing_owner_inputs": [
            "Desired annual owner compensation",
            "Desired annual net profit after owner compensation",
            "Technician count and paid annual hours if the planning defaults do not fit the current workforce",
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
    payload = dict(row.parameters)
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
