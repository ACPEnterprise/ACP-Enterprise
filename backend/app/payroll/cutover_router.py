"""Protected Payroll cutover certification; contains no calculation or execution paths."""

from collections.abc import Awaitable, Callable
from datetime import date, datetime, timezone
from typing import Annotated, Literal, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_database_session
from app.events.schemas import BusinessEventCreate
from app.events.service import BusinessEventService
from app.events.types import EventType
from app.payroll.contracts import canonical_digest
from app.payroll.models import (
    EmployeeCompensationAuthorityVersion,
    PayrollCutoverBridgeEmployeeFactRevision,
    PayrollCutoverBridgePeriodRecord,
    PayrollCutoverFactRevision,
    PayrollCutoverReviewRecord,
    PayrollPaymentDestinationVersion,
    PayrollPayStatementRecord,
    PayrollProtectedInputEnvelope,
)
from app.payroll.permissions import PayrollPermission
from app.payroll.setup_router import _input_cipher
from app.platform.audit.service import AuditEntry, audit_service
from app.platform.employees.models import Employee
from app.platform.idempotency.contracts import (
    IdempotencyIdentity,
    canonical_request_digest,
)
from app.platform.idempotency.errors import reliability_http_error
from app.platform.idempotency.reliability import (
    AuthoritativeOutcome,
    MutationDisposition,
    MutationReliabilityError,
    MutationResult,
    RetentionClass,
    mutation_reliability_service,
)
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.dependencies import require_permission
from app.timekeeping.models import WorkdayTimeEntryRevision
from app.workforce.models import HistoricalWorkforceIdentity

router = APIRouter(
    prefix="/api/v1/payroll/cutover-review", tags=["Payroll Cutover Review"]
)
T = TypeVar("T")
Session = Annotated[AsyncSession, Depends(get_database_session)]
Read = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.CUTOVER_READ))
]
Owner = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.CUTOVER_OWNER_CERTIFY)),
]
Accountant = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.CUTOVER_ACCOUNTANT_CERTIFY)),
]
Approver = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.CUTOVER_APPROVE))
]

OWNER_FACTS = frozenset(
    {
        "employee_identity",
        "compensation_basis",
        "compensation_rate",
        "compensation_effective_date",
        "overtime_applicability",
        "w4_filing_status",
        "w4_step_2",
        "w4_step_3",
        "w4_step_4",
        "residence_jurisdiction",
        "work_jurisdiction",
        "deduction_applicability",
        "benefit_applicability",
        "final_quickbooks_period",
        "final_bridge_pay_date",
        "first_acp_period",
    }
)
ACCOUNTANT_FACTS = frozenset(
    {
        "gross_wages_ytd",
        "federal_taxable_wages_ytd",
        "federal_withholding_ytd",
        "social_security_wages_ytd",
        "social_security_employee_tax_ytd",
        "social_security_employer_tax_ytd",
        "medicare_wages_ytd",
        "medicare_employee_tax_ytd",
        "medicare_employer_tax_ytd",
        "state_local_ytd",
        "deduction_ytd",
        "benefit_ytd",
        "net_pay_ytd",
        "payroll_liabilities",
        "prior_period_coverage",
        "opening_ytd_boundary",
    }
)

# These are cutover-review facts, not a substitute for the native Payroll
# readiness projection.  The two legacy-boundary facts and the manual bridge
# periods describe historical reconciliation and must not prevent a new ACP
# pay period from being prepared when each Employee has an approved opening
# YTD baseline.  The remaining facts are the opening-balance/current authority
# evidence that native calculation still validates per Employee/company.
DEFERRED_HISTORICAL_FACTS = frozenset(
    {"final_quickbooks_period", "final_bridge_pay_date"}
)
OPENING_BASELINE_FACTS = frozenset(ACCOUNTANT_FACTS)
CURRENT_PAYROLL_FACTS = frozenset(
    (OWNER_FACTS - DEFERRED_HISTORICAL_FACTS) | OPENING_BASELINE_FACTS
)

BRIDGE_FACT_DEFINITIONS: tuple[dict[str, str], ...] = (
    {"key": "gross_wages", "label": "Gross wages", "owner": "accountant"},
    {"key": "regular_hours", "label": "Regular hours", "owner": "owner"},
    {"key": "regular_wages", "label": "Regular wages", "owner": "accountant"},
    {"key": "overtime_hours", "label": "Overtime hours", "owner": "owner"},
    {"key": "overtime_wages", "label": "Overtime wages", "owner": "accountant"},
    {"key": "other_earnings", "label": "Other earnings", "owner": "accountant"},
    {"key": "deductions", "label": "Deductions", "owner": "accountant"},
    {"key": "employee_taxes", "label": "Employee taxes", "owner": "accountant"},
    {"key": "employer_taxes", "label": "Employer taxes", "owner": "accountant"},
    {"key": "reimbursements", "label": "Reimbursements", "owner": "accountant"},
    {"key": "net_pay", "label": "Net check", "owner": "accountant"},
    {"key": "check_reference", "label": "Check number/reference", "owner": "owner"},
    {"key": "liability_impact", "label": "Liability impact", "owner": "accountant"},
    {"key": "payment_status", "label": "Payment status", "owner": "owner"},
    {
        "key": "tax_remittance_status",
        "label": "Tax/remittance status",
        "owner": "accountant",
    },
    {"key": "source_document", "label": "Source document", "owner": "owner"},
    {"key": "notes", "label": "Evidence notes", "owner": "owner"},
)


def _stage_evidence(
    session: AsyncSession,
    context: AuthorizationContext,
    event_type: EventType,
    action: str,
    resource_type: str,
    resource_id: UUID,
    details: dict[str, object],
) -> None:
    BusinessEventService.stage(
        session,
        BusinessEventCreate(
            event_type=event_type,
            entity_type=resource_type,
            entity_id=resource_id,
            company_id=context.company.id,
            user_id=context.user.id,
            payload=details,
        ),
    )
    audit_service.stage(
        session,
        AuditEntry(
            action=action,
            resource_type=resource_type,
            actor_user_id=context.user.id,
            company_id=context.company.id,
            resource_id=resource_id,
            details=details,
        ),
    )


class ReviewCreate(BaseModel):
    proposed_legacy_period_end: date | None = None
    proposed_acp_period_start: date | None = None
    opening_ytd_effective_date: date | None = None
    idempotency_key: str = Field(min_length=8, max_length=160)


class FactWrite(BaseModel):
    review_id: UUID
    expected_review_version: int = Field(ge=1)
    employee_id: UUID | None = None
    fact_key: str = Field(min_length=1, max_length=120)
    candidate_reference: dict[str, object] = Field(default_factory=dict)
    candidate_classification: str = Field(min_length=1, max_length=64)
    action: Literal["confirm", "correct", "provide", "not_applicable"]
    certifier_role: Literal["owner", "accountant"]
    certified_value: object | None = None
    idempotency_key: str = Field(min_length=8, max_length=160)


class BridgePeriodWrite(BaseModel):
    review_id: UUID
    expected_review_version: int = Field(ge=1)
    period_start: date
    period_end: date
    pay_date: date
    source_type: Literal[
        "manual_paper_check", "legacy_provider", "other_certified_external"
    ]
    source_reference: str = Field(min_length=1, max_length=240)
    idempotency_key: str = Field(min_length=8, max_length=160)


class BridgeFactWrite(BaseModel):
    expected_period_version: int = Field(ge=1)
    employee_id: UUID | None = None
    source_employee_reference: str | None = Field(default=None, max_length=240)
    fact_key: str = Field(min_length=1, max_length=120)
    certified_value: object
    certifier_role: Literal["owner", "accountant"]
    certify: bool = False
    idempotency_key: str = Field(min_length=8, max_length=160)


class BridgeCertification(BaseModel):
    certifier_role: Literal["owner", "accountant"]
    expected_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=8, max_length=160)


class CutoverApproval(BaseModel):
    expected_review_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=8, max_length=160)


async def _review(
    session: AsyncSession,
    company_id: UUID,
    review_id: UUID | None = None,
    *,
    for_update: bool = False,
) -> PayrollCutoverReviewRecord | None:
    query = select(PayrollCutoverReviewRecord).where(
        PayrollCutoverReviewRecord.company_id == company_id
    )
    if review_id is not None:
        query = query.where(PayrollCutoverReviewRecord.id == review_id)
    query = query.order_by(PayrollCutoverReviewRecord.version.desc())
    if for_update:
        query = query.with_for_update()
    return await session.scalar(query)


def _request_digest(command: BaseModel, **path: object) -> str:
    return canonical_request_digest(
        {
            **path,
            **command.model_dump(mode="python", exclude={"idempotency_key"}),
        }
    )


async def _execute_reliable(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    operation: str,
    idempotency_key: str,
    request_digest: str,
    mutate: Callable[[], Awaitable[AuthoritativeOutcome[T]]],
    recover: Callable[[UUID], Awaitable[T | None]],
) -> MutationResult[T]:
    try:
        return await mutation_reliability_service.execute(
            session,
            identity=IdempotencyIdentity(
                company_id=context.company.id,
                branch_id=context.active_branch.id if context.active_branch else None,
                operation=operation,
                idempotency_key=idempotency_key,
            ),
            actor_user_id=context.user.id,
            request_digest=request_digest,
            retention_class=RetentionClass.FINANCIAL_AUDIT,
            mutate=mutate,
            recover=recover,
        )
    except MutationReliabilityError as error:
        raise reliability_http_error(error) from error


async def _lock_cutover_aggregate(
    session: AsyncSession, company_id: UUID, aggregate: str
) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"),
        {"identity": f"payroll-cutover:{company_id}:{aggregate}"},
    )


def _fact_projection(
    value: PayrollCutoverFactRevision, *, original_state: str | None = None
) -> dict[str, object]:
    return {
        "id": str(value.id),
        "employee_id": str(value.employee_id) if value.employee_id else None,
        "fact_key": value.fact_key,
        "candidate_reference": value.candidate_reference,
        "candidate_classification": value.candidate_classification,
        "action": value.action,
        "certification_state": original_state or value.certification_state,
        "certifier_role": value.certifier_role,
        "certified_value": "••••" if value.protected_envelope_id else None,
        "certified_at": value.certified_at,
        "revision": value.revision,
        "evidence_digest": value.evidence_digest,
    }


@router.post("")
async def create_review(
    command: ReviewCreate, context: Owner, session: Session
) -> dict[str, object]:
    async def mutate() -> AuthoritativeOutcome[PayrollCutoverReviewRecord]:
        await _lock_cutover_aggregate(session, context.company.id, "review")
        existing = await _review(session, context.company.id, for_update=True)
        if existing is not None:
            raise HTTPException(
                409, "A Payroll cutover review already exists for this Company."
            )
        value = PayrollCutoverReviewRecord(
            company_id=context.company.id,
            version=1,
            lifecycle="draft",
            proposed_legacy_period_end=command.proposed_legacy_period_end,
            proposed_acp_period_start=command.proposed_acp_period_start,
            opening_ytd_effective_date=command.opening_ytd_effective_date,
            created_by_user_id=context.user.id,
        )
        session.add(value)
        await session.flush()
        _stage_evidence(
            session,
            context,
            EventType.PAYROLL_CUTOVER_REVIEW_CREATED,
            "payroll.cutover_review.created",
            "payroll_cutover_review",
            value.id,
            {"version": value.version},
        )
        return AuthoritativeOutcome(value, "payroll_cutover_review", value.id, 200)

    async def recover(result_id: UUID) -> PayrollCutoverReviewRecord | None:
        return await session.scalar(
            select(PayrollCutoverReviewRecord).where(
                PayrollCutoverReviewRecord.company_id == context.company.id,
                PayrollCutoverReviewRecord.id == result_id,
            )
        )

    result = await _execute_reliable(
        session,
        context=context,
        operation="payroll.cutover_review.create",
        idempotency_key=command.idempotency_key,
        request_digest=_request_digest(command),
        mutate=mutate,
        recover=recover,
    )
    value = result.value
    if result.disposition is MutationDisposition.REPLAYED:
        return {"id": str(value.id), "version": 1, "lifecycle": "draft"}
    return {"id": str(value.id), "version": value.version, "lifecycle": value.lifecycle}


@router.get("")
async def get_review(context: Read, session: Session) -> dict[str, object]:
    review = await _review(session, context.company.id)
    employees = tuple(
        (
            await session.scalars(
                select(Employee)
                .where(Employee.company_id == context.company.id)
                .order_by(Employee.display_name)
            )
        ).all()
    )
    if review is None:
        return {
            "review": None,
            "employees": [
                {
                    "id": str(e.id),
                    "display_name": e.display_name,
                    "status": e.status,
                    "payroll_classification": "REVIEW_REQUIRED",
                }
                for e in employees
            ],
            "facts": [],
            "bridge_periods": [],
        }
    facts = tuple(
        (
            await session.scalars(
                select(PayrollCutoverFactRevision)
                .where(
                    PayrollCutoverFactRevision.company_id == context.company.id,
                    PayrollCutoverFactRevision.review_id == review.id,
                    PayrollCutoverFactRevision.certification_state != "superseded",
                )
                .order_by(PayrollCutoverFactRevision.fact_key)
            )
        ).all()
    )
    periods = tuple(
        (
            await session.scalars(
                select(PayrollCutoverBridgePeriodRecord)
                .where(
                    PayrollCutoverBridgePeriodRecord.company_id == context.company.id,
                    PayrollCutoverBridgePeriodRecord.review_id == review.id,
                )
                .order_by(PayrollCutoverBridgePeriodRecord.period_start)
            )
        ).all()
    )
    return {
        "review": {
            "id": str(review.id),
            "version": review.version,
            "lifecycle": review.lifecycle,
            "proposed_legacy_period_end": review.proposed_legacy_period_end,
            "proposed_acp_period_start": review.proposed_acp_period_start,
            "opening_ytd_effective_date": review.opening_ytd_effective_date,
        },
        "employees": [
            {
                "id": str(e.id),
                "display_name": e.display_name,
                "status": e.status,
                "payroll_classification": "REVIEW_REQUIRED",
            }
            for e in employees
        ],
        "facts": [_fact_projection(f) for f in facts],
        "source_employees_awaiting_binding": [
            {
                "source": f.candidate_reference.get("source"),
                "source_id": f.candidate_reference.get("source_id"),
                "classification": "EMPLOYEE_ONBOARDING_REQUIRED",
            }
            for f in facts
            if f.employee_id is None
            and f.fact_key == "employee_identity"
            and f.action != "not_applicable"
        ],
        "bridge_periods": [
            {
                "id": str(p.id),
                "period_start": p.period_start,
                "period_end": p.period_end,
                "pay_date": p.pay_date,
                "source_type": p.source_type,
                "certification_state": p.certification_state,
                "source_reference": p.source_reference,
                "coverage_complete": p.coverage_complete,
                "version": p.version,
            }
            for p in periods
        ],
    }


@router.get("/historical-workforce")
async def historical_workforce(
    context: Read,
    session: Session,
    period_start: date = date(2026, 8, 15),
    period_end: date = date(2026, 8, 21),
    pay_date: date = date(2026, 8, 28),
) -> dict[str, object]:
    """Expose source workforce evidence without exposing sealed Payroll results."""
    if period_end < period_start or pay_date < period_end:
        raise HTTPException(422, "Historical Payroll dates are not chronological.")
    employees = tuple(
        (
            await session.scalars(
                select(Employee)
                .where(
                    Employee.company_id == context.company.id,
                    Employee.archived_at.is_(None),
                )
                .order_by(Employee.display_name, Employee.id)
            )
        ).all()
    )
    employee_ids = tuple(employee.id for employee in employees)
    identities = tuple(
        (
            await session.scalars(
                select(HistoricalWorkforceIdentity)
                .where(HistoricalWorkforceIdentity.company_id == context.company.id)
                .order_by(
                    HistoricalWorkforceIdentity.display_name,
                    HistoricalWorkforceIdentity.id,
                )
            )
        ).all()
    )
    identities_by_employee: dict[UUID, list[HistoricalWorkforceIdentity]] = {}
    source_only_identities: list[HistoricalWorkforceIdentity] = []
    for identity in identities:
        if identity.native_employee_id is not None:
            identities_by_employee.setdefault(identity.native_employee_id, []).append(
                identity
            )
        else:
            source_only_identities.append(identity)

    compensation_rows = (
        tuple(
            (
                await session.scalars(
                    select(EmployeeCompensationAuthorityVersion)
                    .where(
                        EmployeeCompensationAuthorityVersion.company_id
                        == context.company.id,
                        EmployeeCompensationAuthorityVersion.employee_id.in_(
                            employee_ids
                        ),
                        EmployeeCompensationAuthorityVersion.lifecycle.in_(
                            ("approved", "superseded")
                        ),
                        EmployeeCompensationAuthorityVersion.effective_start
                        <= period_end,
                        or_(
                            EmployeeCompensationAuthorityVersion.effective_end.is_(
                                None
                            ),
                            EmployeeCompensationAuthorityVersion.effective_end
                            >= period_start,
                        ),
                    )
                    .order_by(
                        EmployeeCompensationAuthorityVersion.employee_id,
                        EmployeeCompensationAuthorityVersion.effective_start.desc(),
                    )
                )
            ).all()
        )
        if employee_ids
        else ()
    )
    compensation_by_employee: dict[
        UUID, list[EmployeeCompensationAuthorityVersion]
    ] = {}
    for compensation_version in compensation_rows:
        compensation_by_employee.setdefault(
            compensation_version.employee_id, []
        ).append(compensation_version)

    time_rows = (
        tuple(
            (
                await session.scalars(
                    select(WorkdayTimeEntryRevision)
                    .where(
                        WorkdayTimeEntryRevision.company_id == context.company.id,
                        WorkdayTimeEntryRevision.employee_id.in_(employee_ids),
                        WorkdayTimeEntryRevision.work_date >= period_start,
                        WorkdayTimeEntryRevision.work_date <= period_end,
                    )
                    .order_by(
                        WorkdayTimeEntryRevision.employee_id,
                        WorkdayTimeEntryRevision.entry_id,
                        WorkdayTimeEntryRevision.revision_number.desc(),
                    )
                )
            ).all()
        )
        if employee_ids
        else ()
    )
    current_time: dict[tuple[UUID, UUID], WorkdayTimeEntryRevision] = {}
    for time_revision in time_rows:
        current_time.setdefault(
            (time_revision.employee_id, time_revision.entry_id), time_revision
        )
    time_by_employee: dict[UUID, list[WorkdayTimeEntryRevision]] = {}
    for time_revision in current_time.values():
        time_by_employee.setdefault(time_revision.employee_id, []).append(time_revision)

    bridge_periods = tuple(
        (
            await session.scalars(
                select(PayrollCutoverBridgePeriodRecord).where(
                    PayrollCutoverBridgePeriodRecord.company_id == context.company.id,
                    PayrollCutoverBridgePeriodRecord.period_start == period_start,
                    PayrollCutoverBridgePeriodRecord.period_end == period_end,
                    PayrollCutoverBridgePeriodRecord.pay_date == pay_date,
                    PayrollCutoverBridgePeriodRecord.certification_state
                    != "superseded",
                )
            )
        ).all()
    )
    bridge_ids = tuple(value.id for value in bridge_periods)
    bridge_facts = (
        tuple(
            (
                await session.scalars(
                    select(PayrollCutoverBridgeEmployeeFactRevision).where(
                        PayrollCutoverBridgeEmployeeFactRevision.company_id
                        == context.company.id,
                        PayrollCutoverBridgeEmployeeFactRevision.bridge_period_id.in_(
                            bridge_ids
                        ),
                        PayrollCutoverBridgeEmployeeFactRevision.certification_state
                        != "superseded",
                    )
                )
            ).all()
        )
        if bridge_ids
        else ()
    )
    facts_by_employee: dict[UUID, list[PayrollCutoverBridgeEmployeeFactRevision]] = {}
    facts_by_source: dict[str, list[PayrollCutoverBridgeEmployeeFactRevision]] = {}
    for fact in bridge_facts:
        if fact.employee_id is not None:
            facts_by_employee.setdefault(fact.employee_id, []).append(fact)
        if fact.source_employee_reference is not None:
            facts_by_source.setdefault(fact.source_employee_reference, []).append(fact)

    def employment_status(employee: Employee) -> tuple[str, bool]:
        if employee.hire_date and employee.hire_date > period_end:
            return "NOT_EMPLOYED_AS_OF_PERIOD", False
        if employee.termination_date and employee.termination_date < period_start:
            return "NOT_EMPLOYED_AS_OF_PERIOD", False
        if employee.status == "active":
            return "ACTIVE_AS_OF_PERIOD", True
        if employee.hire_date and (
            employee.termination_date is None
            or employee.termination_date >= period_start
        ):
            return "FORMER_EMPLOYEE_IN_PERIOD", True
        return "STATUS_AS_OF_UNAVAILABLE", False

    def source_employment_status(
        identity: HistoricalWorkforceIdentity,
    ) -> tuple[str, bool]:
        effective_at = identity.evidence_metadata.get("status_effective_at")
        effective_date: date | None = None
        if isinstance(effective_at, str):
            try:
                effective_date = datetime.fromisoformat(effective_at).date()
            except ValueError:
                effective_date = None
        if effective_date is not None and identity.source_status == "TERMINATED":
            if effective_date > period_end:
                return "FORMER_EMPLOYEE_IN_PERIOD", True
            if effective_date < period_start:
                return "NOT_EMPLOYED_AS_OF_PERIOD", False
            return "FORMER_EMPLOYEE_IN_PERIOD", True
        return "STATUS_AS_OF_UNAVAILABLE", False

    result: list[dict[str, object]] = []
    for employee in employees:
        status_as_of, eligible_as_of = employment_status(employee)
        employee_compensation = compensation_by_employee.get(employee.id, [])
        employee_time = sorted(
            time_by_employee.get(employee.id, []), key=lambda value: value.work_date
        )
        employee_facts = facts_by_employee.get(employee.id, [])
        employee_identities = identities_by_employee.get(employee.id, [])
        result.append(
            {
                "employee_id": str(employee.id),
                "employee_number": employee.employee_number,
                "display_name": employee.display_name,
                "historical_position": employee.job_title,
                "current_status": employee.status,
                "employment_status_as_of": status_as_of,
                "employment_eligible_as_of": eligible_as_of,
                "hire_date": employee.hire_date,
                "termination_date": employee.termination_date,
                "historical_identities": [
                    {
                        "source_system": value.source_system,
                        "source_identity": value.source_identity,
                        "source_status": value.source_status,
                        "lifecycle_state": value.lifecycle_state,
                        "provenance_reference": value.provenance_reference,
                        "evidence_digest": value.evidence_digest,
                    }
                    for value in employee_identities
                ],
                "compensation": [
                    {
                        "authority_version": value.authority_version,
                        "lifecycle": value.lifecycle,
                        "effective_start": value.effective_start,
                        "effective_end": value.effective_end,
                        "compensation_type": value.compensation_type,
                        "hourly_rate": value.hourly_rate,
                        "salary_amount": value.salary_amount,
                        "salary_frequency": value.salary_frequency,
                        "additional_earning_types": value.additional_earning_types,
                        "recurring_components": value.recurring_components,
                        "evidence_digest": value.decision_evidence_digest,
                    }
                    for value in employee_compensation
                ],
                "time_records": [
                    {
                        "work_date": value.work_date,
                        "state": value.state,
                        "provenance": value.provenance,
                        "approved_duration_minutes": value.approved_duration_minutes,
                        "evidence_digest": value.evidence_digest,
                    }
                    for value in employee_time
                ],
                "variable_pay_and_deduction_evidence": sorted(
                    {value.fact_key for value in employee_facts}
                ),
                "source_provenance": sorted(
                    {
                        *[value.provenance_reference for value in employee_identities],
                        *[
                            f"bridge:{period.source_reference}"
                            for period in bridge_periods
                        ],
                        *[
                            f"bridge-evidence:{value.evidence_digest}"
                            for value in employee_facts
                        ],
                        *[
                            f"time-evidence:{value.evidence_digest}"
                            for value in employee_time
                        ],
                    }
                ),
            }
        )
    for identity in source_only_identities:
        status_as_of, eligible_as_of = source_employment_status(identity)
        identity_facts = facts_by_source.get(identity.source_identity, [])
        result.append(
            {
                "employee_id": None,
                "employee_number": None,
                "display_name": identity.display_name,
                "historical_position": None,
                "current_status": identity.source_status or identity.lifecycle_state,
                "employment_status_as_of": status_as_of,
                "employment_eligible_as_of": eligible_as_of,
                "hire_date": None,
                "termination_date": None,
                "historical_identities": [
                    {
                        "source_system": identity.source_system,
                        "source_identity": identity.source_identity,
                        "source_status": identity.source_status,
                        "lifecycle_state": identity.lifecycle_state,
                        "provenance_reference": identity.provenance_reference,
                        "evidence_digest": identity.evidence_digest,
                        "evidence_metadata": identity.evidence_metadata,
                        "unresolved_reason": identity.unresolved_reason,
                    }
                ],
                "compensation": [],
                "time_records": [],
                "variable_pay_and_deduction_evidence": sorted(
                    {value.fact_key for value in identity_facts}
                ),
                "source_provenance": sorted(
                    {
                        identity.provenance_reference,
                        *[
                            f"bridge-evidence:{value.evidence_digest}"
                            for value in identity_facts
                        ],
                    }
                ),
            }
        )
    return {
        "period_start": period_start,
        "period_end": period_end,
        "pay_date": pay_date,
        "employees": result,
        "bridge_periods": [
            {
                "period_start": value.period_start,
                "period_end": value.period_end,
                "pay_date": value.pay_date,
                "source_type": value.source_type,
                "source_reference": value.source_reference,
                "certification_state": value.certification_state,
            }
            for value in bridge_periods
        ],
        "sealed_answer_key_excluded": True,
        "limitations": [
            "This view exposes source workforce evidence only; it never returns calculated QuickBooks or ACP Payroll results.",
            "Protected bridge values remain sealed; fact keys, certification state, and evidence provenance are visible.",
        ],
    }


@router.get("/completion-readiness")
async def completion_readiness(context: Read, session: Session) -> dict[str, object]:
    """Return a value-free bridge/YTD completion queue; never calculate Payroll."""

    review = await _review(session, context.company.id)
    employees = tuple(
        (
            await session.scalars(
                select(Employee)
                .where(Employee.company_id == context.company.id)
                .order_by(Employee.display_name, Employee.id)
            )
        ).all()
    )
    periods: tuple[PayrollCutoverBridgePeriodRecord, ...] = ()
    facts: tuple[PayrollCutoverBridgeEmployeeFactRevision, ...] = ()
    if review is not None:
        periods = tuple(
            (
                await session.scalars(
                    select(PayrollCutoverBridgePeriodRecord)
                    .where(
                        PayrollCutoverBridgePeriodRecord.company_id
                        == context.company.id,
                        PayrollCutoverBridgePeriodRecord.review_id == review.id,
                        PayrollCutoverBridgePeriodRecord.certification_state
                        != "superseded",
                    )
                    .order_by(PayrollCutoverBridgePeriodRecord.period_start)
                )
            ).all()
        )
        facts = tuple(
            (
                await session.scalars(
                    select(PayrollCutoverBridgeEmployeeFactRevision).where(
                        PayrollCutoverBridgeEmployeeFactRevision.company_id
                        == context.company.id,
                        PayrollCutoverBridgeEmployeeFactRevision.certification_state
                        != "superseded",
                    )
                )
            ).all()
        )
    fact_keys = {item["key"] for item in BRIDGE_FACT_DEFINITIONS}
    facts_by_subject: dict[tuple[UUID, UUID], set[str]] = {}
    for fact in facts:
        if fact.employee_id is not None:
            facts_by_subject.setdefault(
                (fact.bridge_period_id, fact.employee_id), set()
            ).add(fact.fact_key)
    employee_rows: list[dict[str, object]] = []
    for employee in employees:
        latest_statement = await session.scalar(
            select(PayrollPayStatementRecord)
            .where(
                PayrollPayStatementRecord.company_id == context.company.id,
                PayrollPayStatementRecord.employee_id == employee.id,
                PayrollPayStatementRecord.lifecycle.in_(("issued", "superseded")),
            )
            .order_by(PayrollPayStatementRecord.created_at.desc())
            .limit(1)
        )
        period_rows = []
        for period in periods:
            present = facts_by_subject.get((period.id, employee.id), set())
            if not present:
                continue
            period_rows.append(
                {
                    "bridge_period_id": str(period.id),
                    "period_start": period.period_start,
                    "period_end": period.period_end,
                    "pay_date": period.pay_date,
                    "certification_state": period.certification_state,
                    "present_fact_keys": sorted(present & fact_keys),
                    "missing_fact_keys": sorted(fact_keys - present),
                }
            )
        employee_rows.append(
            {
                "employee_id": str(employee.id),
                "display_name": employee.display_name,
                "employment_status": employee.status,
                "operational_reactivation_required": False,
                "bridge_periods": period_rows,
                "bridge_population_state": (
                    "RECORDED" if period_rows else "EMPLOYEE_PERIOD_SELECTION_REQUIRED"
                ),
                "acp_ytd_state": (
                    latest_statement.ytd_status if latest_statement else "unavailable"
                ),
                "final_paper_check_recording": (
                    "AVAILABLE_WITHOUT_REACTIVATION"
                    if employee.status in {"inactive", "terminated"}
                    else "NOT_APPLICABLE"
                ),
            }
        )
    return {
        "review_state": review.lifecycle if review else "NOT_STARTED",
        "calculation_performed": False,
        "payroll_executed": False,
        "money_moved": False,
        "required_bridge_fields": BRIDGE_FACT_DEFINITIONS,
        "period_selection_state": "RECORDED"
        if periods
        else "PHYSICAL_EVIDENCE_REQUIRED",
        "employees": employee_rows,
        "final_check_recording_path": "/payroll#manual-bridge-payroll",
        "accounting_requirements": (
            "approved_payroll_run",
            "approved_account_mappings",
            "posted_journal_and_gl_lines",
            "liability_and_settlement_evidence",
            "opening_ytd_certification",
            "employee_identity_and_cutoff_lineage",
        ),
    }


@router.get("/employees/{employee_id}")
async def employee_review(
    employee_id: UUID, context: Read, session: Session
) -> dict[str, object]:
    employee = await session.scalar(
        select(Employee).where(
            Employee.company_id == context.company.id, Employee.id == employee_id
        )
    )
    if employee is None:
        raise HTTPException(404, "Payroll cutover Employee was not found.")
    facts = tuple(
        (
            await session.scalars(
                select(PayrollCutoverFactRevision)
                .where(
                    PayrollCutoverFactRevision.company_id == context.company.id,
                    PayrollCutoverFactRevision.employee_id == employee_id,
                    PayrollCutoverFactRevision.certification_state != "superseded",
                )
                .order_by(PayrollCutoverFactRevision.fact_key)
            )
        ).all()
    )
    return {
        "employee": {
            "id": str(employee.id),
            "display_name": employee.display_name,
            "status": employee.status,
        },
        "facts": [_fact_projection(f) for f in facts],
    }


async def _write_fact(
    command: FactWrite,
    context: AuthorizationContext,
    session: AsyncSession,
    *,
    certified: bool,
) -> PayrollCutoverFactRevision:
    review = await _review(
        session, context.company.id, command.review_id, for_update=True
    )
    if review is None:
        raise HTTPException(404, "Payroll cutover review was not found.")
    if review.version != command.expected_review_version:
        raise HTTPException(
            409, "Payroll cutover review changed; refresh before saving."
        )
    allowed_candidate_keys = {
        "source",
        "source_id",
        "as_of",
        "evidence_digest",
        "classification",
    }
    if set(command.candidate_reference) - allowed_candidate_keys:
        raise HTTPException(
            422, "Candidate references may contain source metadata only."
        )
    if (
        command.employee_id
        and await session.scalar(
            select(Employee.id).where(
                Employee.company_id == context.company.id,
                Employee.id == command.employee_id,
            )
        )
        is None
    ):
        raise HTTPException(404, "Payroll cutover Employee was not found.")
    required = "accountant" if command.fact_key in ACCOUNTANT_FACTS else "owner"
    if certified and command.certifier_role != required:
        raise HTTPException(
            403,
            f"{required.title()} certification authority is required for this fact.",
        )
    previous = await session.scalar(
        select(PayrollCutoverFactRevision)
        .where(
            PayrollCutoverFactRevision.company_id == context.company.id,
            PayrollCutoverFactRevision.review_id == review.id,
            PayrollCutoverFactRevision.employee_id == command.employee_id,
            PayrollCutoverFactRevision.fact_key == command.fact_key,
            PayrollCutoverFactRevision.certification_state != "superseded",
        )
        .order_by(PayrollCutoverFactRevision.revision.desc())
        .with_for_update()
    )
    envelope_id = None
    protected_digest = None
    if command.action != "not_applicable":
        if command.certified_value is None:
            raise HTTPException(
                422, "A value is required; blank is never converted to zero."
            )
        cipher = _input_cipher()
        if cipher is None:
            raise HTTPException(
                503, "Protected Payroll input configuration is unavailable."
            )
        key_id, nonce, ciphertext, protected_digest = cipher.encrypt(
            company_id=context.company.id, payload={"value": command.certified_value}
        )
        envelope = PayrollProtectedInputEnvelope(
            company_id=context.company.id,
            key_id=key_id,
            nonce=nonce,
            ciphertext=ciphertext,
            content_digest=protected_digest,
            created_by_user_id=context.user.id,
        )
        session.add(envelope)
        await session.flush()
        envelope_id = envelope.id
    revision = 1 if previous is None else previous.revision + 1
    content = {
        "company_id": str(context.company.id),
        "review_id": str(review.id),
        "employee_id": str(command.employee_id) if command.employee_id else None,
        "fact_key": command.fact_key,
        "candidate_reference": command.candidate_reference,
        "candidate_classification": command.candidate_classification,
        "action": command.action,
        "state": "certified" if certified else "draft",
        "role": command.certifier_role,
        "revision": revision,
        "protected_digest": protected_digest,
    }
    value = PayrollCutoverFactRevision(
        company_id=context.company.id,
        review_id=review.id,
        employee_id=command.employee_id,
        fact_key=command.fact_key,
        candidate_reference=command.candidate_reference,
        candidate_classification=command.candidate_classification,
        protected_envelope_id=envelope_id,
        action=command.action,
        certification_state="certified" if certified else "draft",
        certifier_role=command.certifier_role,
        actor_user_id=context.user.id,
        certified_at=datetime.now(timezone.utc) if certified else None,
        revision=revision,
        supersedes_revision_id=previous.id if previous else None,
        idempotency_key=command.idempotency_key,
        evidence_digest=canonical_digest(content),
    )
    if previous:
        previous.certification_state = "superseded"
    session.add(value)
    review.lifecycle = "certification_in_progress"
    review.version += 1
    review.updated_at = datetime.now(timezone.utc)
    await session.flush()
    _stage_evidence(
        session,
        context,
        EventType.PAYROLL_CUTOVER_FACT_REVISED,
        "payroll.cutover_fact.certified"
        if certified
        else "payroll.cutover_fact.drafted",
        "payroll_cutover_fact",
        value.id,
        {
            "fact_key": command.fact_key,
            "employee_id": str(command.employee_id) if command.employee_id else None,
            "revision": revision,
            "certifier_role": command.certifier_role,
            "protected_value_present": envelope_id is not None,
        },
    )
    return value


async def _reliable_fact_write(
    command: FactWrite,
    context: AuthorizationContext,
    session: AsyncSession,
    *,
    certified: bool,
) -> dict[str, object]:
    operation = (
        "payroll.cutover_review.certify_fact"
        if certified
        else "payroll.cutover_review.save_fact"
    )

    async def mutate() -> AuthoritativeOutcome[PayrollCutoverFactRevision]:
        value = await _write_fact(command, context, session, certified=certified)
        return AuthoritativeOutcome(value, "payroll_cutover_fact", value.id, 200)

    async def recover(result_id: UUID) -> PayrollCutoverFactRevision | None:
        return await session.scalar(
            select(PayrollCutoverFactRevision).where(
                PayrollCutoverFactRevision.company_id == context.company.id,
                PayrollCutoverFactRevision.id == result_id,
            )
        )

    result = await _execute_reliable(
        session,
        context=context,
        operation=operation,
        idempotency_key=command.idempotency_key,
        request_digest=_request_digest(command, certified=certified),
        mutate=mutate,
        recover=recover,
    )
    return _fact_projection(
        result.value, original_state="certified" if certified else "draft"
    )


@router.post("/facts")
async def save_fact(
    command: FactWrite, context: Owner, session: Session
) -> dict[str, object]:
    return await _reliable_fact_write(command, context, session, certified=False)


@router.post("/certifications")
async def certify_fact(
    command: FactWrite, context: Read, session: Session
) -> dict[str, object]:
    permission = (
        PayrollPermission.CUTOVER_ACCOUNTANT_CERTIFY
        if command.certifier_role == "accountant"
        else PayrollPermission.CUTOVER_OWNER_CERTIFY
    )
    if not context.has_permission(permission):
        raise HTTPException(403, "Required cutover certification authority is missing.")
    return await _reliable_fact_write(command, context, session, certified=True)


@router.post("/bridge-periods")
async def create_bridge_period(
    command: BridgePeriodWrite, context: Owner, session: Session
) -> dict[str, object]:
    if (
        command.period_end < command.period_start
        or command.pay_date < command.period_end
    ):
        raise HTTPException(422, "Bridge Payroll dates are invalid.")

    async def mutate() -> AuthoritativeOutcome[PayrollCutoverBridgePeriodRecord]:
        review = await _review(
            session, context.company.id, command.review_id, for_update=True
        )
        if review is None:
            raise HTTPException(404, "Payroll cutover review was not found.")
        if review.version != command.expected_review_version:
            raise HTTPException(
                409, "Payroll cutover review changed; refresh before saving."
            )
        overlap = await session.scalar(
            select(PayrollCutoverBridgePeriodRecord.id).where(
                PayrollCutoverBridgePeriodRecord.company_id == context.company.id,
                PayrollCutoverBridgePeriodRecord.review_id == review.id,
                PayrollCutoverBridgePeriodRecord.certification_state != "superseded",
                and_(
                    PayrollCutoverBridgePeriodRecord.period_start <= command.period_end,
                    PayrollCutoverBridgePeriodRecord.period_end >= command.period_start,
                ),
            )
        )
        if overlap is not None:
            raise HTTPException(
                409, "Bridge Payroll period overlaps existing certified history."
            )
        value = PayrollCutoverBridgePeriodRecord(
            company_id=context.company.id,
            review_id=review.id,
            period_start=command.period_start,
            period_end=command.period_end,
            pay_date=command.pay_date,
            source_type=command.source_type,
            certification_state="draft",
            source_reference=command.source_reference,
            coverage_complete=False,
            version=1,
            actor_user_id=context.user.id,
            idempotency_key=command.idempotency_key,
            evidence_digest=canonical_digest(command.model_dump(mode="json")),
        )
        session.add(value)
        review.version += 1
        review.updated_at = datetime.now(timezone.utc)
        await session.flush()
        _stage_evidence(
            session,
            context,
            EventType.PAYROLL_CUTOVER_BRIDGE_REVISED,
            "payroll.cutover_bridge_period.drafted",
            "payroll_cutover_bridge_period",
            value.id,
            {
                "period_start": command.period_start.isoformat(),
                "period_end": command.period_end.isoformat(),
                "pay_date": command.pay_date.isoformat(),
                "source_type": command.source_type,
            },
        )
        return AuthoritativeOutcome(
            value, "payroll_cutover_bridge_period", value.id, 200
        )

    async def recover(result_id: UUID) -> PayrollCutoverBridgePeriodRecord | None:
        return await session.scalar(
            select(PayrollCutoverBridgePeriodRecord).where(
                PayrollCutoverBridgePeriodRecord.company_id == context.company.id,
                PayrollCutoverBridgePeriodRecord.id == result_id,
            )
        )

    result = await _execute_reliable(
        session,
        context=context,
        operation="payroll.cutover_review.create_bridge_period",
        idempotency_key=command.idempotency_key,
        request_digest=_request_digest(command),
        mutate=mutate,
        recover=recover,
    )
    existing = result.value
    return {
        "id": str(existing.id),
        "certification_state": "draft",
        "externally_calculated": True,
    }


@router.post("/bridge-periods/{bridge_period_id}/facts")
async def write_bridge_fact(
    bridge_period_id: UUID, command: BridgeFactWrite, context: Read, session: Session
) -> dict[str, object]:
    permission = (
        PayrollPermission.CUTOVER_ACCOUNTANT_CERTIFY
        if command.certifier_role == "accountant"
        else PayrollPermission.CUTOVER_OWNER_CERTIFY
    )
    if not context.has_permission(permission):
        raise HTTPException(403, "Required bridge certification authority is missing.")
    if (command.employee_id is None) == (command.source_employee_reference is None):
        raise HTTPException(
            422,
            "Select exactly one ACP Employee or unresolved source Employee reference.",
        )

    async def mutate() -> AuthoritativeOutcome[
        PayrollCutoverBridgeEmployeeFactRevision
    ]:
        period = await session.scalar(
            select(PayrollCutoverBridgePeriodRecord)
            .where(
                PayrollCutoverBridgePeriodRecord.company_id == context.company.id,
                PayrollCutoverBridgePeriodRecord.id == bridge_period_id,
            )
            .with_for_update()
        )
        if period is None:
            raise HTTPException(404, "Bridge Payroll period was not found.")
        if period.version != command.expected_period_version:
            raise HTTPException(
                409, "Bridge Payroll period changed; refresh before saving."
            )
        if (
            command.employee_id
            and await session.scalar(
                select(Employee.id).where(
                    Employee.company_id == context.company.id,
                    Employee.id == command.employee_id,
                )
            )
            is None
        ):
            raise HTTPException(404, "Bridge Payroll Employee was not found.")
        previous = await session.scalar(
            select(PayrollCutoverBridgeEmployeeFactRevision)
            .where(
                PayrollCutoverBridgeEmployeeFactRevision.company_id
                == context.company.id,
                PayrollCutoverBridgeEmployeeFactRevision.bridge_period_id
                == bridge_period_id,
                PayrollCutoverBridgeEmployeeFactRevision.employee_id
                == command.employee_id,
                PayrollCutoverBridgeEmployeeFactRevision.source_employee_reference
                == command.source_employee_reference,
                PayrollCutoverBridgeEmployeeFactRevision.fact_key == command.fact_key,
            )
            .order_by(PayrollCutoverBridgeEmployeeFactRevision.revision.desc())
            .with_for_update()
        )
        cipher = _input_cipher()
        if cipher is None:
            raise HTTPException(
                503, "Protected Payroll input configuration is unavailable."
            )
        key_id, nonce, ciphertext, protected_digest = cipher.encrypt(
            company_id=context.company.id, payload={"value": command.certified_value}
        )
        envelope = PayrollProtectedInputEnvelope(
            company_id=context.company.id,
            key_id=key_id,
            nonce=nonce,
            ciphertext=ciphertext,
            content_digest=protected_digest,
            created_by_user_id=context.user.id,
        )
        session.add(envelope)
        await session.flush()
        value = PayrollCutoverBridgeEmployeeFactRevision(
            company_id=context.company.id,
            bridge_period_id=bridge_period_id,
            employee_id=command.employee_id,
            source_employee_reference=command.source_employee_reference,
            fact_key=command.fact_key,
            protected_envelope_id=envelope.id,
            certification_state="certified" if command.certify else "draft",
            certifier_role=command.certifier_role,
            actor_user_id=context.user.id,
            revision=1 if previous is None else previous.revision + 1,
            idempotency_key=command.idempotency_key,
            evidence_digest=canonical_digest(
                {
                    "period": str(bridge_period_id),
                    "employee": str(command.employee_id)
                    if command.employee_id
                    else None,
                    "source_employee_reference": command.source_employee_reference,
                    "fact_key": command.fact_key,
                    "protected_digest": protected_digest,
                }
            ),
        )
        if previous:
            previous.certification_state = "superseded"
        session.add(value)
        period.version += 1
        await session.flush()
        _stage_evidence(
            session,
            context,
            EventType.PAYROLL_CUTOVER_BRIDGE_REVISED,
            "payroll.cutover_bridge_fact.certified"
            if command.certify
            else "payroll.cutover_bridge_fact.drafted",
            "payroll_cutover_bridge_fact",
            value.id,
            {
                "bridge_period_id": str(bridge_period_id),
                "employee_id": str(command.employee_id)
                if command.employee_id
                else None,
                "fact_key": command.fact_key,
                "revision": value.revision,
                "protected_value_present": True,
            },
        )
        return AuthoritativeOutcome(value, "payroll_cutover_bridge_fact", value.id, 200)

    async def recover(
        result_id: UUID,
    ) -> PayrollCutoverBridgeEmployeeFactRevision | None:
        return await session.scalar(
            select(PayrollCutoverBridgeEmployeeFactRevision).where(
                PayrollCutoverBridgeEmployeeFactRevision.company_id
                == context.company.id,
                PayrollCutoverBridgeEmployeeFactRevision.id == result_id,
            )
        )

    result = await _execute_reliable(
        session,
        context=context,
        operation="payroll.cutover_review.write_bridge_fact",
        idempotency_key=command.idempotency_key,
        request_digest=_request_digest(command, bridge_period_id=bridge_period_id),
        mutate=mutate,
        recover=recover,
    )
    value = result.value
    return {
        "id": str(value.id),
        "certification_state": "certified" if command.certify else "draft",
        "certified_value": "••••",
    }


@router.post("/bridge-periods/{bridge_period_id}/certify")
async def certify_bridge_period(
    bridge_period_id: UUID,
    command: BridgeCertification,
    context: Read,
    session: Session,
) -> dict[str, object]:
    permission = (
        PayrollPermission.CUTOVER_ACCOUNTANT_CERTIFY
        if command.certifier_role == "accountant"
        else PayrollPermission.CUTOVER_OWNER_CERTIFY
    )
    if not context.has_permission(permission):
        raise HTTPException(
            403, "Required bridge-period certification authority is missing."
        )

    async def mutate() -> AuthoritativeOutcome[PayrollCutoverBridgePeriodRecord]:
        period = await session.scalar(
            select(PayrollCutoverBridgePeriodRecord)
            .where(
                PayrollCutoverBridgePeriodRecord.company_id == context.company.id,
                PayrollCutoverBridgePeriodRecord.id == bridge_period_id,
            )
            .with_for_update()
        )
        if period is None:
            raise HTTPException(404, "Bridge Payroll period was not found.")
        if period.version != command.expected_version:
            raise HTTPException(
                409, "Bridge Payroll period changed; refresh before certifying."
            )
        facts = int(
            await session.scalar(
                select(func.count())
                .select_from(PayrollCutoverBridgeEmployeeFactRevision)
                .where(
                    PayrollCutoverBridgeEmployeeFactRevision.company_id
                    == context.company.id,
                    PayrollCutoverBridgeEmployeeFactRevision.bridge_period_id
                    == bridge_period_id,
                    PayrollCutoverBridgeEmployeeFactRevision.certification_state
                    == "certified",
                )
            )
            or 0
        )
        if facts == 0:
            raise HTTPException(
                409, "Bridge Employee facts must be certified before period coverage."
            )
        now = datetime.now(timezone.utc)
        if command.certifier_role == "owner":
            period.owner_certified_by_user_id = context.user.id
            period.owner_certified_at = now
        else:
            period.accountant_certified_by_user_id = context.user.id
            period.accountant_certified_at = now
        period.coverage_complete = (
            period.owner_certified_at is not None
            and period.accountant_certified_at is not None
        )
        period.certification_state = (
            "certified"
            if period.coverage_complete
            else f"{command.certifier_role}_certified"
        )
        period.version += 1
        _stage_evidence(
            session,
            context,
            EventType.PAYROLL_CUTOVER_BRIDGE_REVISED,
            "payroll.cutover_bridge_period.certified",
            "payroll_cutover_bridge_period",
            period.id,
            {
                "version": period.version,
                "certified_fact_count": facts,
                "externally_calculated": True,
            },
        )
        return AuthoritativeOutcome(
            period, "payroll_cutover_bridge_period", period.id, 200
        )

    async def recover(result_id: UUID) -> PayrollCutoverBridgePeriodRecord | None:
        return await session.scalar(
            select(PayrollCutoverBridgePeriodRecord).where(
                PayrollCutoverBridgePeriodRecord.company_id == context.company.id,
                PayrollCutoverBridgePeriodRecord.id == result_id,
            )
        )

    result = await _execute_reliable(
        session,
        context=context,
        operation="payroll.cutover_review.certify_bridge_period",
        idempotency_key=command.idempotency_key,
        request_digest=_request_digest(command, bridge_period_id=bridge_period_id),
        mutate=mutate,
        recover=recover,
    )
    period = result.value
    role_timestamp = (
        period.owner_certified_at
        if command.certifier_role == "owner"
        else period.accountant_certified_at
    )
    other_timestamp = (
        period.accountant_certified_at
        if command.certifier_role == "owner"
        else period.owner_certified_at
    )
    original_complete = bool(
        role_timestamp is not None
        and other_timestamp is not None
        and other_timestamp <= role_timestamp
    )
    return {
        "id": str(period.id),
        "certification_state": (
            "certified" if original_complete else f"{command.certifier_role}_certified"
        ),
        "coverage_complete": original_complete,
        "externally_calculated": True,
    }


async def _gates(
    context: AuthorizationContext, session: AsyncSession
) -> dict[str, object]:
    review = await _review(session, context.company.id)
    if review is None:
        return {"status": "BLOCKED", "blockers": ["CUTOVER_REVIEW_MISSING"]}
    facts = tuple(
        (
            await session.scalars(
                select(PayrollCutoverFactRevision).where(
                    PayrollCutoverFactRevision.company_id == context.company.id,
                    PayrollCutoverFactRevision.review_id == review.id,
                    PayrollCutoverFactRevision.certification_state == "certified",
                )
            )
        ).all()
    )
    present = {f.fact_key for f in facts}
    periods = tuple(
        (
            await session.scalars(
                select(PayrollCutoverBridgePeriodRecord).where(
                    PayrollCutoverBridgePeriodRecord.company_id == context.company.id,
                    PayrollCutoverBridgePeriodRecord.review_id == review.id,
                )
            )
        ).all()
    )
    blockers = [
        f"FACT_MISSING:{key}"
        for key in sorted((OWNER_FACTS | ACCOUNTANT_FACTS) - present)
    ]
    if not periods:
        blockers.append("MANUAL_BRIDGE_HISTORY_NOT_REVIEWED")
    if any(
        not p.coverage_complete or p.certification_state != "certified" for p in periods
    ):
        blockers.append("MANUAL_BRIDGE_PERIOD_UNCERTIFIED")
    if any(
        value.employee_id is None
        and value.fact_key == "employee_identity"
        and value.action != "not_applicable"
        for value in facts
    ):
        blockers.append("EMPLOYEE_ONBOARDING_REQUIRED")
    current_missing = [
        f"FACT_MISSING:{key}"
        for key in sorted(CURRENT_PAYROLL_FACTS - present)
    ]
    deferred_missing = [
        f"FACT_MISSING:{key}"
        for key in sorted(DEFERRED_HISTORICAL_FACTS - present)
    ]
    if not periods:
        deferred_missing.append("MANUAL_BRIDGE_HISTORY_NOT_REVIEWED")
    elif any(
        not p.coverage_complete or p.certification_state != "certified" for p in periods
    ):
        deferred_missing.append("MANUAL_BRIDGE_PERIOD_UNCERTIFIED")
    return {
        "status": "BLOCKED" if blockers else "READY_FOR_CUTOVER_APPROVAL",
        "blockers": blockers,
        "review_id": str(review.id),
        "payroll_execution_enabled": False,
        "gate_evaluation": {
            # The inventory has 32 named fact keys plus the manual bridge
            # history gate, for the 33 cutover gates used by the operator
            # review.  Keep that historical gate separate from native Payroll.
            "total_gates": len(OWNER_FACTS | ACCOUNTANT_FACTS) + 1,
            "current_payroll_prerequisites": {
                "count": len(CURRENT_PAYROLL_FACTS),
                "missing": current_missing,
                "blocks_native_calculation": True,
                "scope": "approved employee/company opening authority and current payroll inputs",
            },
            "deferred_historical_reconciliation": {
                "count": len(DEFERRED_HISTORICAL_FACTS) + 1,
                "missing": deferred_missing,
                "blocks_native_calculation": False,
                "scope": "QuickBooks boundary and manual bridge history; complete separately without duplicating native payroll",
            },
        },
    }


@router.get("/gates")
async def gates(context: Read, session: Session) -> dict[str, object]:
    return await _gates(context, session)


@router.post("/approve")
async def approve(
    command: CutoverApproval, context: Approver, session: Session
) -> dict[str, object]:
    async def mutate() -> AuthoritativeOutcome[PayrollCutoverReviewRecord]:
        result = await _gates(context, session)
        if result["status"] != "READY_FOR_CUTOVER_APPROVAL":
            raise HTTPException(409, "Payroll cutover gates remain incomplete.")
        review = await _review(session, context.company.id, for_update=True)
        assert review is not None
        if review.version != command.expected_review_version:
            raise HTTPException(
                409, "Payroll cutover review changed; refresh before approval."
            )
        review.lifecycle = "approved"
        review.approved_by_user_id = context.user.id
        review.approved_at = datetime.now(timezone.utc)
        review.version += 1
        _stage_evidence(
            session,
            context,
            EventType.PAYROLL_CUTOVER_REVIEW_APPROVED,
            "payroll.cutover_review.approved",
            "payroll_cutover_review",
            review.id,
            {"version": review.version, "payroll_execution_enabled": False},
        )
        return AuthoritativeOutcome(review, "payroll_cutover_review", review.id, 200)

    async def recover(result_id: UUID) -> PayrollCutoverReviewRecord | None:
        return await session.scalar(
            select(PayrollCutoverReviewRecord).where(
                PayrollCutoverReviewRecord.company_id == context.company.id,
                PayrollCutoverReviewRecord.id == result_id,
            )
        )

    await _execute_reliable(
        session,
        context=context,
        operation="payroll.cutover_review.approve",
        idempotency_key=command.idempotency_key,
        request_digest=_request_digest(command),
        mutate=mutate,
        recover=recover,
    )
    return {"status": "APPROVED", "payroll_execution_enabled": False}


@router.get("/direct-deposit-readiness")
async def direct_deposit_readiness(
    context: Read, session: Session
) -> dict[str, object]:
    destination_count = int(
        await session.scalar(
            select(func.count())
            .select_from(PayrollPaymentDestinationVersion)
            .where(PayrollPaymentDestinationVersion.company_id == context.company.id)
        )
        or 0
    )
    blockers = [
        "DIRECT_DEPOSIT_PROVIDER_NOT_CONFIGURED",
        "EMPLOYER_FUNDING_ACCOUNT_NOT_CONFIGURED",
        "KYC_UNDERWRITING_NOT_COMPLETE",
        "ACH_ORIGINATION_NOT_AUTHORIZED",
        "FUNDING_CUTOFF_RULES_NOT_CONFIGURED",
        "RETURN_NOC_PROCESS_NOT_CONFIGURED",
        "SETTLEMENT_RECONCILIATION_NOT_CONFIGURED",
    ]
    if destination_count == 0:
        blockers += [
            "EMPLOYEE_PAYMENT_DESTINATIONS_NOT_ENROLLED",
            "EMPLOYEE_PAYMENT_AUTHORIZATION_NOT_CAPTURED",
        ]
    return {
        "status": "BLOCKED",
        "blockers": blockers,
        "employee_destination_count": destination_count,
        "can_initiate_ach": False,
    }
