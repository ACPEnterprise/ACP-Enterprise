"""Authenticated commission earning authority API."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_database_session
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.dependencies import require_permission

from .commission_models import CommissionEarningAuthority
from .commission_service import (
    CommissionError,
    CommissionNotFound,
    commission_earning_service,
)
from .contracts import PayrollConflictError
from .permissions import PayrollPermission

router = APIRouter(prefix="/api/v1/payroll/commissions", tags=["Payroll Commissions"])
Session = Annotated[AsyncSession, Depends(get_database_session)]
Read = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.COMPENSATION_READ)),
]
Manage = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.COMPENSATION_MANAGE)),
]
Approve = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.COMPENSATION_APPROVE)),
]


class CommissionEarningCreate(BaseModel):
    job_id: UUID
    employee_id: UUID
    pay_period_id: UUID
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    currency: str = Field(min_length=3, max_length=3)
    policy_version: str = Field(min_length=1, max_length=120)
    evidence_digest: str = Field(min_length=64, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=160)
    audit_reason: str = Field(min_length=3, max_length=500)

    @field_validator("currency")
    @classmethod
    def currency_is_alpha(cls, value: str) -> str:
        value = value.strip().upper()
        if not value.isalpha():
            raise ValueError("currency must contain only letters")
        return value

    @field_validator("evidence_digest")
    @classmethod
    def digest_is_sha256(cls, value: str) -> str:
        value = value.strip().lower()
        if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
            raise ValueError("evidence_digest must be a SHA-256 digest")
        return value


class CommissionEarningView(BaseModel):
    commission_id: UUID
    company_id: UUID
    branch_id: UUID
    job_id: UUID
    employee_id: UUID
    pay_period_id: UUID
    amount: Decimal
    currency: str
    policy_version: str
    evidence_digest: str
    request_digest: str
    idempotency_key: str
    status: str
    created_by_user_id: UUID
    approved_by_user_id: UUID | None
    approved_at: datetime | None


def _view(value: CommissionEarningAuthority) -> CommissionEarningView:
    return CommissionEarningView(
        commission_id=value.id,
        company_id=value.company_id,
        branch_id=value.branch_id,
        job_id=value.job_id,
        employee_id=value.employee_id,
        pay_period_id=value.pay_period_id,
        amount=value.amount,
        currency=value.currency,
        policy_version=value.policy_version,
        evidence_digest=value.evidence_digest,
        request_digest=value.request_digest,
        idempotency_key=value.idempotency_key,
        status=value.status,
        created_by_user_id=value.created_by_user_id,
        approved_by_user_id=value.approved_by_user_id,
        approved_at=value.approved_at,
    )


def _error(error: CommissionError | PayrollConflictError) -> HTTPException:
    if isinstance(error, CommissionNotFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Commission earning not found.")
    if isinstance(error, PayrollConflictError):
        return HTTPException(status.HTTP_409_CONFLICT, str(error))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error))


@router.post(
    "", response_model=CommissionEarningView, status_code=status.HTTP_201_CREATED
)
async def create_commission(
    payload: CommissionEarningCreate, context: Manage, session: Session
) -> CommissionEarningView:
    try:
        value = await commission_earning_service.create(
            session,
            context=context,
            job_id=payload.job_id,
            employee_id=payload.employee_id,
            pay_period_id=payload.pay_period_id,
            amount=payload.amount,
            currency=payload.currency,
            policy_version=payload.policy_version,
            evidence_digest=payload.evidence_digest,
            idempotency_key=payload.idempotency_key,
            audit_reason=payload.audit_reason,
        )
        return _view(value)
    except (CommissionError, PayrollConflictError) as error:
        raise _error(error) from error


@router.post(
    "/{commission_id}/approve",
    response_model=CommissionEarningView,
)
async def approve_commission(
    commission_id: UUID, context: Approve, session: Session
) -> CommissionEarningView:
    try:
        return _view(
            await commission_earning_service.approve(
                session, context=context, commission_id=commission_id
            )
        )
    except (CommissionError, PayrollConflictError) as error:
        raise _error(error) from error


@router.get("", response_model=tuple[CommissionEarningView, ...])
async def list_commissions(
    context: Read, session: Session
) -> tuple[CommissionEarningView, ...]:
    branch_ids = tuple(context.authorized_branch_ids)
    if not branch_ids:
        return ()
    values = (
        await session.scalars(
            select(CommissionEarningAuthority)
            .where(
                CommissionEarningAuthority.company_id == context.company.id,
                CommissionEarningAuthority.branch_id.in_(branch_ids),
            )
            .order_by(
                CommissionEarningAuthority.created_at, CommissionEarningAuthority.id
            )
        )
    ).all()
    return tuple(_view(value) for value in values)


@router.get("/{commission_id}", response_model=CommissionEarningView)
async def read_commission(
    commission_id: UUID, context: Read, session: Session
) -> CommissionEarningView:
    try:
        return _view(
            await commission_earning_service.get(
                session, context=context, commission_id=commission_id
            )
        )
    except CommissionError as error:
        raise _error(error) from error
