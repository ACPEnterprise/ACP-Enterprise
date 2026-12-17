from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.customers.errors import CustomerNotFoundError
from app.customers.repository import CustomerRepository
from app.customers.schemas import (
    ContactUpdate,
    CustomerTimelineEntry,
    CustomerUpdateRequest,
    ServiceLocationUpdate,
    TimelineActor,
    TimelineEntity,
)
from app.events.models import BusinessEvent
from app.events.types import EventType
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import JobPermission
from app.platform.users.models import User

TimelineKind = Literal["customer", "contact", "service_location", "customer_note", "customer_file"]
FILE_ACTIVITY = {
    EventType.CUSTOMER_FILE_UPLOADED.value: "Customer file uploaded",
    EventType.CUSTOMER_FILE_CAPTION_UPDATED.value: "File caption updated",
    EventType.CUSTOMER_FILE_LOCATION_LINKED.value: "File linked to a service location",
    EventType.CUSTOMER_FILE_LOCATION_UNLINKED.value: "File removed from a service location",
    EventType.CUSTOMER_FILE_LOCATION_MOVED.value: "File moved between service locations",
    EventType.CUSTOMER_FILE_JOB_LINKED.value: "File linked to a job",
    EventType.CUSTOMER_FILE_JOB_UNLINKED.value: "File removed from a job",
    EventType.CUSTOMER_FILE_ARCHIVED.value: "Customer file archived",
    EventType.CUSTOMER_FILE_RESTORED.value: "Customer file restored",
}
CHANGE_FIELDS = frozenset(
    field for schema in (CustomerUpdateRequest, ContactUpdate, ServiceLocationUpdate)
    for field in schema.model_fields
)

SAFE_METADATA_FIELDS = frozenset(
    {
        "channel",
        "customer_id",
        "customer_number",
        "customer_type",
        "decision",
        "is_preferred",
        "is_primary",
        "previous_status",
        "status",
        "source",
    }
)


def _event_filter(context, customer_id, entity_type, location_id, entity_id=None):
    # The customer entity owns its events. An inconsistent payload must never
    # attach that same event to a second customer.
    branches = context.authorized_branch_ids
    if context.active_branch is not None:
        branches = branches.intersection({context.active_branch.id})
    clauses = [
        BusinessEvent.company_id == context.company.id,
        or_(BusinessEvent.branch_id.is_(None), BusinessEvent.branch_id.in_(branches)),
        or_(
            (BusinessEvent.entity_type == "customer") & (BusinessEvent.entity_id == customer_id),
            (BusinessEvent.entity_type != "customer")
            & (BusinessEvent.payload["customer_id"].astext == str(customer_id)),
        ),
    ]
    # Customer files belong to a single branch. Never treat an unscoped
    # file event as company-wide activity, including on an unfiltered page.
    clauses.append(or_(
        BusinessEvent.entity_type != "customer_file",
        BusinessEvent.branch_id.in_(branches if len(branches) == 1 else ())
        & BusinessEvent.entity_id.is_not(None),
    ))
    if not context.has_permission(JobPermission.READ):
        clauses.append(BusinessEvent.event_type.not_in((
            EventType.CUSTOMER_FILE_JOB_LINKED.value, EventType.CUSTOMER_FILE_JOB_UNLINKED.value,
        )))
    if entity_type:
        clauses.append(BusinessEvent.entity_type == entity_type)
    if entity_id is not None:
        clauses.append(BusinessEvent.entity_id == entity_id)
    if location_id is not None:
        clauses.extend((BusinessEvent.entity_type == "service_location", BusinessEvent.entity_id == location_id))
    return and_(*clauses)


@dataclass(frozen=True)
class TimelinePage:
    items: list[CustomerTimelineEntry]
    total_count: int


class CustomerTimelineService:
    async def get_timeline(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        customer_id: UUID,
        page: int,
        page_size: int,
        entity_type: TimelineKind | None = None,
        location_id: UUID | None = None,
        entity_id: UUID | None = None,
    ) -> TimelinePage:
        customer = await CustomerRepository.get_including_archived(
            session,
            company_id=context.company.id,
            customer_id=customer_id,
        )
        if customer is None:
            raise CustomerNotFoundError(customer_id)

        event_filter = _event_filter(context, customer_id, entity_type, location_id, entity_id)
        total = await session.scalar(select(func.count()).select_from(BusinessEvent).where(event_filter))
        rows = (
            await session.execute(
                select(BusinessEvent, User)
                .outerjoin(User, User.id == BusinessEvent.user_id)
                .where(event_filter)
                .order_by(BusinessEvent.occurred_at.desc(), BusinessEvent.id.desc())
                .limit(page_size)
                .offset((page - 1) * page_size)
            )
        ).all()
        return TimelinePage(
            items=[
                self._entry(event, actor, customer_id=customer_id)
                for event, actor in rows
            ],
            total_count=int(total or 0),
        )

    def _entry(
        self,
        event: BusinessEvent,
        actor: User | None,
        *,
        customer_id: UUID,
    ) -> CustomerTimelineEntry:
        if event.company_id is None:
            raise ValueError("Customer timeline events require Company ownership")
        metadata = self._safe_metadata(event.payload)
        if metadata.get("customer_id") != str(customer_id):
            metadata.pop("customer_id", None)
        return CustomerTimelineEntry(
            id=event.id,
            timestamp=event.occurred_at,
            event_type=event.event_type,
            actor=(
                TimelineActor(id=actor.id, display_name=actor.display_name)
                if actor is not None
                else None
            ),
            entity=TimelineEntity(type=event.entity_type, id=event.entity_id),
            summary=self._summary(event),
            metadata=metadata,
            branch_id=event.branch_id,
            company_id=event.company_id,
            customer_id=customer_id,
            correlation_id=event.correlation_id,
        )

    @staticmethod
    def _safe_metadata(payload: dict[str, object]) -> dict[str, object]:
        if not isinstance(payload, dict):
            return {}
        metadata = {
            key: value for key, value in payload.items()
            if key in SAFE_METADATA_FIELDS and type(value) in (str, int, bool)
        }
        changed = payload.get("changed_fields")
        if isinstance(changed, list):
            fields = sorted({field for field in changed if isinstance(field, str) and field in CHANGE_FIELDS})
            if fields:
                metadata["changed_fields"] = fields
        return metadata

    @staticmethod
    def _summary(event: BusinessEvent) -> str:
        payload = CustomerTimelineService._safe_metadata(event.payload)
        if event.event_type == "customer.created":
            return "Customer created"
        if event.event_type == "customer.archived":
            return "Customer archived"
        if event.event_type == "customer.restored":
            return "Customer restored"
        if event.event_type == "customer.updated":
            return "Customer updated"
        if event.event_type == "customer.status_changed":
            status = (
                str(payload.get("status", "updated")).replace("_", " ").title()
            )
            return f"Status changed to {status}"
        if event.event_type == "contact.created":
            return "Contact added"
        if event.event_type == "contact.updated":
            if payload.get("is_preferred") is False:
                return "Contact no longer preferred"
            if payload.get("is_preferred") is True:
                return "Contact set as preferred"
            changed = payload.get("changed_fields", [])
            if isinstance(changed, list) and "is_preferred" in changed:
                return "Preferred Contact updated"
            return "Contact updated"
        if event.event_type == "contact.deactivated":
            return "Contact deactivated"
        if event.event_type == "service_location.created":
            return "Service Location added"
        if event.event_type == "service_location.updated":
            if payload.get("is_primary") is False:
                return "Service Location no longer primary"
            if payload.get("is_primary") is True:
                return "Service Location set as primary"
            return "Service Location updated"
        if event.event_type == "service_location.deactivated":
            return "Service Location deactivated"
        if event.entity_type == "customer_file":
            return FILE_ACTIVITY.get(event.event_type, "Customer file updated")
        if event.event_type == "customer.note_added":
            return "Internal note added"
        if event.event_type == "customer.consent_recorded":
            channel = str(payload.get("channel", "communication")).upper()
            decision = str(payload.get("decision", "updated")).replace("_", " ")
            return f"{channel} consent {decision}"
        if event.event_type.startswith("authentication."):
            return "Customer access authentication event"
        return event.event_type.replace(".", " ").replace("_", " ").title()


customer_timeline_service = CustomerTimelineService()
