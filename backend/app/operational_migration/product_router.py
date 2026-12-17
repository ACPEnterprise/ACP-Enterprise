from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Annotated, Literal, cast
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import Field, model_validator
from sqlalchemy import exists, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.customer_migration.models import (
    CustomerSourceIdentity,
    ServiceLocationSourceIdentity,
)
from app.customers.models import Customer, ServiceLocation
from app.customers.schemas import CustomerServiceLookup
from app.database.session import get_database_session
from app.jobs.models import Job, JobAppointmentLink
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import (
    AdministrationPermission,
    CustomerPermission,
    EstimatePermission,
    InvoicePermission,
    JobPermission,
    PaymentPermission,
    SchedulingPermission,
)
from app.platform.permissions.dependencies import require_permission
from app.qbo_source.evidence import ProtectedFilesystemEvidenceStore
from app.qbo_source.runtime import (
    get_production_oauth_runtime,
    get_sandbox_oauth_runtime,
)
from app.scheduling.models import Appointment

from .hcp_customer_source_history import (
    HcpCustomerSourceHistoryError,
    project_customer_source_history,
    project_estimate_history,
    project_service_history,
    read_history_manifest,
    search_customer_source_history,
    search_historical_customer_notes,
    search_historical_estimates,
    search_historical_files,
    search_historical_jobs,
    verified_source_attachment,
)
from .models import JobSourceIdentity
from .product_projection import build_migration_product_projection

router = APIRouter(prefix="/api/v1/migration", tags=["Migration Administration"])
Review = Annotated[
    AuthorizationContext,
    Depends(require_permission(AdministrationPermission.COMPANY_ADMINISTER)),
]
CustomerRead = Annotated[
    AuthorizationContext, Depends(require_permission(CustomerPermission.READ))
]
EstimateRead = Annotated[
    AuthorizationContext, Depends(require_permission(EstimatePermission.READ))
]
InvoiceRead = Annotated[
    AuthorizationContext, Depends(require_permission(InvoicePermission.READ))
]
PaymentRead = Annotated[
    AuthorizationContext, Depends(require_permission(PaymentPermission.READ))
]
DatabaseSession = Annotated[AsyncSession, Depends(get_database_session)]


def _history_unavailable(status_code: int = status.HTTP_404_NOT_FOUND) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"detail": "Historical source evidence is not available."},
        headers={"Cache-Control": "private, no-store"},
    )


def _history_source_branch(
    source_root: Path,
    *contexts: AuthorizationContext,
) -> UUID:
    """Resolve one exact source branch and require every permission context to own it."""
    _, manifest = read_history_manifest(source_root)
    company_id = manifest.get("company_id")
    branch_id = manifest.get("branch_id")
    if not isinstance(company_id, str) or not company_id:
        raise ValueError("historical source company scope is unavailable")
    if not isinstance(branch_id, str) or not branch_id:
        raise ValueError("historical source branch scope is unavailable")
    source_branch_id = UUID(branch_id)
    for context in contexts:
        if str(context.company.id) != company_id:
            raise PermissionError("historical source company scope does not match")
        if source_branch_id not in context.authorized_branch_ids:
            raise PermissionError("historical source branch is not authorized")
        if (
            context.active_branch is not None
            and context.active_branch.id != source_branch_id
        ):
            raise PermissionError("historical source branch is not active")
    return source_branch_id


def _history_scope_response(error: Exception) -> JSONResponse:
    return _history_unavailable(
        status.HTTP_403_FORBIDDEN
        if isinstance(error, PermissionError)
        else status.HTTP_503_SERVICE_UNAVAILABLE
    )


def _immutable_attachment_response(
    item: Mapping[str, object], body: Path
) -> StreamingResponse | None:
    """Snapshot and reverify custody bytes before returning any ASGI response."""
    expected_digest = item.get("content_sha256")
    expected_size = item.get("size_bytes")
    if not isinstance(expected_digest, str) or type(expected_size) is not int:
        return None
    # The response iterator owns and closes this snapshot after ASGI delivery.
    snapshot = tempfile.SpooledTemporaryFile(  # noqa: SIM115
        max_size=8 * 1024 * 1024, mode="w+b"
    )
    digest = hashlib.sha256()
    size = 0
    try:
        with body.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
                snapshot.write(chunk)
        if size != expected_size or digest.hexdigest() != expected_digest:
            snapshot.close()
            return None
        snapshot.seek(0)
    except OSError:
        snapshot.close()
        return None

    def content() -> Iterator[bytes]:
        try:
            while chunk := snapshot.read(1024 * 1024):
                yield chunk
        finally:
            snapshot.close()

    media_type = str(item.get("file_type") or "").strip().lower()
    preview = media_type in {
        "image/jpeg",
        "image/png",
        "image/gif",
        "image/webp",
        "application/pdf",
    }
    filename = str(item.get("file_name") or item.get("source_id") or "attachment")
    filename = filename.replace(chr(92), "/").split("/")[-1]
    filename = (
        "".join(char for char in filename if char.isprintable()).strip(" .")
        or "attachment"
    )
    disposition = "inline" if preview else "attachment"
    return StreamingResponse(
        content(),
        media_type=media_type if preview else "application/octet-stream",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(filename, safe='')}",
            "Content-Length": str(size),
        },
    )


@router.get("/readiness", name="migration-readiness-review")
async def migration_readiness_review(context: Review) -> JSONResponse:
    branch = context.active_branch
    try:
        connected = get_sandbox_oauth_runtime().connection_state() == "connected"
    except Exception:  # noqa: BLE001 - never expose protected runtime failures
        connected = False
    production_connected = False
    production_snapshot: dict[str, object] | None = None
    try:
        production_connected = (
            get_production_oauth_runtime().connection_state() == "connected"
        )
        if production_connected and settings.qbo_production_evidence_root:
            production_snapshot = ProtectedFilesystemEvidenceStore(
                root=Path(settings.qbo_production_evidence_root),
                repository_root=Path(settings.qbo_repository_root),
                bounded_snapshot=True,
            ).latest_bounded_snapshot_summary()
    except Exception:  # noqa: BLE001 - safe unavailable projection
        production_connected = False
        production_snapshot = None
    projection = build_migration_product_projection(
        company_id=str(context.company.id),
        branch_id=str(branch.id) if branch is not None else None,
        qbo_sandbox_connected=connected,
        qbo_production_connected=production_connected,
        qbo_production_snapshot=production_snapshot,
    )
    return JSONResponse(
        content=projection, headers={"Cache-Control": "private, no-store"}
    )


def _history_bindings(company_id: UUID, branch_id: UUID):
    """Use the same reversible source/customer pair for both lookup directions."""
    bindings = CustomerSourceIdentity.__table__
    native = Customer.__table__
    successor = bindings.alias("successor")
    newer = exists(
        select(1)
        .select_from(successor)
        .where(
            successor.c.company_id == company_id,
            successor.c.branch_id == branch_id,
            successor.c.source_system == "housecall_pro_source4",
            or_(
                successor.c.customer_id == bindings.c.customer_id,
                successor.c.source_customer_id == bindings.c.source_customer_id,
            ),
        )
    )
    return (
        select(bindings.c.source_customer_id, bindings.c.customer_id)
        .select_from(bindings.join(native, native.c.id == bindings.c.customer_id))
        .where(
            native.c.company_id == company_id,
            native.c.archived_at.is_(None),
            bindings.c.company_id == company_id,
            bindings.c.branch_id == branch_id,
            or_(
                bindings.c.source_system == "housecall_pro_source4",
                (bindings.c.source_system == "housecall_pro") & ~newer,
            ),
        )
    )


def _binding_conflict(company_id: UUID, branch_id: UUID):
    """Check both directions against eligible pairs, including those off this page."""
    current = CustomerSourceIdentity.__table__.c
    other = _history_bindings(company_id, branch_id).subquery("other_binding")
    return exists(select(1).select_from(other).where(or_(
        (other.c.customer_id == current.customer_id)
        & (other.c.source_customer_id != current.source_customer_id),
        (other.c.source_customer_id == current.source_customer_id)
        & (other.c.customer_id != current.customer_id),
    )))


async def _native_history_identity(
    customer_id: UUID, context: AuthorizationContext, source_branch_id: UUID, session: AsyncSession,
) -> str | JSONResponse:
    source_ids = set(
        (
            await session.scalars(
                _history_bindings(context.company.id, source_branch_id).where(
                    CustomerSourceIdentity.__table__.c.customer_id == customer_id,
                    ~_binding_conflict(context.company.id, source_branch_id),
                )
            )
        ).all()
    )
    if not source_ids:
        # A suppressed legacy link is a conflict, even when no binding survived
        # the successor filter. Only an active customer without a link is empty.
        native = Customer.__table__
        bindings = CustomerSourceIdentity.__table__
        unlinked = await session.scalar(
            select(native.c.id).where(
                native.c.id == customer_id,
                native.c.company_id == context.company.id,
                native.c.archived_at.is_(None),
                ~exists().where(
                    bindings.c.company_id == context.company.id,
                    bindings.c.branch_id == source_branch_id,
                    bindings.c.customer_id == native.c.id,
                    bindings.c.source_system.in_(("housecall_pro", "housecall_pro_source4")),
                ),
            )
        )
        if unlinked == customer_id:
            return JSONResponse(
                content={
                    "contract": "hcp-customer-history-unlinked/v1",
                    "native_customer_id": str(customer_id),
                    "mutation_authority": "none",
                },
                headers={"Cache-Control": "private, no-store"},
            )
    if len(source_ids) != 1:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "Exact HCP Customer source identity is unavailable."},
            headers={"Cache-Control": "private, no-store"},
        )
    return next(iter(source_ids))


JobRead = Annotated[AuthorizationContext, Depends(require_permission(JobPermission.READ))]


def _ambiguous_history_target(company, branch, table, target, source):
    other = table.alias()
    return exists(select(1).select_from(other).where(
        other.c.company_id == company,
        other.c.branch_id == branch,
        other.c.source_system.in_(("housecall_pro", "housecall_pro_source4")),
        or_(
            (other.c[target] == table.c[target]) & (other.c[source] != table.c[source]),
            (other.c[source] == table.c[source]) & (other.c[target] != table.c[target]),
        ),
    ))


def _saved_location_binding(company: UUID, branch: UUID, customer: UUID, location: UUID):
    owner = CustomerSourceIdentity.__table__.c
    site = ServiceLocationSourceIdentity.__table__.c
    address = ServiceLocation.__table__.c
    return _history_bindings(company, branch).add_columns(site.source_location_id).where(
        owner.customer_id == customer, ~_binding_conflict(company, branch),
        site.company_id == company, site.branch_id == branch, site.customer_id == customer,
        site.customer_source_identity_id == owner.id, site.source_system == owner.source_system,
        site.service_location_id == location,
        address.id == site.service_location_id, address.customer_id == customer,
        address.archived_at.is_(None),
        ~_ambiguous_history_target(
            company, branch, ServiceLocationSourceIdentity.__table__, "service_location_id", "source_location_id",
        ),
    )


def _saved_job_binding(
    company: UUID, branch: UUID, customer: UUID, location: UUID, job: UUID, number: str,
    appointment_id: UUID | None = None,
):
    """Require a reversible job and property binding under the eligible customer."""
    owner = CustomerSourceIdentity.__table__.c
    work = JobSourceIdentity.__table__.c
    site = ServiceLocationSourceIdentity.__table__.c
    native = Job.__table__.c
    query = _saved_location_binding(company, branch, customer, location).add_columns(work.source_job_id).where(
        work.company_id == company, work.branch_id == branch,
        work.customer_source_identity_id == owner.id, work.source_system == owner.source_system,
        work.customer_id == customer, work.job_id == job, work.service_location_id == location,
        site.id == work.service_location_source_identity_id,
        native.id == work.job_id, native.company_id == company, native.branch_id == branch,
        native.customer_id == customer, native.service_location_id == location,
        native.job_number == number,
        ~_ambiguous_history_target(company, branch, JobSourceIdentity.__table__, "job_id", "source_job_id"),
    )
    if appointment_id is not None:
        visit = Appointment.__table__.c
        link = JobAppointmentLink.__table__.c
        # Recheck the visit edge in the same statement as the saved job. A
        # changed or disputed association must not open the former job.
        scoped_link = (
            link.company_id == company, link.branch_id == branch,
            link.appointment_id == appointment_id,
        )
        query = query.where(
            exists().where(
                *scoped_link, link.job_id == job, visit.id == link.appointment_id,
                visit.company_id == company, visit.branch_id == branch,
                visit.customer_id == customer, visit.service_location_id == location,
            ),
            ~exists().where(*scoped_link, link.job_id != job),
        )
    return query.limit(2)


@router.get("/source-history/service/locations/{location_id}")
async def hcp_saved_location_history(
    location_id: UUID, customer_id: UUID,
    context: CustomerRead, job_context: JobRead, session: DatabaseSession,
    missing_location_id: bool = False,
) -> JSONResponse:
    return await _saved_service_history(
        context, job_context, session, customer_id, location_id, missing_location_id=missing_location_id,
    )


@router.get("/source-history/service/jobs/{job_id}")
async def hcp_saved_job_history(
    job_id: UUID, customer_id: UUID, location_id: UUID,
    job_number: Annotated[str, Query(pattern=r"^JOB-[0-9]{6,20}$")],
    context: CustomerRead, job_context: JobRead, session: DatabaseSession,
    appointment_id: UUID | None = None,
) -> JSONResponse:
    if appointment_id is not None and not context.has_permission(SchedulingPermission.READ):
        return _history_unavailable(status.HTTP_403_FORBIDDEN)
    return await _saved_service_history(
        context, job_context, session, customer_id, location_id, job_id, job_number, appointment_id,
    )


async def _saved_service_history(
    context: CustomerRead, job_context: JobRead, session: DatabaseSession,
    customer_id: UUID, location_id: UUID, job_id: UUID | None = None, job_number: str = "",
    appointment_id: UUID | None = None, *, missing_location_id: bool = False,
) -> JSONResponse:
    if not settings.hcp_source4_evidence_root:
        return _history_unavailable()
    root = Path(settings.hcp_source4_evidence_root)
    try:
        branch = _history_source_branch(root, context, job_context)
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    try:
        if job_id is None:
            query = _saved_location_binding(context.company.id, branch, customer_id, location_id).limit(2)
        else:
            query = _saved_job_binding(
                context.company.id, branch, customer_id, location_id, job_id, job_number, appointment_id,
            )
        pairs = (await session.execute(query)).all()
        if len(pairs) != 1:
            return _history_unavailable()
        source_customer, _, source_location, *jobs = pairs[0]
        if not all(isinstance(key, str) and key.strip() and key == key.strip()
                   for key in (source_customer, source_location, *jobs)):
            return _history_unavailable()
        result = await run_in_threadpool(
            project_service_history, root, source_customer_id=source_customer,
            expected_company_id=str(context.company.id), expected_branch_id=str(branch),
            scheduling=context.has_permission(SchedulingPermission.READ),
            selected_job=(jobs[0], source_location) if jobs else None,
            selected_site=None if jobs else source_location, defer_files=True, missing_location_id=missing_location_id,
            attachment_root=Path(settings.hcp_historical_attachment_root)
            if settings.hcp_historical_attachment_root else None,
        )
    except (OSError, ValueError, TypeError, SQLAlchemyError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    result.update(
        native_customer_id=str(customer_id), native_location_id=str(location_id),
        source_location_id=source_location,
    )
    if job_id is not None:
        result.update(native_job_id=str(job_id), native_job_number=job_number, source_job_id=jobs[0])
    if appointment_id is not None:
        result["native_appointment_id"] = str(appointment_id)
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


@router.get("/source-history/service")
async def hcp_service_history(
    context: CustomerRead,
    job_context: JobRead,
    session: DatabaseSession,
    customer_id: UUID | None = None,
    source_customer_id: Annotated[str | None, Query(min_length=1)] = None,
    defer_files: bool = False,
) -> JSONResponse:
    if (customer_id is None) == (source_customer_id is None):
        return _history_unavailable(status.HTTP_422_UNPROCESSABLE_CONTENT)
    if not settings.hcp_source4_evidence_root:
        return _history_unavailable()
    root = Path(settings.hcp_source4_evidence_root)
    try:
        branch = _history_source_branch(root, context, job_context)
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    if customer_id is not None:
        identity = await _native_history_identity(customer_id, context, branch, session)
        if isinstance(identity, JSONResponse):
            return identity
        source_customer_id = identity
    if not source_customer_id:
        return _history_unavailable()
    try:
        result = await run_in_threadpool(
            project_service_history, root, source_customer_id=source_customer_id,
            expected_company_id=str(context.company.id), expected_branch_id=str(branch),
            scheduling=context.has_permission(SchedulingPermission.READ),
            defer_files=defer_files,
            attachment_root=Path(settings.hcp_historical_attachment_root)
            if settings.hcp_historical_attachment_root else None,
        )
    except (OSError, ValueError, TypeError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    if customer_id is not None:
        result["native_customer_id"] = str(customer_id)
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


@router.get(
    "/source-history/customers/{customer_id}",
    name="hcp-customer-source-history",
)
async def hcp_customer_source_history(
    customer_id: UUID,
    context: CustomerRead,
    estimate_context: EstimateRead,
    invoice_context: InvoiceRead,
    payment_context: PaymentRead,
    session: DatabaseSession,
    defer_files: bool = False,
) -> JSONResponse:
    """Expose sealed HCP evidence linked by an exact admitted Customer identity."""
    if not settings.hcp_source4_evidence_root:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": "Historical source evidence is not available."},
            headers={"Cache-Control": "private, no-store"},
        )
    if not (
        context.company.id
        == estimate_context.company.id
        == invoice_context.company.id
        == payment_context.company.id
    ):
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": "Historical source scope does not match."},
            headers={"Cache-Control": "private, no-store"},
        )
    source_root = Path(settings.hcp_source4_evidence_root)
    try:
        source_branch_id = _history_source_branch(
            source_root,
            context,
            estimate_context,
            invoice_context,
            payment_context,
        )
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    source_id = await _native_history_identity(customer_id, context, source_branch_id, session)
    if isinstance(source_id, JSONResponse):
        return source_id
    try:
        result = await run_in_threadpool(
            project_customer_source_history,
            source_root,
            allow_unavailable_media=True,
            isolate_record_conflicts=True,
            source_customer_id=source_id,
            expected_company_id=str(context.company.id),
            defer_files=defer_files,
            attachment_root=(
                Path(settings.hcp_historical_attachment_root)
                if settings.hcp_historical_attachment_root
                else None
            ),
        )
    except (OSError, ValueError, HcpCustomerSourceHistoryError):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "Historical source evidence is unavailable."},
            headers={"Cache-Control": "private, no-store"},
        )
    if result.get("source_customer_id") != source_id:
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    result = {**result, "native_customer_id": str(customer_id)}
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


@router.get("/source-history/customers", name="hcp-historical-customer-search")
async def hcp_historical_customer_search(
    context: CustomerRead,
    session: DatabaseSession,
    query: str = "",
    limit: int = 20,
    offset: int = 0,
    location_query: Annotated[str, Query(max_length=300)] = "",
) -> JSONResponse:
    """Search sealed HCP history independently of native Customer admission."""
    if not settings.hcp_source4_evidence_root:
        return _history_unavailable()
    source_root = Path(settings.hcp_source4_evidence_root)
    try:
        source_branch_id = _history_source_branch(source_root, context)
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    try:
        result = await run_in_threadpool(
            search_customer_source_history,
            source_root,
            query=query,
            location_query=location_query,
            include_job_addresses=context.has_permission(JobPermission.READ),
            limit=limit,
            offset=offset,
            expected_company_id=str(context.company.id),
        )
    except HcpCustomerSourceHistoryError as error:
        code = (
            status.HTTP_422_UNPROCESSABLE_CONTENT
            if str(error)
            in {
                "search_query_too_short",
                "search_limit_invalid",
                "search_offset_invalid",
            }
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        return _history_unavailable(code)
    except (OSError, ValueError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    await _attach_native_links(result, "source_customer_id", session, context, source_branch_id)
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


async def _attach_native_links(
    result: dict, field: str, session: AsyncSession, context: AuthorizationContext,
    source_branch_id: UUID,
) -> None:
    """Enrich a sealed page without making the source reader depend on native links."""
    items = cast(list[dict[str, object]], result["items"])
    if not items:
        return
    source_ids = {str(item[field]) for item in items}
    try:
        identities = (await session.execute(
            _history_bindings(context.company.id, source_branch_id).add_columns(
                _binding_conflict(context.company.id, source_branch_id),
            ).where(
                CustomerSourceIdentity.__table__.c.source_customer_id.in_(source_ids),
            )
        )).all()
    except SQLAlchemyError:
        # Read-only request session is closed by the dependency on return.
        for item in items:
            item.update(native_customer_id=None, native_link_status="unavailable")
        return
    native_by_source: dict[str, set[str]] = {}
    disputed = set()
    for source_id, customer_id, conflict in identities:
        if conflict:
            disputed.add(source_id)
        native_by_source.setdefault(source_id, set()).add(str(customer_id))
    for item in items:
        if str(item[field]) in disputed:
            item.update(native_customer_id=None, native_link_status="ambiguous")
            continue
        targets = native_by_source.get(str(item[field]), set())
        item["native_customer_id"] = next(iter(targets)) if len(targets) == 1 else None
        item["native_link_status"] = (
            "linked" if len(targets) == 1 else "ambiguous" if targets else "unlinked"
        )


class ImportedNoteLookup(CustomerServiceLookup):
    location_query: Literal[""] = ""
    selected: str | None = None
    expected_pin: str | None = None


@router.post("/source-history/notes/search")
async def hcp_customer_note_search(
    context: CustomerRead, estimate_context: EstimateRead,
    invoice_context: InvoiceRead, payment_context: PaymentRead,
    session: DatabaseSession, query: ImportedNoteLookup,
) -> JSONResponse:
    if not settings.hcp_source4_evidence_root:
        return _history_unavailable()
    root = Path(settings.hcp_source4_evidence_root)
    try:
        branch = _history_source_branch(
            root, context, estimate_context, invoice_context, payment_context,
        )
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    try:
        result = await run_in_threadpool(
            search_historical_customer_notes, root, term=query.term, page=query.page, customer_query=query.customer_query,
            selected=query.selected, expected_pin=query.expected_pin,
            expected_company_id=str(context.company.id), expected_branch_id=str(branch),
        )
    except (HcpCustomerSourceHistoryError, OSError, ValueError, TypeError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    if query.selected is None:
        await _attach_native_links(result, "customer_id", session, context, branch)
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


@router.get(
    "/source-history/customers/by-source/{source_customer_id}",
    name="hcp-customer-history-by-source",
)
async def hcp_customer_history_by_source(
    source_customer_id: str,
    context: CustomerRead,
    estimate_context: EstimateRead,
    invoice_context: InvoiceRead,
    payment_context: PaymentRead,
    defer_files: bool = False,
) -> JSONResponse:
    """Read one sealed historical Customer without creating a native identity."""
    if not settings.hcp_source4_evidence_root:
        return _history_unavailable()
    if not (
        context.company.id
        == estimate_context.company.id
        == invoice_context.company.id
        == payment_context.company.id
    ):
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": "Historical source scope does not match."},
            headers={"Cache-Control": "private, no-store"},
        )
    source_root = Path(settings.hcp_source4_evidence_root)
    try:
        _history_source_branch(
            source_root,
            context,
            estimate_context,
            invoice_context,
            payment_context,
        )
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    try:
        result = await run_in_threadpool(
            project_customer_source_history,
            source_root,
            allow_unavailable_media=True,
            isolate_record_conflicts=True,
            source_customer_id=source_customer_id,
            expected_company_id=str(context.company.id),
            defer_files=defer_files,
            attachment_root=(
                Path(settings.hcp_historical_attachment_root)
                if settings.hcp_historical_attachment_root
                else None
            ),
        )
    except (OSError, ValueError, HcpCustomerSourceHistoryError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


@router.get("/source-history/estimates")
async def hcp_estimate_history(
    context: CustomerRead, estimate_context: EstimateRead, session: DatabaseSession,
    customer_id: UUID | None = None,
    native_location_id: UUID | None = None,
    missing_location_id: bool = False,
    source_customer_id: Annotated[str | None, Query(min_length=1)] = None,
    location_id: Annotated[str | None, Query(min_length=1, max_length=300)] = None,
    expected_pin: Annotated[str | None, Query(pattern="^[0-9a-f]{64}$")] = None,
) -> JSONResponse:
    if (customer_id is None) == (source_customer_id is None) or (
        source_customer_id is not None and expected_pin is None
    ) or (
        native_location_id is not None and (customer_id is None or location_id is not None)
    ) or (
        missing_location_id and (expected_pin is None or (
            native_location_id is None and (location_id is None or source_customer_id is None)
        ))
    ):
        return _history_unavailable(status.HTTP_422_UNPROCESSABLE_CONTENT)
    if not settings.hcp_source4_evidence_root:
        return _history_unavailable()
    root = Path(settings.hcp_source4_evidence_root)
    try:
        branch = _history_source_branch(root, context, estimate_context)
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    if customer_id is not None and native_location_id is not None:
        try:
            pairs = (await session.execute(_saved_location_binding(
                context.company.id, branch, customer_id, native_location_id,
            ).limit(2))).all()
        except SQLAlchemyError:
            return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
        if len(pairs) != 1:
            return _history_unavailable()
        source_customer_id, _, location_id = pairs[0]
        if not all(isinstance(key, str) and key.strip() and key == key.strip()
                   for key in (source_customer_id, location_id)):
            return _history_unavailable()
    elif customer_id is not None:
        identity = await _native_history_identity(customer_id, context, branch, session)
        if isinstance(identity, JSONResponse):
            return identity
        source_customer_id = identity
    if not source_customer_id:
        return _history_unavailable()
    try:
        result = await run_in_threadpool(
            project_estimate_history, root, source_customer_id=source_customer_id,
            expected_company_id=str(context.company.id), expected_branch_id=str(branch),
            expected_pin=expected_pin, location_id=location_id, saved_location=native_location_id is not None,
            missing_location_id=missing_location_id,
        )
    except (OSError, ValueError, TypeError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    if customer_id is not None:
        result["native_customer_id"] = str(customer_id)
    if native_location_id is not None:
        result["native_location_id"] = str(native_location_id)
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


class ImportedServiceLookup(CustomerServiceLookup):
    location_id: str | None = Field(default=None, min_length=1, max_length=300, pattern=r"^[^\x00]*$")
    missing_location_id: bool = False

    @model_validator(mode="after")
    def require_search(self) -> ImportedServiceLookup:
        if self.location_id and self.missing_location_id:
            raise ValueError("Choose an exact location or records without an ID.")
        if self.term or self.customer_query or self.location_query or not (self.location_id or self.missing_location_id):
            super().require_search()
        return self


class ImportedEstimateLookup(ImportedServiceLookup):
    earlier_only: bool = False
    expected_cutoff: str | None = None
    selected: str | None = None
    selected_customer: str | None = None
    expected_pin: str | None = None


@router.post("/source-history/estimates/search")
async def hcp_estimate_search(
    context: CustomerRead, estimate_context: EstimateRead, query: ImportedEstimateLookup,
    session: DatabaseSession,
) -> JSONResponse:
    if not settings.hcp_source4_evidence_root:
        return _history_unavailable()
    root = Path(settings.hcp_source4_evidence_root)
    try:
        branch = _history_source_branch(root, context, estimate_context)
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    try:
        result = await run_in_threadpool(
            search_historical_estimates, root, **query.model_dump(),
            expected_company_id=str(context.company.id), expected_branch_id=str(branch),
        )
    except (HcpCustomerSourceHistoryError, OSError, ValueError, TypeError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    if query.selected is None:
        await _attach_native_links(result, "customer_id", session, context, branch)
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


@router.post("/source-history/service/search")
async def hcp_job_search(
    context: CustomerRead, job_context: JobRead, query: ImportedServiceLookup,
    session: DatabaseSession,
) -> JSONResponse:
    if not settings.hcp_source4_evidence_root:
        return _history_unavailable()
    root = Path(settings.hcp_source4_evidence_root)
    try:
        branch = _history_source_branch(root, context, job_context)
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    try:
        result = await run_in_threadpool(
            search_historical_jobs, root, **query.model_dump(),
            scheduling=context.has_permission(SchedulingPermission.READ),
            expected_company_id=str(context.company.id), expected_branch_id=str(branch),
        )
    except (HcpCustomerSourceHistoryError, OSError, ValueError, TypeError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    await _attach_native_links(result, "customer_id", session, context, branch)
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


@router.get("/source-history/files/search")
async def hcp_file_search(
    context: CustomerRead,
    job_context: JobRead,
    session: DatabaseSession,
    filename: Annotated[str, Query(max_length=180)] = "",
    unavailable_only: bool = False,
    category: Literal["photos", "documents", "other"] | None = None,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    verify_id: Annotated[str | None, Query(min_length=1)] = None,
    verification_key: Annotated[str | None, Query(pattern="^[a-f0-9]{64}$")] = None,
    location: Annotated[str, Query(max_length=300)] = "",
    location_id: Annotated[str | None, Query(min_length=1, max_length=300)] = None,
    missing_location_id: bool = False,
    customer_query: Annotated[str, Query(max_length=300)] = "",
) -> JSONResponse:
    if not settings.hcp_source4_evidence_root or not settings.hcp_historical_attachment_root:
        return _history_unavailable()
    root = Path(settings.hcp_source4_evidence_root)
    try:
        branch = _history_source_branch(root, context, job_context)
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    try:
        result = await run_in_threadpool(
            search_historical_files, root, Path(settings.hcp_historical_attachment_root),
            customer_query=customer_query, verification_key=verification_key,
            filename=filename, category=category, page=page, verify_id=verify_id, location=location,
            unavailable_only=unavailable_only,
            location_id=location_id, missing_location_id=missing_location_id,
            expected_company_id=str(context.company.id), expected_branch_id=str(branch),
        )
    except HcpCustomerSourceHistoryError as error:
        if str(error) == "invalid_file_search":
            return _history_unavailable(status.HTTP_422_UNPROCESSABLE_CONTENT)
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    except (OSError, ValueError, TypeError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    if verify_id is None:
        await _attach_native_links(result, "customer_id", session, context, branch)
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


@router.get(
    "/source-history/attachments/{attachment_id}",
    name="hcp-source-history-attachment",
)
async def hcp_source_history_attachment(
    attachment_id: str,
    context: CustomerRead,
    verification_key: Annotated[str | None, Query(pattern="^[a-f0-9]{64}$")] = None,
) -> Response:
    """Serve only a recovered, source-indexed body from protected custody."""
    if not settings.hcp_historical_attachment_root:
        return _history_unavailable()
    source_root = (
        Path(settings.hcp_source4_evidence_root)
        if settings.hcp_source4_evidence_root
        else None
    )
    if source_root is None:
        return _history_unavailable()
    try:
        branch = _history_source_branch(source_root, context)
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    # A saved URL must still be authorized by a parent history view.
    if not context.has_permission(JobPermission.READ) and not all(
        context.has_permission(code)
        for code in (EstimatePermission.READ, InvoicePermission.READ, PaymentPermission.READ)
    ):
        return _history_unavailable(status.HTTP_403_FORBIDDEN)
    try:
        custody = Path(settings.hcp_historical_attachment_root).resolve()
        verified = await run_in_threadpool(
            verified_source_attachment,
            source_root,
            custody,
            attachment_id=attachment_id, verification_key=verification_key,
            expected_company_id=str(context.company.id), expected_branch_id=str(branch),
        )
        if verified is None:
            return _history_unavailable()
        item, body = verified
    except (HcpCustomerSourceHistoryError, OSError, ValueError, TypeError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    response = await run_in_threadpool(_immutable_attachment_response, item, body)
    return response if response is not None else _history_unavailable()
