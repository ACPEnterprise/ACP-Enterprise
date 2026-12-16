"""Customer-facing read models for invoice applications and refund requests."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.customers.models import Customer
from app.database.session import get_database_session
from app.invoicing.models import ARLedgerEntry, Invoice, ManualPaymentReceipt
from app.payments.models import PaymentReceipt, Refund
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import (
    CustomerPermission,
    InvoicePermission,
    PaymentPermission,
)
from app.platform.permissions.dependencies import (
    require_all_permissions,
    require_permission,
)

router = APIRouter(prefix="/{customer_id}/payment-activity")
Reader = Annotated[
    AuthorizationContext,
    Depends(require_all_permissions(CustomerPermission.READ, PaymentPermission.READ)),
]
Session = Annotated[AsyncSession, Depends(get_database_session)]
Page = Annotated[int, Query(ge=1, le=100000)]
SIZE = 25


class Activity(BaseModel):
    id: UUID
    amount: Decimal
    currency: str
    occurred_at: datetime
    status: str
    receipt_id: UUID | None = None
    invoice_id: UUID | None = None
    invoice_number: str | None = None
    payment_method: str | None = None
    needs_review: bool = False


class History(BaseModel):
    customer_id: UUID
    items: list[Activity]
    has_more: bool


async def history(db, context, customer_id, response, page, statement, project):
    c = Customer.__table__.c
    if (
        await db.scalar(
            select(c.id).where(c.id == customer_id, c.company_id == context.company.id)
        )
        is None
    ):
        raise HTTPException(404, "Customer unavailable.")
    rows = (await db.execute(statement.limit(SIZE + 1).offset((page - 1) * SIZE))).all()
    response.headers["Cache-Control"] = "private, no-store"
    return History(
        customer_id=customer_id,
        items=[project(row) for row in rows[:SIZE]],
        has_more=len(rows) > SIZE,
    )


def applied(row):
    manual = row.manual_id is not None
    linked = manual != (row.receipt_id is not None)
    valid = (
        row.invoice_id is not None
        and linked
        and (
            (
                row.entry_type == "payment_application"
                and row.amount < 0
                and (not manual or row.manual_amount == -row.amount)
            )
            or (
                row.entry_type == "application_reversal"
                and row.amount > 0
                and not manual
            )
        )
    )
    return Activity(
        id=row.id,
        amount=abs(row.amount),
        currency=row.currency,
        occurred_at=row.occurred_at,
        status=row.entry_type,
        invoice_id=row.invoice_id,
        invoice_number=row.invoice_number,
        receipt_id=row.receipt_id if valid else None,
        payment_method=row.payment_method if valid else None,
        needs_review=not valid,
    )


@router.get(
    "/applications", dependencies=[Depends(require_permission(InvoicePermission.READ))]
)
async def applications(
    customer_id: UUID, context: Reader, db: Session, response: Response, page: Page = 1
) -> History:
    a = ARLedgerEntry.__table__.c
    i = Invoice.__table__.c
    m = ManualPaymentReceipt.__table__.c
    p = PaymentReceipt.__table__.c

    def same_owner(t):
        return and_(
            t.company_id == a.company_id,
            t.customer_id == a.customer_id,
            t.branch_id == a.branch_id,
            t.currency == a.currency,
        )

    statement = (
        select(
            a.id,
            a.entry_type,
            a.amount,
            a.currency,
            a.occurred_at,
            i.id.label("invoice_id"),
            i.invoice_number,
            p.id.label("receipt_id"),
            m.id.label("manual_id"),
            m.payment_method,
            m.amount.label("manual_amount"),
        )
        .select_from(
            ARLedgerEntry.__table__.outerjoin(
                Invoice.__table__, and_(same_owner(i), i.id == a.invoice_id)
            )
            .outerjoin(
                ManualPaymentReceipt.__table__,
                and_(same_owner(m), m.id == a.source_id, m.invoice_id == a.invoice_id),
            )
            .outerjoin(
                PaymentReceipt.__table__, and_(same_owner(p), p.id == a.source_id)
            )
        )
        .where(
            a.company_id == context.company.id,
            a.branch_id.in_(context.authorized_branch_ids),
            a.customer_id == customer_id,
            a.entry_type.in_(("payment_application", "application_reversal")),
        )
        .order_by(a.occurred_at.desc(), a.id.desc())
    )
    return await history(db, context, customer_id, response, page, statement, applied)


def refund_request(row):
    return Activity(
        id=row.id,
        amount=row.amount,
        currency=row.currency,
        status=row.status,
        occurred_at=row.created_at,
        receipt_id=row.receipt_id,
        needs_review=row.status == "reconciliation_required",
    )


@router.get("/refunds")
async def refunds(
    customer_id: UUID, context: Reader, db: Session, response: Response, page: Page = 1
) -> History:
    r = Refund.__table__.c
    p = PaymentReceipt.__table__.c
    statement = (
        select(r.id, r.amount, r.currency, r.status, r.created_at, r.receipt_id)
        .select_from(
            Refund.__table__.join(
                PaymentReceipt.__table__,
                and_(
                    r.company_id == p.company_id,
                    r.branch_id == p.branch_id,
                    r.receipt_id == p.id,
                    r.currency == p.currency,
                ),
            )
        )
        .where(
            p.company_id == context.company.id,
            p.branch_id.in_(context.authorized_branch_ids),
            p.customer_id == customer_id,
        )
        .order_by(r.created_at.desc(), r.id.desc())
    )
    return await history(
        db, context, customer_id, response, page, statement, refund_request
    )
