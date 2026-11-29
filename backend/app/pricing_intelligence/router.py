from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_database_session
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import EconomicsPolicyPermission
from app.platform.permissions.dependencies import require_permission

from .schemas import (
    ApprovalRequest,
    BenchmarkCreate,
    BenchmarkItem,
    CalculationRunItem,
    ObjectiveCreate,
    ObjectiveItem,
    PreviewRequest,
)
from .service import pricing_intelligence_service

router = APIRouter(prefix="/api/v1/pricing-intelligence", tags=["Pricing Intelligence"])
Session = Annotated[AsyncSession, Depends(get_database_session)]
Reader = Annotated[
    AuthorizationContext,
    Depends(require_permission(EconomicsPolicyPermission.READ)),
]
Manager = Annotated[
    AuthorizationContext,
    Depends(require_permission(EconomicsPolicyPermission.DRAFT)),
]
Approver = Annotated[
    AuthorizationContext,
    Depends(require_permission(EconomicsPolicyPermission.APPROVE)),
]


def _http_error(error: Exception) -> HTTPException:
    if isinstance(error, LookupError):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Pricing resource not found.")
    if isinstance(error, RuntimeError):
        return HTTPException(
            status.HTTP_409_CONFLICT, "Pricing resource changed; refresh and retry."
        )
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        "Pricing request requires correction.",
    )


@router.get("/objectives", response_model=list[ObjectiveItem])
async def objectives(context: Reader, session: Session) -> list[ObjectiveItem]:
    return [
        ObjectiveItem.model_validate(value)
        for value in await pricing_intelligence_service.list_objectives(
            session, context=context
        )
    ]


@router.post(
    "/objectives", response_model=ObjectiveItem, status_code=status.HTTP_201_CREATED
)
async def create_objective(
    payload: ObjectiveCreate, context: Manager, session: Session
) -> ObjectiveItem:
    try:
        return ObjectiveItem.model_validate(
            await pricing_intelligence_service.create_objective(
                session, context=context, payload=payload
            )
        )
    except (ValueError, RuntimeError) as error:
        raise _http_error(error) from error


@router.post("/objectives/{objective_id}/approve", response_model=ObjectiveItem)
async def approve_objective(
    objective_id: UUID,
    payload: ApprovalRequest,
    context: Approver,
    session: Session,
) -> ObjectiveItem:
    try:
        return ObjectiveItem.model_validate(
            await pricing_intelligence_service.approve_objective(
                session,
                context=context,
                objective_id=objective_id,
                expected_version=payload.expected_version,
                reason=payload.reason,
            )
        )
    except (LookupError, RuntimeError, ValueError) as error:
        raise _http_error(error) from error


@router.get("/benchmarks", response_model=list[BenchmarkItem])
async def benchmarks(context: Reader, session: Session) -> list[BenchmarkItem]:
    return [
        BenchmarkItem.model_validate(value)
        for value in await pricing_intelligence_service.list_benchmarks(
            session, context=context
        )
    ]


@router.post(
    "/benchmarks", response_model=BenchmarkItem, status_code=status.HTTP_201_CREATED
)
async def create_benchmark(
    payload: BenchmarkCreate, context: Manager, session: Session
) -> BenchmarkItem:
    return BenchmarkItem.model_validate(
        await pricing_intelligence_service.create_benchmark(
            session, context=context, payload=payload
        )
    )


@router.post("/benchmarks/{benchmark_id}/approve", response_model=BenchmarkItem)
async def approve_benchmark(
    benchmark_id: UUID, context: Approver, session: Session
) -> BenchmarkItem:
    try:
        return BenchmarkItem.model_validate(
            await pricing_intelligence_service.approve_benchmark(
                session, context=context, benchmark_id=benchmark_id
            )
        )
    except (LookupError, RuntimeError) as error:
        raise _http_error(error) from error


@router.post(
    "/previews", response_model=CalculationRunItem, status_code=status.HTTP_201_CREATED
)
async def preview(
    payload: PreviewRequest, context: Manager, session: Session
) -> CalculationRunItem:
    try:
        return CalculationRunItem.model_validate(
            await pricing_intelligence_service.preview(
                session, context=context, payload=payload
            )
        )
    except (LookupError, RuntimeError, ValueError) as error:
        raise _http_error(error) from error


@router.get("/previews", response_model=list[CalculationRunItem])
async def previews(context: Reader, session: Session) -> list[CalculationRunItem]:
    return [
        CalculationRunItem.model_validate(value)
        for value in await pricing_intelligence_service.list_runs(
            session, context=context
        )
    ]
