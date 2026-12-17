"""Protected endpoint for non-posting QBO master/dimension evidence."""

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
from .dimension_master_admission import (
    QboDimensionMasterAdmissionError,
    load_dimension_master_binding_receipt,
    qbo_dimension_master_admission_service,
)
from .router import _admission_authority, _ApplicationFactory, _Reconcile

router = APIRouter(tags=["QBO Historical Accounting Evidence"])
PATH = "/api/v1/accounting/source-evidence/qbo/native-application/historical-dimension-master-evidence"


class QboHistoricalDimensionMasterAdmissionRequest(BaseModel):
    source_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bounded_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    family_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    binding_receipt_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    binding_receipt_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.post(PATH, name="qbo-historical-dimension-master-evidence-admission")
async def admit_qbo_historical_dimension_master_evidence(
    command: QboHistoricalDimensionMasterAdmissionRequest,
    authorization: _Reconcile,
    factory: _ApplicationFactory,
) -> JSONResponse:
    expected = settings.qbo_historical_dimension_master_receipt_sha256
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
        if command != QboHistoricalDimensionMasterAdmissionRequest(
            source_manifest_sha256=authority.source_manifest_sha256,
            bounded_snapshot_sha256=authority.bounded_snapshot_sha256,
            admission_plan_sha256=authority.admission_plan_sha256,
            admission_plan_digest=authority.admission_plan_digest,
            family_plan_digest=authority.family_plan_digest,
            binding_receipt_file_sha256=expected,
            binding_receipt_digest=command.binding_receipt_digest,
        ):
            raise QboAdmissionAuthorityError("dimension_master_command_conflicts")
        receipt = load_dimension_master_binding_receipt(
            Path(settings.qbo_accounting_admission_root)
            / "dimension-master-binding-receipt.json",
            expected_sha256=expected,
        )
        if receipt.digest != command.binding_receipt_digest:
            raise QboAdmissionAuthorityError("dimension_master_receipt_conflicts")
        result = await qbo_dimension_master_admission_service.admit(
            factory,
            context=authorization,
            authority=authority,
            envelopes=load_bounded_envelopes(packet),
            binding_receipt=receipt,
        )
        if not result.authorized:
            raise QboAdmissionAuthorityError(
                "dimension_master_families_are_not_explicitly_authorized"
            )
    except (
        KeyError,
        OSError,
        ValueError,
        BoundedEvidenceError,
        QboAdmissionAuthorityError,
        QboDimensionMasterAdmissionError,
    ):
        return _conflict()
    return JSONResponse(
        content={
            "classification": "QBO_HISTORICAL_DIMENSION_MASTER_EVIDENCE_PROCESSED",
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
            "master_data_mutation_performed": False,
            "payroll_execution_performed": False,
            "accounting_posting_performed": False,
            "provider_write_performed": False,
        },
        headers={"Cache-Control": "private, no-store"},
    )


def _conflict() -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "detail": "Historical dimension/master evidence could not be admitted safely."
        },
        headers={"Cache-Control": "private, no-store"},
    )
