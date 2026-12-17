from collections.abc import Sequence
from datetime import UTC
from typing import TypeVar
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.customer_migration.models import CustomerSourceIdentity
from app.customers.errors import CustomerNotFoundError
from app.customers.models import CustomerContact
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

Child = TypeVar("Child", ContactResponse, ServiceLocationResponse, CustomerNoteResponse)


def project_children(
    rows: Sequence[object], schema: type[Child], customer_id: UUID
) -> dict[UUID, Child]:
    """Withhold all copies of ambiguous identities, even if one is unreadable."""
    valid: dict[UUID, Child] = {}
    seen: set[UUID] = set()
    for row in rows:
        identity = getattr(row, "id", None)
        if not isinstance(identity, UUID):
            continue
        if identity in seen:
            valid.pop(identity, None)
            continue
        seen.add(identity)
        try:
            child = schema.model_validate(row)
        except ValidationError:
            continue
        if child.customer_id == customer_id:
            valid[identity] = child
    return valid


Contact = TypeVar("Contact", CustomerContact, ContactResponse)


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

        contacts = project_children(customer.contacts, ContactResponse, customer.id)
        sites = project_children(customer.locations, ServiceLocationResponse, customer.id)
        notes = project_children(customer.notes_history, CustomerNoteResponse, customer.id)
        customer_response = CustomerResponse.model_validate(customer)
        preferred_contact = self.project_preference(customer_response, contacts)
        locations = sorted(sites.values(), key=self._location_sort_key)
        counts = {
            "contacts": len(customer.contacts) - len(contacts),
            "locations": len(customer.locations) - len(sites),
            "notes": len(customer.notes_history) - len(notes),
        }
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
        if any(note.author_user_id for note in notes.values()):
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
            withheld_children={key: count for key, count in counts.items() if count},
            contacts=sorted(contacts.values(), key=self._contact_sort_key),
            locations=locations,
            active_service_locations=[
                site for site in locations if site.active and site.archived_at is None
            ],
            inactive_service_locations=[
                site for site in locations if not site.active or site.archived_at is not None
            ],
            note_history=[
                note.model_copy(
                    update={"author_display_name": authors.get(note.author_user_id)}
                )
                for note in sorted(
                    notes.values(),
                    key=lambda note: (
                        note.created_at if note.created_at.tzinfo
                        else note.created_at.replace(tzinfo=UTC),
                        note.id,
                    ),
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
    def project_preference(
        cls, customer: CustomerResponse, contacts: dict[UUID, ContactResponse]
    ) -> ContactResponse | None:
        primary = None
        if customer.primary_contact_id is not None:
            primary = contacts.get(customer.primary_contact_id)
            if primary is None:
                customer.primary_contact_id = None
                return None
        selected = cls.preferred_contact(primary, list(contacts.values()), customer_id=customer.id)
        return selected if selected and not selected.review_fields else None

    @staticmethod
    def preferred_contact(
        primary_contact: Contact | None,
        contacts: list[Contact],
        *,
        customer_id: UUID,
    ) -> Contact | None:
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
    def _contact_sort_key(contact: ContactResponse) -> tuple[bool, str, str, str]:
        return (
            not contact.is_preferred,
            contact.last_name.casefold(),
            contact.first_name.casefold(),
            str(contact.id),
        )

    @staticmethod
    def _location_sort_key(location: ServiceLocationResponse) -> tuple[bool, str, str]:
        return (
            not location.active,
            (location.nickname or location.address).casefold(),
            str(location.id),
        )


customer_detail_service = CustomerDetailService()
