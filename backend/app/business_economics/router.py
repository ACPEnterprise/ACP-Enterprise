from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_database_session
from app.operational_measurement.foundation import (
    CONTRACT_VERSION as MEASUREMENT_VERSION,
)
from app.operational_measurement.foundation import (
    source_matrix as operational_measurement_source_matrix,
)
from app.operational_measurement.labor_evidence import (
    CONTRACT_VERSION as LABOR_EVIDENCE_VERSION,
)
from app.operational_measurement.labor_evidence import (
    source_readiness as labor_source_readiness,
)
from app.operational_measurement.productive_hour_readiness import (
    CONTRACT_VERSION as PRODUCTIVE_HOUR_READINESS_VERSION,
)
from app.operational_measurement.productive_hour_readiness import (
    downstream_contract as productive_hour_downstream_contract,
)
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import (
    AccountingPermission,
    AccountsPayablePermission,
    AssetPermission,
    CommunicationsPermission,
    EconomicsPolicyPermission,
    InvoicePermission,
    PaymentPermission,
    WorkforcePermission,
)
from app.platform.permissions.dependencies import (
    require_all_permissions,
    require_permission,
)
from app.platform.reliability.correlation import current_correlation_id
from app.platform.reliability.failures import ClientRecovery, FailureCode, SafeFailure

from .break_even_readiness import break_even_input_contract
from .capability_readiness import capability_readiness_matrix
from .cash_operational_service import CashOperationalEconomicsService
from .job_profitability_admission import (
    JobProfitabilityAdmissionError,
    JobProfitabilityAdmissionPayload,
    JobProfitabilityAdmissionRejected,
    JobProfitabilityAdmissionService,
    JobProfitabilityJobNotFound,
)
from .job_profitability_report import (
    JobProfitabilityEvidenceConflict,
    JobProfitabilityEvidenceUnavailable,
    JobProfitabilityReportNotFound,
    JobProfitabilityReportRequest,
    JobProfitabilityReportService,
)
from .operational_sources import OperationalSourceEconomicsService
from .owner_intelligence import (
    OwnerIntelligenceQuery,
    OwnerIntelligenceService,
    OwnerQuestion,
)
from .policy_administration import EconomicsPolicyAdministrationService
from .profitability_admission import ProfitabilityAdmissionError
from .profitability_persistence import ProfitabilityPersistenceError
from .result_history import EconomicsResultHistoryError, EconomicsResultHistoryService
from .source_completeness import source_completeness_matrix
from .workspace import EconomicsWorkspaceService

router = APIRouter(prefix="/api/v1/business-economics", tags=["Business Economics"])
Session = Annotated[AsyncSession, Depends(get_database_session)]
Reader = Annotated[
    AuthorizationContext,
    Depends(require_permission(EconomicsPolicyPermission.MEASUREMENT_READ)),
]
PolicyReader = Annotated[
    AuthorizationContext,
    Depends(require_permission(EconomicsPolicyPermission.READ)),
]
CashOperationalReader = Annotated[
    AuthorizationContext,
    Depends(
        require_all_permissions(
            EconomicsPolicyPermission.MEASUREMENT_READ,
            InvoicePermission.READ,
            PaymentPermission.READ,
            AccountsPayablePermission.REPORT_READ,
            AccountingPermission.REPORT_READ,
        )
    ),
]
OperationalSourceReader = Annotated[
    AuthorizationContext,
    Depends(
        require_all_permissions(
            EconomicsPolicyPermission.MEASUREMENT_READ,
            AssetPermission.READ,
            WorkforcePermission.READ,
            CommunicationsPermission.READ,
            AccountingPermission.REPORT_READ,
        )
    ),
]
Executor = Annotated[
    AuthorizationContext,
    Depends(require_permission(EconomicsPolicyPermission.MEASUREMENT_EXECUTE)),
]


@router.get("/capabilities", response_model=dict[str, object])
async def economics_capabilities(context: Reader) -> dict[str, object]:
    matrix = capability_readiness_matrix()
    return {
        **matrix,
        "company_id": str(context.company.id),
        "branch_id": str(context.active_branch.id) if context.active_branch else None,
    }


@router.get("/measurement-foundation", response_model=dict[str, object])
async def economics_measurement_foundation(context: Reader) -> dict[str, object]:
    """Expose policy-neutral source readiness and bounded future-consumer seams."""
    return {
        "contract_version": MEASUREMENT_VERSION,
        "company_id": str(context.company.id),
        "branch_id": str(context.active_branch.id) if context.active_branch else None,
        "source_matrix": operational_measurement_source_matrix(),
        "labor_evidence": {
            "contract_version": LABOR_EVIDENCE_VERSION,
            "relationship": (
                "Employee",
                "Job",
                "Appointment",
                "worked interval",
                "jobsite hours",
                "paid hours",
                "productive hours",
            ),
            "source_readiness": labor_source_readiness(),
        },
        "productive_hour_readiness": {
            "contract_version": PRODUCTIVE_HOUR_READINESS_VERSION,
            "dimensions": ("COMPANY", "BRANCH", "EMPLOYEE", "JOB"),
            "states": ("AVAILABLE", "PARTIAL", "ABSENT", "CONFLICTING"),
            "downstream_contract": productive_hour_downstream_contract(),
        },
        "break_even_input_readiness": break_even_input_contract(),
        "time_measures": (
            "PAID_TIME",
            "AVAILABLE_TIME",
            "SCHEDULED_TIME",
            "TRAVEL_TIME",
            "ARRIVAL_WAIT_TIME",
            "ACTIVE_JOB_TIME",
            "PAUSED_JOB_TIME",
            "NONPRODUCTIVE_TIME",
            "BREAK_TIME",
            "OVERTIME",
            "UNCLASSIFIED_TIME",
        ),
        "ratio_candidates": (
            "active_job_time_over_paid_time",
            "productive_time_over_available_time",
            "completed_work_time_over_paid_time",
            "scheduled_utilization",
            "capacity_utilization",
        ),
        "canonical_efficiency_kpi": None,
        "beacon_conditions": (
            "MEASUREMENT_INCOMPLETE",
            "PRODUCTIVE_TIME_DECLINING",
            "CONVERSION_CHANGE_OBSERVED",
            "COST_EVIDENCE_STALE",
        ),
        "beacon_thresholds": None,
        "lia_questions": (
            "What do we actually know about productive time?",
            "Why is this efficiency calculation incomplete?",
            "What evidence is missing?",
            "How has conversion changed?",
            "Which cost inputs are authoritative?",
        ),
        "model_lab": {
            "fact_input": "immutable digest-bound measurement snapshot",
            "parameter_input": "separate approved effective-dated policy/model version",
            "output": "separate modeled result with both lineage references",
            "arbitrary_formula_engine": False,
        },
        "mutation_authority": "none",
        "prohibited_outputs": (
            "pricing_change",
            "markup_change",
            "staffing_action",
            "employment_action",
            "accounting_posting",
            "causal_claim",
        ),
    }


@router.get("/workspace", response_model=dict[str, object])
async def economics_workspace(
    session: Session,
    context: Reader,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> dict[str, object]:
    try:
        return await EconomicsWorkspaceService().overview(
            session, context=context, period_start=start, period_end=end
        )
    except ValueError as error:
        failure = SafeFailure(
            FailureCode.VALIDATION,
            "Business Economics request requires correction.",
            ClientRecovery.USER_CORRECTION_REQUIRED,
            current_correlation_id(),
        )
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, failure.detail()
        ) from error


@router.get("/source-completeness", response_model=dict[str, object])
async def economics_source_completeness(
    session: Session,
    context: Reader,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> dict[str, object]:
    try:
        workspace = await EconomicsWorkspaceService().overview(
            session, context=context, period_start=start, period_end=end
        )
        return source_completeness_matrix(workspace)
    except ValueError as error:
        failure = SafeFailure(
            FailureCode.VALIDATION,
            "Business Economics source-completeness request requires correction.",
            ClientRecovery.USER_CORRECTION_REQUIRED,
            current_correlation_id(),
        )
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, failure.detail()
        ) from error


@router.get("/cash-operational", response_model=dict[str, object])
async def cash_operational_economics(
    session: Session,
    context: CashOperationalReader,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> dict[str, object]:
    """Separate earned work, operational obligations, and Accounting cash truth."""
    try:
        return await CashOperationalEconomicsService().overview(
            session, context=context, period_start=start, period_end=end
        )
    except ValueError as error:
        failure = SafeFailure(
            FailureCode.VALIDATION,
            "Cash and operational Economics request requires correction.",
            ClientRecovery.USER_CORRECTION_REQUIRED,
            current_correlation_id(),
        )
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, failure.detail()
        ) from error


@router.get("/operational-sources", response_model=dict[str, object])
async def operational_source_economics(
    session: Session,
    context: OperationalSourceReader,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> dict[str, object]:
    """Project bounded operational readiness without creating economic truth."""
    try:
        return await OperationalSourceEconomicsService().overview(
            session, context=context, period_start=start, period_end=end
        )
    except ValueError as error:
        failure = SafeFailure(
            FailureCode.VALIDATION,
            "Operational source Economics request requires correction.",
            ClientRecovery.USER_CORRECTION_REQUIRED,
            current_correlation_id(),
        )
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, failure.detail()
        ) from error


@router.post(
    "/jobs/{job_id}/profitability-report",
    response_model=dict[str, object],
)
async def job_profitability_report(
    job_id: UUID,
    payload: JobProfitabilityReportRequest,
    session: Session,
    context: Reader,
) -> dict[str, object]:
    """Return one tenant-scoped, admitted profitability report for a Job.

    This is intentionally a POST-shaped read operation so a caller must submit
    an explicit reporting period.  It has no mutation authority: the service
    reads native source evidence and an immutable admitted result only.
    """
    try:
        return await JobProfitabilityReportService().report(
            session,
            context=context,
            job_id=job_id,
            period_start=payload.period_start,
            period_end=payload.period_end,
        )
    except JobProfitabilityReportNotFound as error:
        failure = SafeFailure(
            FailureCode.NOT_FOUND,
            "The requested job profitability report was not found.",
            ClientRecovery.TERMINAL_FAILURE,
            current_correlation_id(),
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, failure.detail()) from error
    except (
        JobProfitabilityEvidenceUnavailable,
        JobProfitabilityEvidenceConflict,
    ) as error:
        failure = SafeFailure(
            FailureCode.RECONCILIATION_REQUIRED,
            "Authoritative job profitability evidence is not available.",
            ClientRecovery.RECONCILIATION_REQUIRED,
            current_correlation_id(),
        )
        raise HTTPException(status.HTTP_409_CONFLICT, failure.detail()) from error
    except ValueError as error:
        failure = SafeFailure(
            FailureCode.VALIDATION,
            "Job profitability report request requires correction.",
            ClientRecovery.USER_CORRECTION_REQUIRED,
            current_correlation_id(),
        )
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, failure.detail()
        ) from error


@router.post(
    "/jobs/{job_id}/profitability/admit",
    response_model=dict[str, object],
    status_code=status.HTTP_201_CREATED,
)
async def admit_job_profitability(
    job_id: UUID,
    payload: JobProfitabilityAdmissionPayload,
    session: Session,
    context: Executor,
) -> dict[str, object]:
    """Admit and persist one sealed, tenant-bound job profitability result."""
    try:
        return await JobProfitabilityAdmissionService().admit_and_persist(
            session,
            context=context,
            job_id=job_id,
            payload=payload,
        )
    except JobProfitabilityJobNotFound as error:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "The requested job was not found in the authorized company scope.",
        ) from error
    except JobProfitabilityAdmissionRejected as error:
        admission = error.admission
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "message": "Job profitability evidence was not admitted.",
                "admission_state": admission.state.value,
                "rejection_reasons": admission.rejection_reasons,
                "blocking_components": [
                    item.value for item in admission.blocking_components
                ],
                "authority_limitations": admission.authority_limitations,
            },
        ) from error
    except JobProfitabilityAdmissionError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Job profitability admission requires correction.",
        ) from error
    except (ProfitabilityAdmissionError, ProfitabilityPersistenceError) as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Job profitability evidence cannot become an admitted result.",
        ) from error
    except ValueError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Job profitability calculation requires correction.",
        ) from error


@router.get("/administration", response_model=dict[str, object])
async def economics_policy_administration(
    session: Session,
    context: PolicyReader,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> dict[str, object]:
    try:
        return await EconomicsPolicyAdministrationService().dashboard(
            session,
            context=context,
            period_start=start,
            period_end=end,
        )
    except ValueError as error:
        failure = SafeFailure(
            FailureCode.VALIDATION,
            "Economics policy administration request requires correction.",
            ClientRecovery.USER_CORRECTION_REQUIRED,
            current_correlation_id(),
        )
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, failure.detail()
        ) from error


@router.get("/results/{result_id}", response_model=dict[str, object])
async def economics_result(
    result_id: UUID, session: Session, context: Reader
) -> dict[str, object]:
    try:
        return await EconomicsWorkspaceService().detail(
            session, context=context, result_id=result_id
        )
    except LookupError as error:
        failure = SafeFailure(
            FailureCode.NOT_FOUND,
            "Business Economics result was not found.",
            ClientRecovery.TERMINAL_FAILURE,
            current_correlation_id(),
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, failure.detail()) from error


@router.get("/results/{result_id}/lineage", response_model=dict[str, object])
async def economics_result_lineage(
    result_id: UUID, session: Session, context: Reader
) -> dict[str, object]:
    try:
        lineage = await EconomicsResultHistoryService().lineage(
            session, context=context, result_id=result_id
        )
    except EconomicsResultHistoryError as error:
        failure = SafeFailure(
            FailureCode.NOT_FOUND,
            "Business Economics result history was not found.",
            ClientRecovery.TERMINAL_FAILURE,
            current_correlation_id(),
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, failure.detail()) from error
    successor_by_predecessor = {
        edge.predecessor_result_id: edge for edge in lineage.supersessions
    }
    predecessor_by_successor = {
        edge.successor_result_id: edge for edge in lineage.supersessions
    }
    return {
        "current_result_id": str(lineage.current.id),
        "results": [
            {
                "result_id": str(item.id),
                "authority_state": "current"
                if item.id == lineage.current.id
                else "historical",
                "result_digest": item.result_digest,
                "package_digest": item.package_digest,
                "computation_digest": item.computation_digest,
                "period_start": item.period_start.isoformat(),
                "period_end": item.period_end.isoformat(),
                "currency": item.currency,
                "predecessor_result_id": str(
                    predecessor_by_successor[item.id].predecessor_result_id
                )
                if item.id in predecessor_by_successor
                else None,
                "successor_result_id": str(
                    successor_by_predecessor[item.id].successor_result_id
                )
                if item.id in successor_by_predecessor
                else None,
                "supersession_reason": successor_by_predecessor[item.id].reason
                if item.id in successor_by_predecessor
                else None,
                "limitations": (item.explanation or {}).get("limitations", []),
            }
            for item in lineage.results
        ],
    }


@router.get("/owner-intelligence", response_model=dict[str, object])
async def owner_intelligence(
    session: Session,
    context: Reader,
    question: Annotated[OwnerQuestion, Query()],
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> dict[str, object]:
    try:
        return await OwnerIntelligenceService().answer(
            session,
            context=context,
            query=OwnerIntelligenceQuery(question, start, end),
        )
    except ValueError as error:
        failure = SafeFailure(
            FailureCode.VALIDATION,
            "Owner Intelligence request requires correction.",
            ClientRecovery.USER_CORRECTION_REQUIRED,
            current_correlation_id(),
        )
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, failure.detail()
        ) from error
