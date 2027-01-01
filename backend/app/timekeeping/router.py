"""Authenticated HTTP boundary for Workday Time authority."""

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import apply_database_tenant_context, get_database_session
from app.database.tenant_context import set_database_tenant_context
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.dependencies import (
    ResolvedAuthorization,
    require_any_permission,
    require_permission,
)
from app.platform.reliability.correlation import current_correlation_id
from app.platform.reliability.failures import ClientRecovery, FailureCode, SafeFailure
from app.payroll.permissions import PayrollPermission
from app.payroll.service import PayrollAuthorityService

from .commands import (
    CorrectJobWorkedInterval,
    CorrectTimeEntry,
    CreatePayPeriod,
    RecordJobClock,
    RecordManualTime,
    RecordPunch,
)
from .period_generation import ensure_scheduled_periods
from .contracts import (
    WorkdayAuthorizationError,
    WorkdayConflictError,
    WorkdayTimeError,
)
from .permissions import TimekeepingPermission
from .query_service import workday_time_queries
from .repository import timekeeping_repository
from .schemas import (
    ActiveJobClockView,
    AdminTimecardOperations,
    AdminTimecardReview,
    CorrectionInput,
    JobClockInput,
    JobClockResult,
    JobLaborActualsQueue,
    JobWorkedIntervalCorrectionInput,
    JobWorkedIntervalView,
    ManualTimeInput,
    PayPeriodCreateInput,
    PayPeriodView,
    PayrollInputEvidenceItem,
    PayrollInputProjectionView,
    PayrollTimeInputView,
    PunchInput,
    PunchResult,
    PunchState,
    TimecardView,
    TimeEntryView,
)
from .service import workday_time_service

router = APIRouter(prefix="/api/v1/timekeeping", tags=["Workday Time"])
Session = Annotated[AsyncSession, Depends(get_database_session)]
OwnPunch = Annotated[
    AuthorizationContext, Depends(require_permission(TimekeepingPermission.OWN_PUNCH))
]
OwnRead = Annotated[
    AuthorizationContext, Depends(require_permission(TimekeepingPermission.OWN_READ))
]
ManualEntry = Annotated[
    AuthorizationContext,
    Depends(require_permission(TimekeepingPermission.MANUAL_ENTRY)),
]
Correct = Annotated[
    AuthorizationContext, Depends(require_permission(TimekeepingPermission.CORRECT))
]
Approve = Annotated[
    AuthorizationContext, Depends(require_permission(TimekeepingPermission.APPROVE))
]
PayPeriodManage = Annotated[
    AuthorizationContext,
    Depends(require_permission(TimekeepingPermission.PAY_PERIOD_MANAGE)),
]
PayPeriodRead = Annotated[
    AuthorizationContext,
    Depends(
        require_any_permission(
            TimekeepingPermission.ADMIN_READ,
            TimekeepingPermission.PAY_PERIOD_MANAGE,
        )
    ),
]
AdminRead = Annotated[
    AuthorizationContext, Depends(require_permission(TimekeepingPermission.ADMIN_READ))
]
IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=128,
        description="Opaque client-generated retry identity",
    ),
]


def _error(value: WorkdayTimeError | WorkdayAuthorizationError) -> HTTPException:
    if isinstance(value, WorkdayAuthorizationError):
        failure = SafeFailure(
            FailureCode.FORBIDDEN,
            "Timekeeping authority does not permit this operation.",
            ClientRecovery.TERMINAL_FAILURE,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_403_FORBIDDEN, failure.detail())
    if isinstance(value, WorkdayConflictError):
        failure = SafeFailure(
            FailureCode.RESOURCE_STATE_CONFLICT,
            "Timekeeping operation conflicts with current authority.",
            ClientRecovery.RETRY_AFTER_REFRESH,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_409_CONFLICT, failure.detail())
    failure = SafeFailure(
        FailureCode.VALIDATION,
        "Timekeeping request requires correction.",
        ClientRecovery.USER_CORRECTION_REQUIRED,
        current_correlation_id(),
    )
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, failure.detail())


def _branch_and_timezone(context: AuthorizationContext) -> tuple[UUID | None, str]:
    if context.active_branch is None:
        return None, context.company.timezone
    return context.active_branch.id, context.active_branch.timezone


@router.post("/me/punches", response_model=PunchResult)
async def punch(
    payload: PunchInput,
    idempotency_key: IdempotencyKey,
    context: OwnPunch,
    session: Session,
) -> PunchResult:
    try:
        employee = await workday_time_queries.self_employee(session, context)
        branch_id, timezone_name = _branch_and_timezone(context)
        event, completed = await workday_time_service.record_punch(
            session,
            context=context,
            command=RecordPunch(
                employee_id=employee.id,
                branch_id=branch_id,
                kind=payload.action,
                occurred_at=datetime.now(timezone.utc),
                timezone=timezone_name,
                idempotency_key=idempotency_key,
                source_device_reference=payload.device_reference,
            ),
        )
        current = await workday_time_queries.state(
            session, context=context, employee_id=employee.id
        )
        return PunchResult(
            punch_id=event.id,
            action=payload.action,
            occurred_at=event.occurred_at,
            state=current,
            completed_entry=(
                workday_time_queries.entry_view(completed)
                if completed is not None
                else None
            ),
        )
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.get("/me/state", response_model=PunchState)
async def own_state(context: OwnRead, session: Session) -> PunchState:
    try:
        employee = await workday_time_queries.self_employee(session, context)
        return await workday_time_queries.state(
            session, context=context, employee_id=employee.id
        )
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.post("/me/job-clock", response_model=JobClockResult)
async def record_own_job_clock(
    payload: JobClockInput,
    idempotency_key: IdempotencyKey,
    context: OwnPunch,
    session: Session,
) -> JobClockResult:
    try:
        employee = await workday_time_queries.self_employee(session, context)
        if context.active_branch is None:
            raise WorkdayTimeError("active Branch is required for Job clock")
        event, completed = await workday_time_service.record_job_clock(
            session,
            context=context,
            command=RecordJobClock(
                employee_id=employee.id,
                branch_id=context.active_branch.id,
                job_id=payload.job_id,
                appointment_id=payload.appointment_id,
                kind=payload.action,
                occurred_at=datetime.now(timezone.utc),
                idempotency_key=idempotency_key,
            ),
        )
        return JobClockResult(
            event_id=event.id,
            action=payload.action,
            occurred_at=event.occurred_at,
            state=await workday_time_queries.active_job_clock(
                session, context=context, employee_id=employee.id
            ),
            completed_interval=(
                workday_time_queries.job_interval_view(completed)
                if completed is not None
                else None
            ),
        )
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.get("/me/job-clock", response_model=ActiveJobClockView)
async def own_active_job_clock(
    context: OwnRead, session: Session
) -> ActiveJobClockView:
    try:
        employee = await workday_time_queries.self_employee(session, context)
        return await workday_time_queries.active_job_clock(
            session, context=context, employee_id=employee.id
        )
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.post(
    "/job-intervals/{revision_id}/corrections",
    response_model=JobWorkedIntervalView,
)
async def correct_job_worked_interval(
    revision_id: UUID,
    payload: JobWorkedIntervalCorrectionInput,
    idempotency_key: IdempotencyKey,
    context: Correct,
    session: Session,
) -> JobWorkedIntervalView:
    try:
        result = await workday_time_service.correct_job_interval(
            session,
            context=context,
            command=CorrectJobWorkedInterval(
                revision_id=revision_id,
                start_at=payload.start_at,
                stop_at=payload.stop_at,
                reason=payload.reason,
                idempotency_key=idempotency_key,
            ),
        )
        return workday_time_queries.job_interval_view(result)
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.get(
    "/pay-periods/{pay_period_id}/employees/{employee_id}/payroll-input-projection",
    response_model=PayrollInputProjectionView,
)
async def payroll_input_projection(
    pay_period_id: UUID,
    employee_id: UUID,
    context: Approve,
    session: Session,
) -> PayrollInputProjectionView:
    period = await timekeeping_repository.pay_period_by_id(
        session, company_id=context.company.id, pay_period_id=pay_period_id
    )
    if period is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pay period not found.")
    try:
        value = await workday_time_service.payroll_input_projection(
            session, context=context, employee_id=employee_id, pay_period=period
        )
        return PayrollInputProjectionView(
            version=value.version,
            employee_id=value.employee_id,
            pay_period_id=value.pay_period_id,
            included=tuple(
                PayrollInputEvidenceItem(**item.__dict__) for item in value.included
            ),
            excluded=tuple(
                PayrollInputEvidenceItem(**item.__dict__) for item in value.excluded
            ),
            total_eligible_minutes=value.total_eligible_minutes,
            projection_digest=value.projection_digest,
        )
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.get("/me/timecard", response_model=TimecardView)
async def own_timecard(context: OwnRead, session: Session) -> TimecardView:
    try:
        return await workday_time_queries.own_timecard(session, context=context)
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.post("/entries/manual", response_model=TimeEntryView)
async def manual_entry(
    payload: ManualTimeInput,
    idempotency_key: IdempotencyKey,
    context: ManualEntry,
    session: Session,
) -> TimeEntryView:
    try:
        branch_id, _ = _branch_and_timezone(context)
        result = await workday_time_service.record_manual_time(
            session,
            context=context,
            command=RecordManualTime(
                employee_id=payload.employee_id,
                branch_id=branch_id,
                work_date=payload.work_date,
                timezone=payload.timezone,
                start_at=payload.start_at,
                end_at=payload.end_at,
                approved_duration_minutes=payload.approved_duration_minutes,
                reason=payload.reason,
                idempotency_key=idempotency_key,
            ),
        )
        return workday_time_queries.entry_view(result)
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.post("/entries/{revision_id}/corrections", response_model=TimeEntryView)
async def correct_entry(
    revision_id: UUID,
    payload: CorrectionInput,
    idempotency_key: IdempotencyKey,
    context: Correct,
    session: Session,
) -> TimeEntryView:
    try:
        result = await workday_time_service.correct(
            session,
            context=context,
            command=CorrectTimeEntry(
                revision_id=revision_id,
                start_at=payload.start_at,
                end_at=payload.end_at,
                approved_duration_minutes=payload.approved_duration_minutes,
                reason=payload.reason,
                correction_kind=payload.correction_kind,
                idempotency_key=idempotency_key,
            ),
        )
        return workday_time_queries.entry_view(result)
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.post("/entries/{revision_id}/submit", response_model=TimeEntryView)
async def submit_entry(
    revision_id: UUID,
    context: ResolvedAuthorization,
    session: Session,
) -> TimeEntryView:
    try:
        result = await workday_time_service.submit(
            session, context=context, revision_id=revision_id
        )
        return workday_time_queries.entry_view(result)
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.post("/entries/{revision_id}/approve", response_model=TimeEntryView)
async def approve_entry(
    revision_id: UUID,
    context: Approve,
    session: Session,
) -> TimeEntryView:
    try:
        result = await workday_time_service.approve(
            session, context=context, revision_id=revision_id
        )
        return workday_time_queries.entry_view(result)
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.get("/pay-periods/current", response_model=PayPeriodView | None)
async def current_pay_period(
    context: PayPeriodRead, session: Session
) -> PayPeriodView | None:
    set_database_tenant_context(
        context.company.id, tuple(context.authorized_branch_ids)
    )
    await apply_database_tenant_context(session)
    _, timezone_name = _branch_and_timezone(context)
    today = datetime.now(timezone.utc).astimezone(ZoneInfo(timezone_name)).date()
    value = await timekeeping_repository.pay_period_for_date(
        session, company_id=context.company.id, work_date=today
    )
    return workday_time_queries.pay_period_view(value) if value is not None else None


@router.get("/pay-periods", response_model=tuple[PayPeriodView, ...])
async def pay_periods(
    context: PayPeriodRead,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=52)] = 26,
) -> tuple[PayPeriodView, ...]:
    set_database_tenant_context(
        context.company.id, tuple(context.authorized_branch_ids)
    )
    await apply_database_tenant_context(session)
    effective_policy = await PayrollAuthorityService().resolve_policy(
        session,
        company_id=context.company.id,
        as_of_date=datetime.now(timezone.utc).date(),
    )
    if effective_policy is not None and context.has_permission(
        PayrollPermission.CALCULATION_EXECUTE
    ):
        timezone_name = _branch_and_timezone(context)[1]
        await ensure_scheduled_periods(
            session,
            context=context,
            policy=effective_policy,
            today=datetime.now(timezone.utc)
            .astimezone(ZoneInfo(timezone_name))
            .date(),
        )
    return await workday_time_queries.admin_pay_periods(
        session, context=context, limit=limit
    )


@router.post(
    "/admin/pay-periods",
    response_model=PayPeriodView,
    status_code=status.HTTP_201_CREATED,
)
async def create_pay_period(
    payload: PayPeriodCreateInput,
    idempotency_key: IdempotencyKey,
    context: PayPeriodManage,
    session: Session,
) -> PayPeriodView:
    """Create or recover one immutable Company-scoped office pay period."""
    _, timezone_name = _branch_and_timezone(context)
    effective_policy = await PayrollAuthorityService().resolve_policy(
        session,
        company_id=context.company.id,
        as_of_date=payload.period_start,
    )
    schedule_definition_id = (
        effective_policy.definition.schedule_definition_id
        if effective_policy is not None
        else f"office.{payload.pay_frequency}.v1"
    )
    schedule_version = (
        effective_policy.definition.schedule_version
        if effective_policy is not None
        else 1
    )
    try:
        value = await workday_time_service.create_pay_period(
            session,
            context=context,
            command=CreatePayPeriod(
                period_start=payload.period_start,
                period_end=payload.period_end,
                processing_date=payload.processing_date,
                payday=payload.payday,
                timezone=timezone_name,
                schedule_definition_id=schedule_definition_id,
                schedule_version=schedule_version,
                idempotency_key=idempotency_key,
            ),
        )
        return workday_time_queries.pay_period_view(value)
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.get("/admin/timecard-review", response_model=AdminTimecardReview)
async def admin_timecard_review(
    context: AdminRead, session: Session
) -> AdminTimecardReview:
    return await workday_time_queries.admin_review(session, context=context)


@router.get(
    "/admin/pay-periods/{pay_period_id}/timecards",
    response_model=AdminTimecardOperations,
)
async def admin_pay_period_timecards(
    pay_period_id: UUID, context: AdminRead, session: Session
) -> AdminTimecardOperations:
    try:
        return await workday_time_queries.admin_operations(
            session, context=context, pay_period_id=pay_period_id
        )
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.get(
    "/admin/pay-periods/{pay_period_id}/job-labor-actuals",
    response_model=JobLaborActualsQueue,
)
async def admin_job_labor_actuals(
    pay_period_id: UUID, context: AdminRead, session: Session
) -> JobLaborActualsQueue:
    try:
        return await workday_time_queries.job_labor_actuals(
            session, context=context, pay_period_id=pay_period_id
        )
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error


@router.get("/pay-periods/{pay_period_id}", response_model=PayPeriodView)
async def pay_period(
    pay_period_id: UUID, context: AdminRead, session: Session
) -> PayPeriodView:
    value = await timekeeping_repository.pay_period_by_id(
        session, company_id=context.company.id, pay_period_id=pay_period_id
    )
    if value is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pay period not found.")
    return workday_time_queries.pay_period_view(value)


@router.post(
    "/pay-periods/{pay_period_id}/employees/{employee_id}/payroll-time-input",
    response_model=PayrollTimeInputView,
)
async def seal_payroll_time_input(
    pay_period_id: UUID,
    employee_id: UUID,
    context: Approve,
    session: Session,
) -> PayrollTimeInputView:
    period = await timekeeping_repository.pay_period_by_id(
        session, company_id=context.company.id, pay_period_id=pay_period_id
    )
    if period is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pay period not found.")
    try:
        value = await workday_time_service.seal_payroll_input(
            session, context=context, employee_id=employee_id, pay_period=period
        )
        return PayrollTimeInputView(
            snapshot_id=value.snapshot_id,
            version=value.version,
            employee_id=value.employee_id,
            pay_period_id=value.pay_period_id,
            period_start=value.period_start,
            period_end=value.period_end,
            approved_revision_ids=tuple(
                item.revision_id for item in value.approved_entries
            ),
            total_approved_minutes=value.total_approved_minutes,
            snapshot_digest=value.snapshot_digest,
        )
    except (WorkdayTimeError, WorkdayAuthorizationError) as error:
        raise _error(error) from error
