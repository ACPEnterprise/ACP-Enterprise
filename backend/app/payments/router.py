from datetime import date, datetime, timezone
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.session import get_database_session
from app.database.tenant_context import set_database_tenant_context
from app.payments.contracts import (
    ApplyReceipt,
    CreateDeposit,
    CreateHostedCheckout,
    CreateIntent,
    RecordDispute,
    RecordSettlement,
    RequestRefund,
)
from app.payments.errors import (
    PaymentConflict,
    PaymentError,
    PaymentNotFound,
    PaymentSecurityError,
)
from app.payments.merchant_runtime import MerchantRuntime
from app.payments.merchant_service import merchant_payment_service
from app.payments.models import (
    MerchantAccountConfiguration,
    PaymentIntent,
    PaymentReceipt,
    ProviderOperationRoute,
)
from app.payments.money_authority import money_authority_service
from app.payments.schemas import (
    ApplyInput,
    CollectInput,
    DepositInput,
    DepositItem,
    DisputeInput,
    HostedCheckoutInput,
    HostedCheckoutItem,
    IntentItem,
    MerchantConfigurationInput,
    MerchantReadinessItem,
    MoneyPositionItem,
    ReceiptItem,
    RefundInput,
    RefundItem,
    SettlementInput,
    SettlementItem,
)
from app.payments.service import PaymentService, payment_service
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import PaymentPermission
from app.platform.permissions.dependencies import require_permission
from app.platform.reliability.correlation import current_correlation_id
from app.platform.reliability.failures import ClientRecovery, FailureCode, SafeFailure

router = APIRouter(prefix="/api/v1/payments", tags=["Payments"])
Session = Annotated[AsyncSession, Depends(get_database_session)]
Read = Annotated[
    AuthorizationContext, Depends(require_permission(PaymentPermission.READ))
]
Collect = Annotated[
    AuthorizationContext, Depends(require_permission(PaymentPermission.COLLECT))
]
Apply = Annotated[
    AuthorizationContext, Depends(require_permission(PaymentPermission.APPLY))
]
RefundPermission = Annotated[
    AuthorizationContext, Depends(require_permission(PaymentPermission.REFUND))
]
FinanceApprove = Annotated[
    AuthorizationContext,
    Depends(require_permission(PaymentPermission.FINANCE_APPROVE)),
]
DepositManage = Annotated[
    AuthorizationContext,
    Depends(require_permission(PaymentPermission.DEPOSIT_MANAGE)),
]
Reconcile = Annotated[
    AuthorizationContext,
    Depends(require_permission(PaymentPermission.RECONCILE)),
]


def _error(exc: PaymentError) -> HTTPException:
    if isinstance(exc, PaymentNotFound):
        return _not_found()
    if isinstance(exc, PaymentConflict):
        failure = SafeFailure(
            FailureCode.RESOURCE_STATE_CONFLICT,
            "Payment operation conflicts with current authority.",
            ClientRecovery.RETRY_AFTER_REFRESH,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_409_CONFLICT, failure.detail())
    if isinstance(exc, PaymentSecurityError):
        failure = SafeFailure(
            FailureCode.FORBIDDEN,
            "Merchant security verification failed.",
            ClientRecovery.TERMINAL_FAILURE,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_403_FORBIDDEN, failure.detail())
    failure = SafeFailure(
        FailureCode.VALIDATION,
        "Payment request violates domain validation rules.",
        ClientRecovery.USER_CORRECTION_REQUIRED,
        current_correlation_id(),
    )
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, failure.detail())


def _not_found() -> HTTPException:
    failure = SafeFailure(
        FailureCode.NOT_FOUND,
        "Payment resource was not found.",
        ClientRecovery.TERMINAL_FAILURE,
        current_correlation_id(),
    )
    return HTTPException(status.HTTP_404_NOT_FOUND, failure.detail())


def _branch(context: AuthorizationContext, branch_id: UUID) -> None:
    if not context.can_access_branch(branch_id):
        raise _not_found()


@router.get("/merchant-readiness", response_model=MerchantReadinessItem)
async def merchant_readiness(context: Read, session: Session) -> MerchantReadinessItem:
    async with session.begin():
        configuration = await merchant_payment_service.active_configuration(
            session, context.company.id
        )
    if configuration is None:
        return MerchantReadinessItem(configured=False, credentials_ready=False)
    runtime = MerchantRuntime(settings)
    return MerchantReadinessItem(
        configured=True,
        credentials_ready=runtime.credentials_ready(configuration),
        provider=configuration.provider,
        environment=configuration.environment,
        accepted_methods=tuple(configuration.accepted_methods),
        mobile_collection_enabled=configuration.mobile_collection_enabled,
        live_money_movement=(
            configuration.environment == "production"
            and settings.environment == "production"
            and settings.merchant_payments_enabled
        ),
    )


@router.post(
    "/merchant-configuration",
    response_model=MerchantReadinessItem,
    status_code=status.HTTP_201_CREATED,
)
async def configure_merchant_account(
    payload: MerchantConfigurationInput,
    context: FinanceApprove,
    session: Session,
) -> MerchantReadinessItem:
    """Bind non-secret merchant metadata to deterministic protected references."""
    if settings.merchant_checkout_return_origin is None:
        raise _error(PaymentSecurityError("Merchant runtime origin is unavailable."))
    runtime = MerchantRuntime(settings)
    if not runtime.supports_provider(payload.provider):
        raise _error(PaymentSecurityError("Merchant provider is not supported."))
    methods = sorted(set(payload.accepted_methods))
    if not methods:
        raise _error(PaymentConflict("At least one payment method is required."))
    async with session.begin():
        configuration = await session.scalar(
            select(MerchantAccountConfiguration).where(
                MerchantAccountConfiguration.company_id == context.company.id,
                MerchantAccountConfiguration.provider == payload.provider,
                MerchantAccountConfiguration.environment == payload.environment,
                MerchantAccountConfiguration.status.in_(("pending", "active")),
            )
        )
        if configuration is None:
            configuration_id = uuid4()
            base_reference = (
                f"payments/{payload.environment}/{payload.provider}/company/"
                f"{context.company.id}"
            )
            configuration = MerchantAccountConfiguration(
                id=configuration_id,
                company_id=context.company.id,
                provider=payload.provider,
                environment=payload.environment,
                merchant_account=payload.merchant_account,
                location_id=payload.location_id,
                api_credential_reference=f"{base_reference}/api",
                webhook_secret_reference=f"{base_reference}/webhook",
                webhook_notification_url=(
                    f"{settings.merchant_checkout_return_origin.rstrip('/')}"
                    f"/api/v1/payments/webhooks/{context.company.id}/{configuration_id}"
                ),
                accepted_methods=methods,
                mobile_collection_enabled=payload.mobile_collection_enabled,
                status="pending",
            )
            session.add(configuration)
            await session.flush()
        elif any(
            (
                configuration.merchant_account != payload.merchant_account,
                configuration.location_id != payload.location_id,
                configuration.accepted_methods != methods,
                configuration.mobile_collection_enabled
                != payload.mobile_collection_enabled,
            )
        ):
            raise _error(
                PaymentConflict(
                    "Existing merchant binding must be disabled before replacement."
                )
            )
    ready = runtime.credentials_ready(configuration)
    if ready and configuration.status != "active":
        async with session.begin():
            locked = await session.scalar(
                select(MerchantAccountConfiguration)
                .where(
                    MerchantAccountConfiguration.company_id == context.company.id,
                    MerchantAccountConfiguration.id == configuration.id,
                )
                .with_for_update()
            )
            assert locked is not None
            locked.status = "active"
            locked.activated_by_user_id = context.user.id
            locked.activated_at = datetime.now(timezone.utc)
            locked.updated_at = datetime.now(timezone.utc)
            configuration = locked
    return MerchantReadinessItem(
        configured=True,
        credentials_ready=ready,
        provider=configuration.provider,
        environment=configuration.environment,
        accepted_methods=tuple(configuration.accepted_methods),
        mobile_collection_enabled=configuration.mobile_collection_enabled,
        live_money_movement=False,
    )


@router.post(
    "/checkout-sessions",
    response_model=HostedCheckoutItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_hosted_checkout(
    payload: HostedCheckoutInput, context: Collect, session: Session
) -> HostedCheckoutItem:
    _branch(context, payload.branch_id)
    async with session.begin():
        configuration = await merchant_payment_service.active_configuration(
            session, context.company.id
        )
    if configuration is None:
        raise _error(PaymentSecurityError("Merchant account is not configured."))
    runtime = MerchantRuntime(settings)
    try:
        provider = await runtime.checkout_provider(configuration)
        if settings.merchant_checkout_return_origin is None:
            raise PaymentSecurityError("Merchant return origin is unavailable.")
        row = await merchant_payment_service.create_checkout(
            session,
            spec=CreateHostedCheckout(
                company_id=context.company.id,
                actor_user_id=context.user.id,
                **payload.model_dump(),
            ),
            configuration=configuration,
            provider=provider,
            return_origin=settings.merchant_checkout_return_origin,
        )
        return HostedCheckoutItem.model_validate(row)
    except PaymentError as exc:
        raise _error(exc) from exc


@router.post(
    "/webhooks/{company_id}/{configuration_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    include_in_schema=False,
)
async def receive_merchant_webhook(
    company_id: UUID,
    configuration_id: UUID,
    request: Request,
    session: Session,
) -> None:
    # Company identity is part of the provider-registered URL. It provides only
    # an initial RLS boundary; no mutation occurs until the protected secret has
    # verified the exact raw body and registered notification URL.
    set_database_tenant_context(company_id)
    async with session.begin():
        configuration = await session.scalar(
            select(MerchantAccountConfiguration).where(
                MerchantAccountConfiguration.company_id == company_id,
                MerchantAccountConfiguration.id == configuration_id,
                MerchantAccountConfiguration.status == "active",
            )
        )
    if configuration is None:
        raise _not_found()
    try:
        runtime = MerchantRuntime(settings)
        signature, timestamp = runtime.webhook_headers(configuration, request.headers)
        raw_body = await _bounded_webhook_body(request)
        evidence = runtime.webhook_verifier(configuration).verify(
            raw_body=raw_body,
            signature=signature,
            timestamp=timestamp,
            merchant_account=configuration.merchant_account,
        )
        reference_kind: str | None = None
        provider_reference_id: str | None = None
        if evidence.event_type in {"payment.created", "payment.updated"}:
            reference_kind = "order"
            provider_reference_id = evidence.allowed_evidence.get("order_id")
        elif evidence.event_type in {"refund.created", "refund.updated"}:
            reference_kind = "refund"
            provider_reference_id = evidence.allowed_evidence.get(
                "provider_operation_id"
            )
        branch_ids: tuple[UUID, ...] = ()
        if reference_kind and provider_reference_id:
            async with session.begin():
                branch_id = await session.scalar(
                    select(ProviderOperationRoute.branch_id).where(
                        ProviderOperationRoute.company_id == company_id,
                        ProviderOperationRoute.provider == configuration.provider,
                        ProviderOperationRoute.merchant_account
                        == configuration.merchant_account,
                        ProviderOperationRoute.reference_kind == reference_kind,
                        ProviderOperationRoute.provider_reference_id
                        == provider_reference_id,
                    )
                )
            if branch_id is None:
                raise PaymentNotFound("Provider operation route was not found.")
            branch_ids = (branch_id,)
        set_database_tenant_context(company_id, branch_ids)
        await merchant_payment_service.apply_webhook(
            session,
            company_id=company_id,
            configuration=configuration,
            evidence=evidence,
        )
    except PaymentError as exc:
        raise _error(exc) from exc


@router.get("/money-position", response_model=MoneyPositionItem)
async def money_position(
    context: Read,
    session: Session,
    period_start: date,
    period_end: date,
    as_of: date,
    branch_id: UUID | None = None,
) -> MoneyPositionItem:
    if period_end < period_start:
        failure = SafeFailure(
            FailureCode.VALIDATION,
            "Money period end must not precede its start.",
            ClientRecovery.USER_CORRECTION_REQUIRED,
            current_correlation_id(),
        )
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, failure.detail())
    if branch_id is not None:
        _branch(context, branch_id)
    result = await money_authority_service.projection(
        session,
        company_id=context.company.id,
        authorized_branch_ids=context.authorized_branch_ids,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        branch_id=branch_id,
    )
    return MoneyPositionItem.model_validate(result)


@router.post("/intents", response_model=IntentItem, status_code=status.HTTP_201_CREATED)
async def collect_payment(
    payload: CollectInput, context: Collect, session: Session
) -> IntentItem:
    _branch(context, payload.branch_id)
    try:
        return IntentItem.model_validate(
            await payment_service.collect(
                session,
                CreateIntent(
                    company_id=context.company.id,
                    actor_user_id=context.user.id,
                    **payload.model_dump(),
                ),
            )
        )
    except PaymentError as exc:
        raise _error(exc) from exc


@router.get("/receipts", response_model=list[ReceiptItem])
async def list_receipts(
    context: Read,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    customer_id: UUID | None = None,
) -> list[ReceiptItem]:
    rows = await payment_service.list_receipts(
        session,
        context.company.id,
        context.authorized_branch_ids,
        limit=limit,
        offset=offset,
        customer_id=customer_id,
    )
    return [ReceiptItem.model_validate(row) for row in rows]


@router.get("/receipts/{receipt_id}", response_model=ReceiptItem)
async def get_receipt(receipt_id: UUID, context: Read, session: Session) -> ReceiptItem:
    row = await payment_service.get_receipt(session, context.company.id, receipt_id)
    if row is None or not context.can_access_branch(row.branch_id):
        raise _not_found()
    return ReceiptItem.model_validate(row)


@router.post("/receipts/{receipt_id}/applications", response_model=ReceiptItem)
async def apply_receipt(
    receipt_id: UUID, payload: ApplyInput, context: Apply, session: Session
) -> ReceiptItem:
    _branch(context, payload.branch_id)
    try:
        return ReceiptItem.model_validate(
            await payment_service.apply(
                session,
                ApplyReceipt(
                    company_id=context.company.id,
                    receipt_id=receipt_id,
                    actor_user_id=context.user.id,
                    **payload.model_dump(),
                ),
            )
        )
    except PaymentError as exc:
        raise _error(exc) from exc


@router.post("/receipts/{receipt_id}/refunds", response_model=RefundItem)
async def refund_receipt(
    receipt_id: UUID, payload: RefundInput, context: RefundPermission, session: Session
) -> RefundItem:
    _branch(context, payload.branch_id)
    try:
        service = payment_service
        async with session.begin():
            receipt = await session.scalar(
                select(PaymentReceipt).where(
                    PaymentReceipt.company_id == context.company.id,
                    PaymentReceipt.branch_id == payload.branch_id,
                    PaymentReceipt.id == receipt_id,
                )
            )
            intent = (
                await session.get(PaymentIntent, receipt.intent_id)
                if receipt is not None
                else None
            )
            configuration = (
                await merchant_payment_service.active_configuration(
                    session, context.company.id
                )
                if intent is not None
                else None
            )
        if intent is not None and intent.provider != payment_service.provider.name:
            if configuration is None or (
                configuration.provider != intent.provider
                or configuration.merchant_account != intent.merchant_account
            ):
                raise PaymentSecurityError("Merchant account is not configured.")
            service = PaymentService(
                await MerchantRuntime(settings).checkout_provider(configuration),
                configuration.merchant_account,
            )
        return RefundItem.model_validate(
            await service.request_refund(
                session,
                RequestRefund(
                    company_id=context.company.id,
                    receipt_id=receipt_id,
                    actor_user_id=context.user.id,
                    **payload.model_dump(),
                ),
            )
        )
    except PaymentError as exc:
        raise _error(exc) from exc


async def _bounded_webhook_body(request: Request, limit: int = 1_048_576) -> bytes:
    content_length = request.headers.get("content-length")
    try:
        if content_length is not None and int(content_length) > limit:
            raise PaymentSecurityError("Merchant webhook payload is too large.")
    except ValueError as error:
        raise PaymentSecurityError(
            "Merchant webhook content length is invalid."
        ) from error
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise PaymentSecurityError("Merchant webhook payload is too large.")
    return bytes(body)


@router.post(
    "/deposits", response_model=DepositItem, status_code=status.HTTP_201_CREATED
)
async def create_deposit(
    payload: DepositInput, context: DepositManage, session: Session
) -> DepositItem:
    _branch(context, payload.branch_id)
    try:
        row = await payment_service.create_deposit(
            session,
            CreateDeposit(
                company_id=context.company.id,
                actor_user_id=context.user.id,
                **payload.model_dump(),
            ),
        )
        return DepositItem.model_validate(row)
    except PaymentError as exc:
        raise _error(exc) from exc


@router.post(
    "/settlements",
    response_model=SettlementItem,
    status_code=status.HTTP_201_CREATED,
)
async def reconcile_settlement(
    payload: SettlementInput, context: Reconcile, session: Session
) -> SettlementItem:
    try:
        async with session.begin():
            configuration = await merchant_payment_service.active_configuration(
                session, context.company.id
            )
        if configuration is None:
            raise PaymentSecurityError("Merchant account is not configured.")
        service = PaymentService(
            await MerchantRuntime(settings).checkout_provider(configuration),
            configuration.merchant_account,
        )
        row = await service.record_settlement(
            session,
            RecordSettlement(
                company_id=context.company.id,
                provider=configuration.provider,
                merchant_account=configuration.merchant_account,
                actor_user_id=context.user.id,
                **payload.model_dump(),
            ),
        )
        return SettlementItem.model_validate(row)
    except PaymentError as exc:
        raise _error(exc) from exc


@router.post("/receipts/{receipt_id}/disputes", response_model=ReceiptItem)
async def reconcile_dispute(
    receipt_id: UUID, payload: DisputeInput, context: Reconcile, session: Session
) -> ReceiptItem:
    _branch(context, payload.branch_id)
    try:
        row = await payment_service.record_dispute(
            session,
            RecordDispute(
                company_id=context.company.id,
                receipt_id=receipt_id,
                actor_user_id=context.user.id,
                **payload.model_dump(),
            ),
        )
        return ReceiptItem.model_validate(row)
    except PaymentError as exc:
        raise _error(exc) from exc
