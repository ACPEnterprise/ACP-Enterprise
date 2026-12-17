"""Protected, evidence-only QBO SalesReceipt admission endpoint."""

from pathlib import Path

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.config import settings

from .admission_authority import QboAdmissionAuthorityError
from .bounded_evidence import (
    BoundedEvidenceError,
    latest_bounded_evidence,
    load_bounded_envelopes,
)
from .router import _admission_authority, _ApplicationFactory, _Reconcile
from .sales_receipt_admission import (
    QboSalesReceiptAdmissionError,
    load_sales_receipt_binding_receipt,
    qbo_sales_receipt_admission_service,
)

router = APIRouter(tags=["QBO Historical Accounting Evidence"])
PATH = "/api/v1/accounting/source-evidence/qbo/native-application/historical-sales-receipt-evidence"


class QboHistoricalSalesReceiptAdmissionRequest(BaseModel):
    source_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bounded_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    family_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    binding_receipt_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    binding_receipt_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.post(PATH, name="qbo-historical-sales-receipt-evidence-admission")
async def admit_qbo_historical_sales_receipt_evidence(
    command: QboHistoricalSalesReceiptAdmissionRequest,
    authorization: _Reconcile,
    factory: _ApplicationFactory,
) -> JSONResponse:
    expected = settings.qbo_historical_sales_receipt_receipt_sha256
    if (
        not settings.qbo_production_acp_company_id
        or settings.qbo_production_acp_company_id != authorization.company.id
        or not settings.qbo_production_evidence_root
        or not settings.qbo_accounting_admission_root
        or not expected
        or command.binding_receipt_file_sha256 != expected
    ):
        return _conflict()
    try:
        packet = latest_bounded_evidence(Path(settings.qbo_production_evidence_root))
        if packet is None:
            raise BoundedEvidenceError("bounded_source_unavailable")
        authority = _admission_authority(
            packet.manifest_sha256, str(packet.manifest["bounded_snapshot_sha256"])
        )
        expected_command = QboHistoricalSalesReceiptAdmissionRequest(
            source_manifest_sha256=authority.source_manifest_sha256,
            bounded_snapshot_sha256=authority.bounded_snapshot_sha256,
            admission_plan_sha256=authority.admission_plan_sha256,
            admission_plan_digest=authority.admission_plan_digest,
            family_plan_digest=authority.family_plan_digest,
            binding_receipt_file_sha256=expected,
            binding_receipt_digest=command.binding_receipt_digest,
        )
        if command != expected_command:
            raise QboAdmissionAuthorityError("sales_receipt_command_digest_mismatch")
        receipt = load_sales_receipt_binding_receipt(
            Path(settings.qbo_accounting_admission_root)
            / "sales-receipt-binding-receipt.json",
            expected_sha256=expected,
        )
        if receipt.digest != command.binding_receipt_digest:
            raise QboAdmissionAuthorityError("sales_receipt_receipt_digest_mismatch")
        result = await qbo_sales_receipt_admission_service.admit(
            factory,
            context=authorization,
            authority=authority,
            envelopes=load_bounded_envelopes(packet),
            binding_receipt=receipt,
        )
        if not result.authorized:
            raise QboAdmissionAuthorityError(
                "sales_receipt_family_is_not_explicitly_authorized"
            )
    except (
        KeyError,
        OSError,
        ValueError,
        BoundedEvidenceError,
        QboAdmissionAuthorityError,
        QboSalesReceiptAdmissionError,
    ):
        return _conflict()
    return JSONResponse(
        content={
            "classification": "QBO_HISTORICAL_SALES_RECEIPT_EVIDENCE_PROCESSED",
            "source_manifest_sha256": authority.source_manifest_sha256,
            "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
            "family_plan_digest": authority.family_plan_digest,
            "binding_receipt_file_sha256": expected,
            "binding_receipt_digest": receipt.digest,
            "authority_digest": result.authority_digest,
            "processed": result.processed,
            "created": result.created,
            "replayed": result.replayed,
            "held": result.held,
            "invoice_mutation_performed": False,
            "ar_mutation_performed": False,
            "cash_mutation_performed": False,
            "bank_mutation_performed": False,
            "accounting_posting_performed": False,
            "provider_write_performed": False,
        },
        headers={"Cache-Control": "private, no-store"},
    )


def _conflict() -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "detail": "Historical SalesReceipt evidence could not be admitted safely."
        },
        headers={"Cache-Control": "private, no-store"},
    )
