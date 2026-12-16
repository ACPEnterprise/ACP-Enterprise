from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Annotated, cast
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.customer_migration.models import CustomerSourceIdentity
from app.database.session import get_database_session
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import (
    AdministrationPermission,
    CustomerPermission,
    EstimatePermission,
    InvoicePermission,
    PaymentPermission,
)
from app.platform.permissions.dependencies import require_permission
from app.qbo_source.evidence import ProtectedFilesystemEvidenceStore
from app.qbo_source.runtime import (
    get_production_oauth_runtime,
    get_sandbox_oauth_runtime,
)

from .hcp_customer_source_history import (
    HcpCustomerSourceHistoryError,
    project_customer_source_history,
    search_customer_source_history,
    verified_source_attachment,
)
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
    manifest_path = source_root / "acquisition-package-manifest.json"
    if not manifest_path.is_file():
        manifest_path = source_root / "current-source-manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    if not isinstance(manifest, Mapping):
        raise TypeError("historical source manifest is invalid")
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
    if not isinstance(expected_digest, str) or not isinstance(expected_size, int):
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
        "image/jpeg", "image/png", "image/gif", "image/webp", "application/pdf",
    }
    filename = str(item.get("file_name") or item.get("source_id") or "attachment")
    filename = filename.replace(chr(92), "/").split("/")[-1]
    filename = "".join(char for char in filename if char.isprintable()).strip(" .") or "attachment"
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
    identities = tuple(
        (
            await session.scalars(
                select(CustomerSourceIdentity).where(
                    CustomerSourceIdentity.company_id == context.company.id,
                    CustomerSourceIdentity.customer_id == customer_id,
                    CustomerSourceIdentity.branch_id == source_branch_id,
                    CustomerSourceIdentity.source_system.in_(
                        ("housecall_pro", "housecall_pro_source4")
                    ),
                )
            )
        ).all()
    )
    source4_ids = {
        identity.source_customer_id
        for identity in identities
        if identity.source_system == "housecall_pro_source4"
    }
    legacy_ids = {
        identity.source_customer_id
        for identity in identities
        if identity.source_system == "housecall_pro"
    }
    # A bridged Customer legitimately retains both its old numeric identity and
    # the current opaque provider identity.  Product history must use SOURCE.4;
    # the predecessor remains audit evidence and is never a second Customer.
    source_ids = source4_ids or legacy_ids
    if len(source_ids) != 1:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "Exact HCP Customer source identity is unavailable."},
            headers={"Cache-Control": "private, no-store"},
        )
    try:
        result = project_customer_source_history(
            source_root,
            source_customer_id=next(iter(source_ids)),
            expected_company_id=str(context.company.id),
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
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


@router.get("/source-history/customers", name="hcp-historical-customer-search")
async def hcp_historical_customer_search(
    context: CustomerRead,
    session: DatabaseSession,
    query: str = "",
    limit: int = 20,
    offset: int = 0,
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
        result = search_customer_source_history(
            source_root,
            query=query,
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
    items = cast(list[dict[str, object]], result["items"])
    if items:
        source_ids = [str(item["source_customer_id"]) for item in items]
        identities = (
            await session.execute(
                select(
                    CustomerSourceIdentity.source_system,
                    CustomerSourceIdentity.source_customer_id,
                    CustomerSourceIdentity.customer_id,
                ).where(
                    CustomerSourceIdentity.company_id == context.company.id,
                    CustomerSourceIdentity.branch_id == source_branch_id,
                    CustomerSourceIdentity.source_customer_id.in_(source_ids),
                    CustomerSourceIdentity.source_system.in_(
                        ("housecall_pro_source4", "housecall_pro")
                    ),
                )
            )
        ).all()
        native_by_source: dict[str, str] = {}
        for source_system, source_id, customer_id in identities:
            # SOURCE.4 is the authoritative successor identity when both
            # predecessor and successor bindings are retained.
            if (
                source_id not in native_by_source
                or source_system == "housecall_pro_source4"
            ):
                native_by_source[source_id] = str(customer_id)
        for item in items:
            item["native_customer_id"] = native_by_source.get(
                str(item["source_customer_id"])
            )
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
        result = project_customer_source_history(
            source_root,
            source_customer_id=source_customer_id,
            expected_company_id=str(context.company.id),
            attachment_root=(
                Path(settings.hcp_historical_attachment_root)
                if settings.hcp_historical_attachment_root
                else None
            ),
        )
    except (OSError, ValueError, HcpCustomerSourceHistoryError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})


@router.get(
    "/source-history/attachments/{attachment_id}",
    name="hcp-source-history-attachment",
)
async def hcp_source_history_attachment(
    attachment_id: str,
    context: CustomerRead,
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
        _history_source_branch(source_root, context)
    except (OSError, ValueError, TypeError, PermissionError) as error:
        return _history_scope_response(error)
    custody = Path(settings.hcp_historical_attachment_root).resolve()
    try:
        verified = verified_source_attachment(
            source_root,
            custody,
            attachment_id=attachment_id,
            expected_company_id=str(context.company.id),
        )
        if verified is None:
            return _history_unavailable()
        item, body = verified
    except (HcpCustomerSourceHistoryError, OSError, ValueError, TypeError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
    response = _immutable_attachment_response(item, body)
    return response if response is not None else _history_unavailable()
