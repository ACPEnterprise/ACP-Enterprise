from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from pydantic import AwareDatetime, ValidationError
from sqlalchemy import func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.customers.appointment_history import router as appointment_history_router
from app.customers.detail import customer_detail_service, project_children
from app.customers.errors import (
    CustomerDuplicateReviewRequired,
    CustomerEditConflict,
    CustomerError,
    CustomerNoteConflict,
    CustomerStatusTransitionError,
)
from app.customers.files import require_branch
from app.customers.files import router as files_router
from app.customers.launch import customer_launch_service
from app.customers.lifecycle import customer_lifecycle_service
from app.customers.models import (
    Customer,
    CustomerContact,
    CustomerNote,
    ServiceLocation,
)
from app.customers.payment_activity import router as activity_router
from app.customers.repository import (
    customer_identity_match,
    location_match,
    matching_channels,
)
from app.customers.schemas import (
    ConsentChannel,
    ContactCreate,
    ContactResponse,
    ContactUpdate,
    CustomerConsentCreate,
    CustomerConsentResponse,
    CustomerCreate,
    CustomerDetail,
    CustomerDetailResponse,
    CustomerIntakeCreate,
    CustomerIntakeResponse,
    CustomerJobLookup,
    CustomerLifecycleResponse,
    CustomerListResponse,
    CustomerNoteCreate,
    CustomerNoteResponse,
    CustomerResponse,
    CustomerSearchContactResponse,
    CustomerSearchItem,
    CustomerSearchLocationResponse,
    CustomerSearchQuery,
    CustomerSearchResponse,
    CustomerServiceLookup,
    CustomerStatusUpdate,
    CustomerTimelineResponse,
    CustomerUpdateRequest,
    DuplicateCheckRequest,
    DuplicateCheckResponse,
    ServiceLocationCreate,
    ServiceLocationResponse,
    ServiceLocationUpdate,
)
from app.customers.search import customer_search_service
from app.customers.service import customer_service
from app.customers.timeline import TimelineKind, customer_timeline_service
from app.customers.update import customer_update_service
from app.database.session import get_database_session
from app.jobs.query import JobSearchQuery
from app.jobs.query_service import JOB_NUMBER, jobs_query_service
from app.platform.idempotency.errors import reliability_http_error
from app.platform.idempotency.reliability import MutationReliabilityError
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import CustomerPermission, JobPermission
from app.platform.permissions.dependencies import require_permission
from app.platform.reliability.correlation import current_correlation_id
from app.platform.reliability.failures import ClientRecovery, FailureCode, SafeFailure

router = APIRouter(prefix="/api/v1/customers", tags=["Customers"])
router.include_router(appointment_history_router)
router.include_router(files_router)
router.include_router(activity_router)
DatabaseSession = Annotated[AsyncSession, Depends(get_database_session)]
CustomerReadContext = Annotated[
    AuthorizationContext, Depends(require_permission(CustomerPermission.READ))
]
CustomerManageContext = Annotated[
    AuthorizationContext, Depends(require_permission(CustomerPermission.MANAGE))
]


def not_found(error: CustomerError) -> HTTPException:
    del error
    failure = SafeFailure(
        FailureCode.NOT_FOUND,
        "Customer resource was not found.",
        ClientRecovery.TERMINAL_FAILURE,
        current_correlation_id(),
    )
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=failure.detail(),
    )


def update_error(error: CustomerError) -> HTTPException:
    if isinstance(error, (CustomerStatusTransitionError, CustomerEditConflict)):
        failure = SafeFailure(
            FailureCode.RESOURCE_STATE_CONFLICT,
            "This record changed while you were editing. Review the latest version before saving."
            if isinstance(error, CustomerEditConflict)
            else "The requested Customer status transition is not allowed.",
            ClientRecovery.RETRY_AFTER_REFRESH,
            current_correlation_id(),
        )
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=failure.detail(),
        )
    return not_found(error)


@router.get("", response_model=CustomerListResponse)
async def list_customers(
    context: CustomerReadContext,
    session: DatabaseSession,
    search: Annotated[str | None, Query(min_length=1, max_length=300)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CustomerListResponse:
    records, total = await customer_service.list_customers(
        session,
        context=context,
        search=search,
        limit=limit,
        offset=offset,
    )
    return CustomerListResponse(
        items=[CustomerResponse.model_validate(record) for record in records],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=CustomerDetail, status_code=status.HTTP_201_CREATED)
async def create_customer(
    data: CustomerCreate,
    context: CustomerManageContext,
    session: DatabaseSession,
    response: Response,
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", min_length=1, max_length=255)
    ] = None,
) -> CustomerDetail:
    if idempotency_key is None:
        record = await customer_service.create_customer(
            session, context=context, data=data
        )
        return CustomerDetail.model_validate(record)
    try:
        record, disposition = await customer_service.create_customer_idempotent(
            session,
            context=context,
            data=data,
            idempotency_key=idempotency_key,
        )
    except MutationReliabilityError as error:
        raise reliability_http_error(error) from error
    response.headers["Idempotency-Status"] = disposition.value
    return CustomerDetail.model_validate(record)


@router.post(
    "/intake",
    response_model=CustomerIntakeResponse,
    status_code=status.HTTP_201_CREATED,
)
async def intake_customer(
    data: CustomerIntakeCreate,
    context: CustomerManageContext,
    session: DatabaseSession,
    response: Response,
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> CustomerIntakeResponse:
    try:
        if idempotency_key is None:
            return await customer_launch_service.intake(
                session, context=context, data=data
            )
        record, disposition = await customer_launch_service.intake_idempotent(
            session, context=context, data=data, idempotency_key=str(idempotency_key)
        )
        response.headers["Idempotency-Status"] = disposition.value
        return record
    except MutationReliabilityError as error:
        raise reliability_http_error(error) from error
    except CustomerDuplicateReviewRequired as error:
        failure = SafeFailure(
            FailureCode.RESOURCE_STATE_CONFLICT,
            "Customer matches changed. Review duplicates before creating a separate record.",
            ClientRecovery.RETRY_AFTER_REFRESH,
            current_correlation_id(),
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=failure.detail()
        ) from error
    except CustomerError as error:
        raise not_found(error) from error


@router.post("/duplicate-check", response_model=DuplicateCheckResponse)
async def check_customer_duplicates(
    data: DuplicateCheckRequest,
    context: CustomerReadContext,
    session: DatabaseSession,
) -> DuplicateCheckResponse:
    try:
        return await customer_launch_service.duplicate_check(
            session, context=context, data=data
        )
    except CustomerError as error:
        raise not_found(error) from error


@router.get("/search", response_model=CustomerSearchResponse)
async def search_customers(
    criteria: Annotated[CustomerSearchQuery, Query()],
    context: CustomerReadContext,
    session: DatabaseSession,
) -> CustomerSearchResponse:
    records, total = await customer_search_service.search(
        session, context=context, criteria=criteria
    )
    items: list[CustomerSearchItem] = []
    for record in records:
        contacts = project_children(record.contacts, ContactResponse, record.id)
        sites = project_children(record.locations, ServiceLocationResponse, record.id)
        customer = CustomerResponse.model_validate(record)
        preferred_contact = customer_detail_service.project_preference(customer, contacts)
        counts = {
            "contacts": len(record.contacts) - len(contacts),
            "locations": len(record.locations) - len(sites),
        }
        primary = None
        matches = []
        matching_sites = {
            row.id for row in record.locations
            if (criteria.location_query or criteria.query)
            and getattr(row, "id", None) in sites and row.matches_directory_query
        }
        matching_contacts = {
            row.id: row for row in record.contacts
            if criteria.query and getattr(row, "id", None) in contacts and row.matches_directory_query
        }
        for location in sorted(
            sites.values(),
            key=lambda site: (
                not site.active or site.archived_at is not None,
                not site.is_primary,
                site.address,
                site.id,
            ),
        ):
            active = location.active and location.archived_at is None
            matched = location.id in matching_sites
            if not matched and (primary is not None or not active):
                continue
            summary = CustomerSearchLocationResponse(
                id=location.id,
                customer_id=record.id,
                nickname=location.nickname,
                address_line_1=location.address,
                address_line_2=location.address_line_2,
                city=location.city,
                state=location.state,
                postal_code=location.postal_code,
                active=active,
            )
            if primary is None and active:
                primary = summary
            if matched:
                matches.append(summary)
        items.append(
            CustomerSearchItem(
                **customer.model_dump(exclude={"notes"}),
                preferred_contact=preferred_contact,
                withheld_children={key: count for key, count in counts.items() if count},
                matching_channels=matching_channels(record, criteria.query),
                matching_contacts=[
                    CustomerSearchContactResponse(
                        matching_channels=matching_channels(matching_contacts[contact.id], criteria.query),
                        id=contact.id,
                        customer_id=record.id,
                        first_name=contact.first_name,
                        last_name=contact.last_name,
                        title=contact.title,
                        relationship_or_role=contact.relationship_or_role,
                        active=contact.active and contact.archived_at is None,
                    )
                    for contact in sorted(
                        contacts.values(),
                        key=lambda row: (row.last_name, row.first_name, row.id),
                    )
                    if contact.id in matching_contacts
                ],
                primary_phone=record.primary_phone,
                secondary_phone=record.secondary_phone,
                email=record.email,
                is_vip=record.is_vip,
                primary_location=primary,
                matching_locations=matches,
            )
        )
    return CustomerSearchResponse.build(
        items=items,
        page=criteria.page,
        page_size=criteria.page_size,
        total_count=total,
    )


@router.post("/jobs/search", dependencies=[Depends(require_permission(JobPermission.READ))])
async def find_customer_jobs(
    query: CustomerJobLookup,
    context: CustomerReadContext,
    session: DatabaseSession,
    response: Response,
):
    require_branch(context, query.branch_id)
    response.headers["Cache-Control"] = "private, no-store"
    # A complete saved job number identifies one job. Do not substitute a
    # different job that mentions it in the description or appointment text.
    number = query.term.upper().removeprefix("#").strip()
    exact = JOB_NUMBER.fullmatch(number) is not None
    page = await jobs_query_service.search_jobs(
        session, context=context,
        query=JobSearchQuery(
            branch_id=query.branch_id, page=query.page, page_size=20,
            job_number=number if exact else None, search_text=None if exact else query.term or None,
            customer_query=query.customer_query, location_query=query.location_query,
        ),
    )
    return {
        "branch_id": query.branch_id,
        "items": [{
            "id": row.id, "job_number": row.job_number, "customer_id": row.customer_id,
            "display_name": row.customer_display_name, "site": row.service_location_id,
            "address": row.service_location_label,
        } for row in page.items],
        "has_more": query.page < page.total_pages,
    }


@router.post("/notes/search")
async def find_customer_notes(
    query: CustomerServiceLookup,
    context: CustomerReadContext,
    session: DatabaseSession,
    response: Response,
):
    response.headers["Cache-Control"] = "private, no-store"
    # Only return pointers. The detail view reads the current text on selection.
    scope = (Customer.company_id == context.company.id, Customer.archived_at.is_(None))
    if query.customer_query:
        scope = (*scope, customer_identity_match(query.customer_query))

    def matches(column):
        return column.icontains(query.term, autoescape=True) if query.term else func.trim(column) != ""

    fields = (Customer.customer_number, Customer.display_name)
    properties = select(
        ServiceLocation.id, ServiceLocation.customer_id, ServiceLocation.updated_at.label("created_at"),
        *fields, literal("location").label("kind"),
        func.concat_ws(
            ", ", ServiceLocation.nickname, ServiceLocation.address, ServiceLocation.address_line_2,
            ServiceLocation.city, ServiceLocation.state, ServiceLocation.postal_code,
        ).label("address"),
    ).join(Customer, Customer.id == ServiceLocation.customer_id).where(
        *scope, ServiceLocation.archived_at.is_(None), matches(ServiceLocation.property_notes),
    )
    # A customer or contact note is not evidence of work at any one property.
    if query.location_query:
        entries = properties.where(location_match(query.location_query)).subquery()
    else:
        entries = union_all(
            select(
                CustomerNote.id, CustomerNote.customer_id, CustomerNote.created_at,
                *fields, literal("note").label("kind"), literal(None).label("address"),
            ).join(Customer, Customer.id == CustomerNote.customer_id).where(
                *scope, matches(CustomerNote.body),
            ),
            select(
                Customer.id, Customer.id.label("customer_id"), Customer.updated_at,
                *fields, literal("context"), literal(None),
            ).where(*scope, matches(Customer.notes)),
            select(
                CustomerContact.id, CustomerContact.customer_id, CustomerContact.updated_at,
                *fields, literal("contact"), literal(None),
            ).join(Customer, Customer.id == CustomerContact.customer_id).where(
                *scope, CustomerContact.archived_at.is_(None),
                matches(CustomerContact.notes),
            ),
            properties,
        ).subquery()
    rows = (await session.execute(
        select(entries)
        .order_by(entries.c.created_at.desc(), entries.c.id.desc(), entries.c.kind)
        .offset((query.page - 1) * 20)
        .limit(21)
    )).mappings().all()
    return {"items": [dict(row) for row in rows[:20]], "has_more": len(rows) > 20}


@router.get("/{customer_id}", response_model=CustomerDetailResponse)
async def get_customer(
    customer_id: UUID,
    context: CustomerReadContext,
    session: DatabaseSession,
) -> CustomerDetailResponse:
    try:
        return await customer_detail_service.get_detail(
            session, context=context, customer_id=customer_id
        )
    except CustomerError as error:
        raise not_found(error) from error


@router.get("/{customer_id}/timeline", response_model=CustomerTimelineResponse)
async def get_customer_timeline(
    customer_id: UUID,
    context: CustomerReadContext,
    session: DatabaseSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    entity_type: TimelineKind | None = None,
    location_id: UUID | None = None,
    entity_id: UUID | None = None,
) -> CustomerTimelineResponse:
    if entity_id is not None and (location_id is not None or entity_type not in ("contact", "customer_note", "customer_file")):
        raise HTTPException(422, "Select one contact, note or file for activity.")
    if location_id is not None and entity_type not in (None, "service_location"):
        raise HTTPException(422, "A location filter requires service location activity.")
    try:
        timeline = await customer_timeline_service.get_timeline(
            session,
            context=context,
            customer_id=customer_id,
            page=page,
            page_size=page_size,
            entity_type=entity_type,
            location_id=location_id,
            entity_id=entity_id,
        )
    except CustomerError as error:
        raise not_found(error) from error
    return CustomerTimelineResponse.build(
        items=timeline.items,
        page=page,
        page_size=page_size,
        total_count=timeline.total_count,
    )


@router.patch("/{customer_id}", response_model=CustomerDetailResponse)
async def update_customer(
    customer_id: UUID,
    data: CustomerUpdateRequest,
    context: CustomerManageContext,
    session: DatabaseSession,
    expected_updated_at: AwareDatetime | None = None,
) -> CustomerDetailResponse:
    try:
        return await customer_update_service.update(
            session, context=context, customer_id=customer_id, data=data,
            expected_updated_at=expected_updated_at,
        )
    except CustomerError as error:
        raise update_error(error) from error


@router.patch("/{customer_id}/status", response_model=CustomerDetailResponse)
async def update_customer_status(
    customer_id: UUID,
    data: CustomerStatusUpdate,
    context: CustomerManageContext,
    session: DatabaseSession,
    expected_updated_at: AwareDatetime | None = None,
) -> CustomerDetailResponse:
    try:
        return await customer_update_service.update(
            session,
            context=context,
            customer_id=customer_id,
            data=CustomerUpdateRequest(status=data.status),
            expected_updated_at=expected_updated_at,
        )
    except CustomerError as error:
        raise update_error(error) from error


@router.post("/{customer_id}/archive", response_model=CustomerLifecycleResponse)
async def archive_customer(
    customer_id: UUID,
    context: CustomerManageContext,
    session: DatabaseSession,
    expected_updated_at: AwareDatetime | None = None,
) -> CustomerLifecycleResponse:
    try:
        return await customer_lifecycle_service.archive(
            session, context=context, customer_id=customer_id,
            expected_updated_at=expected_updated_at,
        )
    except CustomerError as error:
        raise update_error(error) from error


@router.post("/{customer_id}/restore", response_model=CustomerLifecycleResponse)
async def restore_customer(
    customer_id: UUID,
    context: CustomerManageContext,
    session: DatabaseSession,
    expected_updated_at: AwareDatetime | None = None,
) -> CustomerLifecycleResponse:
    try:
        return await customer_lifecycle_service.restore(
            session, context=context, customer_id=customer_id,
            expected_updated_at=expected_updated_at,
        )
    except CustomerError as error:
        raise update_error(error) from error


@router.get("/{customer_id}/contacts", response_model=list[ContactResponse])
async def list_contacts(
    customer_id: UUID,
    response: Response,
    context: CustomerReadContext,
    session: DatabaseSession,
) -> list[ContactResponse]:
    try:
        records = await customer_service.list_contacts(
            session, context=context, customer_id=customer_id
        )
    except CustomerError as error:
        raise not_found(error) from error
    visible = project_children(records, ContactResponse, customer_id)
    if len(records) != len(visible):
        response.headers["X-Withheld-Count"] = str(len(records) - len(visible))
    return list(visible.values())


@router.post(
    "/{customer_id}/contacts",
    response_model=ContactResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_contact(
    customer_id: UUID,
    data: ContactCreate,
    context: CustomerManageContext,
    session: DatabaseSession,
    response: Response,
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> ContactResponse:
    try:
        if idempotency_key is None:
            record = await customer_service.add_contact(
                session, context=context, customer_id=customer_id, data=data
            )
        else:
            record, disposition = await customer_service.add_child_idempotent(
                session,
                context=context,
                customer_id=customer_id,
                data=data,
                idempotency_key=str(idempotency_key),
            )
            response.headers["Idempotency-Status"] = disposition.value
    except MutationReliabilityError as error:
        raise reliability_http_error(error) from error
    except CustomerError as error:
        raise not_found(error) from error
    return ContactResponse.model_validate(record)


@router.patch("/{customer_id}/contacts/{contact_id}", response_model=ContactResponse)
async def update_contact(
    customer_id: UUID,
    contact_id: UUID,
    data: ContactUpdate,
    context: CustomerManageContext,
    session: DatabaseSession,
    expected_updated_at: AwareDatetime | None = None,
) -> ContactResponse:
    try:
        record = await customer_service.update_contact(
            session,
            context=context,
            customer_id=customer_id,
            contact_id=contact_id,
            data=data,
            expected_updated_at=expected_updated_at,
        )
    except ValidationError as error:
        raise HTTPException(
            status_code=422,
            detail="Check the contact fields and active status before saving.",
        ) from error
    except CustomerError as error:
        raise update_error(error) from error
    return ContactResponse.model_validate(record)


@router.get("/{customer_id}/locations", response_model=list[ServiceLocationResponse])
async def list_locations(
    customer_id: UUID,
    response: Response,
    context: CustomerReadContext,
    session: DatabaseSession,
) -> list[ServiceLocationResponse]:
    try:
        records = await customer_service.list_locations(
            session, context=context, customer_id=customer_id
        )
    except CustomerError as error:
        raise not_found(error) from error
    visible = project_children(records, ServiceLocationResponse, customer_id)
    if len(records) != len(visible):
        response.headers["X-Withheld-Count"] = str(len(records) - len(visible))
    return list(visible.values())


@router.post(
    "/{customer_id}/locations",
    response_model=ServiceLocationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_location(
    customer_id: UUID,
    data: ServiceLocationCreate,
    context: CustomerManageContext,
    session: DatabaseSession,
    response: Response,
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> ServiceLocationResponse:
    try:
        if idempotency_key is None:
            record = await customer_service.add_location(
                session, context=context, customer_id=customer_id, data=data
            )
        else:
            record, disposition = await customer_service.add_child_idempotent(
                session,
                context=context,
                customer_id=customer_id,
                data=data,
                idempotency_key=str(idempotency_key),
            )
            response.headers["Idempotency-Status"] = disposition.value
    except MutationReliabilityError as error:
        raise reliability_http_error(error) from error
    except CustomerError as error:
        raise not_found(error) from error
    return ServiceLocationResponse.model_validate(record)


@router.patch(
    "/{customer_id}/locations/{location_id}",
    response_model=ServiceLocationResponse,
)
async def update_location(
    customer_id: UUID,
    location_id: UUID,
    data: ServiceLocationUpdate,
    context: CustomerManageContext,
    session: DatabaseSession,
    expected_updated_at: AwareDatetime | None = None,
) -> ServiceLocationResponse:
    try:
        record = await customer_service.update_location(
            session,
            context=context,
            customer_id=customer_id,
            location_id=location_id,
            data=data,
            expected_updated_at=expected_updated_at,
        )
    except ValidationError as error:
        raise HTTPException(
            status_code=422,
            detail="Check the location fields and active status before saving.",
        ) from error
    except CustomerError as error:
        raise update_error(error) from error
    return ServiceLocationResponse.model_validate(record)


@router.post(
    "/{customer_id}/notes",
    response_model=CustomerNoteResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_customer_note(
    customer_id: UUID,
    data: CustomerNoteCreate,
    context: CustomerManageContext,
    session: DatabaseSession,
) -> CustomerNoteResponse:
    try:
        note = await customer_launch_service.add_note(
            session,
            context=context,
            customer_id=customer_id,
            data=data,
        )
    except CustomerNoteConflict as error:
        raise HTTPException(
            status_code=409,
            detail="This note request was already saved with different text.",
        ) from error
    except CustomerError as error:
        raise not_found(error) from error
    return CustomerNoteResponse.model_validate(note)


@router.get("/{customer_id}/consents", response_model=list[CustomerConsentResponse])
async def list_customer_consents(
    customer_id: UUID,
    context: CustomerReadContext,
    session: DatabaseSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    channel: ConsentChannel | None = None,
) -> list[CustomerConsentResponse]:
    try:
        return await customer_launch_service.list_consents(
            session,
            context=context,
            customer_id=customer_id,
            limit=limit,
            offset=offset,
            channel=channel,
        )
    except CustomerError as error:
        raise not_found(error) from error


@router.post(
    "/{customer_id}/consents",
    response_model=CustomerConsentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def record_customer_consent(
    customer_id: UUID,
    data: CustomerConsentCreate,
    context: CustomerManageContext,
    session: DatabaseSession,
) -> CustomerConsentResponse:
    try:
        return await customer_launch_service.record_consent(
            session, context=context, customer_id=customer_id, data=data
        )
    except CustomerError as error:
        raise not_found(error) from error
