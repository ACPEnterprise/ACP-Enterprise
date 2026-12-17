from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, asc, desc, exists, func, literal, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.customers.models import (
    Customer,
    CustomerContact,
    CustomerNote,
    CustomerNumberSequence,
    ServiceLocation,
)
from app.customers.normalization import (
    address_search_terms,
    address_term_options,
    given_name_first,
    normalize_search_text,
    starts_with_address_number,
)
from app.customers.schemas import (
    CustomerRecordState,
    CustomerSearchQuery,
    CustomerSortField,
    SortDirection,
)
from app.platform.company.membership_models import Membership
from app.platform.users.models import User


def _record_id(query: str) -> UUID | None:
    raw = query.strip()
    if len(raw) != 36:
        return None
    try:
        identity = UUID(raw)
    except ValueError:
        return None
    return identity if str(identity) == raw.lower() else None


def location_match(query: str):
    raw = query.strip()
    if identity := _record_id(raw):
        return ServiceLocation.id == identity
    numbered = starts_with_address_number(raw)

    def contains(column, term):
        if numbered:
            return (literal(" ") + column).icontains(" " + term, autoescape=True)
        return column.icontains(term, autoescape=True)

    locations = [
        contains(column, raw)
        for column in (
            ServiceLocation.nickname,
            ServiceLocation.address,
            ServiceLocation.address_line_2,
            ServiceLocation.city,
            ServiceLocation.postal_code,
        )
    ]
    normalized = normalize_search_text(raw)
    if normalized and not any(char in raw for char in "%_@"):
        locations.append(contains(ServiceLocation.normalized_address, normalized))
    if " " in raw:
        locations.append(contains(
            func.concat_ws(" ", ServiceLocation.address, ServiceLocation.city),
            " ".join(raw.replace(",", " ").split()) or raw,
        ))
    if terms := address_search_terms(raw):
        padded = literal(" ") + ServiceLocation.normalized_address + literal(" ")
        street = literal(" ") + func.replace(func.lower(ServiceLocation.address), ".", " ") + literal(" ")

        def matches_token(term):
            options = address_term_options(term)
            literal_match = padded.contains(f" {term} ")
            if len(options) == 1:
                return literal_match
            # Never expand a city token such as St in St Petersburg into Street.
            suffix_match = or_(*(street.contains(f" {option} ") for option in options))
            if numbered and term == terms[-1]:
                return suffix_match
            return or_(literal_match, suffix_match)

        locations.append(and_(*(matches_token(term) for term in terms)))
    return or_(*locations)


_PHONE_SEPARATORS = " +().-"


def _phone_digits(raw: str) -> str | None:
    if not all(char.isdecimal() or char in _PHONE_SEPARATORS for char in raw):
        return None
    digits = "".join(char for char in raw if char.isdecimal())
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) >= 3 else None


def _phone_match(normalized, original, digits):
    # Migrated contacts can retain formatted numbers without a search key.
    # Keep the normalized lookup separate so its existing index remains usable.
    fallback = original
    for separator in _PHONE_SEPARATORS:
        fallback = func.replace(fallback, separator, "")
    return or_(
        normalized.contains(digits),
        and_(or_(normalized.is_(None), normalized == ""), fallback.contains(digits)),
    )


def matching_channels(row: Customer | CustomerContact, query: str | None) -> list[str]:
    """Explain matches without projecting additional contact values."""
    raw = (query or "").strip()
    if not raw:
        return []
    channels = []
    if digits := _phone_digits(raw):
        fields = ("primary_phone", "secondary_phone") if isinstance(row, Customer) else (
            "mobile_phone", "office_phone"
        )
        for field in fields:
            value = getattr(row, "normalized_" + field) or (getattr(row, field) or "").translate(
                str.maketrans("", "", _PHONE_SEPARATORS)
            )
            if digits in value:
                channels.append(field)
    name = row.display_name if isinstance(row, Customer) else " ".join(
        part for part in (row.first_name, row.last_name) if part
    )
    if ("@" in raw or raw.casefold() not in (name or "").casefold()) and any(
        raw.casefold() in (value or "").casefold() for value in (row.email, row.normalized_email)
    ):
        channels.append("email")
    return channels


def _contact_match(query: str):
    raw = query.strip()
    if identity := _record_id(raw):
        return CustomerContact.id == identity
    matches = [
        column.icontains(raw, autoescape=True)
        for column in (
            func.concat_ws(" ", CustomerContact.first_name, CustomerContact.last_name),
            CustomerContact.normalized_email,
            CustomerContact.email,
            CustomerContact.title,
            CustomerContact.relationship_or_role,
        )
    ]
    if personal := given_name_first(raw):
        matches.append(
            func.concat_ws(" ", CustomerContact.first_name, CustomerContact.last_name)
            .icontains(personal, autoescape=True)
        )
    if digits := _phone_digits(raw):
        matches.extend(
            (
                _phone_match(CustomerContact.normalized_mobile_phone, CustomerContact.mobile_phone, digits),
                _phone_match(CustomerContact.normalized_office_phone, CustomerContact.office_phone, digits),
            )
        )
    return or_(*matches)


def customer_identity_match(query: str, *, include_locations: bool = False):
    """Match native and migrated identities without interpreting address digits as phones."""
    raw = query.strip()
    # Canonical customer IDs from duplicate review must not match unrelated
    # names or contact values that happen to contain the same text.
    if identity := _record_id(raw):
        return Customer.id == identity

    def contains(column):
        return column.icontains(raw, autoescape=True)

    customer = [
        contains(column)
        for column in (
            Customer.customer_number,
            Customer.display_name,
            Customer.legal_name,
            Customer.business_name,
            Customer.email,
            Customer.normalized_email,
            func.concat_ws(" ", Customer.first_name, Customer.last_name),
        )
    ]
    normalized = normalize_search_text(raw)
    if normalized and not any(char in raw for char in "%_@"):
        customer.append(Customer.normalized_name.contains(normalized, autoescape=True))
    if personal := given_name_first(raw):
        customer.append(
            func.concat_ws(" ", Customer.first_name, Customer.last_name)
            .icontains(personal, autoescape=True)
        )
        if folded := normalize_search_text(personal):
            customer.append(Customer.normalized_name.contains(folded, autoescape=True))
    if digits := _phone_digits(raw):
        customer.extend(
            (
                _phone_match(Customer.normalized_primary_phone, Customer.primary_phone, digits),
                _phone_match(Customer.normalized_secondary_phone, Customer.secondary_phone, digits),
            )
        )
    identity_match = or_(
        *customer,
        exists(
            select(1).correlate(Customer).where(
                CustomerContact.customer_id == Customer.id, _contact_match(raw)
            )
        ),
    )
    if not include_locations:
        return identity_match
    return or_(
        identity_match,
        exists(
            select(1).where(
                ServiceLocation.customer_id == Customer.id, location_match(raw)
            )
        ),
    )


def _directory_match(query: str, *, active_sites_only: bool = False):
    if identity := _record_id(query):
        site = select(1).where(ServiceLocation.customer_id == Customer.id, ServiceLocation.id == identity)
        if active_sites_only:
            site = site.where(ServiceLocation.active.is_(True), ServiceLocation.archived_at.is_(None))
        return or_(
            Customer.id == identity,
            exists(select(1).where(CustomerContact.customer_id == Customer.id, CustomerContact.id == identity)),
            exists(site),
        )
    return customer_identity_match(query, include_locations=True)


class CustomerRepository:
    @staticmethod
    async def note_authors(
        session: AsyncSession, *, company_id: UUID, customer_id: UUID
    ) -> dict[UUID, str]:
        rows = await session.execute(
            select(User.id, User.display_name)
            .join(Membership, Membership.user_id == User.id)
            .where(
                Membership.company_id == company_id,
                User.id.in_(
                    select(CustomerNote.author_user_id)
                    .join(Customer, Customer.id == CustomerNote.customer_id)
                    .where(Customer.company_id == company_id, Customer.id == customer_id)
                ),
            )
        )
        return dict(rows.all())

    @staticmethod
    def apply_updates(customer: Customer, changes: dict[str, object]) -> list[str]:
        """Apply an allowlisted Customer mutation to a locked ORM record."""
        allowed_fields = {
            "display_name",
            "legal_name",
            "status",
            "customer_type",
            "preferred_contact_method",
            "normalized_name",
            "updated_at",
            "marketing_source",
            "notes",
            "first_name",
            "last_name",
            "business_name",
            "primary_phone",
            "normalized_primary_phone",
            "secondary_phone",
            "normalized_secondary_phone",
            "email",
            "normalized_email",
            "is_vip",
        }
        unexpected = changes.keys() - allowed_fields
        if unexpected:
            raise ValueError(
                f"Unsupported Customer update fields: {sorted(unexpected)}"
            )
        changed_fields: list[str] = []
        for field, value in changes.items():
            if getattr(customer, field) != value:
                setattr(customer, field, value)
                changed_fields.append(field)
        return changed_fields

    @staticmethod
    async def get_for_lifecycle(
        session: AsyncSession,
        *,
        company_id: UUID,
        customer_id: UUID,
    ) -> Customer | None:
        """Lock an active or archived Customer for a lifecycle transition."""
        return await session.scalar(
            select(Customer)
            .where(
                Customer.id == customer_id,
                Customer.company_id == company_id,
            )
            .with_for_update()
        )

    @staticmethod
    def set_archive_state(
        customer: Customer,
        *,
        archived_at: datetime | None,
        updated_at: datetime,
    ) -> None:
        customer.archived_at = archived_at
        customer.updated_at = updated_at

    @staticmethod
    async def next_customer_number(session: AsyncSession, company_id: UUID) -> str:
        statement = (
            insert(CustomerNumberSequence)
            .values(company_id=company_id, last_value=1)
            .on_conflict_do_update(
                index_elements=[CustomerNumberSequence.company_id],
                set_={
                    "last_value": CustomerNumberSequence.last_value + 1,
                    "updated_at": func.now(),
                },
            )
            .returning(CustomerNumberSequence.last_value)
        )
        value = await session.scalar(statement)
        if value is None:
            raise RuntimeError("Customer number allocation failed")
        return f"CUS-{value:06d}"

    @staticmethod
    async def get(
        session: AsyncSession,
        *,
        company_id: UUID,
        customer_id: UUID,
        with_relationships: bool = False,
        for_update: bool = False,
    ) -> Customer | None:
        statement = select(Customer).where(
            Customer.id == customer_id,
            Customer.company_id == company_id,
            Customer.archived_at.is_(None),
        )
        if with_relationships:
            statement = statement.options(
                selectinload(Customer.contacts),
                selectinload(Customer.locations),
                selectinload(Customer.notes_history),
            )
        if for_update:
            statement = statement.with_for_update()
        return await session.scalar(statement)

    @staticmethod
    async def get_detail(
        session: AsyncSession,
        *,
        company_id: UUID,
        customer_id: UUID,
    ) -> Customer | None:
        """Load the Customer aggregate in a fixed number of queries."""
        statement = (
            select(Customer)
            .where(
                Customer.id == customer_id,
                Customer.company_id == company_id,
                Customer.archived_at.is_(None),
            )
            .options(
                joinedload(Customer.primary_contact),
                selectinload(Customer.contacts),
                selectinload(Customer.locations),
                selectinload(Customer.notes_history),
            )
        )
        return await session.scalar(statement)

    @staticmethod
    async def get_including_archived(
        session: AsyncSession,
        *,
        company_id: UUID,
        customer_id: UUID,
    ) -> Customer | None:
        """Resolve a Company-scoped Customer for read-only historical views."""
        return await session.scalar(
            select(Customer).where(
                Customer.id == customer_id,
                Customer.company_id == company_id,
            )
        )

    @staticmethod
    async def list_customers(
        session: AsyncSession,
        *,
        company_id: UUID,
        search: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Customer], int]:
        filters = [
            Customer.company_id == company_id,
            Customer.archived_at.is_(None),
        ]
        if search and search.strip():
            filters.append(_directory_match(search))
        total = await session.scalar(
            select(func.count()).select_from(Customer).where(*filters)
        )
        records = list(
            (
                await session.scalars(
                    select(Customer)
                    .where(*filters)
                    .order_by(Customer.display_name, Customer.id)
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        )
        return records, int(total or 0)

    @staticmethod
    async def search_customers(
        session: AsyncSession,
        *,
        company_id: UUID,
        criteria: CustomerSearchQuery,
    ) -> tuple[list[Customer], int]:
        filters = [Customer.company_id == company_id]
        if criteria.record_state is CustomerRecordState.CURRENT:
            filters.append(Customer.archived_at.is_(None))
        elif criteria.record_state is CustomerRecordState.ARCHIVED:
            filters.append(Customer.archived_at.is_not(None))
        preferred_contact_exists = exists(
            select(1).where(
                CustomerContact.customer_id == Customer.id,
                CustomerContact.active.is_(True),
                or_(CustomerContact.id == Customer.primary_contact_id, CustomerContact.is_preferred.is_(True)),
                CustomerContact.archived_at.is_(None),
            )
        )
        active_location_exists = exists(
            select(1).where(
                ServiceLocation.customer_id == Customer.id,
                ServiceLocation.active.is_(True),
                ServiceLocation.archived_at.is_(None),
            )
        )

        contacts = selectinload(Customer.contacts)
        locations = selectinload(Customer.locations)
        if criteria.query and criteria.query.strip():
            filters.append(_directory_match(
                criteria.query, active_sites_only=criteria.has_active_service_locations is True,
            ))
            contacts = contacts.with_expression(
                CustomerContact.matches_directory_query, _contact_match(criteria.query)
            )
        # A separate location criterion intersects the customer search. Apply
        # site status to that same matching property before paging customers.
        site_query = (criteria.location_query or "").strip()
        if site_query:
            site_filter = location_match(site_query)
            if identity := _record_id(criteria.query or ""):
                # A location ID and a second address must agree on the same row.
                # Customer and contact IDs may narrow to any site of their owner.
                site_filter = and_(site_filter, or_(
                    ServiceLocation.id == identity,
                    ServiceLocation.customer_id == identity,
                    exists(select(1).correlate(ServiceLocation).where(
                        CustomerContact.customer_id == ServiceLocation.customer_id,
                        CustomerContact.id == identity,
                    )),
                ))
            if criteria.has_active_service_locations is True:
                site_filter = and_(site_filter, ServiceLocation.active.is_(True), ServiceLocation.archived_at.is_(None))
            filters.append(exists(select(1).where(ServiceLocation.customer_id == Customer.id, site_filter)))
            locations = locations.with_expression(ServiceLocation.matches_directory_query, site_filter)
        elif criteria.query and criteria.query.strip():
            locations = locations.with_expression(ServiceLocation.matches_directory_query, location_match(criteria.query))
        if criteria.is_vip is not None:
            filters.append(Customer.is_vip.is_(criteria.is_vip))
        if criteria.status is not None:
            filters.append(Customer.status == criteria.status.value)
        if criteria.customer_type is not None:
            filters.append(Customer.customer_type == criteria.customer_type.value)
        if criteria.has_preferred_contact is not None:
            filters.append(
                preferred_contact_exists
                if criteria.has_preferred_contact
                else ~preferred_contact_exists
            )
        if criteria.has_active_service_locations is not None:
            filters.append(
                active_location_exists
                if criteria.has_active_service_locations
                else ~active_location_exists
            )
        if criteria.created_from is not None:
            filters.append(Customer.created_at >= criteria.created_from)
        if criteria.created_to is not None:
            filters.append(Customer.created_at <= criteria.created_to)
        if criteria.updated_from is not None:
            filters.append(Customer.updated_at >= criteria.updated_from)
        if criteria.updated_to is not None:
            filters.append(Customer.updated_at <= criteria.updated_to)

        sort_columns = {
            CustomerSortField.CUSTOMER_NUMBER: Customer.customer_number,
            CustomerSortField.DISPLAY_NAME: Customer.display_name,
            CustomerSortField.CREATED_AT: Customer.created_at,
            CustomerSortField.UPDATED_AT: Customer.updated_at,
            CustomerSortField.STATUS: Customer.status,
        }
        direction = asc if criteria.sort_direction is SortDirection.ASC else desc
        total = await session.scalar(
            select(func.count()).select_from(Customer).where(*filters)
        )
        records = list(
            (
                await session.scalars(
                    select(Customer)
                    .options(
                        joinedload(Customer.primary_contact),
                        contacts,
                        locations,
                    )
                    .execution_options(populate_existing=True)
                    .where(*filters)
                    .order_by(
                        direction(sort_columns[criteria.sort_by]),
                        direction(Customer.id),
                    )
                    .limit(criteria.page_size)
                    .offset((criteria.page - 1) * criteria.page_size)
                )
            ).all()
        )
        return records, int(total or 0)

    @staticmethod
    async def get_contact(
        session: AsyncSession,
        *,
        company_id: UUID,
        customer_id: UUID,
        contact_id: UUID,
        for_update: bool = False,
    ) -> CustomerContact | None:
        statement = (
            select(CustomerContact)
            .join(Customer, Customer.id == CustomerContact.customer_id)
            .where(
                CustomerContact.id == contact_id,
                CustomerContact.customer_id == customer_id,
                Customer.company_id == company_id,
                Customer.archived_at.is_(None),
            )
        )
        if for_update:
            statement = statement.with_for_update()
        return await session.scalar(statement)

    @staticmethod
    async def list_contacts(
        session: AsyncSession, *, company_id: UUID, customer_id: UUID
    ) -> list[CustomerContact]:
        return list(
            (
                await session.scalars(
                    select(CustomerContact)
                    .join(Customer, Customer.id == CustomerContact.customer_id)
                    .where(
                        CustomerContact.customer_id == customer_id,
                        Customer.company_id == company_id,
                        Customer.archived_at.is_(None),
                    )
                    .order_by(
                        CustomerContact.is_preferred.desc(),
                        CustomerContact.last_name,
                        CustomerContact.first_name,
                        CustomerContact.id,
                    )
                )
            ).all()
        )

    @staticmethod
    async def clear_preferred_contacts(
        session: AsyncSession, *, customer_id: UUID, exclude_id: UUID | None = None
    ) -> list[UUID]:
        records = list(
            (
                await session.scalars(
                    select(CustomerContact)
                    .where(
                        CustomerContact.customer_id == customer_id,
                        CustomerContact.is_preferred.is_(True),
                        CustomerContact.active.is_(True),
                        CustomerContact.archived_at.is_(None),
                    )
                    .with_for_update()
                )
            ).all()
        )
        demoted = [record for record in records if record.id != exclude_id]
        for record in demoted:
            record.is_preferred = False
        if demoted:
            # Release the partial unique index before the ORM orders updates by ID.
            await session.flush()
        return [record.id for record in demoted]

    @staticmethod
    async def get_location(
        session: AsyncSession,
        *,
        company_id: UUID,
        customer_id: UUID,
        location_id: UUID,
        for_update: bool = False,
    ) -> ServiceLocation | None:
        statement = (
            select(ServiceLocation)
            .join(Customer, Customer.id == ServiceLocation.customer_id)
            .where(
                ServiceLocation.id == location_id,
                ServiceLocation.customer_id == customer_id,
                Customer.company_id == company_id,
                Customer.archived_at.is_(None),
            )
        )
        if for_update:
            statement = statement.with_for_update()
        return await session.scalar(statement)

    @staticmethod
    async def clear_primary_locations(
        session: AsyncSession,
        *,
        customer_id: UUID,
        exclude_id: UUID | None = None,
    ) -> list[UUID]:
        records = list(
            (
                await session.scalars(
                    select(ServiceLocation)
                    .where(
                        ServiceLocation.customer_id == customer_id,
                        ServiceLocation.is_primary.is_(True),
                        ServiceLocation.active.is_(True),
                        ServiceLocation.archived_at.is_(None),
                    )
                    .with_for_update()
                )
            ).all()
        )
        demoted = [record for record in records if record.id != exclude_id]
        for record in demoted:
            record.is_primary = False
        return [record.id for record in demoted]

    @staticmethod
    async def list_locations(
        session: AsyncSession, *, company_id: UUID, customer_id: UUID
    ) -> list[ServiceLocation]:
        return list(
            (
                await session.scalars(
                    select(ServiceLocation)
                    .join(Customer, Customer.id == ServiceLocation.customer_id)
                    .where(
                        ServiceLocation.customer_id == customer_id,
                        Customer.company_id == company_id,
                        Customer.archived_at.is_(None),
                    )
                    .order_by(ServiceLocation.nickname, ServiceLocation.id)
                )
            ).all()
        )
