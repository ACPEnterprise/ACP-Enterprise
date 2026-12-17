from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.customer_migration.models import CustomerSourceIdentity
from app.customers.errors import CustomerNotFoundError
from app.customers.models import CustomerContact, ServiceLocation
from app.customers.repository import CustomerRepository
from app.customers.schemas import (
    ContactResponse,
    CustomerDetailMetadata,
    CustomerDetailResponse,
    CustomerNoteResponse,
    CustomerResponse,
    CustomerSourceLineageResponse,
    CustomerStatus,
    CustomerType,
    PreferredContactMethod,
    ServiceLocationResponse,
)
from app.platform.permissions.authorization import AuthorizationContext


class CustomerDetailService:
    """Assemble the canonical Customer detail read model.

    Future operational modules can extend ``CustomerDetailResponse`` with their
    own typed sections while this service remains the aggregate orchestrator.
    Each module must retain repository ownership of its database queries.
    """

    async def get_detail(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
    ) -> CustomerDetailResponse:
        customer = await CustomerRepository.get_detail(
            session,
            company_id=context.company.id,
            customer_id=customer_id,
        )
        if customer is None:
            raise CustomerNotFoundError(customer_id)

        contacts = sorted(customer.contacts, key=self._contact_sort_key)
        locations = sorted(customer.locations, key=self._location_sort_key)
        preferred_contact = self.effective_contact(
            customer.primary_contact, contacts, customer_id=customer.id
        )
        customer_response = CustomerResponse.model_validate(customer)
        location_responses = [
            ServiceLocationResponse.model_validate(location) for location in locations
        ]
        source_lineage = tuple(
            (
                await session.scalars(
                    select(CustomerSourceIdentity)
                    .where(
                        CustomerSourceIdentity.company_id == context.company.id,
                        CustomerSourceIdentity.customer_id == customer.id,
                    )
                    .order_by(
                        CustomerSourceIdentity.created_at,
                        CustomerSourceIdentity.id,
                    )
                )
            ).all()
        )
        authors = {}
        if any(note.author_user_id for note in customer.notes_history):
            authors = await CustomerRepository.note_authors(
                session, company_id=context.company.id, customer_id=customer.id
            )
        return CustomerDetailResponse(
            **customer_response.model_dump(),
            first_name=customer.first_name,
            last_name=customer.last_name,
            business_name=customer.business_name,
            primary_phone=customer.primary_phone,
            secondary_phone=customer.secondary_phone,
            email=customer.email,
            is_vip=customer.is_vip,
            preferred_contact=preferred_contact,
            contacts=[ContactResponse.model_validate(contact) for contact in contacts],
            locations=location_responses,
            active_service_locations=[
                response
                for response, location in zip(
                    location_responses, locations, strict=True
                )
                if location.active and location.archived_at is None
            ],
            inactive_service_locations=[
                response
                for response, location in zip(
                    location_responses, locations, strict=True
                )
                if not location.active or location.archived_at is not None
            ],
            note_history=[
                CustomerNoteResponse.model_validate(note).model_copy(
                    update={"author_display_name": authors.get(note.author_user_id)}
                )
                for note in sorted(
                    customer.notes_history,
                    key=lambda note: (note.created_at, note.id),
                    reverse=True,
                )
            ],
            source_lineage=[
                CustomerSourceLineageResponse(
                    source_system=identity.source_system,
                    source_customer_id=identity.source_customer_id,
                    branch_id=identity.branch_id,
                    bound_at=identity.created_at,
                )
                for identity in source_lineage
            ],
            metadata=CustomerDetailMetadata(
                company_id=customer.company_id,
                customer_number=customer.customer_number,
                status=CustomerStatus(customer.status),
                customer_type=CustomerType(customer.customer_type),
                preferred_contact_method=PreferredContactMethod(
                    customer.preferred_contact_method
                ),
                created_at=customer.created_at,
                updated_at=customer.updated_at,
            ),
        )

    @classmethod
    def effective_contact(
        cls,
        primary_contact: CustomerContact | None,
        contacts: list[CustomerContact],
        *,
        customer_id: UUID,
    ) -> ContactResponse | None:
        selected = cls.preferred_contact(
            primary_contact, contacts, customer_id=customer_id
        )
        if selected is None:
            return None
        response = ContactResponse.model_validate(selected)
        return None if response.review_fields else response

    @staticmethod
    def preferred_contact(
        primary_contact: CustomerContact | None,
        contacts: list[CustomerContact],
        *,
        customer_id: UUID,
    ) -> CustomerContact | None:
        if (
            primary_contact is not None
            and primary_contact.customer_id == customer_id
            and any(row.id == primary_contact.id for row in contacts)
            and primary_contact.active
            and primary_contact.archived_at is None
        ):
            return primary_contact
        return next(
            (
                contact
                for contact in contacts
                if contact.customer_id == customer_id
                and contact.is_preferred
                and contact.active
                and contact.archived_at is None
            ),
            None,
        )

    @staticmethod
    def _contact_sort_key(contact: CustomerContact) -> tuple[bool, str, str, str]:
        return (
            not contact.is_preferred,
            contact.last_name.casefold(),
            contact.first_name.casefold(),
            str(contact.id),
        )

    @staticmethod
    def _location_sort_key(location: ServiceLocation) -> tuple[bool, str, str]:
        return (
            not location.active,
            (location.nickname or location.address).casefold(),
            str(location.id),
        )


customer_detail_service = CustomerDetailService()
