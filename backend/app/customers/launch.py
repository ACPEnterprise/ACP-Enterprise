from decimal import Decimal
from difflib import SequenceMatcher
from uuid import UUID, uuid4, uuid5

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.customers.detail import customer_detail_service
from app.customers.errors import (
    CustomerDuplicateReviewRequired,
    CustomerNoteConflict,
    CustomerNotFoundError,
)
from app.customers.models import (
    Customer,
    CustomerContact,
    CustomerNote,
    ServiceLocation,
)
from app.customers.normalization import (
    build_normalized_address,
    build_normalized_name,
    normalize_email,
    normalize_phone,
    normalize_search_text,
)
from app.customers.repository import CustomerRepository
from app.customers.schemas import (
    ConsentChannel,
    CustomerConsentCreate,
    CustomerConsentResponse,
    CustomerIntakeCreate,
    CustomerIntakeResponse,
    CustomerNoteCreate,
    CustomerResponse,
    DuplicateCheckRequest,
    DuplicateCheckResponse,
    DuplicateMatchResponse,
)
from app.customers.service import customer_service
from app.events.models import BusinessEvent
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


class CustomerLaunchService:
    @staticmethod
    def _validate_scope(context: AuthorizationContext) -> None:
        branch = context.active_branch
        if branch is not None and branch.company_id != context.company.id:
            raise CustomerNotFoundError(branch.id)

    @staticmethod
    def _event(
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        event_type: EventType,
        entity_type: str,
        entity_id: UUID,
        payload: dict[str, object],
    ) -> BusinessEvent:
        return BusinessEventService.stage(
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

    async def duplicate_check(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        data: DuplicateCheckRequest,
    ) -> DuplicateCheckResponse:
        self._validate_scope(context)
        requested_name = build_normalized_name(
            data.first_name, data.last_name, data.business_name
        )
        requested_phones = {
            normalize_phone(value)
            for value in (data.phone, data.secondary_phone)
            if value
        }
        requested_email = normalize_email(data.email) if data.email else None
        requested_address = (
            build_normalized_address(
                data.address_line_1,
                data.address_line_2,
                data.city,
                data.state,
                data.postal_code,
            )
            if data.address_line_1 and data.city and data.state and data.postal_code
            else None
        )
        # Only materialize customer details for matches. Avoid loading the
        # entire contact and location history while the intake lock is held.
        scope = [Customer.company_id == context.company.id]
        # Archived candidates are advisory during interactive review. An archived
        # match alone must never prevent intake of a different customer.
        if not data.include_archived:
            scope.append(Customer.archived_at.is_(None))
        reasons: dict[UUID, list[str]] = {}
        if requested_name:
            names = {requested_name}
            business = normalize_search_text(data.business_name) if data.business_name else ""
            if business:
                names.add(business)
            rows = await session.execute(
                select(
                    Customer.id, Customer.normalized_name, Customer.archived_at,
                    Customer.business_name, Customer.display_name,
                ).where(*scope)
            )
            for identity, name, archived_at, company_name, display_name in rows:
                # The normalized name can include the office contact. A change of
                # contact should not conceal an exact business identity match.
                if (
                    name in names
                    or (business and company_name and normalize_search_text(company_name) == business)
                    or (display_name and normalize_search_text(display_name) in names)
                ):
                    reasons[identity] = ["name"]
                    continue
                if archived_at is not None:
                    continue
                if name and any(
                    SequenceMatcher(None, candidate, name).ratio() >= 0.8
                    for candidate in names
                    if candidate
                ):
                    reasons[identity] = ["name"]
        if requested_phones:
            phone_ids = await session.scalars(
                select(Customer.id).where(
                    *scope,
                    or_(
                        Customer.normalized_primary_phone.in_(requested_phones),
                        Customer.normalized_secondary_phone.in_(requested_phones),
                        Customer.contacts.any(
                            or_(
                                CustomerContact.normalized_mobile_phone.in_(
                                    requested_phones
                                ),
                                CustomerContact.normalized_office_phone.in_(
                                    requested_phones
                                ),
                            )
                        ),
                    ),
                )
            )
            for identity in phone_ids:
                reasons.setdefault(identity, []).append("phone")
        if requested_email:
            email_ids = await session.scalars(
                select(Customer.id).where(
                    *scope,
                    or_(
                        Customer.normalized_email == requested_email,
                        Customer.contacts.any(
                            CustomerContact.normalized_email == requested_email
                        ),
                    ),
                )
            )
            for identity in email_ids:
                reasons.setdefault(identity, []).append("email")
        if requested_address:
            address_ids = await session.scalars(
                select(Customer.id).where(
                    *scope,
                    Customer.locations.any(
                        ServiceLocation.normalized_address == requested_address
                    ),
                )
            )
            for identity in address_ids:
                reasons.setdefault(identity, []).append("address")
        if not reasons:
            return DuplicateCheckResponse(matches=[])
        records = await session.scalars(
            select(Customer)
            .where(*scope, Customer.id.in_(list(reasons)))
            .order_by(Customer.customer_number, Customer.id)
        )
        matches = [
            DuplicateMatchResponse(
                **CustomerResponse.model_validate(customer).model_dump(exclude={"notes"}),
                reasons=reasons[customer.id],
            )
            for customer in records
        ]
        return DuplicateCheckResponse(matches=matches)

    async def intake(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        data: CustomerIntakeCreate,
    ) -> CustomerIntakeResponse:
        async with session.begin():
            return await self._stage_intake(session, context=context, data=data)

    async def intake_idempotent(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        data: CustomerIntakeCreate,
        idempotency_key: str,
    ) -> tuple[CustomerIntakeResponse, MutationDisposition]:
        self._validate_scope(context)
        branch_id = context.active_branch.id if context.active_branch else None
        payload = data.model_dump(mode="json")
        payload["reviewed_duplicate_ids"].sort()
        if site := payload["initial_location"]:
            for field in ("gps_latitude", "gps_longitude"):
                if site[field] is not None:
                    site[field] = Decimal(str(site[field]))

        async def mutate() -> AuthoritativeOutcome[CustomerIntakeResponse]:
            response = await self._stage_intake(session, context=context, data=data)
            return AuthoritativeOutcome(response, "customer", response.customer.id, 201)

        async def recover(result_id: UUID) -> CustomerIntakeResponse | None:
            current = await CustomerRepository.get(
                session, company_id=context.company.id, customer_id=result_id
            )
            if current is None:
                return None
            detail = await customer_detail_service.get_detail(
                session, context=context, customer_id=current.id
            )
            return CustomerIntakeResponse(customer=detail, duplicate_warnings=[])

        result = await mutation_reliability_service.execute(
            session,
            identity=IdempotencyIdentity(
                company_id=context.company.id,
                branch_id=branch_id,
                operation="customers.intake",
                idempotency_key=idempotency_key,
            ),
            actor_user_id=context.user.id,
            request_digest=canonical_request_digest(
                {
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

    async def _stage_intake(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        data: CustomerIntakeCreate,
    ) -> CustomerIntakeResponse:
        self._validate_scope(context)
        display_name = data.business_name or f"{data.first_name} {data.last_name}"
        customer_type = (
            "residential"
            if data.customer_type == "individual"
            else "commercial"
            if data.customer_type == "business"
            else data.customer_type
        )
        site = data.initial_location
        number = await CustomerRepository.next_customer_number(
            session, context.company.id
        )
        # Number allocation serializes same-company intake. Recheck after
        # acquiring its row lock so a concurrent insert cannot bypass review.
        duplicates = await self.duplicate_check(
            session,
            context=context,
            data=DuplicateCheckRequest(
                first_name=data.first_name,
                last_name=data.last_name,
                business_name=data.business_name,
                phone=data.primary_phone,
                secondary_phone=data.secondary_phone,
                email=data.email,
                address_line_1=site.address if site else None,
                address_line_2=site.address_line_2 if site else None,
                city=site.city if site else None,
                state=site.state if site else None,
                postal_code=site.postal_code if site else None,
            ),
        )
        if any(
            match.id not in data.reviewed_duplicate_ids for match in duplicates.matches
        ):
            raise CustomerDuplicateReviewRequired()
        customer = Customer(
            company_id=context.company.id,
            customer_number=number,
            status=data.status.value,
            customer_type=customer_type,
            display_name=display_name,
            preferred_contact_method=data.preferred_contact_method.value,
            marketing_source=data.source,
            notes=data.internal_notes,
            first_name=data.first_name,
            last_name=data.last_name,
            business_name=data.business_name,
            normalized_name=normalize_search_text(display_name),
            primary_phone=data.primary_phone,
            normalized_primary_phone=normalize_phone(data.primary_phone),
            secondary_phone=data.secondary_phone,
            normalized_secondary_phone=(
                normalize_phone(data.secondary_phone) if data.secondary_phone else None
            ),
            email=data.email,
            normalized_email=normalize_email(data.email) if data.email else None,
            is_vip=data.is_vip,
        )
        session.add(customer)
        await session.flush()
        self._event(
            session,
            context=context,
            event_type=EventType.CUSTOMER_CREATED,
            entity_type="customer",
            entity_id=customer.id,
            payload={
                "customer_number": number,
                "customer_type": customer_type,
                "status": data.status.value,
                "origin": "crm_intake",
            },
        )
        if data.first_name and data.last_name:
            contact = CustomerContact(
                customer_id=customer.id,
                first_name=data.first_name,
                last_name=data.last_name,
                email=data.email,
                normalized_email=normalize_email(data.email) if data.email else None,
                mobile_phone=data.primary_phone,
                normalized_mobile_phone=normalize_phone(data.primary_phone),
                is_preferred=True,
                active=True,
            )
            session.add(contact)
            await session.flush()
            customer.primary_contact_id = contact.id
            self._event(
                session,
                context=context,
                event_type=EventType.CONTACT_CREATED,
                entity_type="contact",
                entity_id=contact.id,
                payload={"customer_id": str(customer.id), "is_preferred": True},
            )
        if site is not None:
            await customer_service.stage_location(
                session,
                context=context,
                customer=customer,
                data=site.model_copy(update={"is_primary": True}),
            )
        await session.flush()
        detail = await customer_detail_service.get_detail(
            session, context=context, customer_id=customer.id
        )
        return CustomerIntakeResponse(
            customer=detail, duplicate_warnings=duplicates.matches
        )

    async def add_note(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
        data: CustomerNoteCreate,
    ) -> CustomerNote:
        self._validate_scope(context)
        async with session.begin():
            customer = await CustomerRepository.get(
                session,
                company_id=context.company.id,
                customer_id=customer_id,
                for_update=True,
            )
            if customer is None:
                raise CustomerNotFoundError(customer_id)
            # The customer lock serializes concurrent retries. Never deduplicate by
            # text alone — staff can intentionally record the same message twice.
            note_id = uuid4()
            if data.request_id is not None:
                note_id = uuid5(
                    context.company.id,
                    f"customer_note:{customer.id}:{context.user.id}:{data.request_id}",
                )
                existing = await session.scalar(
                    select(CustomerNote).where(
                        CustomerNote.id == note_id,
                        CustomerNote.customer_id == customer.id,
                        CustomerNote.author_user_id == context.user.id,
                    )
                )
                if existing is not None:
                    if existing.body != data.body:
                        raise CustomerNoteConflict()
                    return existing
            note = CustomerNote(
                id=note_id,
                customer_id=customer.id,
                author_user_id=context.user.id,
                body=data.body,
            )
            session.add(note)
            await session.flush()
            self._event(
                session,
                context=context,
                event_type=EventType.CUSTOMER_NOTE_ADDED,
                entity_type="customer_note",
                entity_id=note.id,
                payload={"customer_id": str(customer.id)},
            )
        return note

    async def record_consent(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
        data: CustomerConsentCreate,
    ) -> CustomerConsentResponse:
        self._validate_scope(context)
        async with session.begin():
            customer = await CustomerRepository.get(
                session,
                company_id=context.company.id,
                customer_id=customer_id,
                for_update=True,
            )
            if customer is None:
                raise CustomerNotFoundError(customer_id)
            event = self._event(
                session,
                context=context,
                event_type=EventType.CUSTOMER_CONSENT_RECORDED,
                entity_type="customer",
                entity_id=customer.id,
                payload={
                    "customer_id": str(customer.id),
                    "channel": data.channel.value,
                    "decision": data.decision.value,
                    "source": data.source,
                    "reason": data.reason,
                },
            )
            await session.flush()
        return CustomerConsentResponse(
            id=event.id,
            customer_id=customer.id,
            channel=data.channel,
            decision=data.decision,
            source=data.source,
            reason=data.reason,
            recorded_at=event.occurred_at,
            recorded_by_user_id=event.user_id,
            branch_id=event.branch_id,
        )

    async def list_consents(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
        limit: int = 100,
        offset: int = 0,
        channel: ConsentChannel | None = None,
    ) -> list[CustomerConsentResponse]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Customer consent pagination is invalid.")
        self._validate_scope(context)
        customer = await CustomerRepository.get(
            session, company_id=context.company.id, customer_id=customer_id
        )
        if customer is None:
            raise CustomerNotFoundError(customer_id)
        statement = select(BusinessEvent).where(
            BusinessEvent.company_id == context.company.id,
            BusinessEvent.entity_type == "customer",
            BusinessEvent.entity_id == customer.id,
            BusinessEvent.event_type == EventType.CUSTOMER_CONSENT_RECORDED.value,
        )
        if channel is not None:
            statement = statement.where(
                BusinessEvent.payload["channel"].as_string() == channel.value
            )
        statement = (
            statement.order_by(
                BusinessEvent.occurred_at.desc(), BusinessEvent.id.desc()
            )
            .offset(offset)
            .limit(limit)
        )
        events = (await session.scalars(statement)).all()
        return [
            CustomerConsentResponse(
                id=event.id,
                customer_id=customer.id,
                channel=event.payload["channel"],
                decision=event.payload["decision"],
                source=event.payload["source"],
                reason=event.payload.get("reason"),
                recorded_at=event.occurred_at,
                recorded_by_user_id=event.user_id,
                branch_id=event.branch_id,
            )
            for event in events
        ]


customer_launch_service = CustomerLaunchService()
