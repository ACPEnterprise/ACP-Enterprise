"""Tenant guards for synthetic Sales Demo operations."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.demo.models import DemoEnvironment
from app.platform.company.models import Company


async def is_ready_demo_company(session: AsyncSession, company_id: UUID) -> bool:
    """Return whether ``company_id`` is an active, ready synthetic Demo tenant."""

    company = await session.get(Company, company_id)
    if company is None or company.status != "active":
        return False
    environment = await session.scalar(
        select(DemoEnvironment).where(
            DemoEnvironment.active_company_id == company_id,
            DemoEnvironment.status == "ready",
        )
    )
    return environment is not None
