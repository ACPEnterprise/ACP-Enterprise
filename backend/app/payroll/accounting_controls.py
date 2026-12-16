"""Read-only Payroll-to-Accounting control and sealed opening evidence contracts."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.models import Journal, JournalLine
from app.platform.permissions.authorization import AuthorizationContext
from app.timekeeping.models import PayPeriod

from .contracts import PayrollAuthorizationError, PayrollConflictError
from .models import (
    PayrollAccountingConsumptionRecord,
    PayrollAccountingMappingVersion,
    PayrollGrossCalculationResultRecord,
    PayrollRunMemberRecord,
    PayrollRunRecord,
    PayrollTaxDeductionResultRecord,
)
from .permissions import PayrollPermission


class PayrollControlDisposition(StrEnum):
    MATCHED = "MATCHED"
    SOURCE_ONLY = "SOURCE_ONLY"
    ACP_ONLY = "ACP_ONLY"
    AMOUNT_DIFFERENCE = "AMOUNT_DIFFERENCE"
    DATE_CUTOFF_DIFFERENCE = "DATE_CUTOFF_DIFFERENCE"
    MISSING_LINK = "MISSING_LINK"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class PayrollControlSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PayrollControlAmount(PayrollControlSchema):
    category: str = Field(min_length=1, max_length=80)
    payroll_amount: Decimal | None
    general_ledger_amount: Decimal | None
    payroll_source_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    ledger_source_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    payroll_cutoff: datetime | None
    ledger_cutoff: datetime | None
    source_linked: bool = True


class PayrollAccountingControlRequest(PayrollControlSchema):
    cutoff_at: datetime
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    amounts: tuple[PayrollControlAmount, ...]

    @model_validator(mode="after")
    def validate_cutoff(self) -> PayrollAccountingControlRequest:
        if self.cutoff_at.tzinfo is None:
            raise ValueError("Payroll Accounting cutoff must be timezone-aware")
        if len({item.category for item in self.amounts}) != len(self.amounts):
            raise ValueError("Payroll Accounting categories must be unique")
        return self


class PayrollControlFinding(PayrollControlSchema):
    category: str
    disposition: PayrollControlDisposition
    payroll_amount: Decimal | None
    general_ledger_amount: Decimal | None
    difference: Decimal | None
    explanation: str


class PayrollAccountingEmployeeProjection(PayrollControlSchema):
    """Employee-level facts used by the six-cycle independent reconciliation.

    These values are projections of persisted, approved Payroll calculation and
    ledger rows.  They are deliberately read-only and contain no credentials or
    payment instructions.
    """

    employee_evidence_id: str
    compensation_basis: str
    regular_pay: Decimal
    overtime_pay: Decimal
    salary_pay: Decimal
    commission_pay: Decimal
    other_earnings: Decimal
    gross: Decimal
    employee_withholding: Decimal
    employee_payroll_taxes: Decimal
    employee_deductions: Decimal
    employer_taxes: Decimal
    net: Decimal
    prior_ytd_gross: Decimal
    prior_ytd_net: Decimal
    prior_ytd_employee_taxes: Decimal
    prior_ytd_deductions: Decimal
    prior_ytd_employer_taxes: Decimal
    current_ytd_gross: Decimal
    current_ytd_net: Decimal
    current_ytd_employee_taxes: Decimal
    current_ytd_deductions: Decimal
    current_ytd_employer_taxes: Decimal
    variance: Decimal = Decimal("0.00")


class PayrollAccountingControlProjection(PayrollControlSchema):
    cutoff_at: datetime
    currency: str
    status: str
    findings: tuple[PayrollControlFinding, ...]
    evidence_digest: str
    employees: tuple[PayrollAccountingEmployeeProjection, ...] = ()
    total_debits: Decimal = Decimal("0.00")
    total_credits: Decimal = Decimal("0.00")


class PayrollOpeningEmployeeEvidence(PayrollControlSchema):
    employee_id: str = Field(min_length=1, max_length=200)
    gross_ytd: Decimal
    tax_ytd: Decimal
    deductions_ytd: Decimal
    net_ytd: Decimal
    employer_liability_ytd: Decimal
    prior_settlement_total: Decimal
    source_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class PayrollOpeningEvidence(PayrollControlSchema):
    package_identity: str = Field(min_length=1, max_length=200)
    cutoff_at: datetime
    source: str = Field(min_length=1, max_length=120)
    accountant_certification_reference: str = Field(min_length=1, max_length=200)
    employees: tuple[PayrollOpeningEmployeeEvidence, ...]
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def verify(self) -> PayrollOpeningEvidence:
        if self.cutoff_at.tzinfo is None:
            raise ValueError("Payroll opening cutoff must be timezone-aware")
        if len({item.employee_id for item in self.employees}) != len(self.employees):
            raise ValueError("Payroll opening employee identities must be unique")
        payload = self.model_dump(mode="json", exclude={"evidence_digest"})
        digest = _digest(payload)
        if digest != self.evidence_digest:
            raise ValueError("Payroll opening evidence digest conflicts")
        return self


def reconcile_payroll_accounting(
    request: PayrollAccountingControlRequest,
) -> PayrollAccountingControlProjection:
    findings: list[PayrollControlFinding] = []
    for item in sorted(request.amounts, key=lambda value: value.category):
        if item.payroll_amount is None and item.general_ledger_amount is None:
            disposition = PayrollControlDisposition.REVIEW_REQUIRED
            explanation = "Neither Payroll nor Accounting has evidence at cutoff."
            difference = None
        elif item.payroll_amount is None:
            disposition = PayrollControlDisposition.ACP_ONLY
            explanation = "Accounting has a balance without linked Payroll evidence."
            difference = None
        elif item.general_ledger_amount is None:
            disposition = PayrollControlDisposition.SOURCE_ONLY
            explanation = "Payroll has evidence without a linked GL balance."
            difference = None
        elif (
            item.payroll_cutoff != request.cutoff_at
            or item.ledger_cutoff != request.cutoff_at
        ):
            disposition = PayrollControlDisposition.DATE_CUTOFF_DIFFERENCE
            explanation = (
                "Payroll and Accounting evidence are not at the identical cutoff."
            )
            difference = item.general_ledger_amount - item.payroll_amount
        elif not item.source_linked:
            disposition = PayrollControlDisposition.MISSING_LINK
            explanation = "The Payroll fact is not linked to the Accounting balance."
            difference = item.general_ledger_amount - item.payroll_amount
        elif item.payroll_amount != item.general_ledger_amount:
            disposition = PayrollControlDisposition.AMOUNT_DIFFERENCE
            explanation = "Payroll subledger and GL control balance differ."
            difference = item.general_ledger_amount - item.payroll_amount
        else:
            disposition = PayrollControlDisposition.MATCHED
            explanation = "Payroll subledger and GL control balance agree at cutoff."
            difference = Decimal(0)
        findings.append(
            PayrollControlFinding(
                category=item.category,
                disposition=disposition,
                payroll_amount=item.payroll_amount,
                general_ledger_amount=item.general_ledger_amount,
                difference=difference,
                explanation=explanation,
            )
        )
    status = (
        "MATCHED"
        if findings
        and all(
            item.disposition is PayrollControlDisposition.MATCHED for item in findings
        )
        else "REVIEW_REQUIRED"
    )
    canonical = request.model_dump(mode="json")
    return PayrollAccountingControlProjection(
        cutoff_at=request.cutoff_at,
        currency=request.currency,
        status=status,
        findings=tuple(findings),
        evidence_digest=_digest(canonical),
    )


async def project_payroll_run_accounting_control(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    payroll_run_id: UUID,
    cutoff_at: datetime,
) -> PayrollAccountingControlProjection:
    """Join an approved Payroll run to its posted, mapped GL evidence."""
    if not context.has_permission(PayrollPermission.ACCOUNTING_READ):
        raise PayrollAuthorizationError("Payroll Accounting permission denied")
    run = await session.scalar(
        select(PayrollRunRecord).where(
            PayrollRunRecord.company_id == context.company.id,
            PayrollRunRecord.id == payroll_run_id,
            PayrollRunRecord.lifecycle == "approved",
        )
    )
    if run is None:
        raise PayrollConflictError("Approved Payroll run was not found")
    consumptions = tuple(
        (
            await session.scalars(
                select(PayrollAccountingConsumptionRecord).where(
                    PayrollAccountingConsumptionRecord.company_id == context.company.id,
                    PayrollAccountingConsumptionRecord.source_id == run.id,
                    PayrollAccountingConsumptionRecord.lifecycle == "posted",
                )
            )
        ).all()
    )
    journal_ids = tuple(row.journal_id for row in consumptions if row.journal_id)
    mappings = tuple(
        (
            await session.scalars(
                select(PayrollAccountingMappingVersion).where(
                    PayrollAccountingMappingVersion.company_id == context.company.id,
                    PayrollAccountingMappingVersion.lifecycle == "approved",
                )
            )
        ).all()
    )
    lines = tuple(
        (
            await session.scalars(
                select(JournalLine)
                .join(Journal, Journal.id == JournalLine.journal_id)
                .where(
                    JournalLine.company_id == context.company.id,
                    JournalLine.journal_id.in_(journal_ids or (None,)),
                    Journal.status == "posted",
                    Journal.effective_date <= cutoff_at.date(),
                )
            )
        ).all()
    )
    period = await session.scalar(
        select(PayPeriod).where(
            PayPeriod.company_id == context.company.id,
            PayPeriod.id == run.pay_period_id,
        )
    )
    if period is None:
        raise PayrollConflictError("Approved Payroll run period was not found")
    by_account: dict[object, Decimal] = {}
    for line in lines:
        by_account[line.account_id] = (
            by_account.get(line.account_id, Decimal(0)) + line.credit - line.debit
        )
    expected = {
        "gross_wages": ("gross_wages", run.aggregate_gross),
        "employee_tax_withholding": (
            "employee_tax_withholding",
            run.aggregate_employee_taxes,
        ),
        "employee_deduction_payable": (
            "employee_deduction_payable",
            run.aggregate_employee_deductions,
        ),
        "employer_payroll_tax_liability": (
            "employer_contribution_liability",
            run.aggregate_employer_contributions,
        ),
        "net_pay_payable": ("net_pay_payable", run.aggregate_net_pay),
    }
    amounts: list[PayrollControlAmount] = []
    for category, (mapping_component, payroll_amount) in expected.items():
        candidates = [item for item in mappings if item.component == mapping_component]
        ledger_amount = None
        ledger_digest = None
        if candidates:
            account_ids = {item.account_id for item in candidates}
            ledger_amount = sum(
                (
                    abs(by_account.get(account_id, Decimal(0)))
                    for account_id in account_ids
                ),
                Decimal(0),
            )
            ledger_digest = _digest(sorted(item.mapping_digest for item in candidates))
        amounts.append(
            PayrollControlAmount(
                category=category,
                payroll_amount=payroll_amount,
                general_ledger_amount=ledger_amount,
                payroll_source_digest=run.run_digest,
                ledger_source_digest=ledger_digest,
                payroll_cutoff=cutoff_at,
                ledger_cutoff=cutoff_at if candidates else None,
                source_linked=bool(candidates and journal_ids),
            )
        )
    control = reconcile_payroll_accounting(
        PayrollAccountingControlRequest(
            cutoff_at=cutoff_at, currency=run.currency, amounts=tuple(amounts)
        )
    )

    if control.status != "MATCHED":
        return control

    members = tuple(
        (
            await session.scalars(
                select(PayrollRunMemberRecord).where(
                    PayrollRunMemberRecord.company_id == context.company.id,
                    PayrollRunMemberRecord.run_id == run.id,
                    PayrollRunMemberRecord.disposition.not_in(("excluded", "not_applicable")),
                )
            )
        ).all()
    )
    if not members or any(
        member.gross_result_id is None or member.tax_result_id is None
        for member in members
    ):
        raise PayrollConflictError(
            "Approved Payroll run lacks complete employee financial results"
        )
    gross_ids = tuple(member.gross_result_id for member in members if member.gross_result_id)
    tax_ids = tuple(member.tax_result_id for member in members if member.tax_result_id)
    gross_rows = {
        row.id: row
        for row in (
            await session.scalars(
                select(PayrollGrossCalculationResultRecord).where(
                    PayrollGrossCalculationResultRecord.company_id == context.company.id,
                    PayrollGrossCalculationResultRecord.id.in_(gross_ids),
                    PayrollGrossCalculationResultRecord.lifecycle == "approved",
                )
            )
        ).all()
    }
    tax_rows = {
        row.id: row
        for row in (
            await session.scalars(
                select(PayrollTaxDeductionResultRecord).where(
                    PayrollTaxDeductionResultRecord.company_id == context.company.id,
                    PayrollTaxDeductionResultRecord.id.in_(tax_ids),
                    PayrollTaxDeductionResultRecord.lifecycle == "approved",
                )
            )
        ).all()
    }
    if len(gross_rows) != len(gross_ids) or len(tax_rows) != len(tax_ids):
        raise PayrollConflictError(
            "Approved Payroll run has missing employee calculation evidence"
        )

    approved_rows = (
        await session.execute(
            select(
                PayrollRunMemberRecord,
                PayrollGrossCalculationResultRecord,
                PayrollTaxDeductionResultRecord,
                PayrollRunRecord,
                PayPeriod,
            )
            .join(
                PayrollGrossCalculationResultRecord,
                PayrollGrossCalculationResultRecord.id
                == PayrollRunMemberRecord.gross_result_id,
            )
            .join(
                PayrollTaxDeductionResultRecord,
                PayrollTaxDeductionResultRecord.id == PayrollRunMemberRecord.tax_result_id,
            )
            .join(PayrollRunRecord, PayrollRunRecord.id == PayrollRunMemberRecord.run_id)
            .join(PayPeriod, PayPeriod.id == PayrollRunRecord.pay_period_id)
            .where(
                PayrollRunMemberRecord.company_id == context.company.id,
                PayrollRunRecord.company_id == context.company.id,
                PayrollRunRecord.lifecycle == "approved",
                PayrollGrossCalculationResultRecord.lifecycle == "approved",
                PayrollTaxDeductionResultRecord.lifecycle == "approved",
                PayPeriod.period_end <= period.period_end,
            )
        )
    ).all()

    def breakdown(gross: PayrollGrossCalculationResultRecord) -> tuple[Decimal, ...]:
        buckets = {"regular": Decimal(0), "overtime": Decimal(0), "salary": Decimal(0), "commission": Decimal(0), "other": Decimal(0)}
        for component in gross.earning_components:
            kind = str(component.get("component_type", ""))
            try:
                amount = Decimal(str(component["amount"]))
            except (KeyError, ValueError, ArithmeticError) as error:
                raise PayrollConflictError("Gross-pay earning component is invalid") from error
            if kind == "regular":
                buckets["regular"] += amount
            elif kind == "overtime_premium":
                buckets["overtime"] += amount
            elif kind == "salary":
                buckets["salary"] += amount
            elif kind == "additional":
                if str(component.get("category", "")).casefold() == "commission":
                    buckets["commission"] += amount
                else:
                    buckets["other"] += amount
            else:
                raise PayrollConflictError(
                    f"Unsupported persisted earning component type: {kind or 'missing'}"
                )
        return tuple(buckets[key] for key in ("regular", "overtime", "salary", "commission", "other"))

    def tax_breakdown(tax: PayrollTaxDeductionResultRecord) -> tuple[Decimal, ...]:
        withholding = payroll_taxes = deductions = employer = Decimal(0)
        for component in tax.components:
            try:
                amount = Decimal(str(component["amount"]))
            except (KeyError, ValueError, ArithmeticError) as error:
                raise PayrollConflictError("Tax or deduction component is invalid") from error
            kind = str(component.get("kind", ""))
            responsibility = str(component.get("responsibility", ""))
            if kind == "employee_deduction":
                deductions += amount
            elif responsibility == "employee_withholding":
                withholding += amount
            elif responsibility == "employee_payroll_tax":
                payroll_taxes += amount
            elif responsibility == "employer_payroll_tax":
                employer += amount
            else:
                raise PayrollConflictError(
                    "Unsupported persisted tax/deduction responsibility"
                )
        return withholding, payroll_taxes, deductions, employer

    totals: dict[UUID, list[Decimal]] = {}
    for member_row, gross_row, tax_row, row_run, row_period in approved_rows:
        regular, overtime, salary, commission, other = breakdown(gross_row)
        withholding, payroll_taxes, deductions, employer = tax_breakdown(tax_row)
        values = totals.setdefault(member_row.employee_id, [Decimal(0)] * 5)
        values[0] += gross_row.gross_pay_total
        values[1] += tax_row.net_pay_candidate
        values[2] += withholding + payroll_taxes
        values[3] += deductions
        values[4] += employer

    employee_rows: list[PayrollAccountingEmployeeProjection] = []
    for member in members:
        gross_row = gross_rows[member.gross_result_id]
        tax_row = tax_rows[member.tax_result_id]
        regular, overtime, salary, commission, other = breakdown(gross_row)
        withholding, payroll_taxes, deductions, employer = tax_breakdown(tax_row)
        cumulative = totals.get(member.employee_id)
        if cumulative is None:
            raise PayrollConflictError("Employee accounting totals are unavailable")
        prior_rows = [
            row
            for row in approved_rows
            if row[0].employee_id == member.employee_id and row[3].id != run.id
        ]
        prior = [Decimal(0)] * 5
        for row in prior_rows:
            prior[0] += row[1].gross_pay_total
            prior[1] += row[2].net_pay_candidate
            prior[2] += row[2].employee_tax_total
            prior[3] += row[2].employee_deduction_total
            prior[4] += row[2].employer_contribution_total
        employee_rows.append(
            PayrollAccountingEmployeeProjection(
                employee_evidence_id=str(member.employee_id),
                compensation_basis=(
                    "commission" if commission and not (regular or overtime or salary or other)
                    else "salaried" if salary and not (regular or overtime or commission or other)
                    else "hourly" if regular else "mixed"
                ),
                regular_pay=regular,
                overtime_pay=overtime,
                salary_pay=salary,
                commission_pay=commission,
                other_earnings=other,
                gross=gross_row.gross_pay_total,
                employee_withholding=withholding,
                employee_payroll_taxes=payroll_taxes,
                employee_deductions=deductions,
                employer_taxes=employer,
                net=tax_row.net_pay_candidate,
                prior_ytd_gross=prior[0],
                prior_ytd_net=prior[1],
                prior_ytd_employee_taxes=prior[2],
                prior_ytd_deductions=prior[3],
                prior_ytd_employer_taxes=prior[4],
                current_ytd_gross=cumulative[0],
                current_ytd_net=cumulative[1],
                current_ytd_employee_taxes=cumulative[2],
                current_ytd_deductions=cumulative[3],
                current_ytd_employer_taxes=cumulative[4],
            )
        )
    total_debits = sum((line.debit for line in lines), Decimal(0))
    total_credits = sum((line.credit for line in lines), Decimal(0))
    evidence_digest = _digest(
        {
            "control": control.evidence_digest,
            "run": run.run_digest,
            "employees": [row.model_dump(mode="json") for row in employee_rows],
            "journal_lines": sorted(str(line.id) for line in lines),
        }
    )
    return control.model_copy(
        update={
            "employees": tuple(employee_rows),
            "total_debits": total_debits,
            "total_credits": total_credits,
            "evidence_digest": evidence_digest,
        }
    )


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
