from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_database_session
from app.platform.idempotency.errors import reliability_http_error
from app.platform.idempotency.reliability import MutationReliabilityError
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import (
    AccountingPermission,
    EstimatePermission,
    PriceBookPermission,
)
from app.platform.permissions.dependencies import require_permission
from app.platform.reliability.correlation import current_correlation_id
from app.platform.reliability.failures import ClientRecovery, FailureCode, SafeFailure

from .candidate_admission import candidate_review_page, material_candidate_review_page
from .errors import (
    PriceBookConflict,
    PriceBookError,
    PriceBookNotFound,
    PriceBookValidation,
)
from .pricing import (
    PricingCalculationRequest,
    PricingCalculationResult,
    calculate_pricing,
)
from .schemas import (
    ActivationReadinessItem,
    ActivationRequest,
    ActivationReviewDecision,
    AdjustmentProposalCreate,
    AdjustmentProposalDecision,
    AdjustmentProposalItem,
    AuditItem,
    BulkMaterializeItem,
    BulkMaterializeRequest,
    CandidateReviewPage,
    CatalogPage,
    CategoryCreate,
    CategoryItem,
    CategoryUpdate,
    CustomEstimateSnapshotRequest,
    LifecycleRequest,
    MaterialCandidateReviewPage,
    OptionCreate,
    OptionGroupCreate,
    OptionGroupItem,
    OptionItem,
    PriceVersionCreate,
    PriceVersionItem,
    PriceVersionUpdate,
    ReviewBatchCreate,
    ReviewBatchDecision,
    ReviewBatchItem,
    ServiceItem,
    ServiceItemCreate,
    ServiceItemUpdate,
    SnapshotItem,
    SnapshotRequest,
    SpreadsheetImportRequest,
    SpreadsheetImportResult,
    TaxClassificationCreate,
    TaxClassificationItem,
)
from .service import price_book_service
from .spreadsheet import export_spreadsheet, import_spreadsheet

router = APIRouter(prefix="/api/v1/price-book", tags=["Price Book"])
DatabaseSession = Annotated[AsyncSession, Depends(get_database_session)]
ReadContext = Annotated[
    AuthorizationContext, Depends(require_permission(PriceBookPermission.READ))
]
ManageContext = Annotated[
    AuthorizationContext, Depends(require_permission(PriceBookPermission.MANAGE))
]
EstimateManageContext = Annotated[
    AuthorizationContext, Depends(require_permission(EstimatePermission.MANAGE))
]
ActivateContext = Annotated[
    AuthorizationContext, Depends(require_permission(PriceBookPermission.ACTIVATE))
]
FinanceApproveContext = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.FINANCE_APPROVE)),
]


@router.post("/pricing/calculate", response_model=PricingCalculationResult)
async def calculate_estimate_pricing(
    payload: PricingCalculationRequest,
    context: EstimateManageContext,
) -> PricingCalculationResult:
    _ = context
    try:
        return calculate_pricing(payload)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error


@router.get("/candidate-review", response_model=CandidateReviewPage)
async def candidate_review(
    context: ReadContext,
    session: DatabaseSession,
    search: Annotated[str | None, Query(max_length=200)] = None,
    category: Annotated[str | None, Query(max_length=200)] = None,
    admission_status: Annotated[str | None, Query(pattern=r"^(admitted|held)$")] = None,
    review_flag: Annotated[str | None, Query(max_length=80)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CandidateReviewPage:
    return CandidateReviewPage.model_validate(
        await candidate_review_page(
            session,
            company_id=context.company.id,
            search=search,
            category=category,
            admission_status=admission_status,
            review_flag=review_flag,
            limit=limit,
            offset=offset,
            costs_visible=context.has_permission(PriceBookPermission.MANAGE),
        )
    )


@router.get("/material-candidate-review", response_model=MaterialCandidateReviewPage)
async def material_candidate_review(
    context: ReadContext,
    session: DatabaseSession,
    search: Annotated[str | None, Query(max_length=200)] = None,
    review_flag: Annotated[str | None, Query(max_length=80)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MaterialCandidateReviewPage:
    return MaterialCandidateReviewPage.model_validate(
        await material_candidate_review_page(
            session,
            company_id=context.company.id,
            search=search,
            review_flag=review_flag,
            limit=limit,
            offset=offset,
            costs_visible=context.has_permission(PriceBookPermission.MANAGE),
        )
    )


@router.get("/spreadsheet/export")
async def spreadsheet_export(
    context: ReadContext, session: DatabaseSession
) -> Response:
    csv_text = await export_spreadsheet(session, context=context)
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="twelvehats-price-book.csv"'
        },
    )


@router.post("/spreadsheet/import", response_model=SpreadsheetImportResult)
async def spreadsheet_import(
    payload: SpreadsheetImportRequest,
    context: ManageContext,
    session: DatabaseSession,
) -> SpreadsheetImportResult:
    try:
        return await import_spreadsheet(
            session,
            context=context,
            csv_text=payload.csv_text,
            mode=payload.mode,
            idempotency_key=payload.idempotency_key,
        )
    except PriceBookError as error:
        raise http_error(error) from error


def http_error(error: PriceBookError) -> HTTPException:
    if isinstance(error, PriceBookNotFound):
        failure = SafeFailure(
            FailureCode.NOT_FOUND,
            "Price Book resource was not found.",
            ClientRecovery.TERMINAL_FAILURE,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_404_NOT_FOUND, failure.detail())
    if isinstance(error, PriceBookConflict):
        failure = SafeFailure(
            FailureCode.RESOURCE_STATE_CONFLICT,
            "Price Book operation conflicts with current authority.",
            ClientRecovery.RETRY_AFTER_REFRESH,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_409_CONFLICT, failure.detail())
    if isinstance(error, PriceBookValidation):
        failure = SafeFailure(
            FailureCode.VALIDATION,
            "Price Book request requires correction.",
            ClientRecovery.USER_CORRECTION_REQUIRED,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, failure.detail())
    failure = SafeFailure(
        FailureCode.INTERNAL_FAILURE,
        "Price Book operation failed safely.",
        ClientRecovery.OWNER_ADMIN_ACTION_REQUIRED,
        current_correlation_id(),
    )
    return HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, failure.detail())


@router.get("", response_model=CatalogPage)
async def catalog(
    context: ReadContext,
    session: DatabaseSession,
    branch_id: Annotated[UUID | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    category_id: Annotated[UUID | None, Query()] = None,
    item_type: Annotated[
        str | None, Query(pattern=r"^(service|material|equipment)$")
    ] = None,
    item_status: Annotated[
        str | None, Query(pattern=r"^(draft|active|inactive|archived)$")
    ] = None,
    version_status: Annotated[
        str | None, Query(pattern=r"^(draft|active|inactive|superseded|archived)$")
    ] = None,
    sellable_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CatalogPage:
    try:
        return await price_book_service.catalog(
            session,
            context=context,
            branch_id=branch_id,
            search=search,
            category_id=category_id,
            item_type=item_type,
            item_status=item_status,
            version_status=version_status,
            sellable_only=sellable_only,
            limit=limit,
            offset=offset,
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.put("/categories/{category_id}", response_model=CategoryItem)
async def update_category(
    category_id: UUID,
    payload: CategoryUpdate,
    context: ManageContext,
    session: DatabaseSession,
) -> CategoryItem:
    try:
        return CategoryItem.model_validate(
            await price_book_service.update_category(
                session, context=context, category_id=category_id, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/categories", response_model=CategoryItem, status_code=status.HTTP_201_CREATED
)
async def create_category(
    payload: CategoryCreate, context: ManageContext, session: DatabaseSession
) -> CategoryItem:
    try:
        return CategoryItem.model_validate(
            await price_book_service.create_category(
                session, context=context, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/tax-classifications",
    response_model=TaxClassificationItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_tax(
    payload: TaxClassificationCreate, context: ManageContext, session: DatabaseSession
) -> TaxClassificationItem:
    try:
        return TaxClassificationItem.model_validate(
            await price_book_service.create_tax(
                session, context=context, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/option-groups",
    response_model=OptionGroupItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_option_group(
    payload: OptionGroupCreate, context: ManageContext, session: DatabaseSession
) -> OptionGroupItem:
    try:
        return OptionGroupItem.model_validate(
            await price_book_service.create_option_group(
                session, context=context, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/option-groups/{group_id}/options",
    response_model=OptionItem,
    status_code=status.HTTP_201_CREATED,
)
async def add_option(
    group_id: UUID,
    payload: OptionCreate,
    context: ManageContext,
    session: DatabaseSession,
) -> OptionItem:
    try:
        return OptionItem.model_validate(
            await price_book_service.add_option(
                session, context=context, group_id=group_id, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/service-items", response_model=ServiceItem, status_code=status.HTTP_201_CREATED
)
async def create_item(
    payload: ServiceItemCreate, context: ManageContext, session: DatabaseSession
) -> ServiceItem:
    try:
        return ServiceItem.model_validate(
            await price_book_service.create_item(
                session, context=context, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.put("/service-items/{item_id}", response_model=ServiceItem)
async def update_item(
    item_id: UUID,
    payload: ServiceItemUpdate,
    context: ManageContext,
    session: DatabaseSession,
) -> ServiceItem:
    try:
        return ServiceItem.model_validate(
            await price_book_service.update_item(
                session, context=context, item_id=item_id, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/service-items/{item_id}/versions",
    response_model=PriceVersionItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_version(
    item_id: UUID,
    payload: PriceVersionCreate,
    context: ManageContext,
    session: DatabaseSession,
) -> PriceVersionItem:
    try:
        return PriceVersionItem.model_validate(
            await price_book_service.create_version(
                session, context=context, item_id=item_id, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post("/versions/{version_id}/activate", response_model=PriceVersionItem)
async def activate(
    version_id: UUID,
    payload: ActivationRequest,
    context: ActivateContext,
    session: DatabaseSession,
) -> PriceVersionItem:
    try:
        return PriceVersionItem.model_validate(
            await price_book_service.activate(
                session,
                context=context,
                version_id=version_id,
                expected_version=payload.expected_version,
                reason=payload.reason,
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.get(
    "/versions/{version_id}/activation-readiness",
    response_model=ActivationReadinessItem,
)
async def activation_readiness(
    version_id: UUID, context: ReadContext, session: DatabaseSession
) -> ActivationReadinessItem:
    try:
        return await price_book_service.activation_readiness(
            session, context=context, version_id=version_id
        )
    except PriceBookError as error:
        raise http_error(error) from error


async def _record_review(
    version_id: UUID,
    payload: ActivationReviewDecision,
    context: AuthorizationContext,
    session: AsyncSession,
    decision: str,
) -> ActivationReadinessItem:
    try:
        return await price_book_service.record_activation_review(
            session,
            context=context,
            version_id=version_id,
            expected_version=payload.expected_version,
            decision=decision,
            reason=payload.reason,
            idempotency_key=payload.idempotency_key,
        )
    except MutationReliabilityError as error:
        raise reliability_http_error(error) from error
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/versions/{version_id}/review/price", response_model=ActivationReadinessItem
)
async def approve_price(
    version_id: UUID,
    payload: ActivationReviewDecision,
    context: ManageContext,
    session: DatabaseSession,
) -> ActivationReadinessItem:
    return await _record_review(version_id, payload, context, session, "price")


@router.post(
    "/versions/{version_id}/review/tax", response_model=ActivationReadinessItem
)
async def approve_tax(
    version_id: UUID,
    payload: ActivationReviewDecision,
    context: FinanceApproveContext,
    session: DatabaseSession,
) -> ActivationReadinessItem:
    return await _record_review(version_id, payload, context, session, "tax")


@router.post(
    "/versions/{version_id}/review/effective-date",
    response_model=ActivationReadinessItem,
)
async def approve_effective_date(
    version_id: UUID,
    payload: ActivationReviewDecision,
    context: ManageContext,
    session: DatabaseSession,
) -> ActivationReadinessItem:
    return await _record_review(version_id, payload, context, session, "effective_date")


@router.post(
    "/versions/{version_id}/review/activation-authorization",
    response_model=ActivationReadinessItem,
)
async def authorize_activation(
    version_id: UUID,
    payload: ActivationReviewDecision,
    context: ActivateContext,
    session: DatabaseSession,
) -> ActivationReadinessItem:
    return await _record_review(
        version_id, payload, context, session, "activation_authorization"
    )


@router.put("/versions/{version_id}/draft", response_model=PriceVersionItem)
async def update_draft(
    version_id: UUID,
    payload: PriceVersionUpdate,
    context: ManageContext,
    session: DatabaseSession,
) -> PriceVersionItem:
    try:
        return PriceVersionItem.model_validate(
            await price_book_service.update_draft(
                session,
                context=context,
                version_id=version_id,
                payload=payload,
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post("/versions/{version_id}/inactivate", response_model=PriceVersionItem)
async def inactivate(
    version_id: UUID,
    payload: LifecycleRequest,
    context: ActivateContext,
    session: DatabaseSession,
) -> PriceVersionItem:
    try:
        return PriceVersionItem.model_validate(
            await price_book_service.transition_lifecycle(
                session,
                context=context,
                version_id=version_id,
                target_status="inactive",
                expected_version=payload.expected_version,
                reason=payload.reason,
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post("/versions/{version_id}/archive", response_model=PriceVersionItem)
async def archive(
    version_id: UUID,
    payload: LifecycleRequest,
    context: ActivateContext,
    session: DatabaseSession,
) -> PriceVersionItem:
    try:
        return PriceVersionItem.model_validate(
            await price_book_service.transition_lifecycle(
                session,
                context=context,
                version_id=version_id,
                target_status="archived",
                expected_version=payload.expected_version,
                reason=payload.reason,
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/service-items/{item_id}/snapshots",
    response_model=SnapshotItem,
    status_code=status.HTTP_201_CREATED,
)
async def snapshot(
    item_id: UUID,
    payload: SnapshotRequest,
    context: ReadContext,
    session: DatabaseSession,
) -> SnapshotItem:
    try:
        return SnapshotItem.model_validate(
            await price_book_service.snapshot(
                session, context=context, item_id=item_id, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/custom-estimate-snapshots",
    response_model=SnapshotItem,
    status_code=status.HTTP_201_CREATED,
)
async def custom_estimate_snapshot(
    payload: CustomEstimateSnapshotRequest,
    context: EstimateManageContext,
    session: DatabaseSession,
) -> SnapshotItem:
    try:
        return SnapshotItem.model_validate(
            await price_book_service.custom_estimate_snapshot(
                session, context=context, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.get("/snapshots/{snapshot_id}", response_model=SnapshotItem)
async def get_snapshot(
    snapshot_id: UUID,
    context: ReadContext,
    session: DatabaseSession,
) -> SnapshotItem:
    try:
        return SnapshotItem.model_validate(
            await price_book_service.get_snapshot(
                session, context=context, snapshot_id=snapshot_id
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.get("/audit", response_model=tuple[AuditItem, ...])
async def audit_history(
    context: ReadContext,
    session: DatabaseSession,
    entity_id: Annotated[UUID | None, Query()] = None,
) -> tuple[AuditItem, ...]:
    return await price_book_service.audit_history(
        session, context=context, entity_id=entity_id
    )


@router.post(
    "/activation-readiness/review-batches",
    response_model=ReviewBatchItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_review_batch(
    payload: ReviewBatchCreate, context: ManageContext, session: DatabaseSession
) -> ReviewBatchItem:
    try:
        return ReviewBatchItem.model_validate(
            await price_book_service.create_review_batch(
                session, context=context, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/activation-readiness/review-batches/{batch_id}/decision",
    response_model=ReviewBatchItem,
)
async def decide_review_batch(
    batch_id: UUID,
    payload: ReviewBatchDecision,
    context: ManageContext,
    session: DatabaseSession,
) -> ReviewBatchItem:
    try:
        return ReviewBatchItem.model_validate(
            await price_book_service.decide_review_batch(
                session, context=context, batch_id=batch_id, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/activation-readiness/adjustment-proposals",
    response_model=AdjustmentProposalItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_adjustment_proposal(
    payload: AdjustmentProposalCreate,
    context: ManageContext,
    session: DatabaseSession,
) -> AdjustmentProposalItem:
    try:
        return AdjustmentProposalItem.model_validate(
            await price_book_service.create_adjustment_proposal(
                session, context=context, payload=payload
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/activation-readiness/adjustment-proposals/{proposal_id}/decision",
    response_model=AdjustmentProposalItem,
)
async def decide_adjustment_proposal(
    proposal_id: UUID,
    payload: AdjustmentProposalDecision,
    context: ManageContext,
    session: DatabaseSession,
) -> AdjustmentProposalItem:
    try:
        return AdjustmentProposalItem.model_validate(
            await price_book_service.decide_adjustment_proposal(
                session,
                context=context,
                proposal_id=proposal_id,
                payload=payload,
            )
        )
    except PriceBookError as error:
        raise http_error(error) from error


@router.post(
    "/activation-readiness/adjustment-proposals/{proposal_id}/materialize",
    response_model=BulkMaterializeItem,
)
async def materialize_adjustment_proposal(
    proposal_id: UUID,
    payload: BulkMaterializeRequest,
    context: ManageContext,
    session: DatabaseSession,
) -> BulkMaterializeItem:
    try:
        return await price_book_service.materialize_adjustment_proposal(
            session, context=context, proposal_id=proposal_id, payload=payload
        )
    except PriceBookError as error:
        raise http_error(error) from error
