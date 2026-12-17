from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.customer_migration.models import CustomerSourceIdentity
from app.database.session import get_database_session
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import (
    AccountingPermission,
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
)
from .hcp_qbo_financial_reconciliation import build_reconciliation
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
ReconciliationRead = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.RECONCILE)),
]
DatabaseSession = Annotated[AsyncSession, Depends(get_database_session)]


def _history_unavailable(status_code: int = status.HTTP_404_NOT_FOUND) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"detail": "Historical source evidence is not available."},
        headers={"Cache-Control": "private, no-store"},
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
    "/source-history/financial-reconciliation",
    name="hcp-qbo-financial-reconciliation",
)
async def hcp_qbo_financial_reconciliation(
    context: ReconciliationRead,
) -> JSONResponse:
    """Read the exact HCP/QBO exception seam without admitting Accounting facts."""
    if (
        not settings.hcp_source4_evidence_root
        or not settings.qbo_manual_archive_root
        or settings.hcp_source4_provider_company_id is None
        or (
            settings.qbo_production_acp_company_id is not None
            and settings.qbo_production_acp_company_id != context.company.id
        )
    ):
        return _history_unavailable()
    try:
        result = build_reconciliation(
            hcp_package_root=Path(settings.hcp_source4_evidence_root),
            qbo_register_path=(
                Path(settings.qbo_manual_archive_root) / "reconciliation-register.json"
            ),
            expected_company_id=str(settings.hcp_source4_provider_company_id),
        )
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return _history_unavailable(status.HTTP_503_SERVICE_UNAVAILABLE)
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
    identities = tuple(
        (
            await session.scalars(
                select(CustomerSourceIdentity).where(
                    CustomerSourceIdentity.company_id == context.company.id,
                    CustomerSourceIdentity.customer_id == customer_id,
                    CustomerSourceIdentity.branch_id.in_(context.authorized_branch_ids),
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
            Path(settings.hcp_source4_evidence_root),
            source_customer_id=next(iter(source_ids)),
        )
    except (OSError, ValueError, HcpCustomerSourceHistoryError):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "Historical source evidence is unavailable."},
            headers={"Cache-Control": "private, no-store"},
        )
    return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})
