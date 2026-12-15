"""Governed commission earning authority service."""

from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.schemas import BusinessEventCreate
from app.events.service import BusinessEventService
from app.events.types import EventType
from app.jobs.models import Job
from app.platform.audit.service import AuditEntry, AuditService, audit_service
from app.platform.employees.models import Employee
from app.platform.permissions.authorization import AuthorizationContext
from app.timekeeping.models import PayPeriod

from .commission_models import CommissionEarningAuthority
from .contracts import PayrollConflictError


class CommissionError(ValueError):
    """Commission request cannot be admitted."""


class CommissionNotFound(CommissionError):
    pass


def _digest(value: str, field: str) -> str:
    normalized = value.strip().lower()
    if len(normalized) != 64 or any(
        char not in "0123456789abcdef" for char in normalized
    ):
        raise CommissionError(f"{field} must be a SHA-256 digest")
    return normalized


def commission_request_digest(
    *,
    company_id: UUID,
    job_id: UUID,
    employee_id: UUID,
    pay_period_id: UUID,
    amount: Decimal,
    currency: str,
    policy_version: str,
    evidence_digest: str,
) -> str:
    from .contracts import canonical_digest

    return canonical_digest(
        {
            "contract": "payroll.commission-earning.v1",
            "company_id": str(company_id),
            "job_id": str(job_id),
            "employee_id": str(employee_id),
            "pay_period_id": str(pay_period_id),
            "amount": str(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "currency": currency,
            "policy_version": policy_version,
            "evidence_digest": evidence_digest,
        }
    )


def stable_commission_id(request_digest: str) -> UUID:
    """Return the replay-stable id for one exact evidence-backed request."""

    return uuid5(NAMESPACE_URL, f"twelvehats:payroll-commission:{request_digest}")


class CommissionEarningService:
    def __init__(self, *, audit: AuditService = audit_service) -> None:
        self._audit = audit

    async def create(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        job_id: UUID,
        employee_id: UUID,
        pay_period_id: UUID,
        amount: Decimal,
        currency: str,
        policy_version: str,
        evidence_digest: str,
        idempotency_key: str,
        audit_reason: str,
    ) -> CommissionEarningAuthority:
        if not idempotency_key.strip():
            raise CommissionError("idempotency_key is required")
        idempotency_key = idempotency_key.strip()
        if not policy_version.strip():
            raise CommissionError("policy_version is required")
        if not audit_reason.strip():
            raise CommissionError("audit_reason is required")
        if amount <= 0:
            raise CommissionError("commission amount must be positive and explicit")
        currency = currency.strip().upper()
        if len(currency) != 3 or not currency.isalpha():
            raise CommissionError("currency must be a three-letter code")
        evidence_digest = _digest(evidence_digest, "evidence_digest")
        amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        request_digest = commission_request_digest(
            company_id=context.company.id,
            job_id=job_id,
            employee_id=employee_id,
            pay_period_id=pay_period_id,
            amount=amount,
            currency=currency,
            policy_version=policy_version.strip(),
            evidence_digest=evidence_digest,
        )

        existing = await session.scalar(
            select(CommissionEarningAuthority).where(
                CommissionEarningAuthority.company_id == context.company.id,
                CommissionEarningAuthority.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            if existing.request_digest != request_digest:
                raise PayrollConflictError(
                    "commission idempotency key was used for a different request"
                )
            return existing

        job = await session.scalar(
            select(Job).where(Job.company_id == context.company.id, Job.id == job_id)
        )
        if job is None:
            raise CommissionNotFound("job evidence was not found")
        if not context.can_access_branch(job.branch_id):
            raise CommissionNotFound("job evidence was not found")
        if job.status != "completed":
            raise CommissionError("completed job evidence is required")
        employee = await session.scalar(
            select(Employee).where(
                Employee.company_id == context.company.id, Employee.id == employee_id
            )
        )
        if employee is None:
            raise CommissionNotFound("employee evidence was not found")
        period = await session.scalar(
            select(PayPeriod).where(
                PayPeriod.company_id == context.company.id,
                PayPeriod.id == pay_period_id,
            )
        )
        if period is None:
            raise CommissionNotFound("pay-period evidence was not found")

        source = await session.scalar(
            select(CommissionEarningAuthority).where(
                CommissionEarningAuthority.company_id == context.company.id,
                CommissionEarningAuthority.job_id == job_id,
                CommissionEarningAuthority.employee_id == employee_id,
                CommissionEarningAuthority.pay_period_id == pay_period_id,
                CommissionEarningAuthority.evidence_digest == evidence_digest,
            )
        )
        if source is not None:
            if source.request_digest != request_digest:
                raise PayrollConflictError(
                    "commission source evidence is already bound to a different earning"
                )
            return source

        value = CommissionEarningAuthority(
            id=stable_commission_id(request_digest),
            company_id=context.company.id,
            branch_id=job.branch_id,
            job_id=job.id,
            employee_id=employee.id,
            pay_period_id=period.id,
            amount=amount,
            currency=currency,
            policy_version=policy_version.strip(),
            evidence_digest=evidence_digest,
            request_digest=request_digest,
            idempotency_key=idempotency_key,
            status="draft",
            created_by_user_id=context.user.id,
            audit_reason=audit_reason.strip(),
        )
        session.add(value)
        self._audit.stage(
            session,
            AuditEntry(
                action="payroll.commission_earning.created",
                resource_type="payroll_commission_earning_authority",
                company_id=context.company.id,
                actor_user_id=context.user.id,
                resource_id=value.id,
                details={
                    "job_id": str(job.id),
                    "employee_id": str(employee.id),
                    "pay_period_id": str(period.id),
                    "evidence_digest": evidence_digest,
                    "request_digest": request_digest,
                },
            ),
        )
        await session.commit()
        return value

    async def approve(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        commission_id: UUID,
    ) -> CommissionEarningAuthority:
        value = await session.scalar(
            select(CommissionEarningAuthority).where(
                CommissionEarningAuthority.company_id == context.company.id,
                CommissionEarningAuthority.id == commission_id,
            )
        )
        if value is None:
            raise CommissionNotFound("commission earning was not found")
        if not context.can_access_branch(value.branch_id):
            raise CommissionNotFound("commission earning was not found")
        if value.status == "approved":
            return value
        if value.created_by_user_id == context.user.id:
            raise PayrollConflictError(
                "commission earning drafter cannot approve the same earning"
            )
        value.status = "approved"
        value.approved_by_user_id = context.user.id
        value.approved_at = datetime.now(timezone.utc)
        BusinessEventService.stage(
            session,
            BusinessEventCreate(
                event_type=EventType.PAYROLL_COMMISSION_EARNING_APPROVED,
                entity_type="payroll_commission_earning_authority",
                entity_id=value.id,
                company_id=value.company_id,
                branch_id=value.branch_id,
                user_id=context.user.id,
                payload={
                    "commission_id": str(value.id),
                    "job_id": str(value.job_id),
                    "employee_id": str(value.employee_id),
                    "pay_period_id": str(value.pay_period_id),
                    "amount": str(value.amount),
                    "currency": value.currency,
                    "policy_version": value.policy_version,
                    "evidence_digest": value.evidence_digest,
                    "request_digest": value.request_digest,
                    "status": value.status,
                },
            ),
        )
        self._audit.stage(
            session,
            AuditEntry(
                action="payroll.commission_earning.approved",
                resource_type="payroll_commission_earning_authority",
                company_id=context.company.id,
                actor_user_id=context.user.id,
                resource_id=value.id,
                details={"request_digest": value.request_digest},
            ),
        )
        await session.commit()
        return value

    async def get(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        commission_id: UUID,
    ) -> CommissionEarningAuthority:
        value = await session.scalar(
            select(CommissionEarningAuthority).where(
                CommissionEarningAuthority.company_id == context.company.id,
                CommissionEarningAuthority.id == commission_id,
            )
        )
        if value is None:
            raise CommissionNotFound("commission earning was not found")
        if not context.can_access_branch(value.branch_id):
            raise CommissionNotFound("commission earning was not found")
        return value


commission_earning_service = CommissionEarningService()
