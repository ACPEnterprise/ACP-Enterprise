import logging
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.ap_reconciliation import (
    ApReconciliationProjection,
    ap_reconciliation_service,
)
from app.accounting.ar_reconciliation import (
    ArReconciliationProjection,
    ar_reconciliation_service,
)
from app.accounting.audit_export import (
    AccountingAuditExport,
    AccountingAuditPage,
    accounting_audit_export_service,
)
from app.accounting.close_controls import (
    AccountantReviewProjection,
    PeriodCloseReadiness,
    ReportComparison,
    accounting_close_control_service,
)
from app.accounting.errors import (
    AccountingConflict,
    AccountingNotFound,
    AccountingPermissionDenied,
    AccountingValidation,
)
from app.accounting.exception_governance import (
    OperationalExceptionDraft,
    SourcePopulationDraft,
    accounting_exception_governance_service,
)
from app.accounting.models import (
    AccountingOperation,
    AccountingOperationalException,
    AccountingPeriod,
    AccountingSourcePopulation,
    AccountingSourcePostingReceipt,
    AccountingSourcePostingRuleLeg,
    AccountingSourcePostingRuleVersion,
    ChartVersion,
    Journal,
    JournalLine,
    OpeningControlException,
    OpeningControlPackage,
)
from app.accounting.opening_controls import (
    ControlExceptionView,
    OpeningControlApply,
    OpeningControlDetail,
    OpeningControlPage,
    OpeningControlPreview,
    OpeningControlPreviewRequest,
    OpeningControlResponse,
    OpeningControlTransition,
    SealedOpeningPackageSelection,
    opening_control_service,
    preview_opening_controls,
)
from app.accounting.opening_source_adapter import SealedOpeningPackageAdapter
from app.accounting.operations import accounting_operation_service
from app.accounting.posting.contracts import PostingSide
from app.accounting.posting.receipts import DomainPostingReceiptSink
from app.accounting.posting.source_posting import (
    SourcePostingRuleDraft,
    SourcePostingRuleLegDraft,
    source_posting_authority,
)
from app.accounting.repository import accounting_repository
from app.accounting.schemas import (
    AccountCreate,
    AccountingDashboardResponse,
    AccountingOperationCreate,
    AccountingOperationResponse,
    AccountResponse,
    AccountStatusUpdate,
    ChartCreate,
    ChartResponse,
    ControlAssignmentCreate,
    ExceptionRecommendationCreate,
    ExceptionResolutionCreate,
    JournalApprove,
    JournalCreate,
    JournalLineResponse,
    JournalResponse,
    JournalTransition,
    OperationalExceptionCreate,
    PeriodCreate,
    PeriodResponse,
    PeriodTransitionRequest,
    ReversalCreate,
    SourcePopulationCreate,
    SourcePostingApproveRequest,
    SourcePostingFinalizeRequest,
    SourcePostingPrepareRequest,
    SourcePostingRuleCreate,
    SourcePostingRuleLegResponse,
    SourcePostingRuleResponse,
    TrialBalanceResponse,
)
from app.accounting.service import accounting_service
from app.accounts_payable.service import accounts_payable_service
from app.core.config import settings
from app.database.session import get_database_session
from app.invoicing.service import invoice_service
from app.payments.service import payment_service
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission
from app.platform.permissions.dependencies import require_permission
from app.platform.reliability.correlation import current_correlation_id
from app.platform.reliability.failures import ClientRecovery, FailureCode, SafeFailure
from app.platform.users.models import User

router = APIRouter(prefix="/api/v1/accounting", tags=["Accounting"])
LOGGER = logging.getLogger(__name__)
DatabaseSession = Annotated[AsyncSession, Depends(get_database_session)]
ReadContext = Annotated[
    AuthorizationContext, Depends(require_permission(AccountingPermission.READ))
]
PrepareContext = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.JOURNAL_PREPARE)),
]
PostContext = Annotated[
    AuthorizationContext, Depends(require_permission(AccountingPermission.JOURNAL_POST))
]
ApproveContext = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.FINANCE_APPROVE)),
]
PeriodContext = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.PERIOD_MANAGE)),
]
ReverseContext = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.JOURNAL_REVERSE)),
]
ReportContext = Annotated[
    AuthorizationContext, Depends(require_permission(AccountingPermission.REPORT_READ))
]
ReconcileContext = Annotated[
    AuthorizationContext, Depends(require_permission(AccountingPermission.RECONCILE))
]
OpeningApproveContext = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.OPENING_STATE_APPROVE)),
]


def source_rule_response(
    rule: AccountingSourcePostingRuleVersion,
    legs: tuple[AccountingSourcePostingRuleLeg, ...],
) -> SourcePostingRuleResponse:
    return SourcePostingRuleResponse(
        id=rule.id,
        company_id=rule.company_id,
        source_type=rule.source_type,
        event_type=rule.event_type,
        rule_version=rule.rule_version,
        currency=rule.currency,
        effective_start=rule.effective_start,
        effective_end=rule.effective_end,
        lifecycle=rule.lifecycle,
        decision_evidence_digest=rule.decision_evidence_digest,
        rule_digest=rule.rule_digest,
        created_by_user_id=rule.created_by_user_id,
        approved_by_user_id=rule.approved_by_user_id,
        approved_at=rule.approved_at,
        legs=tuple(SourcePostingRuleLegResponse.model_validate(leg) for leg in legs),
    )


def source_receipt_response(
    receipt: AccountingSourcePostingReceipt,
) -> dict[str, str | int]:
    return {
        "id": str(receipt.id),
        "company_id": str(receipt.company_id),
        "branch_id": str(receipt.branch_id),
        "source_event_id": str(receipt.source_event_id),
        "source_type": receipt.source_type,
        "source_id": str(receipt.source_id),
        "source_identity": receipt.source_identity,
        "journal_id": str(receipt.journal_id),
        "journal_version": receipt.journal_version,
        "policy_version": receipt.posting_rule_version,
        "effective_date": receipt.effective_date.isoformat(),
        "posted_at": receipt.posted_at.isoformat(),
        "status": receipt.status,
    }


@router.post(
    "/source-posting-rules",
    response_model=SourcePostingRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_source_posting_rule(
    data: SourcePostingRuleCreate,
    context: PeriodContext,
    session: DatabaseSession,
) -> SourcePostingRuleResponse:
    """Create a draft rule; a separate finance approver must approve it."""
    if data.source_type == "invoice" and data.event_type != "invoice.issued":
        raise translate(
            AccountingValidation("Source rule event does not match source type")
        )
    if (
        data.source_type == "invoice_manual_payment"
        and data.event_type != "invoice.manual_payment_recorded"
    ):
        raise translate(
            AccountingValidation("Source rule event does not match source type")
        )
    if (
        data.source_type == "inventory_material_issue"
        and data.event_type != "inventory.material_issued"
    ):
        raise translate(
            AccountingValidation("Source rule event does not match source type")
        )
    if (
        data.source_type == "payroll_commission_earning_authority"
        and data.event_type != "payroll.commission_earning_approved"
    ):
        raise translate(
            AccountingValidation("Source rule event does not match source type")
        )
    if (
        data.source_type == "timekeeping_job_labor"
        and data.event_type != "timekeeping.job_work_clock_recorded"
    ):
        raise translate(
            AccountingValidation("Source rule event does not match source type")
        )
    if (
        data.source_type == "bill"
        and data.event_type != "accounts_payable.bill_approved"
    ):
        raise translate(
            AccountingValidation("Source rule event does not match source type")
        )
    if (
        data.source_type == "vendor_credit"
        and data.event_type != "accounts_payable.vendor_credit_issued"
    ):
        raise translate(
            AccountingValidation("Source rule event does not match source type")
        )
    if (
        data.source_type == "disbursement"
        and data.event_type != "accounts_payable.disbursement_applied"
    ):
        raise translate(
            AccountingValidation("Source rule event does not match source type")
        )
    payment_pairs = {
        "payment_receipt_capture": "payment.receipt_captured",
        "payment_refund": "payment.refund_succeeded",
        "payment_settlement": "payment.settlement_received",
    }
    if (
        data.source_type in payment_pairs
        and data.event_type != payment_pairs[data.source_type]
    ):
        raise translate(
            AccountingValidation("Source rule event does not match source type")
        )
    try:
        rule = await source_posting_authority.create_rule(
            session,
            context=context,
            draft=SourcePostingRuleDraft(
                rule_version=data.rule_version,
                source_type=data.source_type,
                event_type=data.event_type,
                currency=data.currency,
                effective_start=data.effective_start,
                effective_end=data.effective_end,
                decision_evidence_digest=data.decision_evidence_digest,
                legs=tuple(
                    SourcePostingRuleLegDraft(
                        component=leg.component,
                        account_id=leg.account_id,
                        posting_side=PostingSide(leg.posting_side),
                        description=leg.description,
                    )
                    for leg in data.legs
                ),
            ),
        )
        legs = tuple(
            (
                await session.scalars(
                    select(AccountingSourcePostingRuleLeg).where(
                        AccountingSourcePostingRuleLeg.company_id == context.company.id,
                        AccountingSourcePostingRuleLeg.rule_id == rule.id,
                    )
                )
            ).all()
        )
        return source_rule_response(rule, legs)
    except (
        AccountingConflict,
        AccountingValidation,
        AccountingPermissionDenied,
    ) as error:
        raise translate(error) from error


@router.post(
    "/source-posting-rules/{rule_id}/approve",
    response_model=SourcePostingRuleResponse,
)
async def approve_source_posting_rule(
    rule_id: UUID,
    context: ApproveContext,
    session: DatabaseSession,
) -> SourcePostingRuleResponse:
    try:
        rule = await source_posting_authority.approve_rule(
            session, context=context, rule_id=rule_id
        )
        legs = tuple(
            (
                await session.scalars(
                    select(AccountingSourcePostingRuleLeg).where(
                        AccountingSourcePostingRuleLeg.company_id == context.company.id,
                        AccountingSourcePostingRuleLeg.rule_id == rule.id,
                    )
                )
            ).all()
        )
        return source_rule_response(rule, legs)
    except (
        AccountingConflict,
        AccountingValidation,
        AccountingPermissionDenied,
    ) as error:
        raise translate(error) from error


@router.get(
    "/source-posting-rules",
    response_model=tuple[SourcePostingRuleResponse, ...],
)
async def list_source_posting_rules(
    context: ReadContext,
    session: DatabaseSession,
) -> tuple[SourcePostingRuleResponse, ...]:
    rules = tuple(
        (
            await session.scalars(
                select(AccountingSourcePostingRuleVersion)
                .where(
                    AccountingSourcePostingRuleVersion.company_id == context.company.id
                )
                .order_by(AccountingSourcePostingRuleVersion.effective_start.desc())
            )
        ).all()
    )
    result: list[SourcePostingRuleResponse] = []
    for rule in rules:
        legs = tuple(
            (
                await session.scalars(
                    select(AccountingSourcePostingRuleLeg).where(
                        AccountingSourcePostingRuleLeg.company_id == context.company.id,
                        AccountingSourcePostingRuleLeg.rule_id == rule.id,
                    )
                )
            ).all()
        )
        result.append(source_rule_response(rule, legs))
    return tuple(result)


def operation_response(
    row: AccountingOperation, journal_status: str | None = None
) -> AccountingOperationResponse:
    values = {
        name: getattr(row, name)
        for name in AccountingOperationResponse.model_fields
        if name != "journal_status"
    }
    return AccountingOperationResponse(**values, journal_status=journal_status)


@router.get("/dashboard", response_model=AccountingDashboardResponse)
async def accounting_dashboard(
    context: ReadContext, session: DatabaseSession
) -> AccountingDashboardResponse:
    return AccountingDashboardResponse.model_validate(
        await accounting_operation_service.dashboard(session, context=context)
    )


@router.get("/operations", response_model=tuple[AccountingOperationResponse, ...])
async def list_accounting_operations(
    context: ReadContext,
    session: DatabaseSession,
    kind: str | None = Query(default=None),
) -> tuple[AccountingOperationResponse, ...]:
    try:
        rows = await accounting_operation_service.list(
            session, context=context, kind=kind
        )
        return tuple(operation_response(row, status) for row, status in rows)
    except AccountingValidation as error:
        raise translate(error) from error


@router.post(
    "/operations",
    response_model=AccountingOperationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_accounting_operation(
    data: AccountingOperationCreate,
    context: PrepareContext,
    session: DatabaseSession,
) -> AccountingOperationResponse:
    try:
        row = await accounting_operation_service.create(
            session, context=context, data=data
        )
        journal_status = None
        if row.journal_id:
            journal_status = await session.scalar(
                select(Journal.status).where(
                    Journal.company_id == context.company.id,
                    Journal.id == row.journal_id,
                )
            )
        return operation_response(row, journal_status)
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


def translate(error: Exception) -> HTTPException:
    if isinstance(error, AccountingNotFound):
        failure = SafeFailure(
            FailureCode.NOT_FOUND,
            "Accounting resource was not found.",
            ClientRecovery.TERMINAL_FAILURE,
            current_correlation_id(),
        )
        return HTTPException(status_code=404, detail=failure.detail())
    if isinstance(error, AccountingConflict):
        failure = SafeFailure(
            FailureCode.RESOURCE_STATE_CONFLICT,
            "Accounting operation conflicts with current authority.",
            ClientRecovery.RETRY_AFTER_REFRESH,
            current_correlation_id(),
        )
        return HTTPException(status_code=409, detail=failure.detail())
    if isinstance(error, AccountingPermissionDenied):
        failure = SafeFailure(
            FailureCode.FORBIDDEN,
            "Accounting operation is not authorized.",
            ClientRecovery.OWNER_ADMIN_ACTION_REQUIRED,
            current_correlation_id(),
        )
        return HTTPException(
            status_code=403,
            detail=failure.detail(),
        )
    failure = SafeFailure(
        FailureCode.VALIDATION,
        "Accounting request violates domain validation rules.",
        ClientRecovery.USER_CORRECTION_REQUIRED,
        current_correlation_id(),
    )
    return HTTPException(status_code=422, detail=failure.detail())


def response(journal: object, lines: tuple[object, ...]) -> JournalResponse:
    values = {
        name: getattr(journal, name)
        for name in JournalResponse.model_fields
        if name != "lines"
    }
    return JournalResponse(
        **values,
        lines=tuple(JournalLineResponse.model_validate(line) for line in lines),
    )


@router.post(
    "/charts", response_model=ChartResponse, status_code=status.HTTP_201_CREATED
)
async def create_chart(
    data: ChartCreate, context: PeriodContext, session: DatabaseSession
) -> ChartResponse:
    try:
        return ChartResponse.model_validate(
            await accounting_service.create_chart(session, context=context, data=data)
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.get("/accounts", response_model=tuple[AccountResponse, ...])
async def list_accounts(
    context: ReadContext, session: DatabaseSession
) -> tuple[AccountResponse, ...]:
    return tuple(
        AccountResponse.model_validate(row)
        for row in await accounting_repository.list_accounts(
            session, context.company.id
        )
    )


@router.get("/accounts/{account_id}", response_model=AccountResponse)
async def account_detail(
    account_id: UUID, context: ReadContext, session: DatabaseSession
) -> AccountResponse:
    row = await accounting_repository.account(session, context.company.id, account_id)
    if row is None:
        raise translate(AccountingNotFound("Accounting account was not found"))
    return AccountResponse.model_validate(row)


@router.patch("/accounts/{account_id}/status", response_model=AccountResponse)
async def update_account_status(
    account_id: UUID,
    data: AccountStatusUpdate,
    context: PeriodContext,
    session: DatabaseSession,
) -> AccountResponse:
    try:
        return AccountResponse.model_validate(
            await accounting_service.update_account_status(
                session, context=context, account_id=account_id, data=data
            )
        )
    except (AccountingConflict, AccountingNotFound, AccountingValidation) as error:
        raise translate(error) from error


@router.post(
    "/accounts", response_model=AccountResponse, status_code=status.HTTP_201_CREATED
)
async def create_account(
    data: AccountCreate, context: PeriodContext, session: DatabaseSession
) -> AccountResponse:
    try:
        return AccountResponse.model_validate(
            await accounting_service.create_account(session, context=context, data=data)
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post("/control-accounts", status_code=status.HTTP_201_CREATED)
async def assign_control(
    data: ControlAssignmentCreate, context: PeriodContext, session: DatabaseSession
) -> dict[str, str]:
    try:
        record = await accounting_service.assign_control(
            session, context=context, data=data
        )
        return {"id": str(record.id)}
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.get("/periods", response_model=tuple[PeriodResponse, ...])
async def list_periods(
    context: ReadContext, session: DatabaseSession
) -> tuple[PeriodResponse, ...]:
    return tuple(
        PeriodResponse.model_validate(row)
        for row in await accounting_repository.list_periods(session, context.company.id)
    )


async def _read_period(
    session: AsyncSession, context: AuthorizationContext, period_id: UUID
) -> AccountingPeriod:
    period = await session.scalar(
        select(AccountingPeriod).where(
            AccountingPeriod.company_id == context.company.id,
            AccountingPeriod.id == period_id,
        )
    )
    if period is None:
        raise translate(AccountingNotFound("Accounting period was not found"))
    return period


@router.get(
    "/periods/{period_id}/report-comparisons",
    response_model=tuple[ReportComparison, ...],
)
async def report_comparisons(
    period_id: UUID, context: ReportContext, session: DatabaseSession
) -> tuple[ReportComparison, ...]:
    period = await _read_period(session, context, period_id)
    return await accounting_close_control_service.comparisons(
        session, context=context, period=period
    )


@router.get("/accountant-review", response_model=AccountantReviewProjection)
async def accountant_review_queue(
    context: ReconcileContext, session: DatabaseSession
) -> AccountantReviewProjection:
    return await accounting_close_control_service.review_queue(session, context=context)


@router.get("/ar-reconciliation", response_model=ArReconciliationProjection)
async def ar_reconciliation(
    context: ReconcileContext,
    session: DatabaseSession,
    as_of: date,
    branch_id: UUID | None = None,
) -> ArReconciliationProjection:
    """Tie the native operational A/R subledger to its posted GL control."""
    if branch_id is not None and branch_id not in context.authorized_branch_ids:
        raise translate(AccountingPermissionDenied("Branch access is required"))
    chart = await session.scalar(
        select(ChartVersion).where(
            ChartVersion.company_id == context.company.id,
            ChartVersion.is_active.is_(True),
        )
    )
    if chart is None:
        raise translate(AccountingValidation("An active chart is required"))
    return await ar_reconciliation_service.project(
        session,
        company_id=context.company.id,
        authorized_branch_ids=context.authorized_branch_ids,
        as_of=as_of,
        chart_currency=chart.currency,
        company_timezone=context.company.timezone,
        branch_id=branch_id,
    )


@router.get("/ap-reconciliation", response_model=ApReconciliationProjection)
async def ap_reconciliation(
    context: ReconcileContext,
    session: DatabaseSession,
    as_of: date,
    branch_id: UUID | None = None,
) -> ApReconciliationProjection:
    """Tie native A/P obligations and applications to the posted GL control."""
    if branch_id is not None and branch_id not in context.authorized_branch_ids:
        raise translate(AccountingPermissionDenied("Branch access is required"))
    chart = await session.scalar(
        select(ChartVersion).where(
            ChartVersion.company_id == context.company.id,
            ChartVersion.is_active.is_(True),
        )
    )
    if chart is None:
        raise translate(AccountingValidation("An active chart is required"))
    return await ap_reconciliation_service.project(
        session,
        company_id=context.company.id,
        authorized_branch_ids=context.authorized_branch_ids,
        as_of=as_of,
        chart_currency=chart.currency,
        company_timezone=context.company.timezone,
        branch_id=branch_id,
    )


@router.get("/audit", response_model=AccountingAuditPage)
async def accounting_audit(
    context: ReportContext,
    session: DatabaseSession,
    branch_id: UUID | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    before_at: datetime | None = None,
    before_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> AccountingAuditPage:
    """Read a bounded, source-linked Accounting audit page."""
    try:
        return await accounting_audit_export_service.page(
            session,
            context=context,
            branch_id=branch_id,
            start_at=start_at,
            end_at=end_at,
            before_at=before_at,
            before_id=before_id,
            limit=limit,
        )
    except (AccountingPermissionDenied, AccountingValidation) as error:
        raise translate(error) from error


@router.get("/audit/export", response_model=AccountingAuditExport)
async def export_accounting_audit(
    context: ReportContext,
    session: DatabaseSession,
    start_at: datetime,
    end_at: datetime,
    branch_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 1000,
) -> AccountingAuditExport:
    """Create an immutable JSON audit manifest without protected source payloads."""
    try:
        return await accounting_audit_export_service.export(
            session,
            context=context,
            branch_id=branch_id,
            start_at=start_at,
            end_at=end_at,
            limit=limit,
            generated_at=datetime.now(timezone.utc),
        )
    except (AccountingPermissionDenied, AccountingValidation) as error:
        raise translate(error) from error


@router.get("/periods/{period_id}/close-readiness", response_model=PeriodCloseReadiness)
async def period_close_readiness(
    period_id: UUID, context: ReportContext, session: DatabaseSession
) -> PeriodCloseReadiness:
    period = await _read_period(session, context, period_id)
    return await accounting_close_control_service.readiness(
        session, context=context, period=period
    )


@router.post(
    "/periods", response_model=PeriodResponse, status_code=status.HTTP_201_CREATED
)
async def create_period(
    data: PeriodCreate, context: PeriodContext, session: DatabaseSession
) -> PeriodResponse:
    try:
        return PeriodResponse.model_validate(
            await accounting_service.create_period(session, context=context, data=data)
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post("/periods/{period_id}/begin-close", response_model=PeriodResponse)
async def begin_close(
    period_id: UUID,
    data: PeriodTransitionRequest,
    context: PeriodContext,
    session: DatabaseSession,
) -> PeriodResponse:
    try:
        return PeriodResponse.model_validate(
            await accounting_service.begin_close(
                session, context=context, period_id=period_id, data=data
            )
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post("/periods/{period_id}/close", response_model=PeriodResponse)
async def close_period(
    period_id: UUID,
    data: PeriodTransitionRequest,
    context: ReadContext,
    session: DatabaseSession,
) -> PeriodResponse:
    if not context.has_permission(
        AccountingPermission.PERIOD_MANAGE
    ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
        raise translate(
            AccountingPermissionDenied(
                "Period close requires period management and Finance approval."
            )
        )
    try:
        return PeriodResponse.model_validate(
            await accounting_service.close_period(
                session, context=context, period_id=period_id, data=data
            )
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post(
    "/periods/{period_id}/reopen-request", status_code=status.HTTP_202_ACCEPTED
)
async def request_reopen(
    period_id: UUID,
    data: PeriodTransitionRequest,
    context: PeriodContext,
    session: DatabaseSession,
) -> dict[str, str]:
    try:
        transition = await accounting_service.request_reopen(
            session, context=context, period_id=period_id, data=data
        )
        return {"transition_id": str(transition.id)}
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post("/periods/{period_id}/reopen-approval", response_model=PeriodResponse)
async def approve_reopen(
    period_id: UUID,
    data: PeriodTransitionRequest,
    context: ReadContext,
    session: DatabaseSession,
) -> PeriodResponse:
    if not context.has_permission(AccountingPermission.FINANCE_APPROVE):
        raise translate(
            AccountingPermissionDenied(
                "Period reopen approval requires Finance approval."
            )
        )
    try:
        return PeriodResponse.model_validate(
            await accounting_service.approve_reopen(
                session, context=context, period_id=period_id, data=data
            )
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post("/periods/{period_id}/reopen-rejection", response_model=PeriodResponse)
async def reject_reopen(
    period_id: UUID,
    data: PeriodTransitionRequest,
    context: ReadContext,
    session: DatabaseSession,
) -> PeriodResponse:
    if not context.has_permission(AccountingPermission.FINANCE_APPROVE):
        raise translate(
            AccountingPermissionDenied(
                "Period reopen rejection requires Finance approval."
            )
        )
    try:
        return PeriodResponse.model_validate(
            await accounting_service.reject_reopen(
                session, context=context, period_id=period_id, data=data
            )
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post(
    "/journals", response_model=JournalResponse, status_code=status.HTTP_201_CREATED
)
async def create_journal(
    data: JournalCreate, context: PrepareContext, session: DatabaseSession
) -> JournalResponse:
    if data.journal_type in {"automated", "reversal"}:
        raise translate(
            AccountingValidation("Use the governed source posting or journal reversal workflow")
        )
    allow_override = context.has_permission(AccountingPermission.RECONCILE) or (
        data.journal_type == "opening"
        and context.has_permission(AccountingPermission.OPENING_STATE_APPROVE)
    )
    try:
        journal = await accounting_service.create_journal(
            session, context=context, data=data, allow_control_override=allow_override
        )
        return response(
            journal,
            await accounting_repository.lines(session, context.company.id, journal.id),
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.get("/source-postings/journal", response_model=JournalResponse)
async def source_posting_journal(
    data: Annotated[SourcePostingPrepareRequest, Query()],
    context: ReadContext,
    session: DatabaseSession,
) -> JournalResponse:
    """Resume an exact source journal without creating or transitioning it."""
    identity = f"{data.source_type}:{data.source_id}:{data.source_event_id}"
    journal = await session.scalar(
        select(Journal).where(
            Journal.company_id == context.company.id,
            Journal.period_id == data.period_id,
            Journal.journal_type == "automated",
            Journal.source_system == "acp_enterprise",
            Journal.source_type == data.source_type,
            Journal.source_identity == identity,
        )
    )
    if journal is not None:
        lines = await accounting_repository.lines(session, context.company.id, journal.id)
        if accounting_service.journal_lines_visible(context, lines):
            return response(journal, lines)
    raise translate(AccountingNotFound("Source posting journal was not found"))


@router.get("/source-postings/receipt")
async def source_posting_receipt(
    source_type: str,
    source_id: UUID,
    source_event_id: UUID,
    context: ReadContext,
    session: DatabaseSession,
) -> dict[str, str | int]:
    """Read an immutable receipt by its exact authoritative source identity."""
    receipt = await session.scalar(
        select(AccountingSourcePostingReceipt).where(
            AccountingSourcePostingReceipt.company_id == context.company.id,
            AccountingSourcePostingReceipt.source_type == source_type,
            AccountingSourcePostingReceipt.source_id == source_id,
            AccountingSourcePostingReceipt.source_event_id == source_event_id,
        )
    )
    if receipt is None or not context.can_access_branch(receipt.branch_id):
        raise translate(AccountingNotFound("Source posting receipt was not found"))
    return source_receipt_response(receipt)


@router.post("/source-postings/prepare", response_model=JournalResponse)
async def prepare_source_posting(
    data: SourcePostingPrepareRequest,
    context: PrepareContext,
    session: DatabaseSession,
) -> JournalResponse:
    """Prepare a journal from authoritative source identities only."""
    try:
        journal = await source_posting_authority.prepare_source(
            session,
            source_type=data.source_type,
            source_id=data.source_id,
            source_event_id=data.source_event_id,
            period_id=data.period_id,
            context=context,
        )
        return response(
            journal,
            await accounting_repository.lines(session, context.company.id, journal.id),
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        LOGGER.warning(
            "source posting prepare rejected: source_type=%s source_id=%s "
            "source_event_id=%s period_id=%s reason=%s correlation_id=%s",
            data.source_type,
            data.source_id,
            data.source_event_id,
            data.period_id,
            str(error),
            current_correlation_id(),
        )
        raise translate(error) from error


@router.post("/source-postings/finalize", status_code=status.HTTP_201_CREATED)
async def finalize_source_posting(
    data: SourcePostingFinalizeRequest,
    context: PostContext,
    session: DatabaseSession,
) -> dict[str, str | int]:
    """Record the immutable source receipt after separate journal posting."""
    try:
        receipt_sink = DomainPostingReceiptSink(
            session,
            invoices=invoice_service,
            payments=payment_service,
            accounts_payable=accounts_payable_service,
        )
        receipt = await source_posting_authority.finalize_source(
            session,
            source_type=data.source_type,
            source_id=data.source_id,
            source_event_id=data.source_event_id,
            journal_id=data.journal_id,
            context=context,
            receipt_sink=(
                receipt_sink if receipt_sink.supports(data.source_type) else None
            ),
        )
        return source_receipt_response(receipt)
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post("/source-postings/approve", response_model=JournalResponse)
async def approve_source_posting(
    data: SourcePostingApproveRequest,
    context: ApproveContext,
    session: DatabaseSession,
) -> JournalResponse:
    """Approve a prepared source journal using server-derived evidence."""
    try:
        journal = await source_posting_authority.approve_source(
            session,
            source_type=data.source_type,
            source_id=data.source_id,
            source_event_id=data.source_event_id,
            journal_id=data.journal_id,
            expected_version=data.expected_version,
            context=context,
            reason=data.reason,
        )
        return response(
            journal,
            await accounting_repository.lines(session, context.company.id, journal.id),
        )
    except (
        AccountingNotFound,
        AccountingConflict,
        AccountingValidation,
        AccountingPermissionDenied,
    ) as error:
        raise translate(error) from error


@router.get("/journals", response_model=tuple[JournalResponse, ...])
async def list_journals(
    context: ReadContext,
    session: DatabaseSession,
    limit: int = Query(default=100, ge=1, le=500),
) -> tuple[JournalResponse, ...]:
    line_scope = JournalLine.branch_id.in_(context.authorized_branch_ids)
    if context.active_branch is None:
        line_scope = or_(JournalLine.branch_id.is_(None), line_scope)
    rows = (
        await session.scalars(
            select(Journal)
            .where(
                Journal.company_id == context.company.id,
                exists(
                    select(JournalLine.id).where(
                        JournalLine.company_id == context.company.id,
                        JournalLine.journal_id == Journal.id,
                        line_scope,
                    )
                ),
            )
            .order_by(Journal.effective_date.desc(), Journal.created_at.desc())
            .limit(limit)
        )
    ).all()
    items: list[JournalResponse] = []
    for row in rows:
        lines = await accounting_repository.lines(session, context.company.id, row.id)
        if accounting_service.journal_lines_visible(context, lines):
            items.append(response(row, lines))
    return tuple(items)


@router.get("/journals/{journal_id}", response_model=JournalResponse)
async def journal_detail(
    journal_id: UUID, context: ReadContext, session: DatabaseSession
) -> JournalResponse:
    row = await accounting_repository.journal(session, context.company.id, journal_id)
    if row is None:
        raise translate(AccountingNotFound("Accounting journal was not found"))
    lines = await accounting_repository.lines(session, context.company.id, row.id)
    if not accounting_service.journal_lines_visible(context, lines):
        raise translate(AccountingNotFound("Accounting journal was not found"))
    return response(row, lines)


@router.post("/journals/{journal_id}/prepare", response_model=JournalResponse)
async def prepare_journal(
    journal_id: UUID,
    data: JournalTransition,
    context: PrepareContext,
    session: DatabaseSession,
) -> JournalResponse:
    try:
        journal = await accounting_service.prepare_journal(
            session,
            context=context,
            journal_id=journal_id,
            expected_version=data.expected_version,
        )
        return response(
            journal,
            await accounting_repository.lines(session, context.company.id, journal.id),
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post("/journals/{journal_id}/approve", response_model=JournalResponse)
async def approve_journal(
    journal_id: UUID,
    data: JournalApprove,
    context: ApproveContext,
    session: DatabaseSession,
) -> JournalResponse:
    try:
        journal = await accounting_service.approve_journal(
            session,
            context=context,
            journal_id=journal_id,
            expected_version=data.expected_version,
            evidence_digest=data.evidence_digest,
            reason=data.reason,
        )
        return response(
            journal,
            await accounting_repository.lines(session, context.company.id, journal.id),
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post("/journals/{journal_id}/post", response_model=JournalResponse)
async def post_journal(
    journal_id: UUID,
    data: JournalTransition,
    context: PostContext,
    session: DatabaseSession,
) -> JournalResponse:
    try:
        journal = await accounting_service.post_journal(
            session,
            context=context,
            journal_id=journal_id,
            expected_version=data.expected_version,
        )
        return response(
            journal,
            await accounting_repository.lines(session, context.company.id, journal.id),
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post(
    "/journals/{journal_id}/reversals",
    response_model=JournalResponse,
    status_code=status.HTTP_201_CREATED,
)
async def reverse_journal(
    journal_id: UUID,
    data: ReversalCreate,
    context: ReverseContext,
    session: DatabaseSession,
) -> JournalResponse:
    try:
        journal = await accounting_service.reverse_journal(
            session, context=context, journal_id=journal_id, data=data
        )
        return response(
            journal,
            await accounting_repository.lines(session, context.company.id, journal.id),
        )
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.get("/trial-balance", response_model=TrialBalanceResponse)
async def trial_balance(
    context: ReportContext, session: DatabaseSession
) -> TrialBalanceResponse:
    debits, credits = await accounting_repository.trial_balance(
        session, context.company.id
    )
    return TrialBalanceResponse(
        total_debits=debits,
        total_credits=credits,
        net=debits - credits,
        balanced=debits == credits,
    )


@router.post("/opening-controls/sealed-preview", response_model=OpeningControlPreview)
async def preview_sealed_opening_state_controls(
    data: SealedOpeningPackageSelection,
    context: ReconcileContext,
) -> OpeningControlPreview:
    """Preview server-owned sealed evidence; accepts no client calculations."""
    if not settings.qbo_production_evidence_root:
        raise translate(AccountingNotFound("QBO source custody is not configured"))
    try:
        request = SealedOpeningPackageAdapter(
            Path(settings.qbo_production_evidence_root)
        ).resolve(data.package_identity, context=context)
        return preview_opening_controls(request)
    except (AccountingNotFound, AccountingValidation) as error:
        raise translate(error) from error


@router.post(
    "/opening-controls/sealed",
    response_model=OpeningControlResponse,
    status_code=status.HTTP_201_CREATED,
)
async def submit_sealed_opening_state_controls(
    data: SealedOpeningPackageSelection,
    context: ReconcileContext,
    session: DatabaseSession,
) -> OpeningControlResponse:
    if not settings.qbo_production_evidence_root:
        raise translate(AccountingNotFound("QBO source custody is not configured"))
    try:
        request = SealedOpeningPackageAdapter(
            Path(settings.qbo_production_evidence_root)
        ).resolve(data.package_identity, context=context)
        preview = preview_opening_controls(request)
        async with session.begin():
            row = await opening_control_service.submit(
                session,
                context=context,
                request=request,
                expected_digest=preview.evidence_digest,
            )
        return OpeningControlResponse.model_validate(row)
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.get("/opening-controls/{package_id}", response_model=OpeningControlDetail)
async def opening_state_control_detail(
    package_id: UUID, context: ReadContext, session: DatabaseSession
) -> OpeningControlDetail:
    row = await session.scalar(
        select(OpeningControlPackage).where(
            OpeningControlPackage.company_id == context.company.id,
            OpeningControlPackage.id == package_id,
        )
    )
    if row is None:
        raise translate(AccountingNotFound("Opening control package was not found"))
    snapshot = OpeningControlPreviewRequest.model_validate(row.evidence_snapshot)
    actor_ids = tuple(
        value
        for value in (row.prepared_by_user_id, row.approved_by_user_id)
        if value is not None
    )
    actor_rows = (
        await session.execute(
            select(User.id, User.display_name).where(User.id.in_(actor_ids))
        )
    ).all()
    actor_names: dict[UUID, str] = {
        actor_id: display_name for actor_id, display_name in actor_rows
    }
    lifecycle: list[dict[str, object]] = [
        {
            "state": "PREVIEWED",
            "at": row.created_at,
            "actor_role": "preparer",
            "actor_display_name": actor_names.get(
                row.prepared_by_user_id, "Unavailable"
            ),
        }
    ]
    lifecycle.append(
        {
            "state": "READY_FOR_REVIEW"
            if row.status == "READY_FOR_APPROVAL"
            else row.status,
            "at": row.applied_at or row.approved_at or row.created_at,
            "actor_role": "system" if row.status == "REVIEW_REQUIRED" else "reviewer",
            "actor_display_name": (
                actor_names.get(row.approved_by_user_id, "Pending")
                if row.approved_by_user_id
                else "Pending"
            ),
        }
    )
    return OpeningControlDetail(
        package=OpeningControlResponse.model_validate(row),
        trial_balance=snapshot.trial_balance,
        total_debits=row.total_debits,
        total_credits=row.total_credits,
        difference=row.total_debits - row.total_credits,
        equity_categories=tuple(
            sorted(
                {
                    line.equity_category
                    for line in snapshot.trial_balance
                    if line.equity_category
                }
            )
        ),
        ar_difference=(
            row.ar_control_balance - row.ar_subledger_balance
            if row.ar_control_balance is not None
            and row.ar_subledger_balance is not None
            else None
        ),
        ap_difference=(
            row.ap_control_balance - row.ap_subledger_balance
            if row.ap_control_balance is not None
            and row.ap_subledger_balance is not None
            else None
        ),
        source_as_of=row.source_as_of,
        cutoff_at=row.cutoff_at,
        lifecycle=tuple(lifecycle),
    )


@router.get(
    "/opening-controls/{package_id}/subledger/{family}",
    response_model=OpeningControlPage,
)
async def opening_state_subledger_detail(
    package_id: UUID,
    family: Literal["ar", "ap"],
    context: ReadContext,
    session: DatabaseSession,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
) -> OpeningControlPage:
    row = await session.scalar(
        select(OpeningControlPackage).where(
            OpeningControlPackage.company_id == context.company.id,
            OpeningControlPackage.id == package_id,
        )
    )
    if row is None:
        raise translate(AccountingNotFound("Opening control package was not found"))
    snapshot = OpeningControlPreviewRequest.model_validate(row.evidence_snapshot)
    values = snapshot.source_ar if family == "ar" else snapshot.source_ap
    ordered = sorted(
        values,
        key=lambda item: (
            item.party_identity,
            item.document_identity,
            item.source_identity,
        ),
    )
    items = tuple(
        item.model_dump(mode="json") for item in ordered[offset : offset + limit]
    )
    return OpeningControlPage(
        package_id=row.id, items=items, offset=offset, limit=limit, total=len(ordered)
    )


@router.get(
    "/opening-controls/{package_id}/exceptions",
    response_model=tuple[ControlExceptionView, ...],
)
async def opening_state_control_exceptions(
    package_id: UUID,
    context: ReadContext,
    session: DatabaseSession,
) -> tuple[ControlExceptionView, ...]:
    package = await session.scalar(
        select(OpeningControlPackage.id).where(
            OpeningControlPackage.company_id == context.company.id,
            OpeningControlPackage.id == package_id,
        )
    )
    if package is None:
        raise translate(AccountingNotFound("Opening control package was not found"))
    rows = await session.scalars(
        select(OpeningControlException)
        .where(
            OpeningControlException.company_id == context.company.id,
            OpeningControlException.package_id == package_id,
        )
        .order_by(
            OpeningControlException.control_family,
            OpeningControlException.exception_identity,
        )
    )
    return tuple(ControlExceptionView.model_validate(row) for row in rows.all())


@router.post(
    "/opening-controls/{package_id}/approve",
    response_model=OpeningControlResponse,
)
async def approve_opening_state_controls(
    package_id: UUID,
    data: OpeningControlTransition,
    context: OpeningApproveContext,
    session: DatabaseSession,
) -> OpeningControlResponse:
    try:
        async with session.begin():
            row = await opening_control_service.approve(
                session, context=context, package_id=package_id, transition=data
            )
        return OpeningControlResponse.model_validate(row)
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post(
    "/opening-controls/{package_id}/apply",
    response_model=OpeningControlResponse,
)
async def apply_opening_state_controls(
    package_id: UUID,
    data: OpeningControlApply,
    context: OpeningApproveContext,
    session: DatabaseSession,
) -> OpeningControlResponse:
    try:
        async with session.begin():
            row = await opening_control_service.mark_applied(
                session,
                context=context,
                package_id=package_id,
                journal_id=data.journal_id,
                transition=data,
            )
        return OpeningControlResponse.model_validate(row)
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


def _population_document(row: AccountingSourcePopulation) -> dict[str, object]:
    return {
        "id": str(row.id),
        "source_system": row.source_system,
        "population_key": row.population_key,
        "version": row.version,
        "as_of": row.as_of.isoformat(),
        "record_count": row.record_count,
        "manifest_digest": row.manifest_digest,
        "evidence_digest": row.evidence_digest,
        "status": row.status,
        "created_at": row.created_at.isoformat(),
    }


def _exception_document(row: AccountingOperationalException) -> dict[str, object]:
    return {
        "id": str(row.id),
        "population_id": str(row.population_id),
        "period_id": str(row.period_id) if row.period_id else None,
        "exception_identity": row.exception_identity,
        "family": row.family,
        "classification": row.classification,
        "severity": row.severity,
        "status": row.status,
        "operation_restriction": row.operation_restriction,
        "source_identity": row.source_identity,
        "native_identity": row.native_identity,
        "amount": str(row.amount) if row.amount is not None else None,
        "currency": row.currency,
        "description": row.description,
        "evidence_digest": row.evidence_digest,
        "recommendation": row.recommendation,
        "recommendation_digest": row.recommendation_digest,
        "resolution": row.resolution,
        "resolution_digest": row.resolution_digest,
        "version": row.version,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


@router.post("/source-populations", status_code=status.HTTP_201_CREATED)
async def register_accounting_source_population(
    data: SourcePopulationCreate,
    context: ReconcileContext,
    session: DatabaseSession,
) -> dict[str, object]:
    try:
        async with session.begin():
            row = await accounting_exception_governance_service.register_population(
                session,
                company_id=context.company.id,
                actor_id=context.user.id,
                draft=SourcePopulationDraft(**data.model_dump()),
            )
        return _population_document(row)
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.get("/source-populations")
async def list_accounting_source_populations(
    context: ReadContext,
    session: DatabaseSession,
    source_system: str | None = None,
    population_key: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> tuple[dict[str, object], ...]:
    query = select(AccountingSourcePopulation).where(
        AccountingSourcePopulation.company_id == context.company.id
    )
    if source_system is not None:
        query = query.where(AccountingSourcePopulation.source_system == source_system)
    if population_key is not None:
        query = query.where(AccountingSourcePopulation.population_key == population_key)
    rows = (
        await session.scalars(
            query.order_by(
                AccountingSourcePopulation.as_of.desc(),
                AccountingSourcePopulation.version.desc(),
            ).limit(limit)
        )
    ).all()
    return tuple(_population_document(row) for row in rows)


@router.post("/operational-exceptions", status_code=status.HTTP_201_CREATED)
async def record_accounting_operational_exception(
    data: OperationalExceptionCreate,
    context: ReconcileContext,
    session: DatabaseSession,
) -> dict[str, object]:
    try:
        async with session.begin():
            row = await accounting_exception_governance_service.record_exception(
                session,
                company_id=context.company.id,
                actor_id=context.user.id,
                draft=OperationalExceptionDraft(**data.model_dump()),
            )
        return _exception_document(row)
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.get("/operational-exceptions")
async def list_accounting_operational_exceptions(
    context: ReadContext,
    session: DatabaseSession,
    exception_status: str | None = Query(default=None, alias="status"),
    family: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> tuple[dict[str, object], ...]:
    query = select(AccountingOperationalException).where(
        AccountingOperationalException.company_id == context.company.id
    )
    if exception_status is not None:
        query = query.where(AccountingOperationalException.status == exception_status)
    if family is not None:
        query = query.where(AccountingOperationalException.family == family)
    rows = (
        await session.scalars(
            query.order_by(
                AccountingOperationalException.created_at.desc(),
                AccountingOperationalException.id,
            ).limit(limit)
        )
    ).all()
    return tuple(_exception_document(row) for row in rows)


@router.post("/operational-exceptions/{exception_id}/recommendation")
async def recommend_accounting_exception_resolution(
    exception_id: UUID,
    data: ExceptionRecommendationCreate,
    context: ReconcileContext,
    session: DatabaseSession,
) -> dict[str, object]:
    try:
        async with session.begin():
            row = await accounting_exception_governance_service.recommend(
                session,
                company_id=context.company.id,
                exception_id=exception_id,
                actor_id=context.user.id,
                expected_version=data.expected_version,
                recommendation=data.recommendation,
                evidence_digest=data.evidence_digest,
            )
        return _exception_document(row)
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.post("/operational-exceptions/{exception_id}/resolution")
async def resolve_accounting_operational_exception(
    exception_id: UUID,
    data: ExceptionResolutionCreate,
    context: ApproveContext,
    session: DatabaseSession,
) -> dict[str, object]:
    try:
        async with session.begin():
            row = await accounting_exception_governance_service.resolve(
                session,
                company_id=context.company.id,
                exception_id=exception_id,
                actor_id=context.user.id,
                expected_version=data.expected_version,
                disposition=data.disposition,
                resolution=data.resolution,
                evidence_digest=data.evidence_digest,
            )
        return _exception_document(row)
    except (AccountingNotFound, AccountingConflict, AccountingValidation) as error:
        raise translate(error) from error


@router.get("/intelligence-evidence")
async def accounting_intelligence_evidence(
    context: ReadContext,
    session: DatabaseSession,
) -> dict[str, object]:
    exceptions = tuple(
        (
            await session.scalars(
                select(AccountingOperationalException)
                .where(
                    AccountingOperationalException.company_id == context.company.id,
                    AccountingOperationalException.status.in_(
                        ("open", "held", "recommended")
                    ),
                )
                .order_by(
                    (AccountingOperationalException.severity == "blocking").desc(),
                    AccountingOperationalException.severity.desc(),
                    AccountingOperationalException.family,
                    AccountingOperationalException.id,
                )
            )
        ).all()
    )
    populations = tuple(
        (
            await session.scalars(
                select(AccountingSourcePopulation)
                .where(
                    AccountingSourcePopulation.company_id == context.company.id,
                    or_(
                        AccountingSourcePopulation.status == "sealed",
                        AccountingSourcePopulation.id.in_(
                            {row.population_id for row in exceptions}
                        ),
                    ),
                )
                .order_by(
                    AccountingSourcePopulation.source_system,
                    AccountingSourcePopulation.population_key,
                    AccountingSourcePopulation.version.desc(),
                )
            )
        ).all()
    )
    return {
        "contract": "twelvehats.accounting-intelligence-evidence.v1",
        "company_id": str(context.company.id),
        "investigation_owner": "Intelligence",
        "populations": [
            _population_document(row) for row in populations if row.status == "sealed"
        ],
        "historical_populations": [
            _population_document(row) for row in populations if row.status != "sealed"
        ],
        "exceptions": [_exception_document(row) for row in exceptions],
        "open_exception_count": len(exceptions),
        "blocking_exception_count": sum(
            row.severity == "blocking" for row in exceptions
        ),
        "restrictions_are_bounded": True,
        "limitations": [
            "recommendations are not accounting adjustments",
            "terminal resolution requires independent finance approval",
            "unaffected source identities and families remain operational",
        ],
    }
