from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.session import get_database_session
from app.field_service.activities import field_activity_service
from app.field_service.artifacts import field_artifact_service
from app.field_service.errors import (
    FieldServiceConflict,
    FieldServiceError,
    FieldServiceNotFound,
)
from app.field_service.field_purchase_schemas import (
    FieldPurchaseCreate,
    FieldPurchaseDispositionInput,
    FieldPurchaseExtractionInput,
    FieldPurchaseOut,
)
from app.field_service.field_purchases import field_purchase_service
from app.field_service.mobile_context import mobile_field_context
from app.field_service.schemas import (
    ApprovalInput,
    FieldActivityInput,
    FieldActivityOut,
    FieldArtifactFinalizeInput,
    FieldArtifactIntentInput,
    FieldArtifactIntentOut,
    FieldArtifactOut,
    FieldContinuationInput,
    FieldContinuationOut,
    FieldEquipmentProjection,
    FieldEstimatePresentation,
    FieldHistoryProjection,
    FieldHostedCheckoutInput,
    FieldJobSources,
    FieldJobState,
    FieldPriceBookItem,
    FieldReadinessProjection,
    HandoffInput,
    Itinerary,
    NonBillableInput,
    NoteInput,
)
from app.field_service.service import field_service
from app.field_service.sources import field_source_service
from app.invoicing.models import Invoice
from app.jobs.models import Job
from app.payments.contracts import CreateHostedCheckout
from app.payments.errors import PaymentError, PaymentSecurityError
from app.payments.merchant_runtime import MerchantRuntime
from app.payments.merchant_service import merchant_payment_service
from app.payments.schemas import HostedCheckoutItem
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import (
    AssetPermission,
    CommunicationsPermission,
    CustomerPermission,
    EstimatePermission,
    InvoicePermission,
    JobPermission,
    PaymentPermission,
    PriceBookPermission,
)
from app.platform.permissions.dependencies import (
    require_all_permissions,
    require_permission,
)
from app.platform.reliability.correlation import current_correlation_id
from app.platform.reliability.failures import ClientRecovery, FailureCode, SafeFailure

router = APIRouter(prefix="/api/v1/technician", tags=["Technician Field Service"])
Session = Annotated[AsyncSession, Depends(get_database_session)]
Read = Annotated[
    AuthorizationContext, Depends(require_permission(JobPermission.EXECUTE))
]
Execute = Annotated[
    AuthorizationContext, Depends(require_permission(JobPermission.EXECUTE))
]
Manage = Annotated[
    AuthorizationContext, Depends(require_permission(JobPermission.MANAGE))
]
AssetRead = Annotated[
    AuthorizationContext,
    Depends(require_all_permissions(JobPermission.READ, AssetPermission.READ)),
]
EstimateRead = Annotated[
    AuthorizationContext,
    Depends(require_all_permissions(JobPermission.READ, EstimatePermission.READ)),
]
SourceRead = Annotated[
    AuthorizationContext,
    Depends(
        require_all_permissions(
            JobPermission.READ,
            CustomerPermission.READ,
            InvoicePermission.READ,
            PaymentPermission.READ,
            CommunicationsPermission.READ,
        )
    ),
]
PriceBookRead = Annotated[
    AuthorizationContext,
    Depends(require_all_permissions(JobPermission.READ, PriceBookPermission.READ)),
]
PaymentCollect = Annotated[
    AuthorizationContext,
    Depends(require_all_permissions(JobPermission.EXECUTE, PaymentPermission.COLLECT)),
]


def field_error(error: FieldServiceError) -> HTTPException:
    if isinstance(error, FieldServiceNotFound):
        failure = SafeFailure(
            FailureCode.NOT_FOUND,
            "Field Service resource was not found.",
            ClientRecovery.TERMINAL_FAILURE,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_404_NOT_FOUND, failure.detail())
    if isinstance(error, FieldServiceConflict):
        failure = SafeFailure(
            FailureCode.RESOURCE_STATE_CONFLICT,
            "Field Service operation conflicts with current authority.",
            ClientRecovery.RETRY_AFTER_REFRESH,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_409_CONFLICT, failure.detail())
    failure = SafeFailure(
        FailureCode.VALIDATION,
        "Field Service request requires correction.",
        ClientRecovery.USER_CORRECTION_REQUIRED,
        current_correlation_id(),
    )
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, failure.detail())


def field_payment_error(error: PaymentError) -> HTTPException:
    failure = SafeFailure(
        FailureCode.RESOURCE_STATE_CONFLICT,
        "Secure payment checkout could not be established.",
        ClientRecovery.RETRY_AFTER_REFRESH,
        current_correlation_id(),
    )
    code = (
        status.HTTP_403_FORBIDDEN
        if isinstance(error, PaymentSecurityError)
        else status.HTTP_409_CONFLICT
    )
    return HTTPException(code, failure.detail())


@router.post("/jobs/{job_id}/activity", response_model=FieldActivityOut)
async def record_job_activity(
    job_id: UUID, payload: FieldActivityInput, context: Execute, session: Session
) -> FieldActivityOut:
    try:
        return FieldActivityOut.model_validate(
            await field_activity_service.record(
                session, context=context, job_id=job_id, **payload.model_dump()
            )
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.post("/jobs/{job_id}/continuation", response_model=FieldContinuationOut)
async def continue_job(
    job_id: UUID, payload: FieldContinuationInput, context: Execute, session: Session
) -> FieldContinuationOut:
    try:
        return FieldContinuationOut.model_validate(
            await field_activity_service.continue_job(
                session, context=context, job_id=job_id, **payload.model_dump()
            )
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.get("/itinerary", response_model=Itinerary)
async def itinerary(service_date: date, context: Read, session: Session) -> Itinerary:
    try:
        return await field_service.itinerary(
            session, context=context, service_date=service_date
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.get("/jobs/{job_id}", response_model=FieldJobState)
async def job_state(job_id: UUID, context: Read, session: Session) -> FieldJobState:
    try:
        return await field_service.state(session, context=context, job_id=job_id)
    except FieldServiceError as error:
        raise field_error(error) from error


@router.get("/jobs/{job_id}/equipment", response_model=FieldEquipmentProjection)
async def job_equipment(
    job_id: UUID, context: AssetRead, session: Session
) -> FieldEquipmentProjection:
    try:
        return await mobile_field_context.equipment(
            session, context=context, job_id=job_id
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.get("/jobs/{job_id}/estimate", response_model=FieldEstimatePresentation)
async def job_estimate(
    job_id: UUID, context: EstimateRead, session: Session
) -> FieldEstimatePresentation:
    try:
        return await mobile_field_context.estimate(
            session, context=context, job_id=job_id
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.get("/history", response_model=FieldHistoryProjection)
async def completed_history(
    context: Read,
    session: Session,
    start_date: date | None = None,
    end_date: date | None = None,
    q: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> FieldHistoryProjection:
    # Bounds are enforced here so no client can turn this into Company history.
    try:
        return await mobile_field_context.history(
            session,
            context=context,
            start_date=start_date,
            end_date=end_date,
            query=q,
            limit=limit,
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.get("/readiness", response_model=FieldReadinessProjection)
async def technician_readiness(
    context: AssetRead, session: Session
) -> FieldReadinessProjection:
    try:
        return await mobile_field_context.readiness(session, context=context)
    except FieldServiceError as error:
        raise field_error(error) from error


@router.post("/jobs/{job_id}/notes", response_model=FieldJobState)
async def add_note(
    job_id: UUID, payload: NoteInput, context: Execute, session: Session
) -> FieldJobState:
    try:
        return await field_service.note(
            session, context=context, job_id=job_id, payload=payload
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.post("/jobs/{job_id}/customer-approval", response_model=FieldJobState)
async def record_approval(
    job_id: UUID, payload: ApprovalInput, context: Execute, session: Session
) -> FieldJobState:
    try:
        return await field_service.approval(
            session, context=context, job_id=job_id, payload=payload
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.post("/jobs/{job_id}/non-billable", response_model=FieldJobState)
async def authorize_non_billable(
    job_id: UUID, payload: NonBillableInput, context: Manage, session: Session
) -> FieldJobState:
    try:
        return await field_service.non_billable(
            session, context=context, job_id=job_id, payload=payload
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.post("/jobs/{job_id}/invoice-handoff", response_model=FieldJobState)
async def refresh_invoice_handoff(
    job_id: UUID, payload: HandoffInput, context: Execute, session: Session
) -> FieldJobState:
    try:
        return await field_service.refresh_handoff(
            session, context=context, job_id=job_id, payload=payload
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.get("/jobs/{job_id}/sources", response_model=FieldJobSources)
async def job_sources(
    job_id: UUID, context: SourceRead, session: Session
) -> FieldJobSources:
    try:
        return await field_source_service.job_sources(
            session, context=context, job_id=job_id
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.post(
    "/jobs/{job_id}/hosted-checkout",
    response_model=HostedCheckoutItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_field_hosted_checkout(
    job_id: UUID,
    payload: FieldHostedCheckoutInput,
    context: PaymentCollect,
    session: Session,
) -> HostedCheckoutItem:
    """Create checkout without disclosing tenant routing data to the device."""
    try:
        async with session.begin():
            assignment = await field_service._assigned_job(session, context, job_id)
            job = await session.scalar(
                select(Job).where(
                    Job.company_id == context.company.id,
                    Job.branch_id == assignment.branch_id,
                    Job.id == job_id,
                )
            )
            invoice = await session.scalar(
                select(Invoice)
                .where(
                    Invoice.company_id == context.company.id,
                    Invoice.branch_id == assignment.branch_id,
                    Invoice.job_id == job_id,
                )
                .order_by(Invoice.created_at.desc())
                .limit(1)
            )
            configuration = await merchant_payment_service.active_configuration(
                session, context.company.id
            )
        if job is None or invoice is None:
            raise FieldServiceNotFound("Payable assigned Invoice was not found.")
        if configuration is None:
            raise PaymentSecurityError("Merchant account is not configured.")
        runtime = MerchantRuntime(settings)
        provider = await runtime.checkout_provider(configuration)
        if settings.merchant_checkout_return_origin is None:
            raise PaymentSecurityError("Merchant return origin is unavailable.")
        row = await merchant_payment_service.create_checkout(
            session,
            spec=CreateHostedCheckout(
                company_id=context.company.id,
                branch_id=assignment.branch_id,
                customer_id=job.customer_id,
                invoice_id=invoice.id,
                amount=invoice.open_amount,
                currency=invoice.currency,
                accepted_methods=payload.accepted_methods,
                idempotency_key=payload.idempotency_key,
                actor_user_id=context.user.id,
            ),
            configuration=configuration,
            provider=provider,
            return_origin=settings.merchant_checkout_return_origin,
        )
        return HostedCheckoutItem.model_validate(row)
    except FieldServiceError as error:
        raise field_error(error) from error
    except PaymentError as error:
        raise field_payment_error(error) from error


@router.get("/jobs/{job_id}/price-book", response_model=tuple[FieldPriceBookItem, ...])
async def field_price_book(
    job_id: UUID, context: PriceBookRead, session: Session, limit: int = 50
) -> tuple[FieldPriceBookItem, ...]:
    try:
        return await field_source_service.price_book(
            session, context=context, job_id=job_id, limit=min(max(limit, 1), 100)
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.post(
    "/jobs/{job_id}/artifacts/intents",
    response_model=FieldArtifactIntentOut,
    status_code=201,
)
async def create_artifact_intent(
    job_id: UUID,
    payload: FieldArtifactIntentInput,
    context: Execute,
    session: Session,
) -> FieldArtifactIntentOut:
    try:
        return await field_artifact_service.create_intent(
            session, context=context, job_id=job_id, payload=payload
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.post(
    "/jobs/{job_id}/artifacts/intents/{intent_id}/finalize",
    response_model=FieldArtifactOut,
)
async def finalize_artifact(
    job_id: UUID,
    intent_id: UUID,
    payload: FieldArtifactFinalizeInput,
    context: Execute,
    session: Session,
) -> FieldArtifactOut:
    try:
        return await field_artifact_service.finalize(
            session,
            context=context,
            job_id=job_id,
            intent_id=intent_id,
            payload=payload,
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.post(
    "/jobs/{job_id}/field-purchases", response_model=FieldPurchaseOut, status_code=201
)
async def create_field_purchase(
    job_id: UUID, payload: FieldPurchaseCreate, context: Execute, session: Session
) -> FieldPurchaseOut:
    try:
        return await field_purchase_service.create(
            session, context=context, job_id=job_id, payload=payload
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.post(
    "/jobs/{job_id}/field-purchases/{purchase_id}/extractions",
    response_model=FieldPurchaseOut,
)
async def record_field_purchase_extraction(
    job_id: UUID,
    purchase_id: UUID,
    payload: FieldPurchaseExtractionInput,
    context: Execute,
    session: Session,
) -> FieldPurchaseOut:
    try:
        return await field_purchase_service.record_extraction(
            session,
            context=context,
            job_id=job_id,
            purchase_id=purchase_id,
            payload=payload,
        )
    except FieldServiceError as error:
        raise field_error(error) from error


@router.post(
    "/jobs/{job_id}/field-purchases/{purchase_id}/dispositions",
    response_model=FieldPurchaseOut,
)
async def submit_field_purchase_dispositions(
    job_id: UUID,
    purchase_id: UUID,
    payload: FieldPurchaseDispositionInput,
    context: Execute,
    session: Session,
) -> FieldPurchaseOut:
    try:
        return await field_purchase_service.dispose(
            session,
            context=context,
            job_id=job_id,
            purchase_id=purchase_id,
            payload=payload,
        )
    except FieldServiceError as error:
        raise field_error(error) from error
