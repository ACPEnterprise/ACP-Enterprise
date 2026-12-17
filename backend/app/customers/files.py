"""Native CRM attachments. Imported evidence has a separate custody path."""

import re
from datetime import datetime
from hashlib import sha256
from typing import Annotated, Literal
from urllib.parse import quote, unquote
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import String, case, delete, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.customers.models import (
    Customer,
    CustomerFile,
    CustomerFileArchive,
    CustomerFileCaption,
    CustomerFileJob,
    CustomerFileLocation,
    ServiceLocation,
    utc_now,
)
from app.customers.repository import customer_identity_match, location_match
from app.database.session import get_database_session
from app.events.schemas import BusinessEventCreate
from app.events.service import BusinessEventService
from app.events.types import EventType
from app.jobs.models import Job
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import CustomerPermission, JobPermission
from app.platform.permissions.dependencies import require_permission

router = APIRouter()
Database = Annotated[AsyncSession, Depends(get_database_session)]
Reader = Annotated[
    AuthorizationContext, Depends(require_permission(CustomerPermission.READ))
]
LIMIT = 10 * 1024 * 1024
PAGE = 20
PRIVATE = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox; default-src 'none'",
}
files = CustomerFile.__table__
links = CustomerFileLocation.__table__
job_links = CustomerFileJob.__table__
captions = CustomerFileCaption.__table__
archives = CustomerFileArchive.__table__
archive_join = (
    (archives.c.file_id == files.c.id)
    & (archives.c.company_id == files.c.company_id)
    & (archives.c.branch_id == files.c.branch_id)
    & (archives.c.customer_id == files.c.customer_id)
)
archived = func.coalesce(archives.c.archived, False)
described_files = files.outerjoin(
    captions,
    (captions.c.file_id == files.c.id)
    & (captions.c.company_id == files.c.company_id)
    & (captions.c.branch_id == files.c.branch_id)
    & (captions.c.customer_id == files.c.customer_id),
).outerjoin(archives, archive_join)
caption_text = func.coalesce(captions.c.caption, "").label("caption")
sites = ServiceLocation.__table__
customers = Customer.__table__


class FileInfo(BaseModel):
    id: UUID
    customer_id: UUID
    branch_id: UUID
    filename: str
    media_type: str
    sha256: str
    size_bytes: int
    created_at: datetime
    caption: str = ""
    caption_version: int = 0
    archived: bool = False
    archive_version: int = 0


class LocatedFile(FileInfo):
    location_ids: tuple[UUID, ...]
    linked_job_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)


class FilePage(BaseModel):
    job_id: UUID | None = None
    job_only: bool | None = None
    location_id: UUID | None = None
    location_active: bool | None = None
    items: list[LocatedFile]
    has_more: bool
    withheld: int = Field(default=0, ge=0, le=PAGE, exclude_if=lambda count: count == 0)


def require_branch(context: AuthorizationContext, branch_id: UUID):
    branch = context.active_branch
    if branch is None and len(context.authorized_branches) == 1:
        branch = context.authorized_branches[0]
    if (
        branch is None
        or branch.id != branch_id
        or branch.id not in context.authorized_branch_ids
        or branch.company_id != context.company.id
    ):
        raise HTTPException(403, "Select an authorized branch.")


def scope(context: AuthorizationContext, customer_id: UUID, branch_id: UUID):
    require_branch(context, branch_id)
    return {
        "company_id": context.company.id,
        "branch_id": branch_id,
        "customer_id": customer_id,
    }


class FileMatch(BaseModel):
    matching_job_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    id: UUID
    customer_id: UUID
    branch_id: UUID
    customer_number: str
    display_name: str
    filename: str
    created_at: datetime
    size_bytes: int
    media_type: str
    has_location: bool
    caption: str
    matching_locations: list[str] = Field(default_factory=list)
    matching_location_ids: list[UUID] = Field(default_factory=list)


class FileMatches(BaseModel):
    archived_only: bool = Field(default=False, exclude_if=lambda value: not value)
    customer_query: str = ""
    items: list[FileMatch]
    has_more: bool
    withheld: int = Field(default=0, ge=0, le=PAGE, exclude_if=lambda count: count == 0)


def has_location():
    return select(1).select_from(links).where(
        links.c.file_id == files.c.id,
        links.c.customer_id == files.c.customer_id,
        links.c.company_id == files.c.company_id,
        links.c.branch_id == files.c.branch_id,
    ).exists()


def _file_search_uuid(term: str) -> UUID | None:
    if re.fullmatch(r"[a-fA-F0-9]{32}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", term):
        return UUID(term)
    return None


def apply_file_filters(query, filename, category, without_location, *, matching_job=None):
    if without_location:
        query = query.where(~has_location())
    if term := filename.strip():
        matches = [
            files.c.filename.icontains(term, autoescape=True),
            captions.c.caption.icontains(term, autoescape=True),
        ]
        exact = []
        if matching_job is not None:
            exact.append(matching_job.is_not(None))
        if re.fullmatch("[a-fA-F0-9]{8}", term):
            exact.append(files.c.id.cast(String).startswith(term.lower()))
        elif file_id := _file_search_uuid(term):
            exact.append(files.c.id == file_id)
        # Rank before pagination. A caption mentioning an ID must not bury the actual file.
        rank = case(
            *((condition, 0) for condition in exact),
            (func.lower(files.c.filename) == func.lower(term), 1),
            else_=2,
        ).label("file_rank")
        query = query.add_columns(rank).where(or_(*matches, *exact)).order_by(None).order_by(
            rank, files.c.created_at.desc(), files.c.id.desc(),
        )
    if category == "photos":
        query = query.where(
            files.c.media_type.in_(("image/jpeg", "image/png", "image/webp"))
        )
    elif category == "documents":
        query = query.where(files.c.media_type == "application/pdf")
    return query


def _matching_file_job(job_id: UUID | None, number: str = ""):
    """Recheck the live job owner and explicit file link in the file read."""
    jobs = Job.__table__
    return (
        select(jobs.c.id)
        .join_from(job_links, jobs, (job_links.c.job_id == jobs.c.id)
                   & (job_links.c.company_id == jobs.c.company_id)
                   & (job_links.c.branch_id == jobs.c.branch_id)
                   & (job_links.c.customer_id == jobs.c.customer_id))
        .where(
            job_links.c.file_id == files.c.id, job_links.c.company_id == files.c.company_id,
            job_links.c.branch_id == files.c.branch_id, job_links.c.customer_id == files.c.customer_id,
            jobs.c.id == job_id if job_id else jobs.c.job_number == number,
        )
        .correlate(files)
    )


@router.get("/files/search")
async def search_files(
    branch_id: UUID,
    context: Reader,
    db: Database,
    response: Response,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    filename: Annotated[str, Query(max_length=180)] = "",
    category: Literal["photos", "documents"] | None = None,
    without_location: bool = False,
    location: Annotated[str, Query(max_length=300)] = "",
    customer_query: Annotated[str, Query(max_length=300)] = "",
    archived_only: bool = False,
) -> FileMatches:
    require_branch(context, branch_id)
    if archived_only and not context.has_permission(CustomerPermission.MANAGE):
        raise HTTPException(403, "Managing customer files is required.")
    location = location.strip()
    if location and (without_location or not location.replace(",", "").strip()):
        raise HTTPException(422, "Choose a service location or files without a link.")
    customer_query = customer_query.strip()
    if customer_query and not customer_query.replace(",", "").strip():
        raise HTTPException(422, "Enter a customer name, number, or contact.")
    if not archived_only and not customer_query and not location and not filename.strip() and not category and not without_location:
        raise HTTPException(422, "Enter a filename or select a file filter.")
    # Select only directory metadata. Even one page of bodies can exceed 200 MiB.
    query = (
        select(
            files.c.id,
            files.c.customer_id,
            files.c.branch_id,
            customers.c.customer_number,
            customers.c.display_name,
            files.c.filename,
            files.c.sha256,
            caption_text,
            files.c.created_at,
            files.c.size_bytes,
            files.c.media_type,
            has_location().label("has_location"),
        )
        .select_from(described_files)
        .join(
            customers,
            (customers.c.id == files.c.customer_id)
            & (customers.c.company_id == files.c.company_id),
        )
        .where(
            files.c.company_id == context.company.id,
            files.c.branch_id == branch_id,
            customers.c.archived_at.is_(None),
            archived.is_(archived_only),
        )
        .order_by(files.c.created_at.desc(), files.c.id.desc())
        .limit(PAGE + 1)
        .offset((page - 1) * PAGE)
    )
    matching_job = None
    number = filename.strip().upper()
    job_id = _file_search_uuid(number)
    if (job_id or re.fullmatch(r"JOB-[0-9]{6,}", number)) and context.has_permission(JobPermission.READ):
        matching_job = _matching_file_job(job_id, number).scalar_subquery()
        query = query.add_columns(matching_job.label("matching_job_id"))
    query = apply_file_filters(query, filename, category, without_location, matching_job=matching_job)
    if customer_query:
        query = query.where(customer_identity_match(customer_query))
    if location:
        # Apply the site predicate before pagination. Join the labels afterwards
        # so a file linked at two matching sites still occupies one page slot.
        matches = (
            select(
                links.c.file_id, links.c.customer_id, sites.c.id.label("site_id"),
                sites.c.nickname, sites.c.address_line_1, sites.c.address_line_2,
                sites.c.city, sites.c.state, sites.c.postal_code,
            )
            .join_from(
                links, sites,
                (sites.c.id == links.c.location_id)
                & (sites.c.customer_id == links.c.customer_id),
            )
            .where(
                links.c.company_id == context.company.id,
                links.c.branch_id == branch_id,
                location_match(location),
            )
            .cte("matching_file_sites")
        )
        page_files = query.where(
            select(1).select_from(matches).where(
                matches.c.file_id == files.c.id,
                matches.c.customer_id == files.c.customer_id,
            ).exists()
        ).subquery()
        query = (
            select(page_files, matches)
            .join_from(
                page_files, matches,
                (matches.c.file_id == page_files.c.id)
                & (matches.c.customer_id == page_files.c.customer_id),
            )
            .order_by(
                *([page_files.c.file_rank] if filename.strip() else []),
                page_files.c.created_at.desc(), page_files.c.id.desc(), matches.c.site_id,
            )
        )
    # Preserve the database page boundaries, including files with multiple
    # matching sites. An invalid row still consumes one file position.
    found: dict[UUID, FileMatch | None] = {}
    for row in (await db.execute(query)).mappings():
        if row["id"] not in found:
            if len(found) == PAGE:
                found[row["id"]] = None
                break
            try:
                found[row["id"]] = FileMatch.model_validate(row) if usable_metadata(row) else None
            except ValidationError:
                found[row["id"]] = None
        match = found[row["id"]]
        if match is None:
            continue
        if location:
            label = ", ".join(
                row[key] for key in ("nickname", "address_line_1", "address_line_2", "city", "state", "postal_code")
                if row[key]
            )
            match.matching_locations.append(label)
            match.matching_location_ids.append(row["site_id"])
    response.headers.update(PRIVATE)
    items = [item for item in found.values() if item is not None]
    return FileMatches(
        archived_only=archived_only,
        customer_query=customer_query, items=items, has_more=len(found) > PAGE,
        withheld=min(PAGE, len(found)) - len(items),
    )


def filename_type(name: str):
    if (
        not 1 <= len(name) <= 180
        or not name.isprintable()
        or name.startswith(".")
        or name.strip() != name
        or any(ch in name for ch in '/\\:*?"<>|')
    ):
        return None
    return {
        "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
        "webp": "image/webp", "pdf": "application/pdf",
    }.get(name.lower().rpartition(".")[2])


def usable_metadata(row):
    # Directory reads must not load bodies. Full verification still runs on download.
    return (
        isinstance(row["filename"], str)
        and filename_type(row["filename"]) == row["media_type"]
        and row["media_type"] is not None
        and isinstance(row["sha256"], str)
        and re.fullmatch(r"[a-f0-9]{64}", row["sha256"]) is not None
        and isinstance(row["size_bytes"], int)
        and 0 < row["size_bytes"] <= LIMIT
    )


def kind(name: str, data: bytes):
    media_type = filename_type(name)
    if (
        media_type == "image/jpeg"
        and data.startswith(b"\xff\xd8\xff")
        and data.endswith(b"\xff\xd9")
    ):
        return "image/jpeg"
    if (
        media_type == "image/png"
        and data.startswith(b"\x89PNG\r\n\x1a\n")
        and data.endswith(b"\x00\x00\x00\x00IEND\xaeB`\x82")
    ):
        return "image/png"
    if (
        media_type == "image/webp"
        and data.startswith(b"RIFF")
        and data[8:12] == b"WEBP"
        and int.from_bytes(data[4:8], "little") == len(data) - 8
        and data[12:16] in (b"VP8 ", b"VP8L", b"VP8X")
    ):
        return "image/webp"
    if media_type == "application/pdf" and data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF"):
        return "application/pdf"
    return None


def verified(row):
    if (
        not row.content
        or row.size_bytes != len(row.content)
        or sha256(row.content).hexdigest() != row.sha256
        or kind(row.filename, row.content) != row.media_type
    ):
        raise HTTPException(409, "File integrity check failed.")
    return FileInfo.model_validate(row._mapping)


async def require_customer(db, owner, *, lock=False):
    query = select(customers.c.id).where(
        customers.c.company_id == owner["company_id"],
        customers.c.id == owner["customer_id"],
        customers.c.archived_at.is_(None),
    )
    if await db.scalar(query.with_for_update() if lock else query) is None:
        raise HTTPException(404, "Customer unavailable.")


async def require_site(db, owner, location_id, *, adding=False):
    active = sites.c.active.is_(True) & sites.c.archived_at.is_(None)
    query = select(active).where(
        sites.c.id == location_id,
        sites.c.customer_id == owner["customer_id"],
    )
    if adding:
        query = query.where(active).with_for_update()
    available = await db.scalar(query)
    if available is None:
        raise HTTPException(404, "Service location unavailable.")
    return available


async def require_job(db, context, owner, job_id, *, lock=False):
    if not context.has_permission(JobPermission.READ):
        raise HTTPException(403, "Job access required.")
    query = select(Job.__table__.c.id).filter_by(**owner, id=job_id)
    if await db.scalar(query.with_for_update() if lock else query) is None:
        raise HTTPException(404, "Job unavailable.")


async def add_job_link(db, owner, file_id, job_id, user_id) -> bool:
    # The caller holds the customer lock, including during duplicate uploads.
    key = dict(owner, file_id=file_id, job_id=job_id)
    if await db.scalar(select(job_links.c.file_id).filter_by(**key)) is None:
        await db.execute(insert(job_links).values(**key, author_user_id=user_id))
        return True
    return False


async def located_files(db, owner, items: list[FileInfo], *, job_id=None) -> list[LocatedFile]:
    if not items:
        return []
    by_file: dict[UUID, list[UUID]] = {item.id: [] for item in items}
    query = (
        select(links.c.file_id, links.c.location_id)
        .filter_by(**owner)
        .where(links.c.file_id.in_(list(by_file)))
        .order_by(links.c.location_id)
    )
    for row in (await db.execute(query)).all():
        by_file[row.file_id].append(row.location_id)
    linked = set()
    if job_id is not None:
        selected = select(job_links.c.file_id).filter_by(**owner, job_id=job_id).where(
            job_links.c.file_id.in_(list(by_file))
        )
        linked = set((await db.execute(selected)).scalars())
    return [
        LocatedFile(
            **item.model_dump(), location_ids=tuple(by_file[item.id]),
            linked_job_id=job_id if item.id in linked else None,
        )
        for item in items
    ]


async def add_link(db, owner, file_id, location_id, user_id) -> bool:
    # All writes for this customer hold the customer lock, including upload retries.
    key = dict(owner, file_id=file_id, location_id=location_id)
    if await db.scalar(select(links.c.file_id).filter_by(**key)) is None:
        await db.execute(insert(links).values(**key, author_user_id=user_id))
        return True
    return False


def file_metadata(owner):
    return (
        select(
            *(files.c[key] for key in FileInfo.model_fields if key in files.c),
            caption_text,
            func.coalesce(captions.c.version, 0).label("caption_version"),
            archived.label("archived"),
            func.coalesce(archives.c.version, 0).label("archive_version"),
        )
        .select_from(described_files)
        .where(*(files.c[key] == value for key, value in owner.items()))
    )


async def require_file(db, owner, file_id, *, include_archived=False) -> FileInfo:
    row = (await db.execute(
        file_metadata(owner).where(files.c.id == file_id)
    )).mappings().first()
    if row is None or (row["archived"] and not include_archived):
        raise HTTPException(404, "File unavailable.")
    return FileInfo.model_validate(row)


def stage_file_activity(db, context, file: FileInfo, event_type: EventType) -> None:
    # Never copy user-supplied file names, captions, bytes or linked job
    # identifiers into the shared event stream.
    BusinessEventService.stage(db, BusinessEventCreate(
        event_type=event_type, entity_type="customer_file", entity_id=file.id,
        company_id=context.company.id, branch_id=file.branch_id, user_id=context.user.id,
        payload={"customer_id": str(file.customer_id)},
    ))


async def advance_archive_version(db, owner, file: FileInfo, user_id, *, archived: bool | None = None) -> FileInfo:
    """Invalidate an earlier archive decision whenever its subject changes.

    All callers hold the customer write lock. A single operation that changes
    multiple links advances the version once. No-op retries leave it intact.
    """
    key = dict(owner, file_id=file.id)
    values = {
        "archived": file.archived if archived is None else archived,
        "version": file.archive_version + 1,
        "updated_at": utc_now(),
        "author_user_id": user_id,
    }
    if file.archive_version:
        await db.execute(update(archives).filter_by(**key).values(**values))
    else:
        await db.execute(insert(archives).values(**key, **values))
    return file.model_copy(update={"archive_version": values["version"], "archived": values["archived"]})


class ArchiveChange(BaseModel, extra="forbid"):
    archived: bool = Field(strict=True)
    version: int = Field(ge=0, strict=True)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


@router.put(
    "/{customer_id}/files/{file_id}/archive",
    dependencies=[Depends(require_permission(CustomerPermission.MANAGE))],
)
async def change_archive(
    customer_id: UUID, branch_id: UUID, file_id: UUID, change: ArchiveChange,
    context: Reader, db: Database, response: Response,
) -> LocatedFile:
    owner = scope(context, customer_id, branch_id)
    response.headers.update(PRIVATE)
    async with db.begin():
        await require_customer(db, owner, lock=True)
        current = await require_file(db, owner, file_id, include_archived=True)
        if change.sha256 != current.sha256:
            raise HTTPException(409, "File identity changed.")
        if current.archived != change.archived:
            if change.version != current.archive_version:
                raise HTTPException(409, {"code": "FILE_REVIEW_CHANGED"}, headers=PRIVATE)
            if not change.archived:
                # A restore must never republish a damaged upload.
                verified((await db.execute(select(files).filter_by(**owner, id=file_id))).one())
            current = await advance_archive_version(db, owner, current, context.user.id, archived=change.archived)
            stage_file_activity(db, context, current, (
                EventType.CUSTOMER_FILE_ARCHIVED if change.archived else EventType.CUSTOMER_FILE_RESTORED
            ))
        return (await located_files(db, owner, [current]))[0]


class CaptionChange(BaseModel, extra="forbid"):
    caption: str = Field(max_length=500, pattern=r"^[^\x00-\x1f\x7f]*$")
    version: int = Field(ge=0, strict=True)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


@router.put(
    "/{customer_id}/files/{file_id}/caption",
    dependencies=[Depends(require_permission(CustomerPermission.MANAGE))],
)
async def change_caption(
    customer_id: UUID,
    branch_id: UUID,
    file_id: UUID,
    change: CaptionChange,
    context: Reader,
    db: Database,
    response: Response,
) -> FileInfo:
    owner = scope(context, customer_id, branch_id)
    response.headers.update(PRIVATE)
    async with db.begin():
        await require_customer(db, owner, lock=True)
        current = await require_file(db, owner, file_id)
        text = change.caption.strip()
        if current.sha256 != change.sha256:
            raise HTTPException(409, "File identity changed.")
        if text == current.caption:
            return current
        if current.caption_version != change.version:
            raise HTTPException(409, "Caption changed. Refresh before editing.")
        key = dict(owner, file_id=file_id)
        values = {
            "caption": text,
            "version": change.version + 1,
            "updated_at": utc_now(),
            "author_user_id": context.user.id,
        }
        # Retain the version after clearing to detect stale first edits.
        if change.version:
            await db.execute(update(captions).filter_by(**key).values(**values))
        else:
            await db.execute(insert(captions).values(**key, **values))
        await advance_archive_version(db, owner, current, context.user.id)
        stage_file_activity(db, context, current, EventType.CUSTOMER_FILE_CAPTION_UPDATED)
        return await require_file(db, owner, file_id)


class FileMove(BaseModel, extra="forbid"):
    destination_id: UUID


@router.put(
    "/{customer_id}/files/{file_id}/locations/{location_id}/move",
    dependencies=[Depends(require_permission(CustomerPermission.MANAGE))],
)
async def move_location(
    customer_id: UUID, branch_id: UUID, file_id: UUID, location_id: UUID,
    change: FileMove, context: Reader, db: Database, response: Response,
) -> LocatedFile:
    owner = scope(context, customer_id, branch_id)
    response.headers.update(PRIVATE)
    destination = change.destination_id
    if destination == location_id:
        raise HTTPException(422, "Choose a different location.")
    async with db.begin():
        await require_customer(db, owner, lock=True)
        file = await require_file(db, owner, file_id)
        await require_site(db, owner, location_id)
        await require_site(db, owner, destination, adding=True)
        current = (await located_files(db, owner, [file]))[0]
        if location_id not in current.location_ids:
            if destination in current.location_ids:
                return current
            raise HTTPException(409, "File location changed. Refresh before moving it.")
        await add_link(db, owner, file_id, destination, context.user.id)
        await db.execute(
            delete(links).filter_by(**owner, file_id=file_id, location_id=location_id)
        )
        file = await advance_archive_version(db, owner, file, context.user.id)
        stage_file_activity(db, context, file, EventType.CUSTOMER_FILE_LOCATION_MOVED)
        return (await located_files(db, owner, [file]))[0]


@router.put(
    "/{customer_id}/files/{file_id}/locations/{location_id}",
    dependencies=[Depends(require_permission(CustomerPermission.MANAGE))],
)
@router.delete(
    "/{customer_id}/files/{file_id}/locations/{location_id}",
    dependencies=[Depends(require_permission(CustomerPermission.MANAGE))],
)
async def change_location(
    customer_id: UUID,
    branch_id: UUID,
    file_id: UUID,
    location_id: UUID,
    context: Reader,
    db: Database,
    request: Request,
    response: Response,
) -> LocatedFile:
    owner = scope(context, customer_id, branch_id)
    response.headers.update(PRIVATE)
    async with db.begin():
        await require_customer(db, owner, lock=True)
        adding = request.method == "PUT"
        await require_site(db, owner, location_id, adding=adding)
        file = await require_file(db, owner, file_id)
        if adding:
            changed = await add_link(db, owner, file_id, location_id, context.user.id)
        else:
            changed = await db.scalar(
                delete(links).filter_by(**owner, file_id=file_id, location_id=location_id).returning(links.c.file_id)
            )
        if changed:
            file = await advance_archive_version(db, owner, file, context.user.id)
            stage_file_activity(db, context, file, (
                EventType.CUSTOMER_FILE_LOCATION_LINKED if adding else EventType.CUSTOMER_FILE_LOCATION_UNLINKED
            ))
        return (await located_files(db, owner, [file]))[0]


class FileJob(BaseModel):
    id: UUID
    job_number: str
    linked: bool


class FileJobPage(BaseModel):
    customer_id: UUID
    branch_id: UUID
    file_id: UUID
    archived: bool
    archive_version: int
    page: int
    job_number: str
    job_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    items: list[FileJob]
    has_more: bool


@router.get("/{customer_id}/files/{file_id}/jobs")
async def file_jobs(
    customer_id: UUID, branch_id: UUID, file_id: UUID, context: Reader, db: Database,
    response: Response, page: Annotated[int, Query(ge=1, le=100000)] = 1,
    job_number: Annotated[str, Query(max_length=24)] = "",
    job_id: UUID | None = None,
) -> FileJobPage:
    """List explicit links or check one exact job number or ID before linking a saved file."""
    owner = scope(context, customer_id, branch_id)
    if not context.has_permission(JobPermission.READ):
        raise HTTPException(403, "Job access required.")
    number = job_number.strip().upper()
    if job_id is not None and (page != 1 or job_number):
        raise HTTPException(422, "Use a job ID alone on the first page.")
    if job_number and (page != 1 or not re.fullmatch(r"JOB-[0-9]{6,}", number)):
        raise HTTPException(422, "Enter an exact job number.")
    await require_customer(db, owner)
    file = await require_file(
        db, owner, file_id, include_archived=context.has_permission(CustomerPermission.MANAGE),
    )
    jobs = Job.__table__
    linked = select(1).select_from(job_links).filter_by(**owner, file_id=file_id).where(
        job_links.c.job_id == jobs.c.id
    ).exists()
    query = select(jobs.c.id, jobs.c.job_number, linked.label("linked")).where(
        *(jobs.c[key] == value for key, value in owner.items()),
    )
    if job_id is not None:
        query = query.where(jobs.c.id == job_id)
    elif number:
        query = query.where(jobs.c.job_number == number)
    if file.archived or (not number and job_id is None):
        query = query.where(linked)
    rows = (await db.execute(
        query.order_by(jobs.c.job_number.desc()).limit(PAGE + 1).offset((page - 1) * PAGE)
    )).mappings().all()
    response.headers.update(PRIVATE)
    return FileJobPage(
        customer_id=customer_id, branch_id=branch_id, file_id=file_id,
        archived=file.archived, archive_version=file.archive_version, page=page,
        job_number=number, job_id=job_id, items=[FileJob.model_validate(row) for row in rows[:PAGE]],
        has_more=len(rows) > PAGE,
    )


@router.put(
    "/{customer_id}/files/{file_id}/jobs/{job_id}",
    dependencies=[Depends(require_permission(CustomerPermission.MANAGE))],
)
@router.delete(
    "/{customer_id}/files/{file_id}/jobs/{job_id}",
    dependencies=[Depends(require_permission(CustomerPermission.MANAGE))],
)
async def change_job_link(
    customer_id: UUID, branch_id: UUID, file_id: UUID, job_id: UUID,
    context: Reader, db: Database, request: Request, response: Response,
) -> LocatedFile:
    owner = scope(context, customer_id, branch_id)
    response.headers.update(PRIVATE)
    async with db.begin():
        await require_customer(db, owner, lock=True)
        await require_job(db, context, owner, job_id, lock=True)
        file = await require_file(db, owner, file_id)
        if request.method == "PUT":
            changed = await add_job_link(db, owner, file_id, job_id, context.user.id)
        else:
            changed = await db.scalar(
                delete(job_links).filter_by(**owner, file_id=file_id, job_id=job_id).returning(job_links.c.file_id)
            )
        if changed:
            file = await advance_archive_version(db, owner, file, context.user.id)
            stage_file_activity(db, context, file, (
                EventType.CUSTOMER_FILE_JOB_LINKED if request.method == "PUT" else EventType.CUSTOMER_FILE_JOB_UNLINKED
            ))
        return (await located_files(db, owner, [file], job_id=job_id))[0]


@router.get("/{customer_id}/files", response_model_exclude_none=True)
async def list_files(
    customer_id: UUID,
    branch_id: UUID,
    context: Reader,
    db: Database,
    response: Response,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    filename: Annotated[str, Query(max_length=180)] = "",
    category: Literal["photos", "documents"] | None = None,
    location_id: UUID | None = None,
    file_id: UUID | None = None,
    without_location: bool = False,
    archived_only: bool = False,
    job_id: UUID | None = None,
    job_only: bool = False,
) -> FilePage:
    owner = scope(context, customer_id, branch_id)
    if archived_only and not context.has_permission(CustomerPermission.MANAGE):
        raise HTTPException(403, "Managing customer files is required.")
    await require_customer(db, owner)
    query = (
        file_metadata(owner).where(archived.is_(archived_only))
        .order_by(files.c.created_at.desc(), files.c.id.desc())
        .limit(PAGE + 1)
        .offset((page - 1) * PAGE)
    )
    if job_only and job_id is None:
        raise HTTPException(422, "Choose a job.")
    if job_id is not None:
        await require_job(db, context, owner, job_id)
        if job_only:
            query = query.where(files.c.id.in_(select(job_links.c.file_id).filter_by(**owner, job_id=job_id)))
    if file_id is not None:
        query = query.where(files.c.id == file_id)
    location_active = None
    if location_id is not None:
        location_active = await require_site(db, owner, location_id)
        query = query.where(
            files.c.id.in_(
                select(links.c.file_id).filter_by(**owner, location_id=location_id)
            )
        )
    if location_id is not None and without_location:
        raise HTTPException(422, "Choose a location or files without a location.")
    query = apply_file_filters(query, filename, category, without_location)
    rows = (await db.execute(query)).mappings().all()
    response.headers.update(PRIVATE)
    metadata = []
    for row in rows[:PAGE]:
        if usable_metadata(row):
            try:
                metadata.append(FileInfo.model_validate(row))
            except ValidationError:
                continue
    # The anti-join already established the link state at this read snapshot.
    items = (
        [LocatedFile(**item.model_dump(), location_ids=()) for item in metadata]
        if without_location and job_id is None else await located_files(db, owner, metadata, job_id=job_id)
    )
    return FilePage(
        items=items, has_more=len(rows) > PAGE, withheld=min(len(rows), PAGE) - len(items),
        job_id=job_id, job_only=job_only if job_id is not None else None,
        location_id=location_id, location_active=location_active,
    )


@router.post(
    "/{customer_id}/files",
    dependencies=[Depends(require_permission(CustomerPermission.MANAGE))],
)
async def upload_file(
    customer_id: UUID,
    branch_id: UUID,
    context: Reader,
    db: Database,
    request: Request,
    response: Response,
    x_file_name: Annotated[str, Header()],
    x_content_sha256: Annotated[str, Header()],
    location_id: UUID | None = None,
    job_id: UUID | None = None,
) -> LocatedFile:
    owner = scope(context, customer_id, branch_id)
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "Raw file required.")
    length = request.headers.get("content-length", "0")
    if not re.fullmatch("[0-9]{1,10}", length) or int(length) > LIMIT:
        raise HTTPException(413, "File exceeds 10 MiB.")
    body = bytearray()
    async for chunk in request.stream():
        if len(chunk) + len(body) > LIMIT:
            raise HTTPException(413, "File exceeds 10 MiB.")
        body.extend(chunk)
    data = bytes(body)
    digest = sha256(data).hexdigest()
    if digest != x_content_sha256:
        raise HTTPException(422, "Upload integrity check failed.")
    try:
        name = unquote(x_file_name, errors="strict")
    except UnicodeError:
        raise HTTPException(422, "Invalid filename.") from None
    media = kind(name, data)
    if not media:
        raise HTTPException(415, "Unsupported filename or file format.")
    response.headers.update(PRIVATE)
    async with db.begin():
        await require_customer(db, owner, lock=True)
        if job_id is not None:
            await require_job(db, context, owner, job_id, lock=True)
        if location_id is not None:
            await require_site(db, owner, location_id, adding=True)
        previous = (
            await db.execute(select(files).filter_by(**owner, sha256=digest))
        ).first()
        if previous is not None:
            original = verified(previous)
            item = await require_file(db, owner, original.id, include_archived=True)
            if item.archived:
                raise HTTPException(409, {"code": "FILE_ARCHIVED", "file_id": str(item.id)}, headers=PRIVATE)
        else:
            result = await db.execute(
                insert(files)
                .values(
                    **owner,
                    author_user_id=context.user.id,
                    filename=name,
                    media_type=media,
                    sha256=digest,
                    size_bytes=len(data),
                    content=data,
                )
                .returning(*files.c)
            )
            response.status_code = 201
            item = verified(result.one())
        site_added = location_id is not None and await add_link(db, owner, item.id, location_id, context.user.id)
        job_added = job_id is not None and await add_job_link(db, owner, item.id, job_id, context.user.id)
        if previous is not None and (site_added or job_added):
            item = await advance_archive_version(db, owner, item, context.user.id)
        if previous is None:
            stage_file_activity(db, context, item, EventType.CUSTOMER_FILE_UPLOADED)
        if site_added:
            stage_file_activity(db, context, item, EventType.CUSTOMER_FILE_LOCATION_LINKED)
        if job_added:
            stage_file_activity(db, context, item, EventType.CUSTOMER_FILE_JOB_LINKED)
        return (await located_files(db, owner, [item], job_id=job_id))[0]


@router.get("/{customer_id}/files/{file_id}", response_class=Response)
async def download_file(
    customer_id: UUID, branch_id: UUID, file_id: UUID, context: Reader, db: Database,
    job_id: UUID | None = None,
    location_id: Annotated[list[UUID] | None, Query()] = None,
    without_location: bool = False,
    expected_version: Annotated[int | None, Query(ge=0, le=2147483647)] = None,
) -> Response:
    owner = scope(context, customer_id, branch_id)
    if job_id is not None and not context.has_permission(JobPermission.READ):
        raise HTTPException(403, "Job access required.")
    if location_id is not None and (
        without_location or not location_id or len(set(location_id)) != len(location_id)
    ):
        raise HTTPException(422, "Choose distinct locations or files without a location.")
    await require_customer(db, owner)
    query = select(files).select_from(files.outerjoin(archives, archive_join)).where(
        *(files.c[key] == value for key, value in owner.items()),
        files.c.id == file_id, archived.is_(False),
        select(1).select_from(customers).where(
            customers.c.company_id == files.c.company_id,
            customers.c.id == files.c.customer_id, customers.c.archived_at.is_(None),
        ).exists(),
    )
    if expected_version is not None:
        query = query.where(func.coalesce(archives.c.version, 0) == expected_version)
    if job_id is not None:
        query = query.where(_matching_file_job(job_id).exists())
    if without_location:
        query = query.where(~has_location())
    elif location_id:
        # A search result may name several matching properties. Every displayed
        # link must still belong to the same customer when the bytes are read.
        matched = (
            select(func.count())
            .join_from(links, sites, (sites.c.id == links.c.location_id)
                       & (sites.c.customer_id == links.c.customer_id))
            .where(
                links.c.file_id == files.c.id, links.c.company_id == files.c.company_id,
                links.c.branch_id == files.c.branch_id, links.c.customer_id == files.c.customer_id,
                links.c.location_id.in_(location_id),
            ).correlate(files).scalar_subquery()
        )
        query = query.where(matched == len(location_id))
    row = (await db.execute(query)).first()
    if row is None:
        raise HTTPException(404, "File unavailable.")
    info = verified(row)
    return Response(
        row.content,
        media_type="application/octet-stream",
        headers={
            **PRIVATE,
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(info.filename, safe='')}",
            "X-Content-SHA256": info.sha256,
        },
    )
