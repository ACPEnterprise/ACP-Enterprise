from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.customers.errors import (
    CustomerChildNotFoundError,
    CustomerNotFoundError,
    check_edit_version,
)
from app.customers.models import (
    Customer,
    CustomerBillingAddress,
    CustomerContact,
    ServiceLocation,
)
from app.customers.normalization import (
    build_normalized_address,
    normalize_email,
    normalize_phone,
    normalize_search_text,
)
from app.customers.repository import CustomerRepository
from app.customers.schemas import (
    ContactCreate,
    ContactUpdate,
    CustomerCreate,
    ServiceLocationCreate,
    ServiceLocationUpdate,
)
from app.events.schemas import BusinessEventCreate
from app.events.service import BusinessEventService
from app.events.types import EventType
from app.platform.idempotency.contracts import (
    IdempotencyIdentity,
    canonical_request_digest,
)
from app.platform.idempotency.reliability import (
    AuthoritativeOutcome,
    MutationDisposition,
    RetentionClass,
    mutation_reliability_service,
)
from app.platform.permissions.authorization import AuthorizationContext


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def values_for_model(values: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value.value if hasattr(value, "value") else value
        for key, value in values.items()
    }


class CustomerService:
    @staticmethod
    def _stage_event(
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        event_type: EventType,
        entity_type: str,
        entity_id: UUID,
        payload: dict[str, object],
    ) -> None:
        BusinessEventService.stage(
            session,
            BusinessEventCreate(
                event_type=event_type,
                entity_type=entity_type,
                entity_id=entity_id,
                company_id=context.company.id,
                branch_id=context.active_branch.id if context.active_branch else None,
                user_id=context.user.id,
                payload=payload,
            ),
        )

    async def _clear_preferred_contacts(
        self, session: AsyncSession, *, context: AuthorizationContext,
        customer_id: UUID, exclude_id: UUID | None = None,
    ) -> None:
        previous = await CustomerRepository.clear_preferred_contacts(
            session, customer_id=customer_id, exclude_id=exclude_id,
        )
        for entity_id in previous:
            self._stage_event(
                session, context=context, event_type=EventType.CONTACT_UPDATED,
                entity_type="contact", entity_id=entity_id,
                payload={"customer_id": str(customer_id), "changed_fields": ["is_preferred"], "is_preferred": False},
            )

    async def _clear_primary_locations(
        self, session: AsyncSession, *, context: AuthorizationContext,
        customer_id: UUID, exclude_id: UUID | None = None,
    ) -> None:
        previous = await CustomerRepository.clear_primary_locations(
            session, customer_id=customer_id, exclude_id=exclude_id,
        )
        for entity_id in previous:
            self._stage_event(
                session, context=context, event_type=EventType.SERVICE_LOCATION_UPDATED,
                entity_type="service_location", entity_id=entity_id,
                payload={"customer_id": str(customer_id), "changed_fields": ["is_primary"], "is_primary": False},
            )

    @staticmethod
    async def _customer_for_update(
        session: AsyncSession,
        context: AuthorizationContext,
        customer_id: UUID,
    ) -> Customer:
        customer = await CustomerRepository.get(
            session,
            company_id=context.company.id,
            customer_id=customer_id,
            for_update=True,
        )
        if customer is None:
            raise CustomerNotFoundError(customer_id)
        return customer

    async def list_customers(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        search: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Customer], int]:
        return await CustomerRepository.list_customers(
            session,
            company_id=context.company.id,
            search=search,
            limit=limit,
            offset=offset,
        )

    async def get_customer(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
    ) -> Customer:
        customer = await CustomerRepository.get(
            session,
            company_id=context.company.id,
            customer_id=customer_id,
            with_relationships=True,
        )
        if customer is None:
            raise CustomerNotFoundError(customer_id)
        return customer

    async def create_customer(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        data: CustomerCreate,
    ) -> Customer:
        async with session.begin():
            customer = await self._stage_customer(session, context=context, data=data)
        return await self.get_customer(
            session, context=context, customer_id=customer.id
        )

    async def create_customer_idempotent(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        data: CustomerCreate,
        idempotency_key: str,
    ) -> tuple[Customer, MutationDisposition]:
        async def mutate() -> AuthoritativeOutcome[Customer]:
            customer = await self._stage_customer(session, context=context, data=data)
            return AuthoritativeOutcome(customer, "customer", customer.id, 201)

        async def recover(result_id: UUID) -> Customer | None:
            return await CustomerRepository.get(
                session, company_id=context.company.id, customer_id=result_id
            )

        result = await mutation_reliability_service.execute(
            session,
            identity=IdempotencyIdentity(
                company_id=context.company.id,
                branch_id=context.active_branch.id if context.active_branch else None,
                operation="customers.create",
                idempotency_key=idempotency_key,
            ),
            actor_user_id=context.user.id,
            request_digest=canonical_request_digest(data.model_dump(mode="json")),
            retention_class=RetentionClass.OPERATIONAL,
            mutate=mutate,
            recover=recover,
        )
        customer = await self.get_customer(
            session, context=context, customer_id=result.value.id
        )
        return customer, result.disposition

    async def _stage_customer(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        data: CustomerCreate,
    ) -> Customer:
        customer_number = await CustomerRepository.next_customer_number(
            session, context.company.id
        )
        values = values_for_model(data.model_dump())
        customer = Customer(
            **values,
            company_id=context.company.id,
            customer_number=customer_number,
            normalized_name=normalize_search_text(data.display_name),
        )
        session.add(customer)
        await session.flush()
        self._stage_event(
            session,
            context=context,
            event_type=EventType.CUSTOMER_CREATED,
            entity_type="customer",
            entity_id=customer.id,
            payload={
                "customer_number": customer.customer_number,
                "customer_type": customer.customer_type,
                "status": customer.status,
            },
        )
        return customer

    async def stage_migrated_customer(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_data: CustomerCreate,
        contact_data: ContactCreate | None,
        service_location_data: ServiceLocationCreate | None,
        billing_address_data: ServiceLocationCreate | None,
    ) -> Customer:
        """Stage one validated migrated aggregate in the caller's transaction."""
        customer_number = await CustomerRepository.next_customer_number(
            session, context.company.id
        )
        customer = Customer(
            **values_for_model(customer_data.model_dump()),
            company_id=context.company.id,
            customer_number=customer_number,
            normalized_name=normalize_search_text(customer_data.display_name),
        )
        session.add(customer)
        await session.flush()
        self._stage_event(
            session,
            context=context,
            event_type=EventType.CUSTOMER_CREATED,
            entity_type="customer",
            entity_id=customer.id,
            payload={
                "customer_number": customer.customer_number,
                "customer_type": customer.customer_type,
                "status": customer.status,
                "origin": "migration",
            },
        )
        if contact_data is not None:
            contact = CustomerContact(
                customer_id=customer.id,
                first_name=contact_data.first_name,
                last_name=contact_data.last_name,
                title=contact_data.title,
                email=contact_data.email,
                normalized_email=(
                    normalize_email(contact_data.email) if contact_data.email else None
                ),
                mobile_phone=contact_data.mobile_phone,
                normalized_mobile_phone=(
                    normalize_phone(contact_data.mobile_phone)
                    if contact_data.mobile_phone
                    else None
                ),
                office_phone=contact_data.office_phone,
                normalized_office_phone=(
                    normalize_phone(contact_data.office_phone)
                    if contact_data.office_phone
                    else None
                ),
                is_preferred=contact_data.is_preferred,
                active=contact_data.active,
                notes=contact_data.notes,
                relationship_or_role=contact_data.relationship_or_role,
                can_approve_work=contact_data.can_approve_work,
            )
            session.add(contact)
            await session.flush()
            if contact.is_preferred:
                customer.primary_contact_id = contact.id
            self._stage_event(
                session,
                context=context,
                event_type=EventType.CONTACT_CREATED,
                entity_type="contact",
                entity_id=contact.id,
                payload={"customer_id": str(customer.id), "origin": "migration"},
            )
        if service_location_data is not None:
            location = ServiceLocation(
                customer_id=customer.id,
                **service_location_data.model_dump(),
                normalized_address=build_normalized_address(
                    service_location_data.address,
                    service_location_data.address_line_2,
                    service_location_data.city,
                    service_location_data.state,
                    service_location_data.postal_code,
                ),
            )
            session.add(location)
            await session.flush()
            self._stage_event(
                session,
                context=context,
                event_type=EventType.SERVICE_LOCATION_CREATED,
                entity_type="service_location",
                entity_id=location.id,
                payload={"customer_id": str(customer.id), "origin": "migration"},
            )
        if billing_address_data is not None:
            billing = CustomerBillingAddress(
                customer_id=customer.id,
                address=billing_address_data.address,
                address_line_2=billing_address_data.address_line_2,
                city=billing_address_data.city,
                state=billing_address_data.state,
                postal_code=billing_address_data.postal_code,
                country=billing_address_data.country,
                notes=billing_address_data.property_notes,
                normalized_address=build_normalized_address(
                    billing_address_data.address,
                    billing_address_data.address_line_2,
                    billing_address_data.city,
                    billing_address_data.state,
                    billing_address_data.postal_code,
                ),
            )
            session.add(billing)
            await session.flush()
            self._stage_event(
                session,
                context=context,
                event_type=EventType.CUSTOMER_BILLING_ADDRESS_CREATED,
                entity_type="customer_billing_address",
                entity_id=billing.id,
                payload={"customer_id": str(customer.id), "origin": "migration"},
            )
        return customer

    async def list_contacts(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
    ) -> list[CustomerContact]:
        await self.get_customer(session, context=context, customer_id=customer_id)
        return await CustomerRepository.list_contacts(
            session, company_id=context.company.id, customer_id=customer_id
        )

    async def stage_migrated_contact(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
        data: ContactCreate,
    ) -> CustomerContact:
        """Stage one validated migrated Contact in the caller's transaction."""
        customer = await self._customer_for_update(session, context, customer_id)
        if data.is_preferred:
            await self._clear_preferred_contacts(
                session, context=context, customer_id=customer.id
            )
        contact = CustomerContact(
            customer_id=customer.id,
            first_name=data.first_name,
            last_name=data.last_name,
            title=data.title,
            email=data.email,
            normalized_email=normalize_email(data.email) if data.email else None,
            mobile_phone=data.mobile_phone,
            normalized_mobile_phone=(
                normalize_phone(data.mobile_phone) if data.mobile_phone else None
            ),
            office_phone=data.office_phone,
            normalized_office_phone=(
                normalize_phone(data.office_phone) if data.office_phone else None
            ),
            is_preferred=data.is_preferred,
            active=data.active,
            notes=data.notes,
            relationship_or_role=data.relationship_or_role,
            can_approve_work=data.can_approve_work,
        )
        session.add(contact)
        await session.flush()
        if contact.is_preferred:
            customer.primary_contact_id = contact.id
        self._stage_event(
            session,
            context=context,
            event_type=EventType.CONTACT_CREATED,
            entity_type="contact",
            entity_id=contact.id,
            payload={"customer_id": str(customer.id), "origin": "migration"},
        )
        return contact

    async def add_contact(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
        data: ContactCreate,
    ) -> CustomerContact:
        async with session.begin():
            customer = await self._customer_for_update(session, context, customer_id)
            return await self._stage_contact(
                session, context=context, customer=customer, data=data
            )

    async def add_child_idempotent(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
        data: ContactCreate | ServiceLocationCreate,
        idempotency_key: str,
    ) -> tuple[CustomerContact | ServiceLocation, MutationDisposition]:
        branch_id = context.active_branch.id if context.active_branch else None
        entity = "contact" if isinstance(data, ContactCreate) else "service_location"
        payload = data.model_dump(mode="json")
        for key in ("gps_latitude", "gps_longitude"):
            if payload.get(key) is not None:
                payload[key] = Decimal(str(payload[key]))

        async def mutate() -> AuthoritativeOutcome[CustomerContact | ServiceLocation]:
            customer = await self._customer_for_update(session, context, customer_id)
            record: CustomerContact | ServiceLocation
            if isinstance(data, ContactCreate):
                record = await self._stage_contact(
                    session, context=context, customer=customer, data=data
                )
            else:
                record = await self.stage_location(
                    session, context=context, customer=customer, data=data
                )
            return AuthoritativeOutcome(record, entity, record.id, 201)

        async def recover(result_id: UUID) -> CustomerContact | ServiceLocation | None:
            if isinstance(data, ContactCreate):
                return await CustomerRepository.get_contact(
                    session,
                    company_id=context.company.id,
                    customer_id=customer_id,
                    contact_id=result_id,
                )
            return await CustomerRepository.get_location(
                session,
                company_id=context.company.id,
                customer_id=customer_id,
                location_id=result_id,
            )

        result = await mutation_reliability_service.execute(
            session,
            identity=IdempotencyIdentity(
                company_id=context.company.id,
                branch_id=branch_id,
                operation=f"customers.add_{entity}",
                idempotency_key=idempotency_key,
            ),
            actor_user_id=context.user.id,
            request_digest=canonical_request_digest(
                {
                    "customer": customer_id,
                    "actor": context.user.id,
                    "branch": branch_id,
                    "data": payload,
                }
            ),
            retention_class=RetentionClass.OPERATIONAL,
            mutate=mutate,
            recover=recover,
        )
        return result.value, result.disposition

    async def _stage_contact(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer: Customer,
        data: ContactCreate,
    ) -> CustomerContact:
        if data.is_preferred:
            await self._clear_preferred_contacts(
                session, context=context, customer_id=customer.id
            )
        contact = CustomerContact(
            customer_id=customer.id,
            first_name=data.first_name,
            last_name=data.last_name,
            title=data.title,
            email=data.email,
            normalized_email=normalize_email(data.email) if data.email else None,
            mobile_phone=data.mobile_phone,
            normalized_mobile_phone=(
                normalize_phone(data.mobile_phone) if data.mobile_phone else None
            ),
            office_phone=data.office_phone,
            normalized_office_phone=(
                normalize_phone(data.office_phone) if data.office_phone else None
            ),
            is_preferred=data.is_preferred,
            active=data.active,
            notes=data.notes,
            relationship_or_role=data.relationship_or_role,
            can_approve_work=data.can_approve_work,
        )
        session.add(contact)
        await session.flush()
        if contact.is_preferred:
            customer.primary_contact_id = contact.id
        self._stage_event(
            session,
            context=context,
            event_type=EventType.CONTACT_CREATED,
            entity_type="contact",
            entity_id=contact.id,
            payload={
                "customer_id": str(customer.id),
                "is_preferred": contact.is_preferred,
            },
        )
        return contact

    async def update_contact(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
        contact_id: UUID,
        data: ContactUpdate,
        expected_updated_at: datetime | None = None,
    ) -> CustomerContact:
        changes = data.model_dump(exclude_unset=True)
        if changes.get("active") is False and "is_preferred" not in changes:
            changes["is_preferred"] = False
        async with session.begin():
            customer = await self._customer_for_update(session, context, customer_id)
            contact = await CustomerRepository.get_contact(
                session,
                company_id=context.company.id,
                customer_id=customer.id,
                contact_id=contact_id,
                for_update=True,
            )
            if contact is None or contact.archived_at is not None:
                raise CustomerChildNotFoundError("Contact", contact_id)
            if expected_updated_at is not None:
                check_edit_version(contact.updated_at, expected_updated_at)
            # ContactUpdate validates individual edits. Require a valid complete
            # record before restoring access or changing who represents the customer.
            reactivating = changes.get("active") and not contact.active
            if reactivating:
                changes.setdefault("is_preferred", False)
            if reactivating or changes.get("is_preferred") or changes.get("can_approve_work"):
                ContactCreate.model_validate({
                    field: changes.get(field, getattr(contact, field))
                    for field in ContactCreate.model_fields
                })
            if changes.get("is_preferred"):
                await self._clear_preferred_contacts(
                    session, context=context, customer_id=customer.id, exclude_id=contact.id
                )
            changed_fields: list[str] = []
            was_active = contact.active
            for field, value in changes.items():
                if getattr(contact, field) != value:
                    setattr(contact, field, value)
                    changed_fields.append(field)
            if "email" in changed_fields:
                contact.normalized_email = (
                    normalize_email(contact.email) if contact.email else None
                )
            if "mobile_phone" in changed_fields:
                contact.normalized_mobile_phone = (
                    normalize_phone(contact.mobile_phone)
                    if contact.mobile_phone
                    else None
                )
            if "office_phone" in changed_fields:
                contact.normalized_office_phone = (
                    normalize_phone(contact.office_phone)
                    if contact.office_phone
                    else None
                )
            if "is_preferred" in changes:
                previous = customer.primary_contact_id
                if contact.is_preferred and contact.active:
                    customer.primary_contact_id = contact.id
                elif previous == contact.id:
                    customer.primary_contact_id = None
                if (
                    previous != customer.primary_contact_id
                    and "is_preferred" not in changed_fields
                ):
                    changed_fields.append("is_preferred")
            if changed_fields:
                contact.updated_at = utc_now()
                event_type = (
                    EventType.CONTACT_DEACTIVATED
                    if was_active and not contact.active
                    else EventType.CONTACT_UPDATED
                )
                self._stage_event(
                    session,
                    context=context,
                    event_type=event_type,
                    entity_type="contact",
                    entity_id=contact.id,
                    payload={
                        "customer_id": str(customer.id),
                        "changed_fields": sorted(changed_fields),
                        **({"is_preferred": contact.is_preferred} if "is_preferred" in changed_fields else {}),
                    },
                )
        return contact

    async def list_locations(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
    ) -> list[ServiceLocation]:
        await self.get_customer(session, context=context, customer_id=customer_id)
        return await CustomerRepository.list_locations(
            session, company_id=context.company.id, customer_id=customer_id
        )

    async def stage_migrated_service_location(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
        data: ServiceLocationCreate,
    ) -> ServiceLocation:
        """Stage one validated migrated Service Location in the caller transaction."""
        customer = await self._customer_for_update(session, context, customer_id)
        location = ServiceLocation(
            customer_id=customer.id,
            **data.model_dump(),
            normalized_address=build_normalized_address(
                data.address,
                data.address_line_2,
                data.city,
                data.state,
                data.postal_code,
            ),
        )
        session.add(location)
        await session.flush()
        self._stage_event(
            session,
            context=context,
            event_type=EventType.SERVICE_LOCATION_CREATED,
            entity_type="service_location",
            entity_id=location.id,
            payload={"customer_id": str(customer.id), "origin": "migration"},
        )
        return location

    async def add_location(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
        data: ServiceLocationCreate,
    ) -> ServiceLocation:
        async with session.begin():
            customer = await self._customer_for_update(session, context, customer_id)
            return await self.stage_location(
                session, context=context, customer=customer, data=data
            )

    async def stage_location(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer: Customer,
        data: ServiceLocationCreate,
    ) -> ServiceLocation:
        """Stage a location for a newly inserted or locked customer."""
        if (
            customer.company_id != context.company.id
            or customer.archived_at is not None
        ):
            raise CustomerNotFoundError(customer.id)
        if data.is_primary and data.active:
            await self._clear_primary_locations(
                session, context=context, customer_id=customer.id
            )
        values = data.model_dump()
        if not data.active:
            values["is_primary"] = False
        location = ServiceLocation(
            customer_id=customer.id,
            **values,
            normalized_address=build_normalized_address(
                data.address,
                data.address_line_2,
                data.city,
                data.state,
                data.postal_code,
            ),
        )
        session.add(location)
        await session.flush()
        self._stage_event(
            session,
            context=context,
            event_type=EventType.SERVICE_LOCATION_CREATED,
            entity_type="service_location",
            entity_id=location.id,
            payload={"customer_id": str(customer.id)},
        )
        return location

    async def update_location(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
        location_id: UUID,
        data: ServiceLocationUpdate,
        expected_updated_at: datetime | None = None,
    ) -> ServiceLocation:
        changes = data.model_dump(exclude_unset=True)
        async with session.begin():
            customer = await self._customer_for_update(session, context, customer_id)
            location = await CustomerRepository.get_location(
                session,
                company_id=context.company.id,
                customer_id=customer.id,
                location_id=location_id,
                for_update=True,
            )
            if location is None or location.archived_at is not None:
                raise CustomerChildNotFoundError("Service Location", location_id)
            if expected_updated_at is not None:
                check_edit_version(location.updated_at, expected_updated_at)
            # PATCH validates supplied fields. A stored legacy value must not
            # prevent correcting a different field or retiring the location.
            active = changes.get("active", location.active)
            promote = active and changes.get("is_primary") is True
            if promote or (active and not location.active):
                # Do not displace a usable primary or reactivate a site until
                # the effective service address passes current input rules.
                ServiceLocationCreate.model_validate({
                    field: changes.get(field, getattr(location, field))
                    for field in ("address", "city", "state", "postal_code", "country")
                })
            if promote:
                await self._clear_primary_locations(
                    session, context=context,
                    customer_id=customer.id,
                    exclude_id=location.id,
                )
            if not active or (not location.active and not promote):
                changes["is_primary"] = False
            changed_fields: list[str] = []
            was_active = location.active
            for field, value in changes.items():
                if getattr(location, field) != value:
                    setattr(location, field, value)
                    changed_fields.append(field)
            if {
                "address",
                "address_line_2",
                "city",
                "state",
                "postal_code",
            }.intersection(changed_fields):
                location.normalized_address = build_normalized_address(
                    location.address,
                    location.address_line_2,
                    location.city,
                    location.state,
                    location.postal_code,
                )
            if changed_fields:
                location.updated_at = utc_now()
                event_type = (
                    EventType.SERVICE_LOCATION_DEACTIVATED
                    if was_active and not location.active
                    else EventType.SERVICE_LOCATION_UPDATED
                )
                self._stage_event(
                    session,
                    context=context,
                    event_type=event_type,
                    entity_type="service_location",
                    entity_id=location.id,
                    payload={
                        "customer_id": str(customer.id),
                        "changed_fields": sorted(changed_fields),
                        **({"is_primary": location.is_primary} if "is_primary" in changed_fields else {}),
                    },
                )
        return location


customer_service = CustomerService()
