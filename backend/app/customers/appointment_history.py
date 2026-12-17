"""Read appointments independently of calendar windows and job linkage."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.customers.files import require_branch
from app.customers.models import Customer, ServiceLocation
from app.customers.repository import customer_identity_match, location_match
from app.database.session import get_database_session
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import CustomerPermission, SchedulingPermission
from app.platform.permissions.dependencies import require_permission
from app.scheduling.models import Appointment
from app.scheduling.types import AppointmentStatus

router = APIRouter()
PAGE = 20


class AppointmentSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    branch_id: UUID | None = None
    customer_id: UUID | None = None
    service_location_id: UUID | None = None
    location_query: str = Field(default="", max_length=300, pattern=r"^[^\x00]*$")
    customer_query: str = Field(default="", max_length=300, pattern=r"^[^\x00]*$")
    term: str = Field(default="", max_length=200, pattern=r"^[^\x00]*$")
    status: AppointmentStatus | Literal["unscheduled"] | None = None
    page: int = Field(default=1, ge=1, le=100000)


@router.post(
    "/appointments/search",
    dependencies=[Depends(require_permission(SchedulingPermission.READ))],
)
async def search_appointments(
    query: AppointmentSearch,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_database_session)],
    context: Annotated[
        AuthorizationContext, Depends(require_permission(CustomerPermission.READ))
    ],
):
    response.headers["Cache-Control"] = "private, no-store"
    filters = [
        Appointment.company_id == context.company.id,
        Appointment.branch_id.in_(context.authorized_branch_ids),
    ]
    if query.branch_id:
        require_branch(context, query.branch_id)
        filters.append(Appointment.branch_id == query.branch_id)
    if query.customer_id:
        filters.append(Appointment.customer_id == query.customer_id)
    else:
        if not query.branch_id or not (query.term or query.customer_query or query.location_query) or query.service_location_id:
            raise HTTPException(422, "Select a customer or search within a branch.")
        filters.append(Customer.archived_at.is_(None))
    if query.service_location_id:
        filters.append(ServiceLocation.id == query.service_location_id)
    if query.status == "unscheduled":
        filters.append(
            or_(
                Appointment.arrival_window_start_at.is_(None),
                Appointment.arrival_window_end_at.is_(None),
            )
        )
    elif query.status:
        filters.append(Appointment.status == query.status)
    if query.location_query:
        if not query.location_query.replace(",", "").strip():
            raise HTTPException(422, "Enter a service address.")
        filters.append(location_match(query.location_query))
    if query.customer_query:
        filters.append(customer_identity_match(query.customer_query))
    if term := query.term:
        filters.append(
            or_(
                Appointment.appointment_number.icontains(term, autoescape=True),
                Customer.display_name.icontains(term, autoescape=True),
                Customer.customer_number.icontains(term, autoescape=True),
                location_match(term),
            )
        )

    statement = (
        select(
            Appointment.id,
            Appointment.branch_id,
            Appointment.customer_id,
            Appointment.appointment_number,
            Appointment.status,
            Appointment.arrival_window_start_at,
            Appointment.arrival_window_end_at,
            Customer.display_name,
            Customer.customer_number,
            ServiceLocation.id.label("service_location_id"),
            ServiceLocation.nickname,
            ServiceLocation.address.label("address"),
            ServiceLocation.address_line_2,
            ServiceLocation.city,
            ServiceLocation.state,
            ServiceLocation.postal_code,
        )
        .select_from(Appointment)
        .join(
            Customer,
            and_(
                Customer.id == Appointment.customer_id,
                Customer.company_id == Appointment.company_id,
            ),
        )
        .outerjoin(
            ServiceLocation,
            and_(
                ServiceLocation.id == Appointment.service_location_id,
                ServiceLocation.customer_id == Appointment.customer_id,
            ),
        )
        .where(*filters)
        .order_by(
            func.coalesce(
                Appointment.arrival_window_start_at, Appointment.created_at
            ).desc(),
            Appointment.id.desc(),
        )
        .offset((query.page - 1) * PAGE)
        .limit(PAGE + 1)
    )
    rows = (await db.execute(statement)).mappings().all()
    items = []
    for row in rows[:PAGE]:
        result = dict(row)
        parts = [
            result.pop(key)
            for key in (
                "nickname",
                "address",
                "address_line_2",
                "city",
                "state",
                "postal_code",
            )
        ]
        result["address"] = ", ".join(part for part in parts if part)
        items.append(result)
    return {"page": query.page, "items": items, "has_more": len(rows) > PAGE}
