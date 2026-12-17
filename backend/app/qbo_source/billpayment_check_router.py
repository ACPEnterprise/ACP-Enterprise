"""Protected, evidence-only QBO BillPayment/Check admission endpoint."""
from pathlib import Path

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.config import settings

from .admission_authority import QboAdmissionAuthorityError
from .billpayment_check_admission import (
    QboBillPaymentCheckAdmissionError,
    load_binding_register_file,
    qbo_billpayment_check_admission_service,
)
from .bounded_evidence import (
    BoundedEvidenceError,
    latest_bounded_evidence,
    load_bounded_envelopes,
)
from .router import _admission_authority, _ApplicationFactory, _Reconcile

router = APIRouter(tags=["QBO Historical Accounting Evidence"])
PATH = "/api/v1/accounting/source-evidence/qbo/native-application/historical-billpayment-check-evidence"


class Request(BaseModel):
    source_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bounded_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    family_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    binding_register_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    binding_register_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.post(PATH, name="qbo-historical-billpayment-check-evidence-admission")
async def admit(command: Request, authorization: _Reconcile, factory: _ApplicationFactory) -> JSONResponse:
    expected = settings.qbo_historical_billpayment_check_register_sha256
    if not expected or command.binding_register_sha256 != expected or not settings.qbo_production_evidence_root or not settings.qbo_accounting_admission_root or settings.qbo_production_acp_company_id != authorization.company.id:
        return _conflict()
    try:
        packet = latest_bounded_evidence(Path(settings.qbo_production_evidence_root))
        if packet is None:
            raise BoundedEvidenceError("bounded_source_unavailable")
        authority = _admission_authority(packet.manifest_sha256, str(packet.manifest["bounded_snapshot_sha256"]))
        if (command.source_manifest_sha256, command.bounded_snapshot_sha256, command.admission_plan_digest, command.family_plan_digest) != (authority.source_manifest_sha256, authority.bounded_snapshot_sha256, authority.admission_plan_digest, authority.family_plan_digest):
            raise QboAdmissionAuthorityError("billpayment_check_command_mismatch")
        bindings, register_digest = load_binding_register_file(Path(settings.qbo_accounting_admission_root) / "billpayment-check-binding-register.json", expected_sha256=expected)
        if command.binding_register_digest != register_digest:
            raise QboAdmissionAuthorityError("billpayment_check_register_digest_mismatch")
        result = await qbo_billpayment_check_admission_service.admit(factory, context=authorization, authority=authority, envelopes=load_bounded_envelopes(packet), bindings=bindings)
        if not result.authorized:
            raise QboAdmissionAuthorityError("billpayment_check_families_not_authorized")
    except (KeyError, OSError, ValueError, BoundedEvidenceError, QboAdmissionAuthorityError, QboBillPaymentCheckAdmissionError):
        return _conflict()
    return JSONResponse(content={"classification": "QBO_HISTORICAL_BILLPAYMENT_CHECK_EVIDENCE_PROCESSED", "processed": result.processed, "created": result.created, "replayed": result.replayed, "held": result.held, "binding_register_digest": register_digest, "ap_mutation_performed": False, "accounting_posting_performed": False, "cash_or_bank_mutation_performed": False, "provider_write_performed": False}, headers={"Cache-Control": "private, no-store"})


def _conflict() -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": "Historical BillPayment/Check evidence could not be admitted safely."}, headers={"Cache-Control": "private, no-store"})
