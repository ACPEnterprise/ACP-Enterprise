from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_database_session
from app.invoicing.contracts import (
    AmountMutation,
    CreateDirectInvoice,
    CreateFromEstimate,
    DirectInvoiceLine,
    InvoiceMutation,
    PaymentApplication,
    RecordManualPayment,
)
from app.invoicing.errors import InvoiceConflict, InvoiceError, InvoiceNotFound
from app.invoicing.schemas import (
    AmountInput,
    CreateDirectInvoiceInput,
    CreateInvoiceInput,
    CustomerBalanceItem,
    InvoiceCandidateItem,
    InvoiceItem,
    InvoiceWorkspaceItem,
    ManualPaymentInput,
    ManualPaymentItem,
    ManualPaymentResult,
    MutationInput,
    PaymentApplicationInput,
    PaymentReceiptDocumentItem,
    PostingPreviewItem,
    ReceivablesSummary,
    RevenueDocumentItem,
)
from app.invoicing.service import invoice_service
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import InvoicePermission, PaymentPermission
from app.platform.permissions.dependencies import (
    require_all_permissions,
    require_permission,
)
from app.platform.reliability.correlation import current_correlation_id
from app.platform.reliability.failures import ClientRecovery, FailureCode, SafeFailure

router = APIRouter(prefix="/api/v1/invoices", tags=["Invoices"])
Session = Annotated[AsyncSession, Depends(get_database_session)]
Read = Annotated[
    AuthorizationContext, Depends(require_permission(InvoicePermission.READ))
]
Manage = Annotated[
    AuthorizationContext, Depends(require_permission(InvoicePermission.MANAGE))
]
Issue = Annotated[
    AuthorizationContext, Depends(require_permission(InvoicePermission.ISSUE))
]
Adjust = Annotated[
    AuthorizationContext, Depends(require_permission(InvoicePermission.ADJUST))
]
Apply = Annotated[
    AuthorizationContext, Depends(require_permission(InvoicePermission.APPLY_PAYMENT))
]
ManualPayment = Annotated[
    AuthorizationContext,
    Depends(require_permission(InvoicePermission.MANUAL_PAYMENT_RECORD)),
]
PaymentHistoryRead = Annotated[
    AuthorizationContext,
    Depends(require_all_permissions(PaymentPermission.READ, InvoicePermission.READ)),
]


def _error(error: InvoiceError) -> HTTPException:
    if isinstance(error, InvoiceNotFound):
        failure = SafeFailure(
            FailureCode.NOT_FOUND,
            "Invoice was not found.",
            ClientRecovery.TERMINAL_FAILURE,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_404_NOT_FOUND, failure.detail())
    if isinstance(error, InvoiceConflict):
        failure = SafeFailure(
            FailureCode.RESOURCE_STATE_CONFLICT,
            "Invoice operation conflicts with current authority.",
            ClientRecovery.RETRY_AFTER_REFRESH,
            current_correlation_id(),
        )
        return HTTPException(status.HTTP_409_CONFLICT, failure.detail())
    failure = SafeFailure(
        FailureCode.VALIDATION,
        "Invoice request requires correction.",
        ClientRecovery.USER_CORRECTION_REQUIRED,
        current_correlation_id(),
    )
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, failure.detail())


def _branch(context: AuthorizationContext, branch_id: UUID) -> None:
    if not context.can_access_branch(branch_id):
        raise _error(InvoiceNotFound("Invoice was not found."))


@router.get("/workspace", response_model=list[InvoiceWorkspaceItem])
async def invoice_workspace(
    context: Read,
    session: Session,
    as_of: date,
    state: Literal[
        "all",
        "open",
        "overdue",
        "needs_attention",
        "draft",
        "issued",
        "partially_paid",
        "adjusted",
        "paid",
        "voided",
        "cancelled",
    ] = "open",
    query: Annotated[str | None, Query(max_length=160)] = None,
    customer_id: UUID | None = None,
    branch_id: UUID | None = None,
    aging_bucket: Literal[
        "not_due", "due_today", "past_due_1_15", "past_due_16_30", "past_due_31_plus"
    ]
    | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[InvoiceWorkspaceItem]:
    rows = await invoice_service.workspace(
        session,
        context.company.id,
        context.authorized_branch_ids,
        as_of=as_of,
        state=state,
        query=query,
        customer_id=customer_id,
        branch_id=branch_id,
        aging_bucket_filter=aging_bucket,
        limit=limit,
        offset=offset,
    )
    return [InvoiceWorkspaceItem.model_validate(row) for row in rows]


@router.get("/receivables-summary", response_model=ReceivablesSummary)
async def receivables_summary(
    context: Read,
    session: Session,
    as_of: date,
    branch_id: UUID | None = None,
) -> ReceivablesSummary:
    if branch_id is not None:
        _branch(context, branch_id)
    result = await invoice_service.receivables_summary(
        session,
        context.company.id,
        context.authorized_branch_ids,
        as_of=as_of,
        branch_id=branch_id,
    )
    return ReceivablesSummary.model_validate(result)


@router.get("/candidates", response_model=tuple[InvoiceCandidateItem, ...])
async def invoice_candidates(
    context: Read,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> tuple[InvoiceCandidateItem, ...]:
    rows = await invoice_service.candidates(
        session, context.company.id, context.authorized_branch_ids, limit=limit
    )
    return tuple(InvoiceCandidateItem.model_validate(row) for row in rows)


@router.get("/customers/{customer_id}/balance", response_model=CustomerBalanceItem)
async def customer_balance(
    customer_id: UUID, context: Read, session: Session, as_of: date
) -> CustomerBalanceItem:
    row = await invoice_service.customer_balance(
        session,
        context.company.id,
        context.authorized_branch_ids,
        customer_id,
        as_of=as_of,
    )
    if row is None:
        raise _error(InvoiceNotFound("Customer balance was not found."))
    return CustomerBalanceItem.model_validate(row)


@router.get("/{invoice_id}/office-detail", response_model=InvoiceWorkspaceItem)
async def invoice_office_detail(
    invoice_id: UUID, context: Read, session: Session, as_of: date
) -> InvoiceWorkspaceItem:
    rows = await invoice_service.workspace(
        session,
        context.company.id,
        context.authorized_branch_ids,
        as_of=as_of,
        state="all",
        invoice_id=invoice_id,
        limit=1,
    )
    if not rows:
        raise _error(InvoiceNotFound("Invoice was not found."))
    return InvoiceWorkspaceItem.model_validate(rows[0])


@router.get("", response_model=list[InvoiceItem])
async def list_invoices(
    context: Read,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[InvoiceItem]:
    rows = await invoice_service.list(
        session,
        context.company.id,
        context.authorized_branch_ids,
        limit=limit,
        offset=offset,
    )
    return [InvoiceItem.model_validate(row) for row in rows]


@router.get("/{invoice_id}", response_model=InvoiceItem)
async def get_invoice(invoice_id: UUID, context: Read, session: Session) -> InvoiceItem:
    row = await invoice_service.get(session, context.company.id, invoice_id)
    if row is None or not context.can_access_branch(row.branch_id):
        raise _error(InvoiceNotFound("Invoice was not found."))
    return InvoiceItem.model_validate(row)


@router.get("/{invoice_id}/customer-document", response_model=RevenueDocumentItem)
async def customer_document(
    invoice_id: UUID, context: Read, session: Session
) -> RevenueDocumentItem:
    row = await invoice_service.customer_document(
        session, context.company.id, context.authorized_branch_ids, invoice_id
    )
    if row is None:
        raise _error(InvoiceNotFound("Invoice was not found."))
    return RevenueDocumentItem.model_validate(row)


@router.get("/{invoice_id}/posting-preview", response_model=PostingPreviewItem)
async def posting_preview(
    invoice_id: UUID, context: Read, session: Session
) -> PostingPreviewItem:
    row = await invoice_service.posting_preview(
        session, context.company.id, context.authorized_branch_ids, invoice_id
    )
    if row is None:
        raise _error(InvoiceNotFound("Invoice was not found."))
    return PostingPreviewItem.model_validate(row)


@router.post("", response_model=InvoiceItem, status_code=status.HTTP_201_CREATED)
async def create_invoice(
    payload: CreateInvoiceInput, context: Manage, session: Session
) -> InvoiceItem:
    _branch(context, payload.branch_id)
    try:
        row = await invoice_service.create_from_estimate(
            session,
            CreateFromEstimate(
                company_id=context.company.id,
                actor_user_id=context.user.id,
                **payload.model_dump(),
            ),
        )
        return InvoiceItem.model_validate(row)
    except InvoiceError as error:
        raise _error(error) from error


@router.post("/direct", response_model=InvoiceItem, status_code=status.HTTP_201_CREATED)
async def create_direct_invoice(
    payload: CreateDirectInvoiceInput, context: Manage, session: Session
) -> InvoiceItem:
    _branch(context, payload.branch_id)
    try:
        row = await invoice_service.create_direct(
            session,
            CreateDirectInvoice(
                company_id=context.company.id,
                actor_user_id=context.user.id,
                branch_id=payload.branch_id,
                customer_id=payload.customer_id,
                service_location_id=payload.service_location_id,
                job_id=payload.job_id,
                parent_invoice_id=payload.parent_invoice_id,
                workflow_type=payload.workflow_type,
                billing_type=payload.billing_type,
                payment_terms_code=payload.payment_terms_code,
                contract_reference=payload.contract_reference,
                billing_sequence=payload.billing_sequence,
                currency=payload.currency,
                due_date=payload.due_date,
                terms=payload.terms,
                discount_type=payload.discount_type,
                discount_value=payload.discount_value,
                lines=tuple(
                    DirectInvoiceLine(**line.model_dump()) for line in payload.lines
                ),
                idempotency_key=payload.idempotency_key,
            ),
        )
        return InvoiceItem.model_validate(row)
    except InvoiceError as error:
        raise _error(error) from error


def _mutation(
    context: AuthorizationContext, invoice_id: UUID, payload: MutationInput
) -> InvoiceMutation:
    _branch(context, payload.branch_id)
    return InvoiceMutation(
        company_id=context.company.id,
        invoice_id=invoice_id,
        actor_user_id=context.user.id,
        **payload.model_dump(),
    )


@router.post("/{invoice_id}/issue", response_model=InvoiceItem)
async def issue_invoice(
    invoice_id: UUID, payload: MutationInput, context: Issue, session: Session
) -> InvoiceItem:
    try:
        return InvoiceItem.model_validate(
            await invoice_service.issue(
                session, _mutation(context, invoice_id, payload)
            )
        )
    except InvoiceError as error:
        raise _error(error) from error


async def _amount(action, invoice_id, payload, context, session):
    _branch(context, payload.branch_id)
    spec = AmountMutation(
        company_id=context.company.id,
        invoice_id=invoice_id,
        actor_user_id=context.user.id,
        **payload.model_dump(),
    )
    try:
        return InvoiceItem.model_validate(await action(session, spec))
    except InvoiceError as error:
        raise _error(error) from error


@router.post("/{invoice_id}/credits", response_model=InvoiceItem)
async def credit_invoice(
    invoice_id: UUID, payload: AmountInput, context: Adjust, session: Session
) -> InvoiceItem:
    return await _amount(invoice_service.credit, invoice_id, payload, context, session)


@router.post("/{invoice_id}/write-offs", response_model=InvoiceItem)
async def write_off_invoice(
    invoice_id: UUID, payload: AmountInput, context: Adjust, session: Session
) -> InvoiceItem:
    return await _amount(
        invoice_service.write_off, invoice_id, payload, context, session
    )


@router.post("/{invoice_id}/void", response_model=InvoiceItem)
async def void_invoice(
    invoice_id: UUID, payload: MutationInput, context: Adjust, session: Session
) -> InvoiceItem:
    try:
        return InvoiceItem.model_validate(
            await invoice_service.void(session, _mutation(context, invoice_id, payload))
        )
    except InvoiceError as error:
        raise _error(error) from error


@router.post("/{invoice_id}/payment-applications", response_model=InvoiceItem)
async def apply_payment(
    invoice_id: UUID, payload: PaymentApplicationInput, context: Apply, session: Session
) -> InvoiceItem:
    _branch(context, payload.branch_id)
    spec = PaymentApplication(
        company_id=context.company.id,
        invoice_id=invoice_id,
        actor_user_id=context.user.id,
        **payload.model_dump(),
    )
    try:
        return InvoiceItem.model_validate(
            await invoice_service.apply_payment(session, spec)
        )
    except InvoiceError as error:
        raise _error(error) from error


@router.post(
    "/{invoice_id}/manual-payments",
    response_model=ManualPaymentResult,
    status_code=status.HTTP_201_CREATED,
)
async def record_manual_payment(
    invoice_id: UUID,
    payload: ManualPaymentInput,
    context: ManualPayment,
    session: Session,
) -> ManualPaymentResult:
    _branch(context, payload.branch_id)
    try:
        invoice, payment = await invoice_service.record_manual_payment(
            session,
            RecordManualPayment(
                company_id=context.company.id,
                invoice_id=invoice_id,
                actor_user_id=context.user.id,
                **payload.model_dump(),
            ),
        )
        return ManualPaymentResult(
            invoice=InvoiceItem.model_validate(invoice),
            payment=ManualPaymentItem.model_validate(payment),
        )
    except InvoiceError as error:
        raise _error(error) from error


@router.get(
    "/{invoice_id}/manual-payments", response_model=tuple[ManualPaymentItem, ...]
)
async def manual_payment_history(
    invoice_id: UUID, context: PaymentHistoryRead, session: Session
) -> tuple[ManualPaymentItem, ...]:
    rows = await invoice_service.manual_payment_history(
        session,
        context.company.id,
        context.authorized_branch_ids,
        invoice_id,
    )
    return tuple(ManualPaymentItem.model_validate(row) for row in rows)


@router.get(
    "/{invoice_id}/manual-payments/{payment_id}/customer-receipt",
    response_model=PaymentReceiptDocumentItem,
)
async def payment_receipt_document(
    invoice_id: UUID,
    payment_id: UUID,
    context: PaymentHistoryRead,
    session: Session,
) -> PaymentReceiptDocumentItem:
    row = await invoice_service.payment_receipt_document(
        session,
        context.company.id,
        context.authorized_branch_ids,
        invoice_id,
        payment_id,
    )
    if row is None:
        raise _error(InvoiceNotFound("Payment receipt was not found."))
    return PaymentReceiptDocumentItem.model_validate(row)


@router.post("/{invoice_id}/payment-applications/reverse", response_model=InvoiceItem)
async def reverse_payment_application(
    invoice_id: UUID,
    payload: PaymentApplicationInput,
    context: Apply,
    session: Session,
) -> InvoiceItem:
    _branch(context, payload.branch_id)
    spec = PaymentApplication(
        company_id=context.company.id,
        invoice_id=invoice_id,
        actor_user_id=context.user.id,
        **payload.model_dump(),
    )
    try:
        return InvoiceItem.model_validate(
            await invoice_service.reverse_payment_application(session, spec)
        )
    except InvoiceError as error:
        raise _error(error) from error
