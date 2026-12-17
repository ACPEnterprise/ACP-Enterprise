"""Resolve accounting dates from the legal company's calendar."""

from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.errors import AccountingValidation
from app.platform.company.models import Company


async def company_zone(
    session: AsyncSession,
    company_id: UUID,
    error_type: type[Exception] = AccountingValidation,
) -> ZoneInfo:
    name = await session.scalar(select(Company.timezone).where(Company.id == company_id))
    if not name:
        raise error_type("Company accounting timezone is unavailable")
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise error_type("Company accounting timezone is invalid") from error
