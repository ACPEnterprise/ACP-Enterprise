from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.customers.models import Customer, ServiceLocation
from app.customers.schemas import ServiceLocationCreate


@dataclass(frozen=True)
class CustomerServiceLocationReference:
    company_id: UUID
    customer_id: UUID
    service_location_id: UUID
    customer_status: str
    service_location_active: bool


class CustomerReferenceService:
    """Expose immutable Customer facts without leaking Customer ORM records."""

    async def get_service_location_reference(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        customer_id: UUID,
        service_location_id: UUID,
        for_update: bool = False,
        purpose: Literal["work", "estimate", "migration"] = "work",
    ) -> CustomerServiceLocationReference | None:
        # Read the current values even if the caller already loaded these ORM rows.
        statement = (
            select(
                Customer.status,
                ServiceLocation.address,
                ServiceLocation.city,
                ServiceLocation.state,
                ServiceLocation.postal_code,
                ServiceLocation.country,
            )
            .join(ServiceLocation, ServiceLocation.customer_id == Customer.id)
            .where(
                Customer.company_id == company_id,
                Customer.id == customer_id,
                Customer.archived_at.is_(None),
                ServiceLocation.id == service_location_id,
                ServiceLocation.active.is_(True),
                ServiceLocation.archived_at.is_(None),
            )
        )
        if purpose != "estimate":
            statement = statement.where(Customer.status == "active")
        if for_update:
            statement = statement.with_for_update()
        row = (await session.execute(statement)).one_or_none()
        if row is None:
            return None
        # Migration checks parentage without rewriting historical addresses.
        if purpose != "migration":
            try:
                ServiceLocationCreate(
                    address=row.address,
                    city=row.city,
                    state=row.state,
                    postal_code=row.postal_code,
                    country=row.country,
                )
            except ValidationError:
                return None
        return CustomerServiceLocationReference(
            company_id=company_id,
            customer_id=customer_id,
            service_location_id=service_location_id,
            customer_status=row.status,
            service_location_active=True,
        )


customer_reference_service = CustomerReferenceService()
