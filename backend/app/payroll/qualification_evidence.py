"""Fail-closed financial evidence for the native six-cycle Payroll campaign."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.permissions.authorization import AuthorizationContext
from app.timekeeping.models import PayPeriod

from .accounting_controls import project_payroll_run_accounting_control
from .contracts import PayrollConflictError, canonical_digest
from .models import (
    PayrollGrossCalculationResultRecord,
    PayrollPayStatementRecord,
    PayrollRunMemberRecord,
    PayrollRunRecord,
    PayrollTaxDeductionResultRecord,
)

ZERO = Decimal("0.00")


def _amount(value: object, label: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except Exception as error:
        raise PayrollConflictError(f"{label} is not monetary") from error
    if not result.is_finite() or result < 0:
        raise PayrollConflictError(f"{label} is invalid")
    return result


def _tax_parts(row: PayrollTaxDeductionResultRecord) -> tuple[Decimal, Decimal]:
    withholding = ZERO
    payroll_tax = ZERO
    for item in row.components:
        if item.get("kind") != "tax":
            continue
        amount = _amount(item.get("amount"), "Payroll tax component")
        if item.get("responsibility") == "employee_withholding":
            withholding += amount
        elif item.get("responsibility") == "employee_payroll_tax":
            payroll_tax += amount
    if withholding + payroll_tax != row.employee_tax_total:
        raise PayrollConflictError("Payroll employee tax components do not tie")
    return withholding, payroll_tax


def _earnings(row: PayrollGrossCalculationResultRecord) -> dict[str, Any]:
    values = {
        name: ZERO
        for name in (
            "regular_pay",
            "overtime_pay",
            "salary_pay",
            "commission_pay",
            "other_earnings",
        )
    }
    observed: set[str] = set()
    for item in row.earning_components:
        amount = _amount(item.get("amount"), "Payroll earning component")
        component = str(item.get("component_type", ""))
        category = str(item.get("category", "")).lower()
        if component == "regular":
            key = "regular_pay"
        elif component == "overtime_premium":
            key = "overtime_pay"
        elif component == "salary":
            key = "salary_pay"
        elif component == "additional" and "commission" in category:
            key = "commission_pay"
        else:
            key = "other_earnings"
        values[key] += amount
        if amount:
            observed.add(key)
    if sum(values.values(), ZERO) != row.gross_pay_total:
        raise PayrollConflictError("Payroll earning components do not tie")
    if observed <= {"salary_pay"}:
        basis = "salaried"
    elif observed <= {"commission_pay"}:
        basis = "commission"
    elif observed <= {"regular_pay", "overtime_pay"}:
        basis = "hourly"
    else:
        basis = "mixed"
    return {"compensation_basis": basis, **values}


async def project_six_cycle_financial_evidence(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    payroll_run_id: UUID,
    cutoff_at: datetime,
) -> dict[str, object]:
    """Tie immutable employee results, statements, run totals, and the posted GL."""
    control = await project_payroll_run_accounting_control(
        session,
        context=context,
        payroll_run_id=payroll_run_id,
        cutoff_at=cutoff_at,
    )
    if control.status != "MATCHED":
        raise PayrollConflictError("Payroll Accounting control is not MATCHED")
    run = await session.scalar(
        select(PayrollRunRecord).where(
            PayrollRunRecord.company_id == context.company.id,
            PayrollRunRecord.id == payroll_run_id,
            PayrollRunRecord.lifecycle == "approved",
        )
    )
    if run is None:
        raise PayrollConflictError("Approved Payroll run was not found")
    members = tuple(
        (
            await session.scalars(
                select(PayrollRunMemberRecord).where(
                    PayrollRunMemberRecord.company_id == context.company.id,
                    PayrollRunMemberRecord.run_id == run.id,
                    PayrollRunMemberRecord.disposition == "ready",
                )
            )
        ).all()
    )
    if not members or any(
        row.gross_result_id is None or row.tax_result_id is None for row in members
    ):
        raise PayrollConflictError("Payroll run employee evidence is incomplete")

    current_gross = {
        row.id: row
        for row in (
            await session.scalars(
                select(PayrollGrossCalculationResultRecord).where(
                    PayrollGrossCalculationResultRecord.company_id
                    == context.company.id,
                    PayrollGrossCalculationResultRecord.id.in_(
                        tuple(row.gross_result_id for row in members)
                    ),
                    PayrollGrossCalculationResultRecord.lifecycle == "approved",
                )
            )
        ).all()
    }
    current_tax = {
        row.id: row
        for row in (
            await session.scalars(
                select(PayrollTaxDeductionResultRecord).where(
                    PayrollTaxDeductionResultRecord.company_id == context.company.id,
                    PayrollTaxDeductionResultRecord.id.in_(
                        tuple(row.tax_result_id for row in members)
                    ),
                    PayrollTaxDeductionResultRecord.lifecycle == "approved",
                )
            )
        ).all()
    }
    statements = tuple(
        (
            await session.scalars(
                select(PayrollPayStatementRecord).where(
                    PayrollPayStatementRecord.company_id == context.company.id,
                    PayrollPayStatementRecord.employee_id.in_(
                        tuple(row.employee_id for row in members)
                    ),
                    PayrollPayStatementRecord.lifecycle == "issued",
                )
            )
        ).all()
    )
    statement_by_tax = {row.tax_result_id: row for row in statements}
    if len(statement_by_tax) != len(statements):
        raise PayrollConflictError(
            "Native Payroll register has duplicate tax-result rows"
        )

    all_tax = tuple(
        (
            await session.scalars(
                select(PayrollTaxDeductionResultRecord).where(
                    PayrollTaxDeductionResultRecord.company_id == context.company.id,
                    PayrollTaxDeductionResultRecord.employee_id.in_(
                        tuple(row.employee_id for row in members)
                    ),
                    PayrollTaxDeductionResultRecord.lifecycle == "approved",
                    PayrollTaxDeductionResultRecord.pay_period_id.in_(
                        select(PayPeriod.id).where(
                            PayPeriod.company_id == context.company.id,
                            PayPeriod.payday <= cutoff_at.date(),
                        )
                    ),
                )
            )
        ).all()
    )
    ytd: dict[UUID, dict[str, Decimal]] = defaultdict(
        lambda: {
            "gross": ZERO,
            "net": ZERO,
            "employee_taxes": ZERO,
            "deductions": ZERO,
            "employer_taxes": ZERO,
        }
    )
    for row in all_tax:
        bucket = ytd[row.employee_id]
        bucket["gross"] += row.gross_pay
        bucket["net"] += row.net_pay_candidate
        bucket["employee_taxes"] += row.employee_tax_total
        bucket["deductions"] += row.employee_deduction_total
        bucket["employer_taxes"] += row.employer_contribution_total

    native_ytd: dict[UUID, dict[str, Decimal]] = defaultdict(
        lambda: {
            "gross": ZERO,
            "net": ZERO,
            "employee_taxes": ZERO,
            "deductions": ZERO,
            "employer_taxes": ZERO,
        }
    )
    for statement in statements:
        content = statement.content
        bucket = native_ytd[statement.employee_id]
        bucket["gross"] += _amount(content.get("gross_pay"), "statement gross")
        bucket["net"] += _amount(content.get("net_pay"), "statement net")
        bucket["employee_taxes"] += _amount(
            content.get("employee_taxes"), "statement employee taxes"
        )
        bucket["deductions"] += _amount(
            content.get("employee_deductions"), "statement deductions"
        )
        bucket["employer_taxes"] += _amount(
            content.get("employer_taxes"), "statement employer taxes"
        )

    employees: list[dict[str, object]] = []
    historical: list[dict[str, object]] = []
    source_digests: list[str] = []
    native_digests: list[str] = []
    for member in sorted(members, key=lambda value: str(value.employee_id)):
        gross = current_gross.get(member.gross_result_id)
        tax = current_tax.get(member.tax_result_id)
        statement = statement_by_tax.get(member.tax_result_id)
        if gross is None or tax is None or statement is None:
            raise PayrollConflictError("Issued employee Payroll evidence is incomplete")
        content = statement.content
        native = {
            "gross": _amount(content.get("gross_pay"), "statement gross"),
            "net": _amount(content.get("net_pay"), "statement net"),
            "employee_taxes": _amount(
                content.get("employee_taxes"), "statement employee taxes"
            ),
            "deductions": _amount(
                content.get("employee_deductions"), "statement deductions"
            ),
            "employer_taxes": _amount(
                content.get("employer_taxes"), "statement employer taxes"
            ),
        }
        current = ytd[member.employee_id]
        movement = {
            "gross": tax.gross_pay,
            "net": tax.net_pay_candidate,
            "employee_taxes": tax.employee_tax_total,
            "deductions": tax.employee_deduction_total,
            "employer_taxes": tax.employer_contribution_total,
        }
        if native != movement:
            raise PayrollConflictError(
                "Pay statement and calculation evidence do not tie"
            )
        prior = {key: current[key] - movement[key] for key in current}
        withholding, payroll_tax = _tax_parts(tax)
        earning = _earnings(gross)
        employees.append(
            {
                "employee_evidence_id": str(member.employee_id),
                **{key: str(value) for key, value in earning.items()},
                "gross": str(tax.gross_pay),
                "employee_withholding": str(withholding),
                "employee_payroll_taxes": str(payroll_tax),
                "employee_deductions": str(tax.employee_deduction_total),
                "employer_taxes": str(tax.employer_contribution_total),
                "net": str(tax.net_pay_candidate),
                **{f"prior_ytd_{key}": str(value) for key, value in prior.items()},
                **{f"current_ytd_{key}": str(value) for key, value in current.items()},
                "variance": "0.00",
            }
        )
        historical.append(
            {
                "employee_evidence_id": str(member.employee_id),
                **{f"source_{key}_ytd": str(value) for key, value in current.items()},
                **{
                    f"native_{key}_ytd": str(value)
                    for key, value in native_ytd[member.employee_id].items()
                },
            }
        )
        if current != native_ytd[member.employee_id]:
            raise PayrollConflictError(
                "Historical Payroll source and native statement populations do not tie"
            )
        source_digests.extend((gross.calculation_digest, tax.calculation_digest))
        native_digests.append(statement.statement_digest)

    total = run.aggregate_gross + run.aggregate_employer_contributions
    source_digest = canonical_digest(sorted(source_digests))
    native_digest = canonical_digest(
        {"statements": sorted(native_digests), "control": control.evidence_digest}
    )
    return {
        "accounting": {
            "run_id": str(run.id),
            "employees": employees,
            "company_gross": str(run.aggregate_gross),
            "company_net": str(run.aggregate_net_pay),
            "accounting_variance": "0.00",
            "cutoff_at": cutoff_at.isoformat(),
            "source": "native_payroll_accounting_control",
            "total_debits": str(total),
            "total_credits": str(total),
            "source_evidence_digest": control.evidence_digest,
        },
        "historical": {
            "run_id": str(run.id),
            "source_baseline_digest": source_digest,
            "native_register_digest": native_digest,
            "source_record_count": len(statements),
            "employees": historical,
            "aggregate_gross": str(sum((item["gross"] for item in ytd.values()), ZERO)),
            "aggregate_net": str(sum((item["net"] for item in ytd.values()), ZERO)),
            "variance": "0.00",
        },
    }
