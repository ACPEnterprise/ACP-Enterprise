from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.database.session import AsyncSessionFactory
from app.operational_migration.hcp_qbo_invoice_crosswalk import (
    load_immutable_receipt as load_invoice_crosswalk_receipt,
)
from app.payroll.permissions import PayrollPermission
from app.platform.auth.errors import RateLimitExceededError, RateLimitUnavailableError
from app.platform.auth.rate_limit import AuthenticationRateLimiter
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import (
    AccountingPermission,
    AdministrationPermission,
)
from app.platform.permissions.dependencies import require_permission

from .accounting_evidence_projection import (
    Basis,
    QboEvidenceProjectionError,
    project_latest_qbo_workspace,
    unavailable_qbo_workspace,
)
from .admission_authority import (
    QboAdmissionAuthority,
    QboAdmissionAuthorityError,
    load_qbo_admission_authority,
)
from .admission_run_ledger import (
    AdmissionRunHandle,
    QboAdmissionRunLedgerError,
    qbo_admission_run_ledger,
)
from .application_models import (
    QboNativeApplicationRecord,
    QboNativeReviewDecision,
    QboNativeReviewItem,
)
from .bill_admission import QboBillAdmissionError, qbo_bill_admission_service
from .bounded_evidence import (
    BoundedEvidenceError,
    latest_bounded_evidence,
    load_bounded_envelopes,
)
from .callback import CALLBACK_PATH
from .chart_admission import QboChartAdmissionError, qbo_chart_admission_service
from .historical_archive import (
    HistoricalKind,
    HistoricalReport,
    historical_archive_catalog,
    historical_payroll_records,
    historical_report,
    search_historical_archive,
)
from .historical_invoice_admission import (
    QboHistoricalInvoiceAdmissionError,
    qbo_historical_invoice_admission_service,
)
from .intuit import IntuitAuthenticationError, IntuitError, IntuitProtocolError
from .linked_payment_admission import (
    QboHistoricalLinkedPaymentAdmissionError,
    load_linked_payment_binding_receipt,
    qbo_historical_linked_payment_admission_service,
)
from .manual_archive import (
    manual_archive_available,
    manual_archive_readiness,
    project_manual_aged_receivables,
    project_manual_profit_and_loss,
)
from .native_application import (
    FamilyDispositionCount,
    QboApplicationError,
    ReviewDecisionCommand,
    qbo_native_application_service,
    review_action_authority,
)
from .production import (
    ProductionAgedReceivablesRequest,
    ProductionProfitAndLossRequest,
    read_production_aged_receivables,
    read_production_profit_and_loss,
)
from .runtime import (
    SandboxRuntimeError,
    get_production_oauth_runtime,
    get_sandbox_oauth_runtime,
)
from .secrets import SandboxSecretStoreError
from .source_report import project_aged_receivables, project_profit_and_loss
from .transaction_family_readiness import (
    load_transaction_family_readiness,
)
from .unapplied_receipt_admission import (
    QboUnappliedReceiptAdmissionError,
    qbo_unapplied_receipt_admission_service,
)
from .vendor_admission import QboVendorAdmissionError, qbo_vendor_admission_service
from .vendor_credit_admission import (
    QboVendorCreditAdmissionError,
    qbo_vendor_credit_admission_service,
)

router = APIRouter(tags=["QBO Sandbox OAuth"])
_rate_limiter = AuthenticationRateLimiter()
_Administer = Annotated[
    AuthorizationContext,
    Depends(require_permission(AdministrationPermission.COMPANY_ADMINISTER)),
]
_ReportRead = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.REPORT_READ)),
]
_Reconcile = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.RECONCILE)),
]
_PayrollReportRead = Annotated[
    AuthorizationContext,
    Depends(require_permission(PayrollPermission.REPORTING_READ)),
]


def get_qbo_application_session_factory() -> async_sessionmaker[AsyncSession]:
    return AsyncSessionFactory


_ApplicationFactory = Annotated[
    async_sessionmaker[AsyncSession], Depends(get_qbo_application_session_factory)
]

AUTHORIZE_PATH = "/api/v1/integrations/qbo/oauth/authorize"
CONNECTION_PATH = "/api/v1/integrations/qbo/connection"
DISCONNECT_PATH = "/api/v1/integrations/qbo/oauth/disconnect"
_CALLBACK_URI = (
    "https://preview.allcountyhomeservices.com/api/v1/integrations/qbo/oauth/callback"
)
PRODUCTION_AUTHORIZE_PATH = "/api/v1/integrations/qbo/production/oauth/authorize"
PRODUCTION_CONNECTION_PATH = "/api/v1/integrations/qbo/production/connection"
PRODUCTION_CALLBACK_PATH = "/api/v1/integrations/qbo/production/oauth/callback"
ACCOUNTING_EVIDENCE_PATH = "/api/v1/accounting/source-evidence/qbo"
PROFIT_AND_LOSS_PATH = "/api/v1/accounting/source-evidence/qbo/reports/profit-and-loss"
AGED_RECEIVABLES_PATH = (
    "/api/v1/accounting/source-evidence/qbo/reports/aged-receivables"
)
NATIVE_APPLICATION_PATH = "/api/v1/accounting/source-evidence/qbo/native-application"
NATIVE_APPLICATION_RECORDS_PATH = f"{NATIVE_APPLICATION_PATH}/records"
NATIVE_REVIEW_PATH = f"{NATIVE_APPLICATION_PATH}/review-queue"
HISTORICAL_INVOICE_ADMISSION_PATH = (
    f"{NATIVE_APPLICATION_PATH}/historical-invoice-evidence"
)
HISTORICAL_LINKED_PAYMENT_ADMISSION_PATH = (
    f"{NATIVE_APPLICATION_PATH}/historical-linked-payment-evidence"
)
HISTORICAL_CATALOG_PATH = f"{ACCOUNTING_EVIDENCE_PATH}/historical/catalog"
HISTORICAL_RECORDS_PATH = f"{ACCOUNTING_EVIDENCE_PATH}/historical/records"
HISTORICAL_PAYROLL_PATH = f"{ACCOUNTING_EVIDENCE_PATH}/historical/payroll"
HISTORICAL_REPORT_PATH = f"{ACCOUNTING_EVIDENCE_PATH}/historical/reports/{{report}}"


class QboReviewDecisionRequest(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    reason: str = Field(min_length=4, max_length=1000)
    target_native_id: UUID | None = None
    evidence_reference: str | None = Field(default=None, max_length=240)
    supersedes_decision_id: UUID | None = None


class QboNativeApplicationRequest(BaseModel):
    source_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bounded_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    family_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    accountant_register_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    accountant_register_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    reconciliation_register_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    archive_controls_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    population_authority_version: str = Field(min_length=3, max_length=120)
    population_authority_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    population_authority_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    package_receipt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class QboHistoricalInvoiceAdmissionRequest(BaseModel):
    source_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bounded_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    family_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    crosswalk_receipt_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    crosswalk_receipt_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class QboHistoricalLinkedPaymentAdmissionRequest(BaseModel):
    source_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bounded_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    family_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    invoice_crosswalk_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    invoice_crosswalk_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    payment_binding_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    payment_binding_receipt_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def _phase_counts(payload: Mapping[str, object]) -> dict[str, int]:
    return {
        key: value
        for key, value in payload.items()
        if isinstance(value, int) and not isinstance(value, bool)
    }


async def _execute_admission_phase(
    *,
    factory: async_sessionmaker[AsyncSession],
    authorization: AuthorizationContext,
    run: AdmissionRunHandle,
    phase_name: str,
    operation: Callable[[], Awaitable[Any]],
    encode: Callable[[Any], dict[str, object]],
) -> dict[str, object]:
    """Checkpoint one independently committing phase and safely resume replay."""
    decision = await qbo_admission_run_ledger.begin_phase(
        factory,
        context=authorization,
        run=run,
        phase_name=phase_name,
    )
    if not decision.execute:
        if decision.result_payload is None:
            raise QboAdmissionRunLedgerError("completed_phase_payload_is_missing")
        return decision.result_payload
    try:
        result = await operation()
        payload = encode(result)
        await qbo_admission_run_ledger.complete_phase(
            factory,
            context=authorization,
            run=run,
            decision=decision,
            result_counts=_phase_counts(payload),
            result_payload=payload,
        )
        return payload
    except Exception as exc:
        await qbo_admission_run_ledger.fail_phase(
            factory,
            context=authorization,
            run=run,
            decision=decision,
            reason_code=type(exc).__name__,
        )
        raise


_PRODUCTION_CALLBACK_URI = (
    "https://beta.twelve-hats.com/api/v1/integrations/qbo/production/oauth/callback"
)

_SAFE_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
}


def _manual_archive_authorized(authorization: AuthorizationContext) -> bool:
    if not settings.qbo_manual_archive_root:
        return False
    if (
        settings.qbo_production_acp_company_id
        and settings.qbo_production_acp_company_id == authorization.company.id
    ):
        return True
    return bool(
        settings.qbo_manual_archive_company_code
        and authorization.company.code == settings.qbo_manual_archive_company_code
    )


def _family_count_response(item: FamilyDispositionCount) -> dict[str, object]:
    return {
        "source_family": item.source_family,
        "total_source": item.total,
        "applied": item.applied,
        "bound": item.bound,
        "quarantined": item.quarantined,
        "provider_unavailable": item.provider_unavailable,
        "unsupported": item.unsupported,
        "rejected": item.rejected,
        "unexplained": item.unexplained,
        "safe_majority_applied_percentage": item.safe_majority_applied_percentage,
    }


def _admission_authority(
    source_manifest_sha256: str, bounded_snapshot_sha256: str
) -> QboAdmissionAuthority:
    if (
        not settings.qbo_accounting_admission_root
        or not settings.qbo_accounting_admission_receipt_sha256
    ):
        raise QboAdmissionAuthorityError("admission_package_not_configured")
    return load_qbo_admission_authority(
        Path(settings.qbo_accounting_admission_root),
        expected_receipt_sha256=settings.qbo_accounting_admission_receipt_sha256,
        expected_source_manifest_sha256=source_manifest_sha256,
        expected_bounded_snapshot_sha256=bounded_snapshot_sha256,
    )


def _transaction_family_readiness_summary(
    source_readiness: Mapping[str, object],
) -> dict[str, object]:
    """Return secret-free readiness; absence is an explicit HOLD."""

    manifest = source_readiness.get("source_manifest_sha256")
    bounded = source_readiness.get("bounded_snapshot_sha256")
    if (
        not isinstance(manifest, str)
        or not isinstance(bounded, str)
        or not settings.qbo_accounting_admission_root
    ):
        return {
            "state": "HOLD_OR_PARTIAL_READINESS",
            "reason": "Exact transaction-family evidence manifest is unavailable.",
            "families": [],
            "native_financial_mutation_authority": "none",
        }
    try:
        authority = _admission_authority(manifest, bounded)
        path = Path(settings.qbo_accounting_admission_root) / (
            "transaction-family-evidence-manifest.json"
        )
        register = load_transaction_family_readiness(path, authority=authority)
    except (OSError, ValueError):
        return {
            "state": "HOLD_OR_PARTIAL_READINESS",
            "reason": "Exact transaction-family readiness evidence is unavailable or invalid.",
            "families": [],
            "native_financial_mutation_authority": "none",
        }
    return {
        "state": register["state"],
        "reason": None,
        "readiness_digest": register["readiness_digest"],
        "families": register["families"],
        "native_financial_mutation_authority": "none",
    }


def _sealed_evidence_readiness(
    authorization: AuthorizationContext,
) -> dict[str, object]:
    if (
        not settings.qbo_production_acp_company_id
        or settings.qbo_production_acp_company_id != authorization.company.id
        or not settings.qbo_production_evidence_root
    ):
        return {
            "available": False,
            "reason": "Production source custody is not configured for this Company.",
        }
    try:
        packet = latest_bounded_evidence(Path(settings.qbo_production_evidence_root))
        if packet is None:
            if settings.qbo_manual_archive_root and manual_archive_available(
                Path(settings.qbo_manual_archive_root)
            ):
                return manual_archive_readiness(
                    root=Path(settings.qbo_manual_archive_root)
                )
            return {
                "available": False,
                "reason": "No complete sealed QuickBooks acquisition is available.",
            }
        envelopes = load_bounded_envelopes(packet)
        families = Counter(
            envelope.native_entity_type.lower() for _, envelope in envelopes
        )
        try:
            authority = _admission_authority(
                packet.manifest_sha256,
                str(packet.manifest["bounded_snapshot_sha256"]),
            )
            if authority.source_record_count != len(envelopes):
                raise QboAdmissionAuthorityError("bounded_source_record_count_mismatch")
            admission: dict[str, object] = {
                "native_admission_ready": True,
                "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
                "admission_plan_sha256": authority.admission_plan_sha256,
                "admission_plan_digest": authority.admission_plan_digest,
                "family_plan_digest": authority.family_plan_digest,
                "accountant_register_sha256": authority.accountant_register_sha256,
                "accountant_register_digest": authority.accountant_register_digest,
                "reconciliation_register_sha256": (
                    authority.reconciliation_register_sha256
                ),
                "archive_controls_sha256": authority.archive_controls_sha256,
                "population_authority_version": (
                    authority.population_authority_version
                ),
                "population_authority_digest": authority.population_authority_digest,
                "population_authority_sha256": authority.population_authority_sha256,
                "package_receipt_sha256": authority.package_receipt_sha256,
                "admission_reason": None,
            }
        except (OSError, ValueError):
            admission = {
                "native_admission_ready": False,
                "admission_reason": (
                    "The exact protected accounting admission package is not "
                    "configured or failed digest validation."
                ),
            }
        return {
            "available": True,
            "reason": None,
            "source_run_id": packet.manifest.get("run_id"),
            "source_manifest_sha256": packet.manifest_sha256,
            "acquired_at": packet.manifest.get("ended_at"),
            "total_source_records": len(envelopes),
            "source_families": [
                {"source_family": family, "total_source": total}
                for family, total in sorted(families.items())
            ],
            "evidence_mode": "bounded_api_envelopes",
            **admission,
        }
    except (KeyError, OSError, ValueError, BoundedEvidenceError):
        if settings.qbo_manual_archive_root and manual_archive_available(
            Path(settings.qbo_manual_archive_root)
        ):
            return manual_archive_readiness(root=Path(settings.qbo_manual_archive_root))
        return {
            "available": False,
            "reason": "Sealed QuickBooks evidence failed custody or digest validation.",
        }


@router.post(NATIVE_APPLICATION_PATH, name="qbo-native-clean-majority-application")
async def apply_qbo_native_clean_majority(
    command: QboNativeApplicationRequest,
    authorization: _Reconcile,
    factory: _ApplicationFactory,
) -> JSONResponse:
    """Apply sealed QBO evidence only; never call or mutate QuickBooks."""
    if (
        not settings.qbo_production_acp_company_id
        or settings.qbo_production_acp_company_id != authorization.company.id
        or not settings.qbo_production_evidence_root
    ):
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "Sealed QBO Production evidence is unavailable."},
            headers={"Cache-Control": "private, no-store"},
        )
    try:
        packet = latest_bounded_evidence(Path(settings.qbo_production_evidence_root))
        if packet is None:
            raise BoundedEvidenceError("bounded_source_unavailable")
        authority = _admission_authority(
            packet.manifest_sha256,
            str(packet.manifest["bounded_snapshot_sha256"]),
        )
        if command != QboNativeApplicationRequest(
            source_manifest_sha256=authority.source_manifest_sha256,
            bounded_snapshot_sha256=authority.bounded_snapshot_sha256,
            admission_plan_sha256=authority.admission_plan_sha256,
            admission_plan_digest=authority.admission_plan_digest,
            family_plan_digest=authority.family_plan_digest,
            accountant_register_sha256=authority.accountant_register_sha256,
            accountant_register_digest=authority.accountant_register_digest,
            reconciliation_register_sha256=(authority.reconciliation_register_sha256),
            archive_controls_sha256=authority.archive_controls_sha256,
            population_authority_version=authority.population_authority_version,
            population_authority_digest=authority.population_authority_digest,
            population_authority_sha256=authority.population_authority_sha256,
            package_receipt_sha256=authority.package_receipt_sha256,
        ):
            raise QboAdmissionAuthorityError("admission_command_digest_mismatch")
        envelopes = load_bounded_envelopes(packet)
        if authority.source_record_count != len(envelopes):
            raise QboAdmissionAuthorityError("bounded_source_record_count_mismatch")
        catalog_dispositions = packet.manifest.get("catalog_dispositions", [])
        if not isinstance(catalog_dispositions, list):
            raise BoundedEvidenceError("bounded_catalog_dispositions_invalid")
        acquired_at = datetime.fromisoformat(str(packet.manifest["ended_at"]))
        run = await qbo_admission_run_ledger.prepare(
            factory,
            context=authorization,
            source_run_id=str(packet.manifest.get("run_id") or packet.manifest_sha256),
            authority_digests=command.model_dump(),
        )

        async def record_provider_unavailable() -> dict[str, object]:
            recorded = 0
            for disposition in catalog_dispositions:
                if not isinstance(disposition, Mapping):
                    raise BoundedEvidenceError("bounded_catalog_dispositions_invalid")
                state = str(disposition.get("disposition", ""))
                family = str(disposition.get("entity_kind", ""))
                if "UNAVAILABLE" not in state or not family:
                    continue
                encoded = json.dumps(
                    dict(disposition), sort_keys=True, separators=(",", ":")
                ).encode()
                await qbo_native_application_service.record_provider_unavailable(
                    factory,
                    context=authorization,
                    realm_id=str(packet.bounded_manifest["realm_id"]),
                    source_family=family,
                    reason_code="provider_family_unavailable",
                    explanation=(
                        "QuickBooks did not provide this source family in the sealed "
                        "bounded acquisition."
                    ),
                    evidence_digest=hashlib.sha256(encoded).hexdigest(),
                    acquired_at=acquired_at,
                )
                recorded += 1
            return {"processed": len(catalog_dispositions), "recorded": recorded}

        provider_payload = await _execute_admission_phase(
            factory=factory,
            authorization=authorization,
            run=run,
            phase_name="provider_unavailable",
            operation=record_provider_unavailable,
            encode=lambda value: value,
        )
        chart_payload = await _execute_admission_phase(
            factory=factory,
            authorization=authorization,
            run=run,
            phase_name="chart_admission",
            operation=lambda: qbo_chart_admission_service.admit(
                factory,
                context=authorization,
                authority=authority,
                envelopes=envelopes,
            ),
            encode=lambda value: {
                "authorized": value.authorized,
                "processed": value.processed,
                "created": value.created,
                "replayed": value.replayed,
                "held": value.held,
                "chart_id": str(value.chart_id) if value.chart_id else None,
                "authority_digest": value.authority_digest,
                "opening_balance_authority": "none",
                "control_assignment_authority": "none",
            },
        )
        vendor_payload = await _execute_admission_phase(
            factory=factory,
            authorization=authorization,
            run=run,
            phase_name="vendor_admission",
            operation=lambda: qbo_vendor_admission_service.admit(
                factory, context=authorization, authority=authority, envelopes=envelopes
            ),
            encode=lambda value: {
                "authorized": value.authorized,
                "processed": value.processed,
                "created": value.created,
                "replayed": value.replayed,
                "held": value.held,
                "authority_digest": value.authority_digest,
                "bill_authority": "none",
                "posting_authority": "none",
                "payment_authority": "none",
            },
        )
        bill_payload = await _execute_admission_phase(
            factory=factory,
            authorization=authorization,
            run=run,
            phase_name="bill_admission",
            operation=lambda: qbo_bill_admission_service.admit(
                factory, context=authorization, authority=authority, envelopes=envelopes
            ),
            encode=lambda value: {
                "authorized": value.authorized,
                "processed": value.processed,
                "created": value.created,
                "replayed": value.replayed,
                "held": value.held,
                "authority_digest": value.authority_digest,
                "posting_authority": "none",
                "payment_authority": "none",
            },
        )
        vendor_credit_payload = await _execute_admission_phase(
            factory=factory,
            authorization=authorization,
            run=run,
            phase_name="vendor_credit_admission",
            operation=lambda: qbo_vendor_credit_admission_service.admit(
                factory, context=authorization, authority=authority, envelopes=envelopes
            ),
            encode=lambda value: {
                "authorized": value.authorized,
                "processed": value.processed,
                "created": value.created,
                "replayed": value.replayed,
                "held": value.held,
                "authority_digest": value.authority_digest,
                "application_authority": "none",
                "posting_authority": "none",
                "payment_authority": "none",
            },
        )
        unapplied_receipt_payload = await _execute_admission_phase(
            factory=factory,
            authorization=authorization,
            run=run,
            phase_name="unapplied_receipt_admission",
            operation=lambda: qbo_unapplied_receipt_admission_service.admit(
                factory, context=authorization, authority=authority, envelopes=envelopes
            ),
            encode=lambda value: {
                "authorized": value.authorized,
                "processed": value.processed,
                "created": value.created,
                "replayed": value.replayed,
                "held": value.held,
                "authority_digest": value.authority_digest,
                "invoice_application_authority": "none",
                "ar_mutation_authority": "none",
                "posting_authority": "none",
                "cash_mutation_authority": "none",
            },
        )
        result_payload = await _execute_admission_phase(
            factory=factory,
            authorization=authorization,
            run=run,
            phase_name="clean_majority_disposition",
            operation=lambda: qbo_native_application_service.apply_clean_majority(
                factory, context=authorization, envelopes=envelopes
            ),
            encode=lambda value: {
                "processed": value.processed,
                "created": value.created,
                "replayed": value.replayed,
                "families": [
                    _family_count_response(item) for item in value.family_counts
                ],
            },
        )
        completion_digest = await qbo_admission_run_ledger.finalize(
            factory, context=authorization, run=run
        )
    except (
        KeyError,
        OSError,
        ValueError,
        BoundedEvidenceError,
        QboApplicationError,
        QboBillAdmissionError,
        QboChartAdmissionError,
        QboVendorAdmissionError,
        QboVendorCreditAdmissionError,
        QboUnappliedReceiptAdmissionError,
        QboAdmissionRunLedgerError,
    ):
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "Sealed QBO evidence could not be applied safely."},
            headers={"Cache-Control": "private, no-store"},
        )
    return JSONResponse(
        content={
            "classification": "QBO_NATIVE_CLEAN_MAJORITY_PROCESSED",
            "source_run_id": packet.manifest.get("run_id"),
            "source_manifest_sha256": packet.manifest_sha256,
            "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
            "admission_plan_sha256": authority.admission_plan_sha256,
            "admission_plan_digest": authority.admission_plan_digest,
            "family_plan_digest": authority.family_plan_digest,
            "accountant_register_sha256": authority.accountant_register_sha256,
            "accountant_register_digest": authority.accountant_register_digest,
            "reconciliation_register_sha256": (
                authority.reconciliation_register_sha256
            ),
            "archive_controls_sha256": authority.archive_controls_sha256,
            "population_authority_version": authority.population_authority_version,
            "population_authority_digest": authority.population_authority_digest,
            "population_authority_sha256": authority.population_authority_sha256,
            "package_receipt_sha256": authority.package_receipt_sha256,
            "processed": result_payload["processed"],
            "created": result_payload["created"],
            "replayed": result_payload["replayed"],
            "families": result_payload["families"],
            "provider_unavailable_admission": provider_payload,
            "chart_admission": chart_payload,
            "vendor_admission": vendor_payload,
            "bill_admission": bill_payload,
            "vendor_credit_admission": vendor_credit_payload,
            "unapplied_receipt_admission": unapplied_receipt_payload,
            "admission_run": {
                "id": str(run.id),
                "branch_id": str(run.branch_id),
                "package_digest": run.package_digest,
                "completion_receipt_digest": completion_digest,
                "phase_graph_version": 1,
                "state": "DISPOSITION_PACKAGE_READY",
                "native_migration_state": "REVIEW_REQUIRED",
                "independent_phase_commits": True,
                "rollback_performed": False,
            },
            "qbo_write_performed": False,
            "accounting_posting_performed": False,
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.post(
    HISTORICAL_INVOICE_ADMISSION_PATH,
    name="qbo-historical-invoice-evidence-admission",
)
async def admit_qbo_historical_invoice_evidence(
    command: QboHistoricalInvoiceAdmissionRequest,
    authorization: _Reconcile,
    factory: _ApplicationFactory,
) -> JSONResponse:
    """Bind exact QBO evidence to existing native Invoices without mutation."""

    if (
        not settings.qbo_production_acp_company_id
        or settings.qbo_production_acp_company_id != authorization.company.id
        or not settings.qbo_production_evidence_root
        or not settings.qbo_accounting_admission_root
        or not settings.qbo_historical_invoice_crosswalk_receipt_sha256
        or command.crosswalk_receipt_file_sha256
        != settings.qbo_historical_invoice_crosswalk_receipt_sha256
    ):
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "Sealed historical Invoice admission evidence is unavailable."
            },
            headers={"Cache-Control": "private, no-store"},
        )
    try:
        packet = latest_bounded_evidence(Path(settings.qbo_production_evidence_root))
        if packet is None:
            raise BoundedEvidenceError("bounded_source_unavailable")
        authority = _admission_authority(
            packet.manifest_sha256,
            str(packet.manifest["bounded_snapshot_sha256"]),
        )
        if command != QboHistoricalInvoiceAdmissionRequest(
            source_manifest_sha256=authority.source_manifest_sha256,
            bounded_snapshot_sha256=authority.bounded_snapshot_sha256,
            admission_plan_sha256=authority.admission_plan_sha256,
            admission_plan_digest=authority.admission_plan_digest,
            family_plan_digest=authority.family_plan_digest,
            crosswalk_receipt_file_sha256=(
                settings.qbo_historical_invoice_crosswalk_receipt_sha256
            ),
            crosswalk_receipt_digest=command.crosswalk_receipt_digest,
        ):
            raise QboAdmissionAuthorityError(
                "historical_invoice_admission_command_digest_mismatch"
            )
        crosswalk = load_invoice_crosswalk_receipt(
            Path(settings.qbo_accounting_admission_root)
            / "invoice-crosswalk-receipt.json",
            expected_sha256=command.crosswalk_receipt_file_sha256,
        )
        if crosswalk.digest != command.crosswalk_receipt_digest:
            raise QboAdmissionAuthorityError(
                "historical_invoice_crosswalk_receipt_digest_mismatch"
            )
        result = await qbo_historical_invoice_admission_service.admit(
            factory,
            context=authorization,
            authority=authority,
            envelopes=load_bounded_envelopes(packet),
            crosswalk=crosswalk,
        )
        if not result.authorized:
            raise QboAdmissionAuthorityError(
                "historical_invoice_family_is_not_explicitly_authorized"
            )
    except (
        KeyError,
        OSError,
        ValueError,
        BoundedEvidenceError,
        QboAdmissionAuthorityError,
        QboHistoricalInvoiceAdmissionError,
    ):
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "Historical Invoice evidence could not be admitted safely."},
            headers={"Cache-Control": "private, no-store"},
        )
    return JSONResponse(
        content={
            "classification": "QBO_HISTORICAL_INVOICE_EVIDENCE_PROCESSED",
            "source_manifest_sha256": authority.source_manifest_sha256,
            "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
            "admission_plan_sha256": authority.admission_plan_sha256,
            "family_plan_digest": authority.family_plan_digest,
            "crosswalk_receipt_file_sha256": (
                command.crosswalk_receipt_file_sha256
            ),
            "crosswalk_receipt_digest": command.crosswalk_receipt_digest,
            "processed": result.processed,
            "created": result.created,
            "replayed": result.replayed,
            "held": result.held,
            "authority_digest": result.authority_digest,
            "native_invoice_mutation_performed": False,
            "ar_mutation_performed": False,
            "accounting_posting_performed": False,
            "notification_sent": False,
            "qbo_write_performed": False,
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.post(
    HISTORICAL_LINKED_PAYMENT_ADMISSION_PATH,
    name="qbo-historical-linked-payment-evidence-admission",
)
async def admit_qbo_historical_linked_payment_evidence(
    command: QboHistoricalLinkedPaymentAdmissionRequest,
    authorization: _Reconcile,
    factory: _ApplicationFactory,
) -> JSONResponse:
    """Bind exact linked-payment evidence without applying money or AR facts."""

    if (
        not settings.qbo_production_acp_company_id
        or settings.qbo_production_acp_company_id != authorization.company.id
        or not settings.qbo_production_evidence_root
        or not settings.qbo_accounting_admission_root
        or not settings.qbo_historical_invoice_crosswalk_receipt_sha256
        or not settings.qbo_historical_linked_payment_receipt_sha256
        or command.invoice_crosswalk_file_sha256
        != settings.qbo_historical_invoice_crosswalk_receipt_sha256
        or command.payment_binding_file_sha256
        != settings.qbo_historical_linked_payment_receipt_sha256
    ):
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "Sealed historical linked-payment evidence is unavailable."
            },
            headers={"Cache-Control": "private, no-store"},
        )
    try:
        packet = latest_bounded_evidence(Path(settings.qbo_production_evidence_root))
        if packet is None:
            raise BoundedEvidenceError("bounded_source_unavailable")
        authority = _admission_authority(
            packet.manifest_sha256,
            str(packet.manifest["bounded_snapshot_sha256"]),
        )
        if command != QboHistoricalLinkedPaymentAdmissionRequest(
            source_manifest_sha256=authority.source_manifest_sha256,
            bounded_snapshot_sha256=authority.bounded_snapshot_sha256,
            admission_plan_sha256=authority.admission_plan_sha256,
            admission_plan_digest=authority.admission_plan_digest,
            family_plan_digest=authority.family_plan_digest,
            invoice_crosswalk_file_sha256=(
                settings.qbo_historical_invoice_crosswalk_receipt_sha256
            ),
            invoice_crosswalk_digest=command.invoice_crosswalk_digest,
            payment_binding_file_sha256=(
                settings.qbo_historical_linked_payment_receipt_sha256
            ),
            payment_binding_receipt_digest=command.payment_binding_receipt_digest,
        ):
            raise QboAdmissionAuthorityError(
                "historical_linked_payment_command_digest_mismatch"
            )
        invoice_crosswalk = load_invoice_crosswalk_receipt(
            Path(settings.qbo_accounting_admission_root)
            / "invoice-crosswalk-receipt.json",
            expected_sha256=command.invoice_crosswalk_file_sha256,
        )
        binding_receipt = load_linked_payment_binding_receipt(
            Path(settings.qbo_accounting_admission_root)
            / "linked-payment-binding-receipt.json",
            expected_sha256=command.payment_binding_file_sha256,
        )
        if (
            invoice_crosswalk.digest != command.invoice_crosswalk_digest
            or binding_receipt.digest != command.payment_binding_receipt_digest
        ):
            raise QboAdmissionAuthorityError(
                "historical_linked_payment_receipt_digest_mismatch"
            )
        result = await qbo_historical_linked_payment_admission_service.admit(
            factory,
            context=authorization,
            authority=authority,
            envelopes=load_bounded_envelopes(packet),
            invoice_crosswalk=invoice_crosswalk,
            binding_receipt=binding_receipt,
        )
        if not result.authorized:
            raise QboAdmissionAuthorityError(
                "historical_linked_payment_family_is_not_explicitly_authorized"
            )
    except (
        KeyError,
        OSError,
        ValueError,
        BoundedEvidenceError,
        QboAdmissionAuthorityError,
        QboHistoricalLinkedPaymentAdmissionError,
    ):
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "Historical linked-payment evidence could not be admitted safely."
            },
            headers={"Cache-Control": "private, no-store"},
        )
    return JSONResponse(
        content={
            "classification": "QBO_HISTORICAL_LINKED_PAYMENT_EVIDENCE_PROCESSED",
            "source_manifest_sha256": authority.source_manifest_sha256,
            "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
            "admission_plan_sha256": authority.admission_plan_sha256,
            "family_plan_digest": authority.family_plan_digest,
            "invoice_crosswalk_file_sha256": command.invoice_crosswalk_file_sha256,
            "invoice_crosswalk_digest": command.invoice_crosswalk_digest,
            "payment_binding_file_sha256": command.payment_binding_file_sha256,
            "payment_binding_receipt_digest": (
                command.payment_binding_receipt_digest
            ),
            "processed": result.processed,
            "created": result.created,
            "replayed": result.replayed,
            "held": result.held,
            "authority_digest": result.authority_digest,
            "native_receipt_mutation_performed": False,
            "ar_mutation_performed": False,
            "cash_mutation_performed": False,
            "bank_mutation_performed": False,
            "accounting_posting_performed": False,
            "notification_sent": False,
            "qbo_write_performed": False,
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.get(NATIVE_APPLICATION_PATH, name="qbo-native-application-ledger")
async def qbo_native_application_ledger(
    authorization: _Reconcile,
    factory: _ApplicationFactory,
) -> JSONResponse:
    counts = await qbo_native_application_service.family_counts(
        factory, context=authorization
    )
    summary = await qbo_native_application_service.ledger_summary(
        factory, context=authorization
    )
    admission_run = await qbo_admission_run_ledger.latest_status(
        factory, context=authorization
    )
    source_readiness = _sealed_evidence_readiness(authorization)
    return JSONResponse(
        content={
            "source_evidence": source_readiness,
            "transaction_family_readiness": (
                _transaction_family_readiness_summary(source_readiness)
            ),
            "families": [_family_count_response(item) for item in counts],
            "last_execution": {
                "total_dispositions": summary.total_dispositions,
                "last_applied_at": (
                    summary.last_applied_at.isoformat()
                    if summary.last_applied_at is not None
                    else None
                ),
            },
            "admission_run": admission_run,
            "qbo_write_performed": False,
            "accounting_posting_performed": False,
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.get(
    NATIVE_APPLICATION_RECORDS_PATH,
    name="qbo-native-application-record-readback",
)
async def qbo_native_application_record_readback(
    authorization: _Reconcile,
    factory: _ApplicationFactory,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 500,
) -> JSONResponse:
    page = await qbo_native_application_service.current_records(
        factory, context=authorization, offset=offset, limit=limit
    )
    admission_run = await qbo_admission_run_ledger.latest_status(
        factory, context=authorization
    )
    items = [
        {
            "record_key": f"{item.source_family}:{item.provider_record_id}",
            "source_family": item.source_family,
            "provider_record_id": item.provider_record_id,
            "provider_version": item.provider_version,
            "source_digest": item.source_digest,
            "evidence_digest": item.evidence_digest,
            "disposition": item.disposition,
            "reason_code": item.reason_code,
            "native_type": item.native_type,
            "native_id": str(item.native_id) if item.native_id is not None else None,
            "application_version": item.version,
        }
        for item in page.items
    ]
    next_offset = page.offset + len(items)
    return JSONResponse(
        content={
            "contract": "twelvehats.qbo-native-record-readback.v1",
            "company_id": str(authorization.company.id),
            "branch_id": (
                str(authorization.active_branch.id)
                if authorization.active_branch is not None
                else None
            ),
            "admission_run": admission_run,
            "items": items,
            "total": page.total,
            "offset": page.offset,
            "limit": page.limit,
            "next_offset": next_offset if next_offset < page.total else None,
            "source_bytes_included": False,
            "qbo_write_performed": False,
            "accounting_posting_performed": False,
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.get(NATIVE_REVIEW_PATH, name="qbo-native-review-queue")
async def qbo_native_review_queue(
    authorization: _Reconcile,
    factory: _ApplicationFactory,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> JSONResponse:
    items = await qbo_native_application_service.open_review_items(
        factory, context=authorization, limit=limit
    )
    application_ids = [item.application_record_id for item in items]
    async with factory() as session:
        records = {
            record.id: record
            for record in (
                await session.scalars(
                    select(QboNativeApplicationRecord).where(
                        QboNativeApplicationRecord.company_id
                        == authorization.company.id,
                        QboNativeApplicationRecord.id.in_(application_ids),
                    )
                )
            ).all()
        }
        decisions = {
            decision.review_item_id: decision
            for decision in (
                await session.scalars(
                    select(QboNativeReviewDecision).where(
                        QboNativeReviewDecision.company_id == authorization.company.id,
                        QboNativeReviewDecision.review_item_id.in_(
                            [item.id for item in items]
                        ),
                        QboNativeReviewDecision.superseded_at.is_(None),
                    )
                )
            ).all()
        }
    return JSONResponse(
        content={
            "items": [
                {
                    "id": str(item.id),
                    "source_family": item.source_family,
                    "provider_record_id": item.provider_record_id,
                    "provider_version": (
                        records[item.application_record_id].provider_version
                        if item.application_record_id in records
                        else None
                    ),
                    "reference_number": item.reference_number,
                    "source_date": item.source_date,
                    "source_amount": item.source_amount,
                    "source_entity_names": item.source_entity_names,
                    "candidate_native_ids": item.candidate_native_ids,
                    "conflicting_fields": item.conflicting_fields,
                    "exact_conflict": item.exact_conflict,
                    "affected_dependents": item.affected_dependents,
                    "allowed_actions": [
                        {
                            "action": action,
                            "required_authority": review_action_authority(action),
                        }
                        for action in item.allowed_actions
                    ],
                    "current_decision": (
                        {
                            "id": str(decisions[item.id].id),
                            "action": decisions[item.id].action,
                            "authority_class": decisions[item.id].authority_class,
                            "reason": decisions[item.id].reason,
                            "decided_at": decisions[item.id].decided_at.isoformat(),
                        }
                        if item.id in decisions
                        else None
                    ),
                    "state": item.state,
                    "unlocks": len(item.affected_dependents),
                }
                for item in items
            ]
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.post(
    f"{NATIVE_REVIEW_PATH}/{{review_item_id}}/decisions",
    name="qbo-native-review-decision",
)
async def decide_qbo_native_review(
    review_item_id: UUID,
    command: QboReviewDecisionRequest,
    authorization: _Reconcile,
    factory: _ApplicationFactory,
) -> JSONResponse:
    try:
        decision = await qbo_native_application_service.decide_review(
            factory,
            context=authorization,
            review_item_id=review_item_id,
            command=ReviewDecisionCommand(
                action=command.action,
                reason=command.reason,
                target_native_id=command.target_native_id,
                evidence_reference=command.evidence_reference,
                supersedes_decision_id=command.supersedes_decision_id,
            ),
        )
    except QboApplicationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    re_evaluated = 0
    if settings.qbo_production_evidence_root:
        async with factory() as session:
            item = await session.scalar(
                select(QboNativeReviewItem).where(
                    QboNativeReviewItem.id == review_item_id,
                    QboNativeReviewItem.company_id == authorization.company.id,
                )
            )
        if item is not None and item.affected_dependents:
            try:
                packet = latest_bounded_evidence(
                    Path(settings.qbo_production_evidence_root)
                )
                if packet is not None:
                    dependent_ids = set(item.affected_dependents)
                    bounded = tuple(
                        value
                        for value in load_bounded_envelopes(packet)
                        if value[1].native_id in dependent_ids
                    )
                    if bounded:
                        replay = (
                            await qbo_native_application_service.apply_clean_majority(
                                factory, context=authorization, envelopes=bounded
                            )
                        )
                        re_evaluated = replay.processed
            except (
                KeyError,
                OSError,
                ValueError,
                BoundedEvidenceError,
                QboApplicationError,
            ):
                re_evaluated = 0
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content={
            "decision_id": str(decision.id),
            "review_item_id": str(decision.review_item_id),
            "action": decision.action,
            "authority_class": decision.authority_class,
            "decided_at": decision.decided_at.isoformat(),
            "dependent_records_re_evaluated": re_evaluated,
            "qbo_write_performed": False,
            "accounting_posting_performed": False,
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.get(ACCOUNTING_EVIDENCE_PATH, name="qbo-accounting-source-evidence")
async def qbo_accounting_source_evidence(
    basis: Basis,
    authorization: _ReportRead,
) -> JSONResponse:
    """Return sealed QBO evidence; never query QBO or create Accounting truth."""
    production_authorized = bool(
        settings.qbo_production_acp_company_id
        and settings.qbo_production_acp_company_id == authorization.company.id
    )
    if not production_authorized and not _manual_archive_authorized(authorization):
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": "QBO source evidence is not available."},
            headers={"Cache-Control": "private, no-store"},
        )
    if (
        not settings.qbo_production_evidence_root
        and not settings.qbo_manual_archive_root
    ):
        workspace = unavailable_qbo_workspace(
            basis=basis, limitation="live_qbo_authorization_blocked"
        )
    else:
        try:
            workspace = project_latest_qbo_workspace(
                evidence_root=(
                    Path(settings.qbo_production_evidence_root)
                    if settings.qbo_production_evidence_root
                    else Path(settings.qbo_manual_archive_root or "/unavailable")
                    / "missing-bounded-root"
                ),
                basis=basis,
                runtime_root=(
                    Path(settings.qbo_production_runtime_root)
                    if settings.qbo_production_runtime_root
                    else None
                ),
                manual_archive_root=(
                    Path(settings.qbo_manual_archive_root)
                    if settings.qbo_manual_archive_root
                    else None
                ),
            )
        except (OSError, ValueError, QboEvidenceProjectionError):
            workspace = unavailable_qbo_workspace(
                basis=basis, limitation="protected_qbo_evidence_invalid"
            )
    return JSONResponse(
        content=workspace, headers={"Cache-Control": "private, no-store"}
    )


@router.get(PROFIT_AND_LOSS_PATH, name="qbo-source-backed-profit-and-loss")
async def qbo_source_backed_profit_and_loss(
    start_date: date,
    end_date: date,
    basis: Basis,
    authorization: _ReportRead,
) -> JSONResponse:
    """Read a real-company provider P&L without creating ACP ledger truth."""
    production_authorized = bool(
        settings.qbo_production_acp_company_id
        and settings.qbo_production_acp_company_id == authorization.company.id
    )
    manual_authorized = _manual_archive_authorized(authorization)
    if not production_authorized and not manual_authorized:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": "QBO source report is not available."},
            headers={"Cache-Control": "private, no-store"},
        )
    if start_date > end_date:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"detail": "Report start date must not follow end date."},
            headers={"Cache-Control": "private, no-store"},
        )
    try:
        if manual_authorized and settings.qbo_manual_archive_root:
            try:
                workspace = project_manual_profit_and_loss(
                    root=Path(settings.qbo_manual_archive_root),
                    start_date=start_date.isoformat(),
                    end_date=end_date.isoformat(),
                    basis=basis,
                )
                return JSONResponse(
                    content=workspace, headers={"Cache-Control": "private, no-store"}
                )
            except QboEvidenceProjectionError:
                if not production_authorized:
                    raise
        document, marker = await read_production_profit_and_loss(
            ProductionProfitAndLossRequest(start_date, end_date, basis)
        )
        workspace = project_profit_and_loss(
            document,
            realm_id=str(marker["realm_id"]),
            expected_company_name=str(marker["company_name"]),
        )
    except (
        OSError,
        ValueError,
        QboEvidenceProjectionError,
        SandboxRuntimeError,
        SandboxSecretStoreError,
        IntuitError,
    ):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "QBO source report is temporarily unavailable."},
            headers={"Cache-Control": "private, no-store"},
        )
    return JSONResponse(
        content=workspace, headers={"Cache-Control": "private, no-store"}
    )


@router.get(AGED_RECEIVABLES_PATH, name="qbo-source-backed-aged-receivables")
async def qbo_source_backed_aged_receivables(
    report_date: date,
    authorization: _ReportRead,
) -> JSONResponse:
    """Read QBO's net A/R aging total without creating ACP Accounting truth."""
    production_authorized = bool(
        settings.qbo_production_acp_company_id
        and settings.qbo_production_acp_company_id == authorization.company.id
    )
    manual_authorized = _manual_archive_authorized(authorization)
    if not production_authorized and not manual_authorized:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": "QBO source report is not available."},
            headers={"Cache-Control": "private, no-store"},
        )
    try:
        if manual_authorized and settings.qbo_manual_archive_root:
            try:
                workspace = project_manual_aged_receivables(
                    root=Path(settings.qbo_manual_archive_root),
                    report_date=report_date.isoformat(),
                )
                return JSONResponse(
                    content=workspace, headers={"Cache-Control": "private, no-store"}
                )
            except QboEvidenceProjectionError:
                if not production_authorized:
                    raise
        document, marker = await read_production_aged_receivables(
            ProductionAgedReceivablesRequest(report_date)
        )
        workspace = project_aged_receivables(
            document,
            realm_id=str(marker["realm_id"]),
            expected_company_name=str(marker["company_name"]),
        )
    except (
        OSError,
        ValueError,
        QboEvidenceProjectionError,
        SandboxRuntimeError,
        SandboxSecretStoreError,
        IntuitError,
    ):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "QBO A/R summary is temporarily unavailable."},
            headers={"Cache-Control": "private, no-store"},
        )
    return JSONResponse(
        content=workspace, headers={"Cache-Control": "private, no-store"}
    )


def _historical_root() -> Path:
    if not settings.qbo_manual_archive_root:
        raise QboEvidenceProjectionError("manual_archive_not_configured")
    return Path(settings.qbo_manual_archive_root)


def _historical_unavailable() -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "QBO historical source evidence is unavailable."},
        headers={"Cache-Control": "private, no-store"},
    )


@router.get(HISTORICAL_CATALOG_PATH, name="qbo-historical-catalog")
async def qbo_historical_catalog(authorization: _ReportRead) -> JSONResponse:
    if not _manual_archive_authorized(authorization):
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": "QBO historical source evidence is not available."},
            headers={"Cache-Control": "private, no-store"},
        )
    try:
        content = historical_archive_catalog(root=_historical_root())
    except (OSError, ValueError, QboEvidenceProjectionError):
        return _historical_unavailable()
    return JSONResponse(content=content, headers={"Cache-Control": "private, no-store"})


@router.get(HISTORICAL_RECORDS_PATH, name="qbo-historical-records")
async def qbo_historical_records(
    authorization: _ReportRead,
    kind: HistoricalKind = "all",
    query: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    transaction_type: str | None = None,
    account: str | None = None,
    offset: int = 0,
    limit: int = 100,
) -> JSONResponse:
    if not _manual_archive_authorized(authorization):
        return JSONResponse(status_code=404, content={"detail": "Not found."})
    if offset < 0 or limit < 1 or limit > 200:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"detail": "Invalid historical record page."},
        )
    if start_date and end_date and start_date > end_date:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"detail": "Report start date must not follow end date."},
        )
    try:
        content = search_historical_archive(
            root=_historical_root(),
            kind=kind,
            query=query,
            start_date=start_date,
            end_date=end_date,
            transaction_type=transaction_type,
            account=account,
            offset=offset,
            limit=limit,
        )
    except (KeyError, OSError, ValueError, QboEvidenceProjectionError):
        return _historical_unavailable()
    return JSONResponse(content=content, headers={"Cache-Control": "private, no-store"})


@router.get(HISTORICAL_PAYROLL_PATH, name="qbo-historical-payroll")
async def qbo_historical_payroll(
    authorization: _PayrollReportRead,
    query: str | None = None,
    offset: int = 0,
    limit: int = 100,
) -> JSONResponse:
    if not _manual_archive_authorized(authorization):
        return JSONResponse(status_code=404, content={"detail": "Not found."})
    if offset < 0 or limit < 1 or limit > 200:
        return JSONResponse(
            status_code=422, content={"detail": "Invalid payroll page."}
        )
    try:
        content = historical_payroll_records(
            root=_historical_root(), query=query, offset=offset, limit=limit
        )
    except (OSError, ValueError, QboEvidenceProjectionError):
        return _historical_unavailable()
    return JSONResponse(content=content, headers={"Cache-Control": "private, no-store"})


@router.get(HISTORICAL_REPORT_PATH, name="qbo-historical-report")
async def qbo_historical_source_report(
    report: HistoricalReport,
    authorization: _ReportRead,
    start_date: date | None = None,
    end_date: date | None = None,
) -> JSONResponse:
    if not _manual_archive_authorized(authorization):
        return JSONResponse(status_code=404, content={"detail": "Not found."})
    if start_date and end_date and start_date > end_date:
        return JSONResponse(
            status_code=422,
            content={"detail": "Report start date must not follow end date."},
        )
    try:
        content = historical_report(
            root=_historical_root(),
            report=report,
            start_date=start_date,
            end_date=end_date,
        )
    except (KeyError, OSError, ValueError, QboEvidenceProjectionError):
        return _historical_unavailable()
    return JSONResponse(content=content, headers={"Cache-Control": "private, no-store"})


def _safe_response(status_code: int, code: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"status": "sandbox_oauth_callback", "result": code},
        headers=_SAFE_HEADERS,
    )


def _connection_response(status_code: int, connection_state: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "status": "qbo_sandbox_connection",
            "connection_state": connection_state,
        },
        headers=_SAFE_HEADERS,
    )


def _production_response(status_code: int, result: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"status": "qbo_production_oauth_callback", "result": result},
        headers=_SAFE_HEADERS,
    )


@router.get(PRODUCTION_CONNECTION_PATH, name="qbo-production-connection-evidence")
async def qbo_production_connection_evidence(
    authorization: _Administer,
) -> JSONResponse:
    """Expose safe production authority/readability evidence; never query QBO."""
    del authorization
    try:
        evidence = await get_production_oauth_runtime().connection_evidence()
    except (SandboxRuntimeError, SandboxSecretStoreError, OSError, ValueError):
        evidence = {
            "connection_state": "unavailable",
            "provider_environment": "production",
            "company_identity_sha256": None,
            "company_info_verified_at": None,
            "company_info_readability": "unverified",
            "credential_state": "unverified",
            "token_realm_binding": "unverified",
            "refresh_authority": "unverified",
            "acquisition_eligible": False,
        }
    return JSONResponse(
        content={
            "status": "qbo_production_connection",
            **evidence,
            "mutation_authority": "none",
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.post(PRODUCTION_AUTHORIZE_PATH, name="qbo-production-oauth-authorize")
async def qbo_production_oauth_authorize(
    authorization: _Administer,
) -> JSONResponse:
    identifier = hashlib.sha256(str(authorization.user.id).encode()).hexdigest()
    try:
        await _rate_limiter.enforce(
            bucket="qbo-production-oauth-initiation",
            identifier_hash=identifier,
            limit=1,
            window_seconds=900,
        )
        authorization_url = await get_production_oauth_runtime().begin(
            redirect_uri=_PRODUCTION_CALLBACK_URI
        )
    except RateLimitExceededError:
        return _production_response(
            status.HTTP_429_TOO_MANY_REQUESTS, "initiation_limited"
        )
    except (
        RateLimitUnavailableError,
        SandboxRuntimeError,
        SandboxSecretStoreError,
        ValueError,
    ):
        return _production_response(
            status.HTTP_503_SERVICE_UNAVAILABLE, "production_not_configured"
        )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "status": "qbo_production_oauth_initiation",
            "authorization_url": authorization_url,
        },
        headers=_SAFE_HEADERS,
    )


@router.get(PRODUCTION_CALLBACK_PATH, name="qbo-production-oauth-callback")
async def qbo_production_oauth_callback(
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    realm_id: Annotated[str | None, Query(alias="realmId")] = None,
    provider_error: Annotated[str | None, Query(alias="error")] = None,
    internal_code: Annotated[str | None, Header(alias="X-ACP-QBO-Code")] = None,
    internal_state: Annotated[str | None, Header(alias="X-ACP-QBO-State")] = None,
    internal_realm: Annotated[str | None, Header(alias="X-ACP-QBO-Realm")] = None,
    internal_error: Annotated[str | None, Header(alias="X-ACP-QBO-Error")] = None,
) -> JSONResponse:
    code = internal_code or code
    state = internal_state or state
    realm_id = internal_realm or realm_id
    provider_error = internal_error or provider_error
    if not state or (not provider_error and not all((code, realm_id))):
        return _production_response(
            status.HTTP_400_BAD_REQUEST, "connection_not_completed"
        )
    try:
        await get_production_oauth_runtime().complete(
            code=code, state=state, realm_id=realm_id, provider_error=provider_error
        )
    except (SandboxRuntimeError, SandboxSecretStoreError):
        return _production_response(
            status.HTTP_503_SERVICE_UNAVAILABLE, "production_not_configured"
        )
    except (IntuitAuthenticationError, IntuitProtocolError) as error:
        return _production_response(
            status.HTTP_400_BAD_REQUEST, _safe_callback_error(error)
        )
    except Exception:  # noqa: BLE001
        return _production_response(
            status.HTTP_502_BAD_GATEWAY, "provider_verification_failed"
        )
    return _production_response(status.HTTP_200_OK, "connection_completed")


@router.get(CONNECTION_PATH, name="qbo-sandbox-connection-status")
async def qbo_sandbox_connection_status(
    authorization: _Administer,
) -> JSONResponse:
    del authorization
    try:
        state = get_sandbox_oauth_runtime().connection_state()
    except (SandboxRuntimeError, SandboxSecretStoreError):
        return _connection_response(status.HTTP_503_SERVICE_UNAVAILABLE, "unavailable")
    return _connection_response(status.HTTP_200_OK, state)


@router.post(DISCONNECT_PATH, name="qbo-sandbox-oauth-disconnect")
async def qbo_sandbox_oauth_disconnect(
    authorization: _Administer,
) -> JSONResponse:
    identifier = hashlib.sha256(str(authorization.user.id).encode()).hexdigest()
    try:
        await _rate_limiter.enforce(
            bucket="qbo-sandbox-oauth-disconnect",
            identifier_hash=identifier,
            limit=2,
            window_seconds=600,
        )
        state = await get_sandbox_oauth_runtime().disconnect()
    except RateLimitExceededError:
        return _connection_response(
            status.HTTP_429_TOO_MANY_REQUESTS, "disconnect_failed"
        )
    except RateLimitUnavailableError:
        return _connection_response(
            status.HTTP_503_SERVICE_UNAVAILABLE, "disconnect_failed"
        )
    except (IntuitAuthenticationError, IntuitProtocolError):
        return _connection_response(status.HTTP_502_BAD_GATEWAY, "disconnect_failed")
    except (SandboxRuntimeError, SandboxSecretStoreError, OSError, ValueError):
        return _connection_response(
            status.HTTP_503_SERVICE_UNAVAILABLE, "disconnect_failed"
        )
    return _connection_response(status.HTTP_200_OK, state)


def _safe_callback_error(error: IntuitAuthenticationError | IntuitProtocolError) -> str:
    if error.code == "oauth_state_expired":
        return "state_expired"
    if error.code == "oauth_state_replayed":
        return "state_replayed"
    if error.code == "oauth_provider_rejected":
        return "provider_rejected"
    if error.code.startswith(("oauth_state", "oauth_environment")):
        return "state_invalid"
    if error.code.startswith("token_") or error.code == "invalid_token_response":
        return "token_exchange_failed"
    if error.code == "company_realm_mismatch":
        return "realm_mismatch"
    if error.code == "company_identity_mismatch":
        return "company_name_mismatch"
    if error.code.startswith("company_info"):
        return "companyinfo_failed"
    return "provider_verification_failed"


@router.post(AUTHORIZE_PATH, name="qbo-sandbox-oauth-authorize")
async def qbo_sandbox_oauth_authorize(
    request: Request,
    authorization: _Administer,
) -> JSONResponse:
    """Create protected state and return one sandbox authorization URL."""
    del request
    identifier = hashlib.sha256(str(authorization.user.id).encode()).hexdigest()
    try:
        await _rate_limiter.enforce(
            bucket="qbo-sandbox-oauth-initiation",
            identifier_hash=identifier,
            limit=3,
            window_seconds=600,
        )
        authorization_url = await get_sandbox_oauth_runtime().begin(
            redirect_uri=_CALLBACK_URI
        )
    except RateLimitExceededError:
        return _safe_response(status.HTTP_429_TOO_MANY_REQUESTS, "initiation_limited")
    except RateLimitUnavailableError:
        return _safe_response(
            status.HTTP_503_SERVICE_UNAVAILABLE, "initiation_safeguard_unavailable"
        )
    except (SandboxRuntimeError, SandboxSecretStoreError, ValueError):
        return _safe_response(
            status.HTTP_503_SERVICE_UNAVAILABLE, "sandbox_not_configured"
        )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "status": "sandbox_oauth_initiation",
            "authorization_url": authorization_url,
        },
        headers=_SAFE_HEADERS,
    )


@router.get(CALLBACK_PATH, name="qbo-sandbox-oauth-callback")
async def qbo_sandbox_oauth_callback(
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    realm_id: Annotated[str | None, Query(alias="realmId")] = None,
    provider_error: Annotated[str | None, Query(alias="error")] = None,
    error_description: Annotated[str | None, Query()] = None,
    internal_code: Annotated[str | None, Header(alias="X-ACP-QBO-Code")] = None,
    internal_state: Annotated[str | None, Header(alias="X-ACP-QBO-State")] = None,
    internal_realm: Annotated[str | None, Header(alias="X-ACP-QBO-Realm")] = None,
    internal_error: Annotated[str | None, Header(alias="X-ACP-QBO-Error")] = None,
) -> JSONResponse:
    del error_description
    effective_code = internal_code or code
    effective_state = internal_state or state
    effective_realm = internal_realm or realm_id
    effective_error = internal_error or provider_error
    if not effective_state or (
        not effective_error and not all((effective_code, effective_realm))
    ):
        return _safe_response(status.HTTP_400_BAD_REQUEST, "connection_not_completed")
    try:
        runtime = get_sandbox_oauth_runtime()
        await runtime.complete(
            code=effective_code,
            state=effective_state,
            realm_id=effective_realm,
            provider_error=effective_error,
        )
    except (SandboxRuntimeError, SandboxSecretStoreError):
        return _safe_response(
            status.HTTP_503_SERVICE_UNAVAILABLE, "sandbox_not_configured"
        )
    except (IntuitAuthenticationError, IntuitProtocolError) as error:
        return _safe_response(status.HTTP_400_BAD_REQUEST, _safe_callback_error(error))
    except ValueError:
        return _safe_response(
            status.HTTP_400_BAD_REQUEST, "provider_verification_failed"
        )
    except Exception:  # noqa: BLE001 - external boundary returns no sensitive detail
        return _safe_response(
            status.HTTP_502_BAD_GATEWAY, "provider_verification_failed"
        )
    return _safe_response(status.HTTP_200_OK, "connection_completed")
