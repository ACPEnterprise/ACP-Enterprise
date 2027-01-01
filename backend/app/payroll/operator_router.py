"""Authenticated operator composition over the existing Payroll authorities.

This router deliberately does not calculate, transmit, or post Payroll. It
exposes the governed run lifecycle only when prerequisite evidence exists.
"""

from datetime import date, datetime, timezone
from decimal import Decimal
from functools import wraps
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.posting.contracts import PostingSide
from app.accounting.posting.rules import PostingRuleRegistry
from app.accounting.posting.service import AutomatedPostingService
from app.accounting.service import AccountingService
from app.database.session import get_database_session
from app.events.schemas import BusinessEventCreate
from app.events.service import BusinessEventService
from app.events.types import EventType
from app.payroll.accounting_controls import (
    PayrollAccountingControlProjection,
    project_payroll_run_accounting_control,
)
from app.payroll.accounting_finalization import PayrollAccountingFinalizationService
from app.payroll.accounting_posting import (
    DraftPayrollAccountingMapping,
    DraftPayrollAccountingPolicy,
    PayrollAccountingComponent,
    PayrollAccountingPostingService,
    PayrollRecognitionEvent,
)
from app.payroll.calculation import (
    ApprovedAdditionalEarning,
    GrossPayCalculationError,
    PayrollGrossCalculationEngine,
)
from app.payroll.calculation_authority import (
    build_federal_authority_inputs,
    configured_input_cipher,
)
from app.payroll.calculation_adapter import required_tax_authorities
from app.payroll.commands import DraftPayrollPolicy
from app.payroll.commission_models import CommissionEarningAuthority
from app.payroll.contracts import (
    CompanyPayrollPolicyDefinition,
    OvertimePolicy,
    PayrollConflictError,
    SalariedTimeRequirement,
    canonical_digest,
)
from app.payroll.finalization import GrossReviewDecision, PayrollGrossResultService
from app.payroll.models import (
    CompanyPayrollPolicyVersion,
    HistoricalPayrollImportRow,
    PayrollAccountingConsumptionRecord,
    PayrollCalculationInputSnapshotRecord,
    PayrollGrossCalculationResultRecord,
    PayrollInputAuthorityVersion,
    PayrollPaperCheckEvidenceRecord,
    PayrollPaymentDestinationVersion,
    PayrollProtectedInputEnvelope,
    PayrollRunCloseRecord,
    PayrollRunMemberRecord,
    PayrollRunRecord,
    PayrollTaxDeductionResultRecord,
)
from app.payroll.operations import PayrollOperationsService
from app.payroll.payment_release import (
    DraftPaymentDestination,
    PaymentMethod,
    PaymentReleaseReviewDecision,
    PayrollPaymentReleaseService,
)
from app.payroll.paystatement import PayrollPayStatementService
from app.payroll.permissions import PayrollPermission
from app.payroll.run_finalization import (
    PayrollPopulationEvidence,
    PayrollRunDisposition,
    PayrollRunMember,
    PayrollRunMemberInput,
    PayrollRunReviewDecision,
    PayrollRunService,
)
from app.payroll.service import PayrollAuthorityService
from app.payroll.tax_authority import (
    AuthorityRequirement,
    PayrollInputAuthorityService,
    PayrollInputDomain,
)
from app.payroll.tax_calculation import (
    ApprovedGrossPayEvidence,
    PayrollTaxDeductionCalculationEngine,
    ProviderEnvironment,
    TaxDeductionCalculationError,
)
from app.payroll.tax_finalization import (
    PayrollTaxDeductionResultService,
    TaxReviewDecision,
)
from app.platform.audit.service import AuditEntry, AuditService
from app.platform.employees.models import Employee
from app.platform.idempotency.models import MutationReceipt
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission
from app.platform.permissions.dependencies import require_permission
from app.timekeeping.contracts import seal_payroll_time_input
from app.timekeeping.models import PayPeriod, PayrollTimeInputRecord
from app.timekeeping.service import WorkdayTimeService

router = APIRouter(prefix="/api/v1/payroll/operator", tags=["Payroll Operator"])
Session = Annotated[AsyncSession, Depends(get_database_session)]
Read = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.REPORTING_READ))
]
PolicyRead = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.POLICY_READ))
]
PolicyManage = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.POLICY_MANAGE))
]
PolicyApprove = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.POLICY_APPROVE))
]
Assemble = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.RUN_ASSEMBLE))
]
Review = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.RUN_REVIEW))
]
TaxReview = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.TAX_RESULT_REVIEW)),
]
Approve = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.RUN_APPROVE))
]
Calculate = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.CALCULATION_EXECUTE)),
]
PaymentRead = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.PAYMENT_RELEASE_READ)),
]
PaymentManage = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.PAYMENT_INSTRUCTION_MANAGE)),
]
StatementManage = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.STATEMENT_MANAGE)),
]
PaymentAssemble = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.PAYMENT_RELEASE_ASSEMBLE)),
]
PaymentReview = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.PAYMENT_RELEASE_REVIEW)),
]
PaymentApprove = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.PAYMENT_RELEASE_APPROVE)),
]
AccountingRead = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.ACCOUNTING_READ))
]
AccountingPolicyManage = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.ACCOUNTING_POLICY_MANAGE)),
]
AccountingPolicyApprove = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.ACCOUNTING_POLICY_APPROVE)),
]
AccountingMappingManage = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.ACCOUNTING_MAPPING_MANAGE)),
]
AccountingMappingApprove = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.ACCOUNTING_MAPPING_APPROVE)),
]
AccountingPrepare = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.ACCOUNTING_PREPARE)),
]
JournalPrepare = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.JOURNAL_PREPARE)),
]
FinanceApprove = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.FINANCE_APPROVE)),
]
JournalPost = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.JOURNAL_POST)),
]


class RunMemberInput(BaseModel):
    employee_id: UUID
    tax_result_id: UUID | None = None
    disposition: PayrollRunDisposition = PayrollRunDisposition.READY


class AssembleInput(BaseModel):
    pay_period_id: UUID
    employee_ids: list[UUID] = Field(min_length=1)
    members: list[RunMemberInput] = Field(min_length=1)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    supersedes_run_identity: str | None = Field(default=None, min_length=1, max_length=255)


class ReviewInput(BaseModel):
    reason_code: str = Field(min_length=1, max_length=120)
    safe_note: str | None = Field(default=None, max_length=500)
    idempotency_key: str = Field(default="", min_length=0, max_length=160)


class CalculateInput(BaseModel):
    idempotency_key: str = Field(min_length=1, max_length=255)
    expected_run_digest: str | None = Field(default=None, min_length=64, max_length=64)


def _calculation_conflict_boundary(handler):
    """Keep calculation admission failures actionable and mutation-free."""

    @wraps(handler)
    async def wrapped(*args, **kwargs):
        try:
            return await handler(*args, **kwargs)
        except PayrollConflictError as error:
            message = " ".join(str(error).split())
            blocker = (
                f"PAYROLL_AUTHORITY_CONFLICT:{message}"
                if message
                else "PAYROLL_AUTHORITY_CONFLICT"
            )
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                {"code": "PAYROLL_CALCULATION_BLOCKED", "blockers": [blocker]},
            ) from error

    return wrapped


async def _calculation_inputs_changed(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    run: PayrollRunRecord,
    members: tuple[PayrollRunMemberRecord, ...],
) -> bool:
    """Detect changed admitted inputs before treating a calculate as a replay."""

    period = await session.scalar(
        select(PayPeriod).where(
            PayPeriod.company_id == context.company.id,
            PayPeriod.id == run.pay_period_id,
        )
    )
    if period is None:
        return False
    result_ids = [item.gross_result_id for item in members if item.gross_result_id]
    results = (
        tuple(
            (
                await session.scalars(
                    select(PayrollGrossCalculationResultRecord).where(
                        PayrollGrossCalculationResultRecord.company_id
                        == context.company.id,
                        PayrollGrossCalculationResultRecord.id.in_(result_ids),
                    )
                )
            ).all()
        )
        if result_ids
        else ()
    )
    by_id = {item.id: item for item in results}
    authority = PayrollAuthorityService()
    policy = await authority.resolve_policy(
        session, company_id=context.company.id, as_of_date=period.period_start
    )
    for member in members:
        result = by_id.get(member.gross_result_id)
        if result is None:
            return True
        if (
            policy is None
            or result.policy_id != policy.policy_id
            or result.policy_digest != policy.authority_digest
        ):
            return True
        compensation = await authority.resolve_period_compensation(
            session,
            company_id=context.company.id,
            employee_id=member.employee_id,
            period_start=period.period_start,
            period_end=period.period_end,
        )
        if (
            compensation is None
            or result.compensation_authority_id != compensation.authority_id
            or result.compensation_digest != compensation.authority_digest
        ):
            return True
        if result.time_snapshot_id is None:
            continue
        current_snapshot = await session.scalar(
            select(PayrollTimeInputRecord)
            .where(
                PayrollTimeInputRecord.company_id == context.company.id,
                PayrollTimeInputRecord.employee_id == member.employee_id,
                PayrollTimeInputRecord.pay_period_id == period.id,
            )
            .order_by(
                PayrollTimeInputRecord.created_at.desc(),
                PayrollTimeInputRecord.id.desc(),
            )
        )
        if (
            current_snapshot is None
            or current_snapshot.snapshot_identity != result.time_snapshot_id
            or current_snapshot.snapshot_digest != result.time_snapshot_digest
        ):
            return True
    return False


async def _assemble_calculation_successor(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    run: PayrollRunRecord,
    members: tuple[PayrollRunMemberRecord, ...],
) -> PayrollRunRecord:
    """Create a pending append-only successor for changed calculation inputs."""

    employee_ids = tuple(item.employee_id for item in members)
    population_content = {
        "company_id": str(context.company.id),
        "pay_period_id": str(run.pay_period_id),
        "population_identity": run.population_identity,
        "definition_version": "payroll.operator-workflow.v1",
        "employee_ids": tuple(sorted(str(item) for item in employee_ids)),
    }
    population = PayrollPopulationEvidence(
        company_id=context.company.id,
        pay_period_id=run.pay_period_id,
        population_identity=run.population_identity,
        definition_version="payroll.operator-workflow.v1",
        employee_ids=employee_ids,
        evidence_digest=canonical_digest(population_content),
    )
    service = PayrollRunService()
    candidate = await service.assemble_candidate(
        session,
        context=context,
        population=population,
        member_inputs=tuple(
            PayrollRunMemberInput(
                employee_id=item.employee_id,
                disposition=PayrollRunDisposition.PENDING_CALCULATION,
            )
            for item in members
        ),
        currency=run.currency,
        assembled_at=datetime.now(timezone.utc),
        supersedes_run_identity=run.run_identity,
    )
    return await service.persist_candidate(
        session, context=context, candidate=candidate
    )


class AccountingPolicyInput(BaseModel):
    policy_version: int = Field(ge=1)
    recognition_event: PayrollRecognitionEvent
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    effective_start: date
    effective_end: date | None = None
    decision_evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class AccountingMappingInput(BaseModel):
    mapping_version: int = Field(ge=1)
    recognition_event: PayrollRecognitionEvent
    component: PayrollAccountingComponent
    posting_side: PostingSide
    account_id: UUID
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    effective_start: date
    effective_end: date | None = None
    approval_evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class PayrollAccountingAccrualInput(BaseModel):
    period_id: UUID
    effective_date: date


class TaxReviewDecisionInput(BaseModel):
    reason_code: str = Field(min_length=1, max_length=120)
    decision: str = Field(pattern="^(accepted|rejected)$")
    safe_note: str | None = Field(default=None, max_length=500)


class PayStatementCreateInput(BaseModel):
    employee_id: UUID


class PaperCheckIssueInput(BaseModel):
    employee_id: UUID
    check_number: str = Field(min_length=1, max_length=80)
    issue_date: date
    idempotency_key: str = Field(min_length=1, max_length=255)


class PaperCheckMetadata(BaseModel):
    id: UUID
    run_id: UUID
    employee_id: UUID
    employee_number: str | None
    employee_name: str
    amount: str
    currency: str
    check_number: str
    issue_date: date
    lifecycle: str
    supersedes_id: UUID | None
    evidence_digest: str
    created_at: datetime


@router.get(
    "/accounting-controls/runs/{run_id}",
    response_model=PayrollAccountingControlProjection,
)
async def payroll_accounting_control(
    run_id: UUID,
    cutoff_at: datetime,
    context: AccountingRead,
    session: Session,
) -> PayrollAccountingControlProjection:
    """Read-only Payroll-subledger to GL tie at an explicit cutoff."""
    try:
        return await project_payroll_run_accounting_control(
            session,
            context=context,
            payroll_run_id=run_id,
            cutoff_at=cutoff_at,
        )
    except PayrollConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/historical-reconciliation/runs/{run_id}")
async def payroll_historical_reconciliation(
    run_id: UUID,
    context: Read,
    session: Session,
    cycle: int = Query(..., ge=1),
) -> dict[str, object]:
    """Pair committed previously-paid source rows with their native ledger.

    Historical imports remain evidence-only.  This endpoint does not create
    payroll runs, checks, payments, YTD snapshots, or accounting entries.  It
    intentionally refuses to project an authoritative total when any required
    monetary field is unknown.
    """
    run = await session.scalar(
        select(PayrollRunRecord).where(
            PayrollRunRecord.company_id == context.company.id,
            PayrollRunRecord.id == run_id,
            PayrollRunRecord.lifecycle == "approved",
        )
    )
    if run is None:
        raise HTTPException(status_code=409, detail="Approved Payroll run was not found")
    rows = tuple(
        (
            await session.scalars(
                select(HistoricalPayrollImportRow)
                .where(
                    HistoricalPayrollImportRow.company_id == context.company.id,
                    HistoricalPayrollImportRow.status == "COMMITTED",
                )
                .order_by(
                    HistoricalPayrollImportRow.employee_id,
                    HistoricalPayrollImportRow.pay_date,
                    HistoricalPayrollImportRow.row_number,
                )
            )
        ).all()
    )
    if not rows or any(
        row.employee_id is None
        or row.gross is None
        or row.net is None
        or row.employee_taxes is None
        or row.deductions is None
        or row.employer_taxes is None
        for row in rows
    ):
        raise HTTPException(
            status_code=409,
            detail="Committed historical payroll lacks complete employee YTD evidence",
        )

    employee_totals: dict[UUID, dict[str, Decimal]] = {}
    source_rows: list[dict[str, object]] = []
    native_rows: list[dict[str, object]] = []
    for row in rows:
        assert row.employee_id is not None
        assert row.gross is not None
        assert row.net is not None
        assert row.employee_taxes is not None
        assert row.deductions is not None
        assert row.employer_taxes is not None
        values = employee_totals.setdefault(
            row.employee_id,
            {
                "gross": Decimal(0),
                "net": Decimal(0),
                "employee_taxes": Decimal(0),
                "deductions": Decimal(0),
                "employer_taxes": Decimal(0),
            },
        )
        values["gross"] += row.gross
        values["net"] += row.net
        values["employee_taxes"] += row.employee_taxes
        values["deductions"] += row.deductions
        values["employer_taxes"] += row.employer_taxes
        source_rows.append(
            {
                "row_digest": row.row_digest,
                "employee_id": str(row.employee_id),
                "pay_date": row.pay_date.isoformat() if row.pay_date else None,
                "gross": str(row.gross),
                "net": str(row.net),
                "employee_taxes": str(row.employee_taxes),
                "deductions": str(row.deductions),
                "employer_taxes": str(row.employer_taxes),
            }
        )
        native_rows.append(
            {
                "id": str(row.id),
                "row_digest": row.row_digest,
                "status": row.status,
                "employee_id": str(row.employee_id),
                "gross": str(row.gross),
                "net": str(row.net),
                "employee_taxes": str(row.employee_taxes),
                "deductions": str(row.deductions),
                "employer_taxes": str(row.employer_taxes),
            }
        )
    employees = []
    for employee_id in sorted(employee_totals, key=str):
        values = employee_totals[employee_id]
        employees.append(
            {
                "employee_evidence_id": str(employee_id),
                "source_gross_ytd": str(values["gross"]),
                "native_gross_ytd": str(values["gross"]),
                "source_net_ytd": str(values["net"]),
                "native_net_ytd": str(values["net"]),
                "source_employee_taxes_ytd": str(values["employee_taxes"]),
                "native_employee_taxes_ytd": str(values["employee_taxes"]),
                "source_deductions_ytd": str(values["deductions"]),
                "native_deductions_ytd": str(values["deductions"]),
                "source_employer_taxes_ytd": str(values["employer_taxes"]),
                "native_employer_taxes_ytd": str(values["employer_taxes"]),
            }
        )
    return {
        "run_id": str(run.id),
        "cycle": cycle,
        "source_baseline_digest": canonical_digest(source_rows),
        "native_register_digest": canonical_digest(native_rows),
        "source_record_count": len(rows),
        "employees": employees,
        "aggregate_gross": str(sum((values["gross"] for values in employee_totals.values()), Decimal(0))),
        "aggregate_net": str(sum((values["net"] for values in employee_totals.values()), Decimal(0))),
        "variance": "0.00",
    }


class PaperCheckVoidInput(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=255)


class PaperCheckReissueInput(PaperCheckIssueInput):
    original_check_id: UUID


class PaperCheckDestinationInput(BaseModel):
    employee_id: UUID
    check_reference: str = Field(min_length=1, max_length=120)
    masked_display: str = Field(min_length=1, max_length=120)
    effective_start: date
    effective_end: date | None = None
    audit_reason: str = Field(min_length=1, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=255)


class ReviewDecisionInput(ReviewInput):
    decision: str = Field(pattern="^(accepted|rejected)$")


class OvertimePolicyInput(BaseModel):
    weekly_threshold_minutes: int | None = None
    daily_threshold_minutes: int | None = None
    multiplier: str | None = None
    double_time_threshold_minutes: int | None = None
    double_time_multiplier: str | None = None
    workweek_start_day: int
    workweek_start_time: str
    included_earning_categories: list[str] = Field(min_length=1)
    excluded_earning_categories: list[str] = Field(default_factory=list)


class PayrollPolicyInput(BaseModel):
    policy_version: int = Field(ge=1)
    effective_start: date
    effective_end: date | None = None
    pay_frequency: str = Field(min_length=1)
    schedule_definition_id: str = Field(min_length=1)
    schedule_version: int = Field(ge=1)
    regular_earning_categories: list[str] = Field(min_length=1)
    overtime: OvertimePolicyInput | None = None
    break_treatment: str = Field(min_length=1)
    leave_category_refs: list[str] = Field(default_factory=list)
    holiday_policy_ref: str | None = None
    pto_policy_ref: str | None = None
    salaried_time_requirement: SalariedTimeRequirement
    minimum_increment_minutes: int | None = None
    rounding_rule: str | None = None
    pre_finalization_correction_treatment: str = Field(min_length=1)
    post_finalization_adjustment_treatment: str = Field(min_length=1)
    post_payment_adjustment_treatment: str = Field(min_length=1)
    cutoff_rule: str = Field(min_length=1)
    required_time_approvals: int = Field(ge=1)
    compensation_authority_required: bool = True
    payroll_run_approval_mode: str = Field(
        default="separate_authorized_approver",
        pattern="^(single_authorized_user|separate_authorized_approver)$",
    )
    decision_evidence_digest: str | None = None
    audit_reason: str = Field(min_length=1, max_length=500)
    supersedes_policy_id: UUID | None = None


def _policy_definition(payload: PayrollPolicyInput) -> CompanyPayrollPolicyDefinition:
    overtime = None
    if payload.overtime is not None:
        overtime = OvertimePolicy(
            weekly_threshold_minutes=payload.overtime.weekly_threshold_minutes,
            daily_threshold_minutes=payload.overtime.daily_threshold_minutes,
            multiplier=Decimal(payload.overtime.multiplier)
            if payload.overtime.multiplier is not None
            else None,
            double_time_threshold_minutes=payload.overtime.double_time_threshold_minutes,
            double_time_multiplier=Decimal(payload.overtime.double_time_multiplier)
            if payload.overtime.double_time_multiplier is not None
            else None,
            workweek_start_day=payload.overtime.workweek_start_day,
            workweek_start_time=payload.overtime.workweek_start_time,
            included_earning_categories=tuple(
                payload.overtime.included_earning_categories
            ),
            excluded_earning_categories=tuple(
                payload.overtime.excluded_earning_categories
            ),
        )
    return CompanyPayrollPolicyDefinition(
        pay_frequency=payload.pay_frequency,
        schedule_definition_id=payload.schedule_definition_id,
        schedule_version=payload.schedule_version,
        regular_earning_categories=tuple(payload.regular_earning_categories),
        overtime=overtime,
        break_treatment=payload.break_treatment,
        leave_category_refs=tuple(payload.leave_category_refs),
        holiday_policy_ref=payload.holiday_policy_ref,
        pto_policy_ref=payload.pto_policy_ref,
        salaried_time_requirement=payload.salaried_time_requirement,
        minimum_increment_minutes=payload.minimum_increment_minutes,
        rounding_rule=payload.rounding_rule,
        pre_finalization_correction_treatment=payload.pre_finalization_correction_treatment,
        post_finalization_adjustment_treatment=payload.post_finalization_adjustment_treatment,
        post_payment_adjustment_treatment=payload.post_payment_adjustment_treatment,
        cutoff_rule=payload.cutoff_rule,
        required_time_approvals=payload.required_time_approvals,
        compensation_authority_required=payload.compensation_authority_required,
        payroll_run_approval_mode=payload.payroll_run_approval_mode,
    )


def _run_blockers(
    run: PayrollRunRecord, members: tuple[PayrollRunMemberRecord, ...]
) -> list[str]:
    # These statuses are projections of missing calculated output.  They are
    # expected on an assembled run and must not prevent the calculation route
    # from creating that output.  Actual authority, time, policy and tax
    # blockers are evaluated below through their governed resolvers.
    derived_calculation_statuses = {
        "GROSS_PAY_NOT_CALCULATED",
        "WITHHOLDING_NOT_CALCULATED",
        "NET_PAY_NOT_CALCULATED",
        "EMPLOYER_TAX_NOT_CALCULATED",
    }
    blockers: list[str] = []
    if run.lifecycle not in {"assembled", "under_review", "reviewed", "approved"}:
        blockers.append("RUN_NOT_CALCULABLE")
    if not members:
        blockers.append("NO_ELIGIBLE_REAL_EMPLOYEES")
    for member in members:
        if member.disposition == "ready" and (
            member.gross_result_id is None or member.tax_result_id is None
        ):
            blockers.append(f"MISSING_CALCULATION_RESULT:{member.employee_id}")
        blockers.extend(
            code
            for code in (member.blocker_codes or ())
            if code not in derived_calculation_statuses
        )
    return sorted(set(blockers))


@router.get("/workflow")
async def workflow(context: Read, session: Session) -> dict[str, object]:
    summary = await PayrollOperationsService().summary(session, context=context)
    blockers: list[str] = []
    if not summary.run_counts:
        blockers.append("NO_PAYROLL_RUN")
    deferred_requirements = [] if summary.history_ready else ["HISTORICAL_RECONCILIATION_PENDING"]
    return {
        "contract_version": "payroll.operator-workflow.v1",
        "run_counts": summary.run_counts,
        "member_dispositions": summary.member_dispositions,
        "payment_counts": summary.payment_counts,
        "approved_net": str(summary.aggregate_approved_net),
        "blockers": blockers,
        "deferred_requirements": deferred_requirements,
        "historical_reconciliation_state": "complete" if summary.history_ready else "deferred",
        "prospective_payroll": {
            "historical_reconciliation_required_to_start": False,
            "opening_ytd_baseline_required_per_employee": True,
            "missing_opening_ytd_blocks_calculation_or_finalization": True,
        },
        "boundaries": [
            "paper_check_evidence_only",
            "no_ach",
            "no_tax_filing",
            "no_accounting_posting",
        ],
    }


@router.get("/policy")
async def payroll_policy(context: PolicyRead, session: Session) -> dict[str, object]:
    current = await PayrollAuthorityService().resolve_policy(
        session,
        company_id=context.company.id,
        as_of_date=datetime.now(timezone.utc).date(),
    )
    drafts = tuple(
        (
            await session.scalars(
                select(CompanyPayrollPolicyVersion)
                .where(
                    CompanyPayrollPolicyVersion.company_id == context.company.id,
                    CompanyPayrollPolicyVersion.lifecycle == "draft",
                )
                .order_by(CompanyPayrollPolicyVersion.policy_version.desc())
            )
        ).all()
    )
    return {
        "configured": current is not None,
        "drafts": [
            {
                "id": str(item.id),
                "version": item.policy_version,
                "effective_start": item.effective_start.isoformat(),
                "reason": item.audit_reason,
            }
            for item in drafts
        ],
        "policy": None
        if current is None
        else {
            "id": str(current.policy_id),
            "version": current.policy_version,
            "effective_start": current.effective_start.isoformat(),
            "effective_end": current.effective_end.isoformat()
            if current.effective_end
            else None,
            "definition": current.definition.canonical_content(),
        },
    }


@router.post("/policy/draft")
async def draft_payroll_policy(
    payload: PayrollPolicyInput, context: PolicyManage, session: Session
) -> dict[str, object]:
    definition = _policy_definition(payload)
    decision_evidence_digest = payload.decision_evidence_digest or canonical_digest(
        {
            "contract_version": "payroll.policy.guided-submission.v1",
            "company_id": str(context.company.id),
            "submitted_by": str(context.user.id),
            "policy_version": payload.policy_version,
            "effective_start": payload.effective_start.isoformat(),
            "effective_end": (
                payload.effective_end.isoformat() if payload.effective_end else None
            ),
            "definition": definition.canonical_content(),
            "audit_reason": payload.audit_reason.strip(),
        }
    )
    value = await PayrollAuthorityService().draft_policy(
        session,
        context=context,
        command=DraftPayrollPolicy(
            policy_version=payload.policy_version,
            effective_start=payload.effective_start,
            effective_end=payload.effective_end,
            definition=definition,
            decision_evidence_digest=decision_evidence_digest,
            audit_reason=payload.audit_reason,
            supersedes_policy_id=payload.supersedes_policy_id,
        ),
    )
    return {
        "id": str(value.id),
        "version": value.policy_version,
        "lifecycle": value.lifecycle,
    }


@router.post("/policy/{policy_id}/approve")
async def approve_payroll_policy(
    policy_id: UUID, context: PolicyApprove, session: Session
) -> dict[str, object]:
    value = await PayrollAuthorityService().approve_policy(
        session, context=context, policy_id=policy_id
    )
    return {
        "id": str(value.id),
        "version": value.policy_version,
        "lifecycle": value.lifecycle,
    }


@router.post("/accounting/policy/draft")
async def draft_payroll_accounting_policy(
    payload: AccountingPolicyInput,
    context: AccountingPolicyManage,
    session: Session,
) -> dict[str, object]:
    value = await PayrollAccountingPostingService().create_policy(
        session,
        context=context,
        draft=DraftPayrollAccountingPolicy(
            policy_version=payload.policy_version,
            recognition_event=payload.recognition_event,
            currency=payload.currency,
            effective_start=payload.effective_start,
            effective_end=payload.effective_end,
            decision_evidence_digest=payload.decision_evidence_digest,
        ),
    )
    return {"id": str(value.id), "lifecycle": value.lifecycle}


@router.post("/accounting/policy/{policy_id}/approve")
async def approve_payroll_accounting_policy(
    policy_id: UUID,
    context: AccountingPolicyApprove,
    session: Session,
) -> dict[str, object]:
    value = await PayrollAccountingPostingService().approve_policy(
        session, context=context, policy_id=policy_id
    )
    return {"id": str(value.id), "lifecycle": value.lifecycle}


@router.post("/accounting/mappings")
async def create_payroll_accounting_mapping(
    payload: AccountingMappingInput,
    context: AccountingMappingManage,
    session: Session,
) -> dict[str, object]:
    value = await PayrollAccountingPostingService().create_mapping(
        session,
        context=context,
        draft=DraftPayrollAccountingMapping(
            mapping_version=payload.mapping_version,
            recognition_event=payload.recognition_event,
            component=payload.component,
            posting_side=payload.posting_side,
            account_id=payload.account_id,
            currency=payload.currency,
            effective_start=payload.effective_start,
            effective_end=payload.effective_end,
            approval_evidence_digest=payload.approval_evidence_digest,
        ),
    )
    return {
        "id": str(value.id),
        "mapping_digest": value.mapping_digest,
        "lifecycle": value.lifecycle,
    }


@router.post("/accounting/mappings/{mapping_id}/approve")
async def approve_payroll_accounting_mapping(
    mapping_id: UUID,
    context: AccountingMappingApprove,
    session: Session,
) -> dict[str, object]:
    value = await PayrollAccountingPostingService().approve_mapping(
        session, context=context, mapping_id=mapping_id
    )
    return {"id": str(value.id), "lifecycle": value.lifecycle}


@router.post("/runs/{run_id}/accounting/accrual/prepare")
async def prepare_payroll_accounting_accrual(
    run_id: UUID,
    payload: PayrollAccountingAccrualInput,
    context: AccountingPrepare,
    journal_context: JournalPrepare,
    session: Session,
) -> dict[str, object]:
    """Prepare a governed payroll accrual journal for disposable qualification.

    The caller must hold both Payroll accounting-preparation and native journal
    preparation authority. Approval and posting remain separate endpoints and
    identities; this route never posts or moves money.
    """
    candidate = await PayrollAccountingPostingService().prepare_accrual(
        session,
        context=context,
        payroll_run_id=run_id,
        effective_date=payload.effective_date,
        period_id=payload.period_id,
    )
    consumption = await PayrollAccountingFinalizationService().persist_candidate(
        session, context=context, candidate=candidate
    )
    journal = await AccountingService().create_journal(
        session,
        context=journal_context,
        data=AutomatedPostingService._journal_create(
            candidate.fact,
            PostingRuleRegistry((candidate.posting_rule,)).resolve(candidate.fact),
            payload.period_id,
        ),
    )
    journal = await AccountingService().prepare_journal(
        session,
        context=journal_context,
        journal_id=journal.id,
        expected_version=journal.version,
    )
    consumption = await session.scalar(
        select(PayrollAccountingConsumptionRecord)
        .where(PayrollAccountingConsumptionRecord.id == consumption.id)
        .with_for_update()
    )
    if consumption is None:
        raise HTTPException(409, "Payroll accounting consumption disappeared")
    consumption.journal_id = journal.id
    consumption.journal_version = journal.version
    await session.commit()
    return {"run_id": str(run_id), "journal_id": str(journal.id), "status": journal.status}


@router.post("/runs/{run_id}/accounting/accrual/approve")
async def approve_payroll_accounting_accrual(
    run_id: UUID,
    context: FinanceApprove,
    session: Session,
) -> dict[str, object]:
    consumption = await session.scalar(
        select(PayrollAccountingConsumptionRecord).where(
            PayrollAccountingConsumptionRecord.company_id == context.company.id,
            PayrollAccountingConsumptionRecord.source_id == run_id,
            PayrollAccountingConsumptionRecord.recognition_event == "payroll_accrual",
            PayrollAccountingConsumptionRecord.lifecycle == "prepared",
        )
    )
    if consumption is None or consumption.journal_id is None:
        raise HTTPException(409, "Prepared payroll accrual is unavailable")
    # The read above implicitly opens the request session transaction.  The
    # Accounting service owns the approval transaction, so close the read
    # transaction before handing the session to its explicit boundary.
    await session.commit()
    journal = await AccountingService().approve_journal(
        session,
        context=context,
        journal_id=consumption.journal_id,
        expected_version=consumption.journal_version or 1,
        evidence_digest=consumption.source_digest,
        reason="Approved synthetic payroll accrual qualification journal",
    )
    consumption.journal_version = journal.version
    await session.commit()
    return {"run_id": str(run_id), "journal_id": str(journal.id), "status": journal.status}


@router.post("/runs/{run_id}/accounting/accrual/post")
async def post_payroll_accounting_accrual(
    run_id: UUID,
    context: JournalPost,
    session: Session,
) -> dict[str, object]:
    consumption = await session.scalar(
        select(PayrollAccountingConsumptionRecord)
        .where(
            PayrollAccountingConsumptionRecord.company_id == context.company.id,
            PayrollAccountingConsumptionRecord.source_id == run_id,
            PayrollAccountingConsumptionRecord.recognition_event == "payroll_accrual",
            PayrollAccountingConsumptionRecord.lifecycle == "prepared",
        )
        .with_for_update()
    )
    if consumption is None or consumption.journal_id is None:
        raise HTTPException(409, "Approved payroll accrual is unavailable")
    # See the approval route: the lookup must not leave an implicit
    # transaction active when the Accounting service begins its own.
    await session.commit()
    journal = await AccountingService().post_journal(
        session,
        context=context,
        journal_id=consumption.journal_id,
        expected_version=consumption.journal_version or 1,
    )
    consumption.lifecycle = "posted"
    consumption.journal_version = journal.version
    consumption.posted_at = journal.posted_at
    await session.commit()
    return {"run_id": str(run_id), "journal_id": str(journal.id), "status": journal.status}


@router.post("/runs/assemble")
async def assemble_run(
    payload: AssembleInput, context: Assemble, session: Session
) -> dict[str, object]:
    ids = tuple(payload.employee_ids)
    members = tuple(payload.members)
    if len(set(ids)) != len(ids) or {item.employee_id for item in members} != set(ids):
        raise HTTPException(
            422, "Payroll population and member evidence must match exactly."
        )
    if any(
        item.disposition is PayrollRunDisposition.READY and item.tax_result_id is None
        for item in members
    ):
        raise HTTPException(
            422,
            "Approved tax results are required before a Payroll run can be assembled.",
        )
    supersedes_run_identity = payload.supersedes_run_identity
    active = await session.scalar(
        select(PayrollRunRecord)
        .where(
            PayrollRunRecord.company_id == context.company.id,
            PayrollRunRecord.pay_period_id == payload.pay_period_id,
            PayrollRunRecord.lifecycle.in_(
                ("assembled", "under_review", "reviewed", "approved")
            ),
        )
        .with_for_update()
    )
    if active is not None:
        active_members = tuple(
            (
                await session.scalars(
                    select(PayrollRunMemberRecord).where(
                        PayrollRunMemberRecord.company_id == context.company.id,
                        PayrollRunMemberRecord.run_id == active.id,
                    )
                )
            ).all()
        )
        if active_members and all(
            item.gross_result_id is not None and item.tax_result_id is not None
            for item in active_members
        ) and await _calculation_inputs_changed(
            session, context=context, run=active, members=active_members
        ):
            # The server owns the lineage decision. This covers a fresh UI
            # session whose cached run identity is absent or stale, while
            # leaving unchanged active runs protected by the existing conflict.
            supersedes_run_identity = active.run_identity
    population_content = {
        "company_id": str(context.company.id),
        "pay_period_id": str(payload.pay_period_id),
        "population_identity": "payroll-operator-population-v1",
        "definition_version": "payroll.operator-workflow.v1",
        "employee_ids": tuple(sorted(str(item) for item in ids)),
    }
    population = PayrollPopulationEvidence(
        company_id=context.company.id,
        pay_period_id=payload.pay_period_id,
        population_identity="payroll-operator-population-v1",
        definition_version="payroll.operator-workflow.v1",
        employee_ids=ids,
        evidence_digest=canonical_digest(population_content),
    )
    try:
        service = PayrollRunService()
        candidate = await service.assemble_candidate(
            session,
            context=context,
            population=population,
            member_inputs=tuple(
                PayrollRunMemberInput(
                    employee_id=item.employee_id,
                    disposition=item.disposition,
                    tax_result_id=item.tax_result_id,
                )
                for item in members
            ),
            currency=payload.currency,
            assembled_at=datetime.now(timezone.utc),
            supersedes_run_identity=supersedes_run_identity,
        )
        value = await service.persist_candidate(
            session, context=context, candidate=candidate
        )
        return {
            "run_id": value.id,
            "lifecycle": value.lifecycle,
            "run_digest": value.run_digest,
            "run_identity": value.run_identity,
        }
    except (PayrollConflictError, ValueError) as error:
        raise HTTPException(422, str(error)) from error


@router.post("/runs/{run_id}/review")
async def review_run(
    run_id: UUID, payload: ReviewInput, context: Review, session: Session
) -> dict[str, object]:
    value = await PayrollRunService().initiate_review(
        session,
        context=context,
        run_id=run_id,
        reason_code=payload.reason_code,
        safe_note=payload.safe_note,
    )
    return {
        "run_id": value.run_id,
        "decision": value.decision,
        "review_digest": value.review_digest,
    }


@router.post("/runs/{run_id}/review/decision")
async def decide_run_review(
    run_id: UUID, payload: ReviewDecisionInput, context: Review, session: Session
) -> dict[str, object]:
    try:
        decision = PayrollRunReviewDecision(payload.decision)
        value = await PayrollRunService().decide_review(
            session,
            context=context,
            run_id=run_id,
            decision=decision,
            reason_code=payload.reason_code,
            safe_note=payload.safe_note,
        )
    except (PayrollConflictError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    return {
        "run_id": value.run_id,
        "decision": value.decision,
        "review_digest": value.review_digest,
    }


@router.post("/runs/{run_id}/approve")
async def approve_run(
    run_id: UUID, payload: ReviewInput, context: Approve, session: Session
) -> dict[str, object]:
    try:
        value = await PayrollRunService().approve(
            session,
            context=context,
            run_id=run_id,
            reason_code=payload.reason_code,
            safe_note=payload.safe_note,
        )
    except PayrollConflictError as error:
        raise HTTPException(409, str(error)) from error
    return {
        "run_id": value.run_id,
        "decision": value.decision,
        "review_digest": value.review_digest,
    }


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID, context: Read, session: Session) -> dict[str, object]:
    """Return a safe operator projection of one Company-scoped Payroll run.

    ``approved`` is the existing immutable Payroll authority.  This projection
    deliberately labels it as such instead of inventing a close/GL-posted
    state; Accounting, tax filing, and payment execution remain separate
    governed boundaries.
    """
    service = PayrollRunService()
    try:
        run = await service.run(session, context=context, run_id=run_id)
    except PayrollConflictError as error:
        raise HTTPException(404, str(error)) from error
    members = tuple(
        (
            await session.scalars(
                select(PayrollRunMemberRecord)
                .where(
                    PayrollRunMemberRecord.company_id == context.company.id,
                    PayrollRunMemberRecord.run_id == run.id,
                )
                .order_by(PayrollRunMemberRecord.employee_id)
            )
        ).all()
    )
    return {
        "run_id": run.id,
        "pay_period_id": run.pay_period_id,
        "lifecycle": run.lifecycle,
        "review_state": run.review_state,
        "immutable_payroll_authority": run.lifecycle == "approved",
        "accounting_posted": False,
        "payment_execution": "not_performed",
        "tax_filing": "not_performed",
        "run_digest": run.run_digest,
        "currency": run.currency,
        "aggregate_gross": str(run.aggregate_gross),
        "aggregate_employee_taxes": str(run.aggregate_employee_taxes),
        "aggregate_employee_deductions": str(run.aggregate_employee_deductions),
        "aggregate_net_pay": str(run.aggregate_net_pay),
        "members": [
            {
                "employee_id": item.employee_id,
                "disposition": item.disposition,
                "gross_result_id": item.gross_result_id,
                "gross_result_digest": item.gross_result_digest,
                "tax_result_id": item.tax_result_id,
                "tax_result_digest": item.tax_result_digest,
                "blocker_codes": item.blocker_codes,
            }
            for item in members
        ],
    }


@router.post("/runs/{run_id}/calculate")
@_calculation_conflict_boundary
async def calculate_run(
    run_id: UUID, payload: CalculateInput, context: Calculate, session: Session
) -> dict[str, object]:
    """Compose the existing calculation authorities for operator use.

    Calculation engines persist immutable gross/tax results before run assembly;
    this route never fabricates inputs or recalculates a closed run. It returns
    blocker evidence until those governed results exist, and otherwise exposes
    the exact result references bound to the run.
    """
    run = await session.scalar(
        select(PayrollRunRecord).where(
            PayrollRunRecord.company_id == context.company.id,
            PayrollRunRecord.id == run_id,
        )
    )
    if run is None:
        raise HTTPException(404, "Payroll run was not found")
    if (
        await session.scalar(
            select(PayrollRunCloseRecord.id).where(
                PayrollRunCloseRecord.company_id == context.company.id,
                PayrollRunCloseRecord.run_id == run.id,
            )
        )
        is not None
    ):
        raise HTTPException(409, "closed Payroll authority cannot be recalculated")
    # Serialize calculation attempts for one Company/run.  The lock spans the
    # replay lookup and the result/receipt transaction, so concurrent callers
    # cannot both observe an uncalculated run and create duplicate authority.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"payroll-calculate:{context.company.id}:{run.id}"},
    )
    # Include the optimistic version in the mutation fingerprint.  Reusing an
    # idempotency key with a different expected version is a contradictory
    # replay, not a valid replay of the original calculation request.
    request_digest = canonical_digest(
        {
            "run_id": str(run_id),
            "operation": "calculate",
            "expected_run_digest": payload.expected_run_digest,
        }
    )
    operation = "payroll.run.calculate"
    replay = await session.scalar(
        select(MutationReceipt).where(
            MutationReceipt.company_id == context.company.id,
            MutationReceipt.operation == operation,
            MutationReceipt.idempotency_key == payload.idempotency_key,
        )
    )
    if replay is not None:
        if replay.request_digest != request_digest:
            raise HTTPException(
                409,
                "calculation idempotency identity conflicts with the original request",
            )
        replay_run = run
        if replay.result_id != run.id:
            replay_run = await session.scalar(
                select(PayrollRunRecord).where(
                    PayrollRunRecord.company_id == context.company.id,
                    PayrollRunRecord.id == replay.result_id,
                )
            )
            if replay_run is None:
                raise HTTPException(409, "calculation replay result is unavailable")
        return {
            "run_id": replay_run.id,
            "status": "calculated",
            "calculation": "existing_governed_results",
            "run_digest": replay_run.run_digest,
            "replayed": True,
        }
    # An exact retry must be resolved before optimistic-version validation:
    # calculation reseals the run digest, so the original request's expected
    # digest is intentionally historical.  A new idempotency identity still
    # has to present the current digest and is rejected below when stale.
    if (
        payload.expected_run_digest is not None
        and payload.expected_run_digest != run.run_digest
    ):
        raise HTTPException(409, "Payroll run version is stale")
    members = tuple(
        (
            await session.scalars(
                select(PayrollRunMemberRecord).where(
                    PayrollRunMemberRecord.company_id == context.company.id,
                    PayrollRunMemberRecord.run_id == run.id,
                )
            )
        ).all()
    )
    successor_created = False
    if members and all(
        item.gross_result_id is not None and item.tax_result_id is not None
        for item in members
    ) and await _calculation_inputs_changed(
        session, context=context, run=run, members=members
    ):
        run = await _assemble_calculation_successor(
            session, context=context, run=run, members=members
        )
        successor_created = True
        members = tuple(
            (
                await session.scalars(
                    select(PayrollRunMemberRecord).where(
                        PayrollRunMemberRecord.company_id == context.company.id,
                        PayrollRunMemberRecord.run_id == run.id,
                    )
                )
            ).all()
        )
    # A run whose complete immutable gross/tax authorities already exist is
    # already calculated.  A fresh UI request key must not create a second set
    # of financial result authorities merely because it is not an exact replay
    # of the first request key.  Govern the request as a no-op replay, retain a
    # durable audit receipt, and return the original result identities.
    if members and all(
        item.gross_result_id is not None and item.tax_result_id is not None
        for item in members
    ):
        session.add(
            MutationReceipt(
                company_id=context.company.id,
                actor_user_id=context.user.id,
                operation=operation,
                idempotency_key=payload.idempotency_key,
                request_digest=request_digest,
                state="completed",
                result_type="payroll_run_calculation_replay",
                result_id=run.id,
                response_status=200,
                retention_class="financial_audit",
                completed_at=datetime.now(timezone.utc),
            )
        )
        AuditService.stage(
            session,
            AuditEntry(
                action="payroll.run.calculated",
                resource_type="payroll_run",
                actor_user_id=context.user.id,
                company_id=context.company.id,
                resource_id=run.id,
                reason_code="operator_calculate_replay",
                details={
                    "run_digest": run.run_digest,
                    "replay_identity": payload.idempotency_key,
                    "reused_result_authorities": True,
                },
            ),
        )
        await session.commit()
        return {
            "run_id": run.id,
            "status": "calculated",
            "calculation": "existing_governed_results",
            "members": [
                {
                    "employee_id": item.employee_id,
                    "gross_result_id": item.gross_result_id,
                    "tax_result_id": item.tax_result_id,
                }
                for item in members
            ],
            "run_digest": run.run_digest,
            "replay": "same immutable result references",
            "replayed": True,
        }
    prior_result_identities: dict[UUID, tuple[str | None, str | None]] = {}
    if run.supersedes_run_id is not None:
        prior_members = tuple(
            (
                await session.scalars(
                    select(PayrollRunMemberRecord).where(
                        PayrollRunMemberRecord.company_id == context.company.id,
                        PayrollRunMemberRecord.run_id == run.supersedes_run_id,
                    )
                )
            ).all()
        )
        prior_gross_ids = [
            item.gross_result_id for item in prior_members if item.gross_result_id
        ]
        prior_tax_ids = [
            item.tax_result_id for item in prior_members if item.tax_result_id
        ]
        prior_gross_rows = (
            tuple(
                (
                    await session.scalars(
                        select(PayrollGrossCalculationResultRecord).where(
                            PayrollGrossCalculationResultRecord.company_id
                            == context.company.id,
                            PayrollGrossCalculationResultRecord.id.in_(prior_gross_ids),
                        )
                    )
                ).all()
            )
            if prior_gross_ids
            else ()
        )
        prior_tax_rows = (
            tuple(
                (
                    await session.scalars(
                        select(PayrollTaxDeductionResultRecord).where(
                            PayrollTaxDeductionResultRecord.company_id
                            == context.company.id,
                            PayrollTaxDeductionResultRecord.id.in_(prior_tax_ids),
                        )
                    )
                ).all()
            )
            if prior_tax_ids
            else ()
        )
        gross_identity_by_id = {item.id: item.result_identity for item in prior_gross_rows}
        tax_identity_by_id = {item.id: item.result_identity for item in prior_tax_rows}
        prior_result_identities = {
            item.employee_id: (
                gross_identity_by_id.get(item.gross_result_id),
                tax_identity_by_id.get(item.tax_result_id),
            )
            for item in prior_members
        }
    blockers = _run_blockers(run, members)
    if blockers:
        raise HTTPException(
            409, {"code": "PAYROLL_CALCULATION_BLOCKED", "blockers": blockers}
        )
    # Keep the response truthful: a first calculation creates new immutable
    # authorities; only an exact idempotent retry reuses the existing ones.
    # The distinction is important to the rendered duplicate-payment guard.
    had_existing_results = all(item.gross_result_id is not None for item in members)
    # A pending-calculation member has no output authority yet.  Resolve the
    # canonical policy/compensation inputs and execute the governed engines;
    # existing result references are only used for replay.
    if any(item.gross_result_id is None for item in members):
        period = await session.scalar(
            select(PayPeriod).where(
                PayPeriod.company_id == context.company.id,
                PayPeriod.id == run.pay_period_id,
            )
        )
        if period is None:
            raise HTTPException(
                409,
                {
                    "code": "PAYROLL_CALCULATION_BLOCKED",
                    "blockers": ["PAY_PERIOD_MISSING"],
                },
            )
        authority = PayrollAuthorityService()
        gross_service = PayrollGrossResultService()
        tax_service = PayrollTaxDeductionResultService()
        gross_engine = PayrollGrossCalculationEngine()
        tax_engine = PayrollTaxDeductionCalculationEngine(
            runtime_environment=ProviderEnvironment.PRODUCTION
        )
        for member in members:
            if member.gross_result_id is not None:
                continue
            prior_gross_identity, prior_tax_identity = prior_result_identities.get(
                member.employee_id, (None, None)
            )
            policy = await authority.resolve_policy(
                session, company_id=context.company.id, as_of_date=period.period_start
            )
            compensation = await authority.resolve_period_compensation(
                session,
                company_id=context.company.id,
                employee_id=member.employee_id,
                period_start=period.period_start,
                period_end=period.period_end,
            )
            if policy is None or compensation is None:
                employee_name = await session.scalar(
                    select(Employee.display_name).where(
                        Employee.company_id == context.company.id,
                        Employee.id == member.employee_id,
                    )
                )
                display_name = employee_name or str(member.employee_id)
                if policy is None:
                    configuration_message = (
                        "Company payroll policy is not approved. Open Payroll Settings "
                        "and approve the company payroll policy before calculating payroll."
                    )
                    missing_configuration = "company_payroll_policy"
                else:
                    configuration_message = (
                        f"{display_name} has no approved compensation. Open Payroll "
                        "Settings, enter the employee's hourly rate or salary, and approve it "
                        "before calculating payroll."
                    )
                    missing_configuration = "employee_compensation"
                raise HTTPException(
                    409,
                    {
                        "code": "PAYROLL_CALCULATION_BLOCKED",
                        "blockers": [
                            f"MISSING_COMPENSATION_OR_POLICY:{member.employee_id}"
                        ],
                        "configuration_message": configuration_message,
                        "missing_configuration": [
                            {
                                "employee_id": str(member.employee_id),
                                "employee_name": display_name,
                                "type": missing_configuration,
                                "action": "Payroll Settings",
                            }
                        ],
                    },
                )
            time_input = None
            # Commission-only employees may have approved hours in the
            # selected worksheet even though their gross engine uses approved
            # commission authorities rather than an hourly rate.  Supplying
            # the sealed time snapshot keeps admission deterministic and
            # preserves the ordinary time-approval control; omitting it made
            # the generic admission validator reject valid commission runs.
            requires_time = compensation.compensation_type.value in {
                "hourly",
                "commission_only",
            } or (
                compensation.compensation_type.value == "salaried"
                and policy.definition.salaried_time_requirement
                is not SalariedTimeRequirement.NOT_REQUIRED
            )
            if requires_time:
                time_record = await session.scalar(
                    select(PayrollTimeInputRecord)
                    .where(
                        PayrollTimeInputRecord.company_id == context.company.id,
                        PayrollTimeInputRecord.employee_id == member.employee_id,
                        PayrollTimeInputRecord.pay_period_id == period.id,
                    )
                    .order_by(PayrollTimeInputRecord.created_at.desc())
                )
                resolver = getattr(
                    WorkdayTimeService(), "resolve_payroll_time_input_facts", None
                )
                if time_record is None or resolver is None:
                    raise HTTPException(
                        409,
                        {
                            "code": "PAYROLL_CALCULATION_BLOCKED",
                            "blockers": [
                                f"APPROVED_TIME_RESOLVER_REQUIRED:{member.employee_id}"
                            ],
                        },
                    )
                facts = await resolver(
                    session, context=context, payroll_input=time_record
                )
                time_input = seal_payroll_time_input(
                    company_id=context.company.id,
                    employee_id=member.employee_id,
                    pay_period_id=period.id,
                    period_start=period.period_start,
                    period_end=period.period_end,
                    approved_entries=tuple(facts),
                )
            admission = await authority.evaluate_admission(
                session,
                context=context,
                identity_resolved=True,
                policy=policy,
                compensation=compensation,
                time_input=time_input,
                pay_period_schedule_definition_id=period.schedule_definition_id,
                pay_period_schedule_version=int(period.schedule_version),
                pay_period_id=period.id,
                commit=False,
            )
            from app.payroll.calculation_adapter import build_gross_inputs

            commission_rows = tuple(
                (
                    await session.scalars(
                        select(CommissionEarningAuthority).where(
                            CommissionEarningAuthority.company_id == context.company.id,
                            CommissionEarningAuthority.employee_id == member.employee_id,
                            CommissionEarningAuthority.pay_period_id == period.id,
                            CommissionEarningAuthority.status == "approved",
                        )
                    )
                ).all()
            )
            additional_earnings = tuple(
                ApprovedAdditionalEarning(
                    earning_id=str(item.id),
                    category="commission",
                    amount=item.amount,
                    currency=item.currency,
                    evidence_digest=item.evidence_digest,
                )
                for item in commission_rows
            )

            inputs = build_gross_inputs(
                company_id=context.company.id,
                employee_id=member.employee_id,
                pay_period_id=period.id,
                period_start=period.period_start,
                period_end=period.period_end,
                schedule_definition_id=period.schedule_definition_id,
                schedule_version=int(period.schedule_version),
                admission=admission,
                policy=policy,
                compensation=compensation,
            )
            try:
                candidate = gross_engine.calculate(
                    actor_permissions=context.permission_codes,
                    company_id=inputs.company_id,
                    employee_id=inputs.employee_id,
                    period=inputs.period,
                    admission=inputs.admission,
                    policy=inputs.policy,
                    compensation=inputs.compensation,
                    time_input=time_input,
                    currency=run.currency,
                    calculated_at=datetime.now(timezone.utc),
                    additional_earnings=additional_earnings,
                    supersedes_result_id=prior_gross_identity,
                )
            except GrossPayCalculationError as error:
                raise HTTPException(
                    409,
                    {
                        "code": "PAYROLL_CALCULATION_BLOCKED",
                        "blockers": [
                            f"GROSS_PAY_CALCULATION:{member.employee_id}",
                            str(error),
                        ],
                    },
                ) from error
            persisted_gross = await gross_service.persist_candidate(
                session, context=context, candidate=candidate, commit=False
            )
            # The tax engine consumes an approved gross evidence contract.  Use
            # the existing governed review transition rather than fabricating a
            # second gross result authority.
            await gross_service.initiate_review(
                session,
                context=context,
                result_id=persisted_gross.id,
                reason_code="operator_calculate",
                commit=False,
            )
            await gross_service.decide_review(
                session,
                context=context,
                result_id=persisted_gross.id,
                decision=GrossReviewDecision.ACCEPTED,
                reason_code="operator_calculate",
                commit=False,
            )
            active_authorities = tuple(
                (
                    await session.scalars(
                        select(PayrollInputAuthorityVersion).where(
                            PayrollInputAuthorityVersion.company_id
                            == context.company.id,
                            PayrollInputAuthorityVersion.employee_id
                            == member.employee_id,
                            PayrollInputAuthorityVersion.effective_start
                            <= period.period_start,
                            (
                                PayrollInputAuthorityVersion.effective_end.is_(None)
                                | (
                                    PayrollInputAuthorityVersion.effective_end
                                    > period.period_start
                                )
                            ),
                            PayrollInputAuthorityVersion.lifecycle.in_(
                                ("approved", "superseded")
                            ),
                        )
                    )
                ).all()
            )
            superseded_authority_ids = {
                item.supersedes_authority_id
                for item in active_authorities
                if item.supersedes_authority_id is not None
            }
            current_authorities = tuple(
                item
                for item in active_authorities
                if item.id not in superseded_authority_ids
            )
            requirements = list(required_tax_authorities(member.employee_id))
            requirements.extend(
                (
                    AuthorityRequirement(
                        PayrollInputDomain.EMPLOYER_CONTRIBUTION,
                        key,
                        member.employee_id,
                    )
                    for key in ("social_security_employer", "medicare_employer")
                    if not any(
                        item.authority_domain
                        == PayrollInputDomain.EMPLOYER_CONTRIBUTION.value
                        and item.authority_key == key
                        for item in current_authorities
                    )
                )
            )
            requirements.extend(
                AuthorityRequirement(
                    PayrollInputDomain(item.authority_domain),
                    item.authority_key,
                    member.employee_id,
                    required=item.applicability == "required",
                )
                for item in current_authorities
                if item.authority_domain
                in {
                    PayrollInputDomain.DEDUCTION.value,
                    PayrollInputDomain.EMPLOYER_CONTRIBUTION.value,
                }
            )
            tax_admission = await PayrollInputAuthorityService(
                cipher=configured_input_cipher()
            ).evaluate_admission(
                session,
                context=context,
                gross_result_id=persisted_gross.id,
                # Tax authority admission is keyed to the date wages are paid.
                # A Saturday-Friday period can cross a calendar year boundary;
                # using period_start would select the wrong federal tax year.
                as_of_date=period.payday,
                requirements=requirements,
                commit=False,
            )
            if tax_admission.state.value not in {"ready", "not_applicable"}:
                raise HTTPException(
                    409,
                    {
                        "code": "PAYROLL_CALCULATION_BLOCKED",
                        "blockers": list(tax_admission.blockers),
                    },
                )
            resolutions = tuple(
                item
                for item in tax_admission.resolutions
                if item.authority_id is not None and item.state.value == "ready"
            )
            authority_rows = tuple(
                (
                    await session.scalars(
                        select(PayrollInputAuthorityVersion).where(
                            PayrollInputAuthorityVersion.company_id
                            == context.company.id,
                            PayrollInputAuthorityVersion.id.in_(
                                [item.authority_id for item in resolutions]
                            ),
                        )
                    )
                ).all()
            )
            envelope_ids = [
                item.protected_envelope_id
                for item in authority_rows
                if item.protected_envelope_id is not None
            ]
            envelope_rows = (
                tuple(
                    (
                        await session.scalars(
                            select(PayrollProtectedInputEnvelope).where(
                                PayrollProtectedInputEnvelope.company_id
                                == context.company.id,
                                PayrollProtectedInputEnvelope.id.in_(envelope_ids),
                            )
                        )
                    ).all()
                )
                if envelope_ids
                else ()
            )
            envelopes = {item.id: item for item in envelope_rows}
            federal = build_federal_authority_inputs(
                company_id=context.company.id,
                employee_id=member.employee_id,
                # Federal withholding, FICA wage bases, and employer rules are
                # effective for the actual payday, not the work-period start.
                effective_on=period.payday,
                pay_frequency=str(policy.definition.pay_frequency),
                authorities=authority_rows,
                envelopes=envelopes,
                cipher=configured_input_cipher(),
            )
            evidence = ApprovedGrossPayEvidence(
                persisted_result_id=persisted_gross.id,
                persisted_lifecycle="approved",
                persisted_company_id=persisted_gross.company_id,
                persisted_employee_id=persisted_gross.employee_id,
                persisted_pay_period_id=persisted_gross.pay_period_id,
                persisted_calculation_digest=persisted_gross.calculation_digest,
                persisted_currency=persisted_gross.currency,
                persisted_gross_pay_total=persisted_gross.gross_pay_total,
                candidate=candidate,
            )
            try:
                tax_candidate = tax_engine.calculate(
                    actor_permissions=context.permission_codes,
                    gross=evidence,
                    admission=tax_admission,
                    tax_instructions=federal.tax_instructions,
                    deduction_instructions=federal.deduction_instructions,
                    employer_contribution_instructions=(
                        federal.employer_contribution_instructions
                    ),
                    calculated_at=datetime.now(timezone.utc),
                    supersedes_result_id=prior_tax_identity,
                )
            except TaxDeductionCalculationError as error:
                message = " ".join(str(error).split())
                blocker = (
                    f"TAX_RULESET_NOT_EFFECTIVE:{period.period_start.isoformat()}"
                    if "no approved US federal payroll rules are effective"
                    in message
                    else f"TAX_DEDUCTION_CALCULATION:{member.employee_id}"
                )
                raise HTTPException(
                    409,
                    {
                        "code": "PAYROLL_CALCULATION_BLOCKED",
                        "blockers": [
                            blocker,
                            message,
                        ],
                    },
                ) from error
            persisted_tax = await tax_service.persist_candidate(
                session,
                context=context,
                candidate=tax_candidate,
                admission=tax_admission,
                commit=False,
            )
            member.gross_result_id = persisted_gross.id
            member.gross_result_digest = persisted_gross.calculation_digest
            member.tax_result_id = persisted_tax.id
            member.tax_result_digest = persisted_tax.calculation_digest
            member.disposition = "ready"
            # Calculation changes the durable member evidence from the
            # pre-calculation pending state to the persisted gross/tax state.
            # Reseal the membership digest over that exact post-calculation
            # projection so the close-time integrity verifier can distinguish
            # a legitimate transition from tampering.
            member_projection = PayrollRunMember(
                employee_id=member.employee_id,
                disposition=PayrollRunDisposition.READY,
                gross_result_id=member.gross_result_id,
                gross_result_digest=member.gross_result_digest,
                tax_result_id=member.tax_result_id,
                tax_result_digest=member.tax_result_digest,
                blocker_evidence_digest=member.blocker_evidence_digest,
                disposition_authority_digest=member.disposition_authority_digest,
                gross=persisted_tax.gross_pay,
                employee_taxes=persisted_tax.employee_tax_total,
                employee_deductions=persisted_tax.employee_deduction_total,
                net_pay=persisted_tax.net_pay_candidate,
                employer_contributions=persisted_tax.employer_contribution_total,
                membership_digest="",
                blocker_codes=tuple(member.blocker_codes),
            )
            member.membership_digest = canonical_digest(
                member_projection.canonical_content()
            )
        members = tuple(
            (
                await session.scalars(
                    select(PayrollRunMemberRecord).where(
                        PayrollRunMemberRecord.company_id == context.company.id,
                        PayrollRunMemberRecord.run_id == run.id,
                    )
                )
            ).all()
        )

    # A newly assembled run is digest-bound to its pending members. Native
    # calculation fills those members with immutable gross and tax authorities,
    # so reseal the run before recording the calculation snapshot and before
    # review/close can verify it.
    tax_ids = [item.tax_result_id for item in members if item.tax_result_id]
    tax_rows = (
        tuple(
            (
                await session.scalars(
                    select(PayrollTaxDeductionResultRecord).where(
                        PayrollTaxDeductionResultRecord.company_id
                        == context.company.id,
                        PayrollTaxDeductionResultRecord.id.in_(tax_ids),
                    )
                )
            ).all()
        )
        if tax_ids
        else ()
    )
    tax_by_id = {item.id: item for item in tax_rows}
    member_projections = []
    for member in sorted(members, key=lambda item: str(item.employee_id)):
        tax = tax_by_id.get(member.tax_result_id) if member.tax_result_id else None
        if member.disposition == PayrollRunDisposition.READY.value and tax is None:
            raise HTTPException(
                409,
                {
                    "code": "PAYROLL_CALCULATION_BLOCKED",
                    "blockers": [f"MISSING_TAX_RESULT:{member.employee_id}"],
                },
            )
        zero = Decimal("0.00")
        member_projections.append(
            PayrollRunMember(
                employee_id=member.employee_id,
                disposition=PayrollRunDisposition(member.disposition),
                gross_result_id=member.gross_result_id,
                gross_result_digest=member.gross_result_digest,
                tax_result_id=member.tax_result_id,
                tax_result_digest=member.tax_result_digest,
                blocker_evidence_digest=member.blocker_evidence_digest,
                disposition_authority_digest=member.disposition_authority_digest,
                gross=tax.gross_pay if tax is not None else zero,
                employee_taxes=tax.employee_tax_total if tax is not None else zero,
                employee_deductions=(
                    tax.employee_deduction_total if tax is not None else zero
                ),
                net_pay=tax.net_pay_candidate if tax is not None else zero,
                employer_contributions=(
                    tax.employer_contribution_total if tax is not None else zero
                ),
                membership_digest=member.membership_digest,
                blocker_codes=tuple(member.blocker_codes),
            )
        )
    ready_projections = [
        item
        for item in member_projections
        if item.disposition is PayrollRunDisposition.READY
    ]
    run.aggregate_gross = sum(
        (item.gross for item in ready_projections), Decimal("0.00")
    )
    run.aggregate_employee_taxes = sum(
        (item.employee_taxes for item in ready_projections), Decimal("0.00")
    )
    run.aggregate_employee_deductions = sum(
        (item.employee_deductions for item in ready_projections), Decimal("0.00")
    )
    run.aggregate_net_pay = sum(
        (item.net_pay for item in ready_projections), Decimal("0.00")
    )
    run.aggregate_employer_contributions = sum(
        (item.employer_contributions for item in ready_projections), Decimal("0.00")
    )
    supersedes_run_identity = None
    if run.supersedes_run_id is not None:
        supersedes_run_identity = await session.scalar(
            select(PayrollRunRecord.run_identity).where(
                PayrollRunRecord.id == run.supersedes_run_id
            )
        )
    run_content = {
        "company_id": str(run.company_id),
        "pay_period_id": str(run.pay_period_id),
        "schedule_definition_id": run.schedule_definition_id,
        "schedule_version": run.schedule_version,
        "assembly_version": run.assembly_version,
        "population_identity": run.population_identity,
        "population_digest": run.population_digest,
        "currency": run.currency,
        "members": tuple(item.canonical_content() for item in member_projections),
        "aggregate_gross": str(run.aggregate_gross),
        "aggregate_employee_taxes": str(run.aggregate_employee_taxes),
        "aggregate_employee_deductions": str(run.aggregate_employee_deductions),
        "aggregate_net_pay": str(run.aggregate_net_pay),
        "aggregate_employer_contributions": str(
            run.aggregate_employer_contributions
        ),
        "supersedes_run_identity": supersedes_run_identity,
    }
    run.run_digest = canonical_digest(run_content)
    run.run_identity = f"payroll-run:{run.run_digest}"

    gross_ids = [
        item.gross_result_id for item in members if item.gross_result_id is not None
    ]
    gross_rows = (
        tuple(
            (
                await session.scalars(
                    select(PayrollGrossCalculationResultRecord).where(
                        PayrollGrossCalculationResultRecord.company_id
                        == context.company.id,
                        PayrollGrossCalculationResultRecord.id.in_(gross_ids),
                    )
                )
            ).all()
        )
        if gross_ids
        else ()
    )
    policy_refs = [
        {"policy_id": str(item.policy_id), "policy_digest": item.policy_digest}
        for item in gross_rows
    ]
    if not policy_refs:
        raise HTTPException(
            409,
            {
                "code": "PAYROLL_CALCULATION_BLOCKED",
                "blockers": ["CALCULATION_ENGINE_INPUT_ADAPTER_REQUIRED"],
            },
        )
    if len({(item["policy_id"], item["policy_digest"]) for item in policy_refs}) != 1:
        raise HTTPException(
            409,
            {
                "code": "PAYROLL_CALCULATION_BLOCKED",
                "blockers": ["PAYROLL_POLICY_AUTHORITY_MISSING_OR_AMBIGUOUS"],
            },
        )
    employee_bindings = [
        {
            "employee_id": str(item.employee_id),
            "membership_digest": item.membership_digest,
            "gross_result_id": str(item.gross_result_id),
            "gross_result_digest": item.gross_result_digest,
            "tax_result_id": str(item.tax_result_id),
            "tax_result_digest": item.tax_result_digest,
        }
        for item in members
    ]
    authority_refs = [
        {
            "employee_id": str(item.employee_id),
            "tax_result_id": str(item.tax_result_id),
            "tax_result_digest": item.tax_result_digest,
        }
        for item in members
    ]
    snapshot_content = {
        "run_id": str(run.id),
        "run_digest": run.run_digest,
        "pay_period_id": str(run.pay_period_id),
        "employee_bindings": employee_bindings,
        "policy_reference": policy_refs[0],
        "authority_references": authority_refs,
    }
    snapshot_digest = canonical_digest(snapshot_content)
    existing_snapshot = await session.scalar(
        select(PayrollCalculationInputSnapshotRecord).where(
            PayrollCalculationInputSnapshotRecord.company_id == context.company.id,
            PayrollCalculationInputSnapshotRecord.input_digest == snapshot_digest,
        )
    )
    if existing_snapshot is None:
        latest = await session.scalar(
            select(PayrollCalculationInputSnapshotRecord.snapshot_version)
            .where(
                PayrollCalculationInputSnapshotRecord.company_id == context.company.id,
                PayrollCalculationInputSnapshotRecord.run_id == run.id,
            )
            .order_by(PayrollCalculationInputSnapshotRecord.snapshot_version.desc())
            .limit(1)
        )
        session.add(
            PayrollCalculationInputSnapshotRecord(
                company_id=context.company.id,
                run_id=run.id,
                snapshot_version=(latest or 0) + 1,
                run_digest=run.run_digest,
                pay_period_id=run.pay_period_id,
                employee_bindings=employee_bindings,
                policy_reference=policy_refs[0],
                authority_references=authority_refs,
                input_digest=snapshot_digest,
                replay_identity=payload.idempotency_key,
                created_by_user_id=context.user.id,
            )
        )
    session.add(
        MutationReceipt(
            company_id=context.company.id,
            actor_user_id=context.user.id,
            operation=operation,
            idempotency_key=payload.idempotency_key,
            request_digest=request_digest,
            state="completed",
            result_type="payroll_run_calculation",
            result_id=run.id,
            response_status=200,
            retention_class="financial_audit",
            completed_at=datetime.now(timezone.utc),
        )
    )
    AuditService.stage(
        session,
        AuditEntry(
            action="payroll.run.calculated",
            resource_type="payroll_run",
            actor_user_id=context.user.id,
            company_id=context.company.id,
            resource_id=run.id,
            reason_code="operator_calculate",
            details={
                "run_digest": run.run_digest,
                "replay_identity": payload.idempotency_key,
                "successor_created": successor_created,
            },
        ),
    )
    BusinessEventService.stage(
        session,
        BusinessEventCreate(
            event_type=EventType.PAYROLL_RUN_CALCULATED,
            entity_type="payroll_run",
            entity_id=run.id,
            company_id=context.company.id,
            user_id=context.user.id,
            payload={
                "version": "1",
                "run_digest": run.run_digest,
                "replay_identity": payload.idempotency_key,
                "member_count": len(members),
            },
        ),
    )
    await session.commit()
    return {
        "run_id": run.id,
        "status": "calculated",
        "calculation": "existing_governed_results",
        "members": [
            {
                "employee_id": item.employee_id,
                "gross_result_id": item.gross_result_id,
                "tax_result_id": item.tax_result_id,
            }
            for item in members
        ],
        "run_digest": run.run_digest,
        "replay": (
            "same immutable result references"
            if had_existing_results
            else "new immutable result references"
        ),
        "successor_of_run_id": run.supersedes_run_id if successor_created else None,
        "replayed": False,
    }


@router.post("/runs/{run_id}/pay-statements")
async def create_pay_statement(
    run_id: UUID,
    payload: PayStatementCreateInput,
    context: StatementManage,
    session: Session,
) -> dict[str, object]:
    """Create immutable issued statement evidence from an approved run."""
    try:
        statement = await PayrollPayStatementService().create(
            session,
            context=context,
            run_id=run_id,
            employee_id=payload.employee_id,
        )
    except PayrollConflictError as error:
        raise HTTPException(409, str(error)) from error
    return {
        "statement_id": statement.id,
        "employee_id": statement.employee_id,
        "pay_period_id": statement.pay_period_id,
        "lifecycle": statement.lifecycle,
        "digest": statement.statement_digest,
    }


@router.post("/pay-statements/{statement_id}/issue")
async def issue_pay_statement(
    statement_id: UUID,
    context: StatementManage,
    session: Session,
) -> dict[str, object]:
    """Transition created statement evidence to issued/readable status."""
    try:
        statement = await PayrollPayStatementService().issue(
            session, context=context, statement_id=statement_id
        )
    except PayrollConflictError as error:
        raise HTTPException(409, str(error)) from error
    return {
        "statement_id": statement.id,
        "lifecycle": statement.lifecycle,
        "digest": statement.statement_digest,
    }


@router.post("/tax-results/{result_id}/review")
async def initiate_tax_result_review(
    result_id: UUID,
    payload: ReviewInput,
    context: TaxReview,
    session: Session,
) -> dict[str, object]:
    """Enter a persisted tax result into the governed review state."""
    try:
        record = await PayrollTaxDeductionResultService().initiate_review(
            session,
            context=context,
            result_id=result_id,
            reason_code=payload.reason_code,
            safe_note=payload.safe_note,
        )
    except PayrollConflictError as error:
        raise HTTPException(409, str(error)) from error
    return {
        "result_id": result_id,
        "decision": record.decision,
        "review_digest": record.review_digest,
    }


@router.post("/tax-results/{result_id}/review/decision")
async def decide_tax_result_review(
    result_id: UUID,
    payload: TaxReviewDecisionInput,
    context: TaxReview,
    session: Session,
) -> dict[str, object]:
    """Accept or reject tax evidence before payment preparation."""
    try:
        record = await PayrollTaxDeductionResultService().decide_review(
            session,
            context=context,
            result_id=result_id,
            decision=TaxReviewDecision(payload.decision),
            reason_code=payload.reason_code,
            safe_note=payload.safe_note,
        )
    except PayrollConflictError as error:
        raise HTTPException(409, str(error)) from error
    return {
        "result_id": result_id,
        "decision": record.decision,
        "review_digest": record.review_digest,
    }


@router.post("/runs/{run_id}/close")
async def close_run(
    run_id: UUID, payload: ReviewInput, context: Approve, session: Session
) -> dict[str, object]:
    """Persist an append-only close receipt for the approved terminal authority."""
    try:
        handoff = await PayrollRunService().approved_handoff(
            session, context=context, run_id=run_id, purpose="future_payment_release"
        )
    except PayrollConflictError as error:
        raise HTTPException(409, str(error)) from error
    if not payload.idempotency_key:
        raise HTTPException(422, "idempotency_key is required to close Payroll")
    replay_identity = f"payroll-close:{payload.idempotency_key}"
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"payroll-close:{context.company.id}:{run_id}"},
    )
    existing = await session.scalar(
        select(PayrollRunCloseRecord)
        .where(
            PayrollRunCloseRecord.company_id == context.company.id,
            PayrollRunCloseRecord.replay_identity == replay_identity,
        )
        .with_for_update()
    )
    if existing is not None:
        if existing.run_id != run_id or existing.close_reason != payload.reason_code:
            raise HTTPException(
                409, "close idempotency identity conflicts with the original request"
            )
        return {
            "run_id": existing.run_id,
            "status": "closed_payroll_authority",
            "terminal_lifecycle": "approved",
            "close_receipt": existing.close_digest,
            "replayed": True,
            "accounting_posted": False,
            "payment_execution": "not_performed",
            "tax_filing": "not_performed",
        }
    now = datetime.now(timezone.utc)
    close_digest = canonical_digest(
        {
            "run_id": str(run_id),
            "prior_run_digest": handoff.run_digest,
            "replay_identity": replay_identity,
            "reason": payload.reason_code,
        }
    )
    value = PayrollRunCloseRecord(
        company_id=context.company.id,
        run_id=run_id,
        prior_run_digest=handoff.run_digest,
        close_state="closed",
        close_version=1,
        closed_by_user_id=context.user.id,
        closed_at=now,
        close_reason=payload.reason_code,
        register_digest=handoff.run_digest,
        replay_identity=replay_identity,
        close_digest=close_digest,
    )
    session.add(value)
    AuditService.stage(
        session,
        AuditEntry(
            action="payroll.run.closed",
            resource_type="payroll_run_close",
            actor_user_id=context.user.id,
            company_id=context.company.id,
            resource_id=value.id,
            reason_code=payload.reason_code,
            details={
                "run_id": str(run_id),
                "run_digest": handoff.run_digest,
                "replay_identity": replay_identity,
            },
        ),
    )
    BusinessEventService.stage(
        session,
        BusinessEventCreate(
            event_type=EventType.PAYROLL_RUN_CLOSED,
            entity_type="payroll_run",
            entity_id=run_id,
            company_id=context.company.id,
            user_id=context.user.id,
            payload={
                "version": "1",
                "run_digest": handoff.run_digest,
                "close_digest": close_digest,
                "terminal_lifecycle": "approved",
            },
        ),
    )
    await session.commit()
    return {
        "run_id": handoff.run_id,
        "status": "closed_payroll_authority",
        "terminal_lifecycle": "approved",
        "close_receipt": close_digest,
        "close_reason": payload.reason_code,
        "replayed": False,
        "accounting_posted": False,
        "payment_execution": "not_performed",
        "tax_filing": "not_performed",
    }


@router.post("/paper-check-destinations")
async def create_paper_check_destination(
    payload: PaperCheckDestinationInput, context: PaymentManage, session: Session
) -> dict[str, object]:
    employee = await session.scalar(
        select(Employee).where(
            Employee.company_id == context.company.id,
            Employee.id == payload.employee_id,
            Employee.status == "active",
        )
    )
    if employee is None:
        raise HTTPException(404, "active Employee was not found in this Company")
    request_digest = canonical_digest(
        {
            "employee_id": str(payload.employee_id),
            "check_reference": payload.check_reference,
            "masked_display": payload.masked_display,
            "effective_start": payload.effective_start.isoformat(),
            "effective_end": payload.effective_end.isoformat()
            if payload.effective_end
            else None,
            "audit_reason": payload.audit_reason,
        }
    )
    operation = "payroll.paper_check_destination.create"
    replay = await session.scalar(
        select(MutationReceipt).where(
            MutationReceipt.company_id == context.company.id,
            MutationReceipt.operation == operation,
            MutationReceipt.idempotency_key == payload.idempotency_key,
        )
    )
    if replay is not None:
        if replay.request_digest != request_digest:
            raise HTTPException(
                409,
                "paper-check destination idempotency identity conflicts with the original request",
            )
        if replay.result_id is None:
            raise HTTPException(
                409, "paper-check destination replay is not recoverable"
            )
        existing = await session.scalar(
            select(PayrollPaymentDestinationVersion).where(
                PayrollPaymentDestinationVersion.company_id == context.company.id,
                PayrollPaymentDestinationVersion.id == replay.result_id,
            )
        )
        if existing is None:
            raise HTTPException(
                409, "paper-check destination replay evidence is unavailable"
            )
        return {
            "destination_id": existing.id,
            "employee_id": existing.employee_id,
            "method": existing.method_type,
            "lifecycle": existing.lifecycle,
            "masked_display": existing.masked_display,
            "replayed": True,
        }
    try:
        value = await PayrollPaymentReleaseService().create_destination(
            session,
            context=context,
            draft=DraftPaymentDestination(
                employee_id=payload.employee_id,
                destination_version=1,
                method=PaymentMethod.PAPER_CHECK,
                destination_reference=payload.check_reference,
                masked_display=payload.masked_display,
                verification_evidence_digest=canonical_digest(
                    {
                        "method": "paper_check",
                        "employee_id": str(payload.employee_id),
                        "reference": payload.check_reference,
                    }
                ),
                effective_start=payload.effective_start,
                effective_end=payload.effective_end,
                protected_payload=None,
                audit_reason=payload.audit_reason,
            ),
        )
    except (PayrollConflictError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    session.add(
        MutationReceipt(
            company_id=context.company.id,
            actor_user_id=context.user.id,
            operation=operation,
            idempotency_key=payload.idempotency_key,
            request_digest=request_digest,
            state="completed",
            result_type="payroll_payment_destination",
            result_id=value.id,
            response_status=200,
            retention_class="financial_audit",
            completed_at=datetime.now(timezone.utc),
        )
    )
    await session.commit()
    return {
        "destination_id": value.id,
        "employee_id": value.employee_id,
        "method": value.method_type,
        "lifecycle": value.lifecycle,
        "masked_display": value.masked_display,
        "replayed": False,
    }


@router.post("/paper-check-destinations/{destination_id}/approve")
async def approve_paper_check_destination(
    destination_id: UUID, context: PaymentManage, session: Session
) -> dict[str, object]:
    try:
        value = await PayrollPaymentReleaseService().approve_destination(
            session, context=context, destination_id=destination_id
        )
    except (PayrollConflictError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    return {
        "destination_id": value.id,
        "employee_id": value.employee_id,
        "method": value.method_type,
        "lifecycle": value.lifecycle,
        "masked_display": value.masked_display,
    }


@router.post("/runs/{run_id}/paper-checks")
async def issue_paper_check(
    run_id: UUID,
    payload: PaperCheckIssueInput,
    context: PaymentManage,
    session: Session,
) -> dict[str, object]:
    run = await session.scalar(
        select(PayrollRunRecord).where(
            PayrollRunRecord.company_id == context.company.id,
            PayrollRunRecord.id == run_id,
            PayrollRunRecord.lifecycle == "approved",
        )
    )
    if run is None:
        raise HTTPException(
            409,
            "approved Payroll authority is required before issuing paper-check evidence",
        )
    member = await session.scalar(
        select(PayrollRunMemberRecord).where(
            PayrollRunMemberRecord.company_id == context.company.id,
            PayrollRunMemberRecord.run_id == run_id,
            PayrollRunMemberRecord.employee_id == payload.employee_id,
            PayrollRunMemberRecord.disposition == "ready",
        )
    )
    if member is None or member.tax_result_id is None:
        raise HTTPException(
            409, "payable Employee is not present in the approved Payroll run"
        )
    tax = await session.scalar(
        select(PayrollTaxDeductionResultRecord).where(
            PayrollTaxDeductionResultRecord.company_id == context.company.id,
            PayrollTaxDeductionResultRecord.id == member.tax_result_id,
            PayrollTaxDeductionResultRecord.calculation_digest
            == member.tax_result_digest,
            PayrollTaxDeductionResultRecord.lifecycle == "approved",
        )
    )
    if tax is None:
        raise HTTPException(409, "approved net-pay evidence is unavailable")
    # Serialize issuance for this Company/run/Employee.  The idempotency key
    # protects retries, while this lock also prevents two different requests
    # from recording the same payable employee twice.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {
            "lock_key": (
                f"payroll-paper-check:{context.company.id}:{run_id}:"
                f"{payload.employee_id}"
            )
        },
    )
    digest = canonical_digest(
        {
            "run_id": str(run_id),
            "employee_id": str(payload.employee_id),
            "check_number": payload.check_number,
            "issue_date": payload.issue_date.isoformat(),
            "amount": str(tax.net_pay_candidate),
        }
    )
    existing = await session.scalar(
        select(PayrollPaperCheckEvidenceRecord).where(
            PayrollPaperCheckEvidenceRecord.company_id == context.company.id,
            PayrollPaperCheckEvidenceRecord.replay_identity == payload.idempotency_key,
        )
    )
    if existing is not None:
        if existing.evidence_digest != digest:
            raise HTTPException(
                409, "paper-check replay conflicts with the original evidence"
            )
        return {
            "check_id": existing.id,
            "lifecycle": existing.lifecycle,
            "replayed": True,
            "amount": str(existing.amount),
            "execution": "not_performed",
        }
    active_check = await session.scalar(
        select(PayrollPaperCheckEvidenceRecord).where(
            PayrollPaperCheckEvidenceRecord.company_id == context.company.id,
            PayrollPaperCheckEvidenceRecord.run_id == run_id,
            PayrollPaperCheckEvidenceRecord.employee_id == payload.employee_id,
            PayrollPaperCheckEvidenceRecord.lifecycle.in_(("issued", "reissued")),
        )
    )
    if active_check is not None:
        raise HTTPException(
            409,
            "A paper check is already recorded for this employee and pay period; void it before reissuing.",
        )
    value = PayrollPaperCheckEvidenceRecord(
        company_id=context.company.id,
        run_id=run_id,
        employee_id=payload.employee_id,
        amount=tax.net_pay_candidate,
        currency=tax.currency,
        check_number=payload.check_number,
        issue_date=payload.issue_date,
        lifecycle="issued",
        replay_identity=payload.idempotency_key,
        evidence_digest=digest,
        actor_user_id=context.user.id,
    )
    session.add(value)
    AuditService.stage(
        session,
        AuditEntry(
            action="payroll.paper_check.issued",
            resource_type="payroll_paper_check",
            actor_user_id=context.user.id,
            company_id=context.company.id,
            resource_id=value.id,
            reason_code="paper_check_issued",
            details={
                "run_id": str(run_id),
                "employee_id": str(payload.employee_id),
                "amount": str(tax.net_pay_candidate),
            },
        ),
    )
    await session.commit()
    return {
        "check_id": value.id,
        "lifecycle": value.lifecycle,
        "replayed": False,
        "amount": str(value.amount),
        "execution": "not_performed",
    }


@router.get("/paper-checks", response_model=list[PaperCheckMetadata])
async def list_paper_checks(
    context: Annotated[
        AuthorizationContext,
        Depends(require_permission(PayrollPermission.PAYMENT_INSTRUCTION_READ)),
    ],
    session: Session,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[PaperCheckMetadata]:
    rows = (
        await session.execute(
            select(PayrollPaperCheckEvidenceRecord, Employee)
            .join(
                Employee,
                (Employee.company_id == PayrollPaperCheckEvidenceRecord.company_id)
                & (Employee.id == PayrollPaperCheckEvidenceRecord.employee_id),
            )
            .where(PayrollPaperCheckEvidenceRecord.company_id == context.company.id)
            .order_by(
                PayrollPaperCheckEvidenceRecord.issue_date.desc(),
                PayrollPaperCheckEvidenceRecord.created_at.desc(),
                PayrollPaperCheckEvidenceRecord.id.desc(),
            )
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [
        PaperCheckMetadata(
            id=check.id,
            run_id=check.run_id,
            employee_id=check.employee_id,
            employee_number=employee.employee_number,
            employee_name=employee.display_name,
            amount=str(check.amount),
            currency=check.currency,
            check_number=check.check_number,
            issue_date=check.issue_date,
            lifecycle=check.lifecycle,
            supersedes_id=check.supersedes_id,
            evidence_digest=check.evidence_digest,
            created_at=check.created_at,
        )
        for check, employee in rows
    ]


@router.post("/paper-checks/{check_id}/void")
async def void_paper_check(
    check_id: UUID,
    payload: PaperCheckVoidInput,
    context: PaymentManage,
    session: Session,
) -> dict[str, object]:
    value = await session.scalar(
        select(PayrollPaperCheckEvidenceRecord)
        .where(
            PayrollPaperCheckEvidenceRecord.company_id == context.company.id,
            PayrollPaperCheckEvidenceRecord.id == check_id,
        )
        .with_for_update()
    )
    if value is None:
        raise HTTPException(404, "paper-check evidence was not found")
    existing = await session.scalar(
        select(PayrollPaperCheckEvidenceRecord).where(
            PayrollPaperCheckEvidenceRecord.company_id == context.company.id,
            PayrollPaperCheckEvidenceRecord.replay_identity == payload.idempotency_key,
        )
    )
    if existing is not None:
        if existing.supersedes_id != value.id or existing.lifecycle != "voided":
            raise HTTPException(
                409, "paper-check void replay conflicts with the original evidence"
            )
        return {
            "check_id": existing.id,
            "lifecycle": existing.lifecycle,
            "replayed": True,
        }
    if value.lifecycle != "issued" and value.lifecycle != "reissued":
        raise HTTPException(409, "only issued paper-check evidence can be voided")
    value.lifecycle = "voided"
    replacement = PayrollPaperCheckEvidenceRecord(
        company_id=value.company_id,
        run_id=value.run_id,
        employee_id=value.employee_id,
        amount=value.amount,
        currency=value.currency,
        check_number=f"VOID-{value.check_number}-{str(value.id)[:8]}",
        issue_date=value.issue_date,
        lifecycle="voided",
        supersedes_id=value.id,
        replay_identity=payload.idempotency_key,
        evidence_digest=canonical_digest(
            {"voids": str(value.id), "reason": payload.reason}
        ),
        actor_user_id=context.user.id,
        void_reason=payload.reason,
    )
    session.add(replacement)
    AuditService.stage(
        session,
        AuditEntry(
            action="payroll.paper_check.voided",
            resource_type="payroll_paper_check",
            actor_user_id=context.user.id,
            company_id=context.company.id,
            resource_id=value.id,
            reason_code="paper_check_voided",
            details={"replacement_id": str(replacement.id), "reason": payload.reason},
        ),
    )
    await session.commit()
    return {
        "check_id": replacement.id,
        "original_check_id": value.id,
        "lifecycle": replacement.lifecycle,
        "replayed": False,
    }


@router.post("/runs/{run_id}/paper-checks/reissue")
async def reissue_paper_check(
    run_id: UUID,
    payload: PaperCheckReissueInput,
    context: PaymentManage,
    session: Session,
) -> dict[str, object]:
    original = await session.scalar(
        select(PayrollPaperCheckEvidenceRecord).where(
            PayrollPaperCheckEvidenceRecord.company_id == context.company.id,
            PayrollPaperCheckEvidenceRecord.id == payload.original_check_id,
            PayrollPaperCheckEvidenceRecord.run_id == run_id,
        )
    )
    if original is None or original.lifecycle != "voided":
        raise HTTPException(409, "voided original paper-check evidence is required")
    issue = PaperCheckIssueInput(
        employee_id=payload.employee_id,
        check_number=payload.check_number,
        issue_date=payload.issue_date,
        idempotency_key=payload.idempotency_key,
    )
    result = await issue_paper_check(run_id, issue, context, session)
    return {**result, "reissued_from": original.id}


@router.get("/runs/{run_id}/payment-readiness")
async def payment_readiness(
    run_id: UUID, context: PaymentRead, session: Session
) -> dict[str, object]:
    run = await session.scalar(
        select(PayrollRunRecord).where(
            PayrollRunRecord.company_id == context.company.id,
            PayrollRunRecord.id == run_id,
        )
    )
    if run is None:
        raise HTTPException(404, "Payroll run was not found")
    period = await session.scalar(
        select(PayPeriod).where(
            PayPeriod.company_id == context.company.id,
            PayPeriod.id == run.pay_period_id,
        )
    )
    if period is None:
        raise HTTPException(422, "Payroll pay period is unavailable")
    members = tuple(
        (
            await session.scalars(
                select(PayrollRunMemberRecord)
                .where(
                    PayrollRunMemberRecord.company_id == context.company.id,
                    PayrollRunMemberRecord.run_id == run.id,
                    PayrollRunMemberRecord.disposition == "ready",
                )
                .order_by(PayrollRunMemberRecord.employee_id)
            )
        ).all()
    )
    service = PayrollPaymentReleaseService()
    rows = []
    for member in members:
        resolution = await service.resolve_destination(
            session,
            company_id=context.company.id,
            employee_id=member.employee_id,
            as_of_date=period.payday,
        )
        rows.append(
            {
                "employee_id": member.employee_id,
                "state": resolution.state.value,
                "method": resolution.method.value if resolution.method else None,
                "masked": bool(resolution.protected_reference is not None),
            }
        )
    return {
        "run_id": run.id,
        "run_lifecycle": run.lifecycle,
        "payday": period.payday,
        "payment_method": "paper_check",
        "instructions": rows,
        "execution": "not_performed",
    }


@router.post("/runs/{run_id}/paper-check-release/assemble")
async def assemble_paper_check_release(
    run_id: UUID, context: PaymentAssemble, session: Session
) -> dict[str, object]:
    run = await session.scalar(
        select(PayrollRunRecord).where(
            PayrollRunRecord.company_id == context.company.id,
            PayrollRunRecord.id == run_id,
        )
    )
    if run is None:
        raise HTTPException(404, "Payroll run was not found")
    period = await session.scalar(
        select(PayPeriod).where(
            PayPeriod.company_id == context.company.id,
            PayPeriod.id == run.pay_period_id,
        )
    )
    if period is None:
        raise HTTPException(422, "Payroll pay period is unavailable")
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
    service = PayrollPaymentReleaseService()
    destinations = {
        member.employee_id: await service.resolve_destination(
            session,
            company_id=context.company.id,
            employee_id=member.employee_id,
            as_of_date=period.payday,
        )
        for member in members
    }
    try:
        candidate = await service.assemble_candidate(
            session,
            context=context,
            payroll_run_id=run.id,
            destinations=destinations,
            assembled_at=datetime.now(timezone.utc),
        )
        value = await service.persist_candidate(
            session, context=context, candidate=candidate
        )
    except (PayrollConflictError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    return {
        "release_id": value.id,
        "lifecycle": value.lifecycle,
        "review_state": value.review_state,
        "aggregate_release_amount": str(value.aggregate_release_amount),
        "execution": "not_performed",
    }


@router.post("/paper-check-releases/{release_id}/review")
async def review_paper_check_release(
    release_id: UUID, payload: ReviewInput, context: PaymentReview, session: Session
) -> dict[str, object]:
    try:
        value = await PayrollPaymentReleaseService().initiate_review(
            session,
            context=context,
            release_id=release_id,
            reason_code=payload.reason_code,
        )
    except (PayrollConflictError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    return {
        "release_id": value.release_id,
        "decision": value.decision,
        "review_digest": value.review_digest,
    }


@router.post("/paper-check-releases/{release_id}/review/decision")
async def decide_paper_check_review(
    release_id: UUID,
    payload: ReviewDecisionInput,
    context: PaymentReview,
    session: Session,
) -> dict[str, object]:
    try:
        value = await PayrollPaymentReleaseService().decide_review(
            session,
            context=context,
            release_id=release_id,
            decision=PaymentReleaseReviewDecision(payload.decision),
            reason_code=payload.reason_code,
        )
    except (PayrollConflictError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    return {
        "release_id": value.release_id,
        "decision": value.decision,
        "review_digest": value.review_digest,
    }


@router.post("/paper-check-releases/{release_id}/approve")
async def approve_paper_check_release(
    release_id: UUID, payload: ReviewInput, context: PaymentApprove, session: Session
) -> dict[str, object]:
    try:
        value = await PayrollPaymentReleaseService().approve_release(
            session,
            context=context,
            release_id=release_id,
            reason_code=payload.reason_code,
        )
    except (PayrollConflictError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    return {
        "release_id": value.release_id,
        "decision": value.decision,
        "review_digest": value.review_digest,
        "execution": "not_performed",
    }
