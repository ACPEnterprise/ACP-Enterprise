"""Idempotent pay-period provisioning from approved company schedules."""

from datetime import date, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.payroll.contracts import ApprovedPayrollPolicy
from app.platform.audit.service import AuditEntry, audit_service
from app.platform.permissions.authorization import AuthorizationContext

from .models import PayPeriod


def _aligned_start(value: date, weekday: int) -> date:
    return value - timedelta(days=(value.weekday() - weekday) % 7)


async def ensure_scheduled_periods(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    policy: ApprovedPayrollPolicy,
    today: date,
    future_weeks: int = 8,
) -> tuple[PayPeriod, ...]:
    """Materialize historical, current, and upcoming weekly periods."""
    existing = list(
        (
            await session.scalars(
                select(PayPeriod)
                .where(PayPeriod.company_id == context.company.id)
                .order_by(PayPeriod.period_start, PayPeriod.id)
            )
        ).all()
    )
    if policy.definition.pay_frequency != "weekly":
        return tuple(existing)
    weekday = (
        policy.definition.overtime.workweek_start_day
        if policy.definition.overtime is not None
        else 5
    )
    first_start = _aligned_start(policy.effective_start, weekday)
    if first_start < policy.effective_start:
        first_start += timedelta(days=7)
    current_start = _aligned_start(today, weekday)
    last_start = current_start + timedelta(days=7 * future_weeks)
    anchor = existing[0] if existing else None
    processing_offset = anchor.processing_date - anchor.period_end if anchor else timedelta(days=7)
    payday_offset = anchor.payday - anchor.period_end if anchor else timedelta(days=7)
    existing_keys = {(item.period_start, item.period_end) for item in existing}
    additions: list[PayPeriod] = []
    cursor = first_start
    timezone_name = context.active_branch.timezone if context.active_branch else context.company.timezone
    while cursor <= last_start:
        end = cursor + timedelta(days=6)
        if (cursor, end) not in existing_keys:
            period = PayPeriod(
                    id=uuid4(),
                    company_id=context.company.id,
                    period_start=cursor,
                    period_end=end,
                    processing_date=end + processing_offset,
                    payday=end + payday_offset,
                    timezone=timezone_name,
                    schedule_definition_id=policy.definition.schedule_definition_id,
                    schedule_version=policy.definition.schedule_version,
                    created_by_user_id=context.user.id,
                )
            additions.append(period)
            audit_service.stage(
                session,
                AuditEntry(
                    action="timekeeping.pay_period_created",
                    resource_type="pay_period",
                    actor_user_id=context.user.id,
                    company_id=context.company.id,
                    resource_id=period.id,
                    details={
                        "period_start": cursor.isoformat(),
                        "period_end": end.isoformat(),
                        "processing_date": period.processing_date.isoformat(),
                        "payday": period.payday.isoformat(),
                        "schedule_definition_id": period.schedule_definition_id,
                        "schedule_version": period.schedule_version,
                        "generation": "approved_company_schedule",
                    },
                ),
            )
        cursor += timedelta(days=7)
    if additions:
        session.add_all(additions)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
    return tuple(
        (
            await session.scalars(
                select(PayPeriod)
                .where(PayPeriod.company_id == context.company.id)
                .order_by(PayPeriod.period_start, PayPeriod.id)
            )
        ).all()
    )
