"""Protected, evidence-only QBO Deposit and Transfer admission endpoint."""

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
from .deposit_transfer_admission import (
    QboDepositTransferAdmissionError,
    load_duplicate_exclusion_register_file,
    qbo_deposit_transfer_admission_service,
)
from .router import _admission_authority, _ApplicationFactory, _Reconcile

router = APIRouter(tags=["QBO Historical Accounting Evidence"])
PATH = "/api/v1/accounting/source-evidence/qbo/native-application/historical-deposit-transfer-evidence"


class QboHistoricalDepositTransferAdmissionRequest(BaseModel):
    source_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bounded_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admission_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    family_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    duplicate_register_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    duplicate_register_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.post(PATH, name="qbo-historical-deposit-transfer-evidence-admission")
async def admit_qbo_historical_deposit_transfer_evidence(
    command: QboHistoricalDepositTransferAdmissionRequest,
    authorization: _Reconcile,
    factory: _ApplicationFactory,
) -> JSONResponse:
    expected = settings.qbo_historical_deposit_transfer_register_sha256
    if (
        not settings.qbo_production_acp_company_id
        or settings.qbo_production_acp_company_id != authorization.company.id
        or not settings.qbo_production_evidence_root
        or not settings.qbo_accounting_admission_root
        or not expected
        or command.duplicate_register_file_sha256 != expected
    ):
        return _conflict()
    try:
        packet = latest_bounded_evidence(Path(settings.qbo_production_evidence_root))
        if packet is None:
            raise BoundedEvidenceError("bounded_source_unavailable")
        authority = _admission_authority(
            packet.manifest_sha256,
            str(packet.manifest["bounded_snapshot_sha256"]),
        )
        expected_command = QboHistoricalDepositTransferAdmissionRequest(
            source_manifest_sha256=authority.source_manifest_sha256,
            bounded_snapshot_sha256=authority.bounded_snapshot_sha256,
            admission_plan_sha256=authority.admission_plan_sha256,
            admission_plan_digest=authority.admission_plan_digest,
            family_plan_digest=authority.family_plan_digest,
            duplicate_register_file_sha256=expected,
            duplicate_register_digest=command.duplicate_register_digest,
        )
        if command != expected_command:
            raise QboAdmissionAuthorityError(
                "deposit_transfer_command_digest_mismatch"
            )
        duplicate_register = load_duplicate_exclusion_register_file(
            Path(settings.qbo_accounting_admission_root)
            / "deposit-transfer-duplicate-register.json",
            expected_sha256=expected,
        )
        if duplicate_register.digest != command.duplicate_register_digest:
            raise QboAdmissionAuthorityError(
                "deposit_transfer_register_digest_mismatch"
            )
        result = await qbo_deposit_transfer_admission_service.admit(
            factory,
            context=authorization,
            authority=authority,
            envelopes=load_bounded_envelopes(packet),
            duplicate_register=duplicate_register,
        )
        if not result.authorized:
            raise QboAdmissionAuthorityError(
                "deposit_transfer_families_are_not_explicitly_authorized"
            )
    except (
        KeyError,
        OSError,
        ValueError,
        BoundedEvidenceError,
        QboAdmissionAuthorityError,
        QboDepositTransferAdmissionError,
    ):
        return _conflict()
    return JSONResponse(
        content={
            "classification": "QBO_HISTORICAL_DEPOSIT_TRANSFER_EVIDENCE_PROCESSED",
            "source_manifest_sha256": authority.source_manifest_sha256,
            "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
            "family_plan_digest": authority.family_plan_digest,
            "duplicate_register_file_sha256": expected,
            "duplicate_register_digest": duplicate_register.digest,
            "authority_digest": result.authority_digest,
            "processed": result.processed,
            "created": result.created,
            "replayed": result.replayed,
            "held": result.held,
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
            "detail": "Historical Deposit/Transfer evidence could not be admitted safely."
        },
        headers={"Cache-Control": "private, no-store"},
    )
