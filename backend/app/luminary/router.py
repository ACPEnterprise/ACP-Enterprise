from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.business_economics.source_completeness import source_completeness_matrix
from app.business_economics.workspace import EconomicsWorkspaceService
from app.database.session import get_database_session
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import LuminaryPermission
from app.platform.permissions.dependencies import (
    require_all_permissions,
    require_permission,
)
from app.platform.reliability.correlation import current_correlation_id
from app.platform.reliability.failures import ClientRecovery, FailureCode, SafeFailure

from .owner_economics import ScenarioAssumption, ScenarioKind
from .planning import (
    PlanningAssessmentRequest,
    approve_assessment,
    current_assessment,
    save_assessment,
)
from .service import LuminaryNotFoundError, luminary_service

router = APIRouter(prefix="/api/v1/luminary", tags=["Luminary"])
Session = Annotated[AsyncSession, Depends(get_database_session)]
Reader = Annotated[
    AuthorizationContext, Depends(require_permission(LuminaryPermission.READ))
]
require_luminary_analyst = require_all_permissions(
    LuminaryPermission.READ,
    LuminaryPermission.ANALYZE,
)
Analyst = Annotated[AuthorizationContext, Depends(require_luminary_analyst)]


def _luminary_http_error(error: Exception) -> HTTPException:
    if isinstance(error, LuminaryNotFoundError):
        failure = SafeFailure(
            FailureCode.NOT_FOUND,
            "Luminary evidence was not found.",
            ClientRecovery.TERMINAL_FAILURE,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_404_NOT_FOUND, failure.detail())
    if isinstance(error, ValueError):
        failure = SafeFailure(
            FailureCode.VALIDATION,
            "Luminary request requires correction.",
            ClientRecovery.USER_CORRECTION_REQUIRED,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, failure.detail())
    failure = SafeFailure(
        FailureCode.INTERNAL_FAILURE,
        "Luminary is temporarily unavailable.",
        ClientRecovery.TEMPORARILY_UNAVAILABLE,
        current_correlation_id(),
    )
    return HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, failure.detail())


@router.post("/analyses", response_model=dict[str, object])
async def analyze(
    session: Session,
    context: Analyst,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> dict[str, object]:
    try:
        value = await luminary_service.analyze(
            session, context=context, period_start=start, period_end=end
        )
        await session.commit()
        return value
    except Exception as error:
        await session.rollback()
        raise _luminary_http_error(error) from error


@router.get("/briefing", response_model=dict[str, object])
async def briefing(
    session: Session,
    context: Reader,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> dict[str, object]:
    try:
        value = await luminary_service.latest(
            session, context=context, period_start=start, period_end=end
        )
        await session.commit()
        return value
    except Exception as error:
        await session.rollback()
        raise _luminary_http_error(error) from error


@router.get("/findings/{finding_id}", response_model=dict[str, object])
async def finding(
    finding_id: UUID, session: Session, context: Reader
) -> dict[str, object]:
    try:
        return await luminary_service.finding(
            session, context=context, finding_id=finding_id
        )
    except Exception as error:
        raise _luminary_http_error(error) from error


@router.get("/history", response_model=list[dict[str, object]])
async def history(
    session: Session, context: Reader, limit: Annotated[int, Query(ge=1, le=100)] = 24
) -> list[dict[str, object]]:
    try:
        return await luminary_service.history(session, context=context, limit=limit)
    except Exception as error:
        raise _luminary_http_error(error) from error


@router.get("/source-readiness", response_model=dict[str, object])
async def source_readiness(
    session: Session,
    context: Reader,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> dict[str, object]:
    """Truthful admission map; unavailable sources never become implied facts."""
    workspace = await EconomicsWorkspaceService().overview(
        session, context=context, period_start=start, period_end=end
    )
    return {
        "company_id": str(context.company.id),
        "branch_id": str(context.active_branch.id) if context.active_branch else None,
        "profitability": source_completeness_matrix(workspace),
        "sources": [
            {
                "domain": "business_economics",
                "state": "authoritative",
                "use": "profitability, revenue, admitted costs, attribution, quality, and lineage",
            },
            {
                "domain": "beacon",
                "state": "authoritative_reference",
                "use": "condition identity and workflow link; Beacon retains lifecycle",
            },
            {
                "domain": "jobs_customers_branches",
                "state": "admitted_through_economics",
                "use": "authoritative identity and rollup scope",
            },
            {
                "domain": "payroll_purchasing_inventory_accounting",
                "state": "admitted_through_economics",
                "use": "accepted measured cost provenance only",
            },
            {
                "domain": "scheduling_dispatch_operations",
                "state": "policy_required",
                "use": "no cross-domain association until an admitted measurement contract exists",
            },
            {
                "domain": "cash_collection",
                "state": "partial",
                "use": "native operational AR/payment/deposit evidence is available; Accounting cash totals remain separately gated",
            },
            {
                "domain": "cash_basis_accounting",
                "state": "external_gate",
                "use": "only admitted native Accounting reports may establish recognized cash-basis income or expense",
            },
        ],
        "limitations": [
            "Luminary does not infer Employee-to-Job attribution.",
            "Luminary does not infer causality or choose allocation policy.",
            "Luminary does not create Beacon workflow or operational mutations.",
            "Luminary treats work, obligations, settlement, deposit, and Accounting recognition as distinct events.",
        ],
    }


@router.get("/owner-economics", response_model=dict[str, object])
async def owner_economics_readonly(
    session: Session,
    context: Reader,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
    scenario_kind: Annotated[ScenarioKind | None, Query()] = None,
    change_basis_points: Annotated[int | None, Query(ge=-10_000, le=10_000)] = None,
) -> dict[str, object]:
    """Pure owner Economics projection; this path has no mutation authority."""
    try:
        scenario = (
            ScenarioAssumption(scenario_kind, change_basis_points)
            if scenario_kind is not None
            else None
        )
        if scenario_kind is None and change_basis_points is not None:
            raise ValueError("scenario kind is required for a changed assumption")
        return await luminary_service.owner_economics_readonly(
            session,
            context=context,
            period_start=start,
            period_end=end,
            scenario=scenario,
        )
    except Exception as error:
        raise _luminary_http_error(error) from error


@router.get("/lia/briefing", response_model=dict[str, object])
async def lia_briefing(
    session: Session,
    context: Reader,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> dict[str, object]:
    """Stable, permission-aware evidence contract; LIA remains a separate product."""
    return await briefing(session, context, start, end)


@router.get("/planning/current", response_model=dict[str, object])
async def planning_current(
    session: Session, context: Reader
) -> dict[str, object]:
    """Return the best available planning assessment before limitations."""
    try:
        return await current_assessment(session, context)
    except Exception as error:
        raise _luminary_http_error(error) from error


@router.post("/planning", response_model=dict[str, object])
async def planning_save(
    request: PlanningAssessmentRequest,
    session: Session,
    context: Analyst,
) -> dict[str, object]:
    """Persist a preliminary assessment for owner review; no financial posting."""
    try:
        value = await save_assessment(session, context, request)
        await session.commit()
        return value
    except Exception as error:
        await session.rollback()
        raise _luminary_http_error(error) from error


@router.post("/planning/{assessment_id}/approve", response_model=dict[str, object])
async def planning_approve(
    assessment_id: UUID,
    session: Session,
    context: Analyst,
) -> dict[str, object]:
    """Approve advisory planning inputs for downstream estimates."""
    try:
        value = await approve_assessment(session, context, assessment_id)
        await session.commit()
        return value
    except Exception as error:
        await session.rollback()
        raise _luminary_http_error(error) from error
