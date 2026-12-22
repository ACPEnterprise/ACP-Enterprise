"""Governed import and review of payroll that was already paid elsewhere.

This surface stages source evidence and commits it as historical evidence only.
It never creates a Payroll run, check, payment, liability, journal entry, or
year-to-date balance.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.session import get_database_session
from app.payroll.contracts import canonical_digest
from app.payroll.historical_import import (
    HistoricalPayrollImportError,
    HistoricalPayrollPreview,
    HistoricalPayrollPreviewRow,
    preview_historical_payroll,
)
from app.payroll.historical_migration import apply_plan, build_plan
from app.payroll.models import (
    HistoricalPaycheck,
    HistoricalPayrollImportBatch,
    HistoricalPayrollImportRow,
    HistoricalPayrollReconciliation,
)
from app.payroll.permissions import PayrollPermission
from app.platform.employees.models import Employee
from app.platform.company.membership_models import Membership
from app.platform.users.models import User
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.dependencies import require_permission

router = APIRouter(
    prefix="/api/v1/payroll/historical-import", tags=["Historical Payroll Import"]
)
Session = Annotated[AsyncSession, Depends(get_database_session)]
Read = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.CUTOVER_READ))
]
Approve = Annotated[
    AuthorizationContext, Depends(require_permission(PayrollPermission.CUTOVER_APPROVE))
]

COMMIT_CONFIRMATION = "IMPORT_AS_PREVIOUSLY_PAID"
SEALED_RECOVERY_CONFIRMATION = "ADMIT_SEALED_ALL_COUNTY_HISTORY"

_RECONCILIATION_FIELDS = (
    "gross",
    "net",
    "employee_taxes",
    "deductions",
    "employer_taxes",
)
_TAXABLE_SOURCE_KEYS = {
    "federal": "federal_taxable_wages",
    "social_security": "social_security_wages",
    "medicare": "medicare_wages",
    "state": "state_taxable_wages",
}


class HistoricalImportCommit(BaseModel):
    confirmation: str = Field(min_length=1, max_length=80)


class SealedRecoveryAdmission(BaseModel):
    confirmation: str = Field(min_length=1, max_length=80)


class HistoricalImportRowResolution(BaseModel):
    employee_number: str = Field(min_length=1, max_length=80)
    reason: str = Field(min_length=3, max_length=500)


class ManualHistoricalPayrollLine(BaseModel):
    employee_number: str = Field(min_length=1, max_length=80)
    employee_name: str | None = Field(default=None, max_length=200)
    check_number: str | None = Field(default=None, max_length=80)
    regular_hours: Decimal | None = Field(default=None, ge=0)
    overtime_hours: Decimal | None = Field(default=None, ge=0)
    salary: Decimal | None = Field(default=None, ge=0)
    commission: Decimal | None = Field(default=None, ge=0)
    bonus: Decimal | None = Field(default=None, ge=0)
    gross: Decimal | None = Field(default=None, ge=0)
    federal_withholding: Decimal | None = Field(default=None, ge=0)
    state_withholding: Decimal | None = Field(default=None, ge=0)
    social_security: Decimal | None = Field(default=None, ge=0)
    medicare: Decimal | None = Field(default=None, ge=0)
    federal_taxable_wages: Decimal | None = Field(default=None, ge=0)
    social_security_wages: Decimal | None = Field(default=None, ge=0)
    medicare_wages: Decimal | None = Field(default=None, ge=0)
    state_taxable_wages: Decimal | None = Field(default=None, ge=0)
    employee_taxes: Decimal | None = Field(default=None, ge=0)
    deductions: Decimal | None = Field(default=None, ge=0)
    employer_taxes: Decimal | None = Field(default=None, ge=0)
    net: Decimal | None = Field(default=None, ge=0)
    source_reference: str | None = Field(default=None, max_length=240)
    supporting_document: str | None = Field(default=None, max_length=240)


class ManualHistoricalPayrollDraft(BaseModel):
    period_start: date | None = None
    period_end: date | None = None
    pay_date: date | None = None
    source_reference: str = Field(min_length=1, max_length=240)
    lines: list[ManualHistoricalPayrollLine] = Field(min_length=1)


class HistoricalPayrollReconciliationInput(BaseModel):
    employee_id: UUID
    gross: Decimal = Field(ge=0)
    net: Decimal = Field(ge=0)
    employee_taxes: Decimal = Field(ge=0)
    deductions: Decimal = Field(ge=0)
    employer_taxes: Decimal = Field(ge=0)
    taxable_wages: dict[str, Decimal] = Field(default_factory=dict)
    opening_ytd_balances: dict[str, Decimal] = Field(default_factory=dict)
    accounting_action: str = Field(
        pattern="^(reference_existing|prepare_internal_entry|hold)$"
    )
    accounting_transaction_refs: list[str] = Field(default_factory=list, max_length=100)
    evidence_reference: str = Field(min_length=1, max_length=240)


@router.post("/sealed-recovery/admit", status_code=status.HTTP_201_CREATED)
async def admit_sealed_all_county_history(
    payload: SealedRecoveryAdmission, authorization: Approve, session: Session
) -> dict[str, object]:
    """Admit custody-verified historical evidence; never creates payable truth.

    This route is intentionally separate from manual-check reconciliation. It uses
    the existing sealed archive planner and deterministic source identities, so a
    replay updates associations/evidence and creates zero duplicate rows.
    """
    if payload.confirmation != SEALED_RECOVERY_CONFIRMATION:
        raise HTTPException(
            status_code=400, detail="sealed recovery confirmation is required"
        )
    if authorization.company.code != "ALL_COUNTY":
        raise HTTPException(
            status_code=403, detail="sealed All County recovery is company-scoped"
        )
    if not settings.qbo_manual_archive_root:
        raise HTTPException(status_code=422, detail="sealed payroll source is unavailable")
    existing_import = await session.scalar(
        select(HistoricalPayrollImportRow.id).where(
            HistoricalPayrollImportRow.company_id == authorization.company.id,
            HistoricalPayrollImportRow.status == "COMMITTED",
        ).limit(1)
    )
    if existing_import is not None:
        raise HTTPException(
            status_code=409,
            detail="manual historical import evidence already exists; reconcile that batch before sealed recovery",
        )
    employees = list(
        (
            await session.scalars(
                select(Employee)
                .where(Employee.company_id == authorization.company.id)
                .order_by(Employee.employee_number)
            )
        ).all()
    )
    native_identifiers: dict[UUID, list[str]] = {}
    for employee in employees:
        if employee.membership_id is None:
            continue
        membership = await session.scalar(
            select(Membership).where(
                Membership.company_id == authorization.company.id,
                Membership.id == employee.membership_id,
            )
        )
        if membership is None:
            continue
        user = await session.scalar(select(User).where(User.id == membership.user_id))
        if user is not None and user.normalized_email:
            native_identifiers[employee.id] = [
                f"email:{user.normalized_email.casefold()}"
            ]
    try:
        plan = build_plan(
            archive_root=Path(settings.qbo_manual_archive_root),
            employees=employees,
            native_identifiers=native_identifiers,
        )
    except (OSError, ValueError) as error:
        raise HTTPException(
            status_code=422, detail="sealed payroll source failed governed validation"
        ) from error
    if (
        len(plan.paychecks) != 709
        or plan.aggregate_gross != Decimal("791559.79")
        or plan.aggregate_net != Decimal("658979.95")
    ):
        raise HTTPException(
            status_code=422,
            detail="sealed payroll control totals do not match owner-authorized recovery",
        )
    result = await apply_plan(
        session=session, company_id=authorization.company.id, plan=plan
    )
    await session.commit()
    return {
        "contract_version": "all-county-sealed-payroll-recovery/v1",
        "confirmation": SEALED_RECOVERY_CONFIRMATION,
        "source": "mounted_custody_verified_qbo_manual_archive",
        **result,
        "mutation_boundary": {
            "historical_evidence_only": True,
            "payroll_runs_created": 0,
            "payments_created": 0,
            "liabilities_created": 0,
            "accounting_entries_created": 0,
            "ytd_balances_changed": 0,
            "external_provider_writes": False,
        },
    }


def _iso(value: object) -> object:
    if isinstance(value, (datetime,)) or hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    return value


def _row_json(row: HistoricalPayrollPreviewRow) -> dict[str, object]:
    value = asdict(row)
    return {key: _iso(item) for key, item in value.items()}


def _preview_payload(
    preview: HistoricalPayrollPreview, batch_id: UUID
) -> dict[str, object]:
    return {
        "batch_id": str(batch_id),
        "contract_version": "historical-payroll-import/v1",
        "status": "preview_ready",
        "source_sha256": preview.source_sha256,
        "file_format": preview.file_format,
        "mapped_columns": dict(preview.mapped_columns),
        "counts": dict(preview.counts),
        "source_totals": dict(preview.source_totals),
        "existing_overlap_count": preview.existing_overlap_count,
        "preview_digest": preview.preview_digest,
        "period_totals": [
            {key: _iso(value) for key, value in item.items()}
            for item in preview.period_totals
        ],
        "employee_totals": [dict(item) for item in preview.employee_totals],
        "rows": [_row_json(row) for row in preview.rows],
        "commit_rule": "Only READY rows may be recorded as previously paid; no payment or payroll run is created.",
    }


def _money_from_payload(value: object) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return Decimal(str(value).replace(",", "").replace("$", "")).quantize(
            Decimal("0.01")
        )
    except (InvalidOperation, ValueError):
        return None


def _known_total(values: list[Decimal | None]) -> tuple[Decimal | None, int]:
    unknown = sum(value is None for value in values)
    known_values = [value for value in values if value is not None]
    return (
        None if unknown else sum(known_values, Decimal(0)).quantize(Decimal("0.01")),
        unknown,
    )


def _decimal_json(values: dict[str, Decimal | None]) -> dict[str, object]:
    return {
        key: ("UNKNOWN" if value is None else str(value))
        for key, value in values.items()
    }


@router.post("/preview", status_code=status.HTTP_201_CREATED)
async def preview_import(
    authorization: Read,
    session: Session,
    file: Annotated[UploadFile, File(...)],
    column_mapping: Annotated[str | None, Form()] = None,
) -> dict[str, object]:
    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=400, detail="historical payroll source is empty"
        )
    if len(content) > 50 * 1024 * 1024:
        raise HTTPException(
            status_code=413, detail="historical payroll source exceeds 50 MiB"
        )
    requested_mapping: dict[str, str] | None = None
    if column_mapping:
        try:
            requested_mapping = json.loads(column_mapping)
        except json.JSONDecodeError as error:
            raise HTTPException(
                status_code=400, detail="column_mapping must be valid JSON"
            ) from error
        if not isinstance(requested_mapping, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in requested_mapping.items()
        ):
            raise HTTPException(
                status_code=400,
                detail="column_mapping must map canonical names to source headers",
            )

    employees = (
        (
            await session.execute(
                select(Employee)
                .where(Employee.company_id == authorization.company.id)
                .order_by(Employee.display_name)
            )
        )
        .scalars()
        .all()
    )
    employee_rows = [
        {
            "id": str(employee.id),
            "employee_number": employee.employee_number,
            "display_name": employee.display_name,
        }
        for employee in employees
    ]
    existing_rows = (
        (
            await session.execute(
                select(HistoricalPayrollImportRow).where(
                    HistoricalPayrollImportRow.company_id == authorization.company.id,
                    HistoricalPayrollImportRow.status == "COMMITTED",
                )
            )
        )
        .scalars()
        .all()
    )
    existing_records: list[dict[str, object]] = [
        {
            "employee_id": str(row.employee_id) if row.employee_id else None,
            "pay_date": row.pay_date.isoformat() if row.pay_date else None,
            "check_number": row.check_number,
            "gross": str(row.gross) if row.gross is not None else None,
            "net": str(row.net) if row.net is not None else None,
        }
        for row in existing_rows
    ]
    historical_rows = (
        (
            await session.execute(
                select(HistoricalPaycheck).where(
                    HistoricalPaycheck.company_id == authorization.company.id
                )
            )
        )
        .scalars()
        .all()
    )
    existing_records.extend(
        {
            "employee_id": str(row.native_employee_id)
            if row.native_employee_id
            else row.source_identity,
            "pay_date": row.pay_date.isoformat() if row.pay_date else None,
            "check_number": row.reference,
            "gross": str(row.gross_wages) if row.gross_wages is not None else None,
            "net": str(row.net_wages) if row.net_wages is not None else None,
        }
        for row in historical_rows
    )
    try:
        preview = preview_historical_payroll(
            content,
            filename=file.filename or "historical-payroll.csv",
            employees=employee_rows,
            existing_records=existing_records,
            column_mapping=requested_mapping,
        )
    except HistoricalPayrollImportError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    now = datetime.now(timezone.utc)
    batch = HistoricalPayrollImportBatch(
        company_id=authorization.company.id,
        source_sha256=preview.source_sha256,
        filename=file.filename or "historical-payroll.csv",
        file_format=preview.file_format,
        mapped_columns=dict(preview.mapped_columns),
        status="preview_ready",
        counts=dict(preview.counts),
        source_totals=dict(preview.source_totals),
        preview_digest=preview.preview_digest,
        created_by_user_id=authorization.user.id,
        created_at=now,
        updated_at=now,
    )
    session.add(batch)
    await session.flush()
    for item in preview.rows:
        session.add(
            HistoricalPayrollImportRow(
                company_id=authorization.company.id,
                batch_id=batch.id,
                row_number=item.row_number,
                row_digest=item.row_digest,
                employee=item.employee,
                employee_id=UUID(item.employee_id) if item.employee_id else None,
                source_employee_reference=item.source_employee_reference,
                period_start=item.period_start,
                period_end=item.period_end,
                pay_date=item.pay_date,
                check_number=item.check_number,
                gross=item.gross,
                net=item.net,
                employee_taxes=item.employee_taxes,
                deductions=item.deductions,
                employer_taxes=item.employer_taxes,
                status=item.status,
                match_reason=item.match_reason,
                duplicate_of=item.duplicate_of,
                errors=list(item.errors),
                source_reference=item.source_reference,
                supporting_document=item.supporting_document,
                source_payload={
                    key: _iso(value) for key, value in item.source_payload.items()
                },
            )
        )
    await session.commit()
    return _preview_payload(preview, batch.id)


@router.post("/manual-draft", status_code=status.HTTP_201_CREATED)
async def create_manual_draft(
    payload: ManualHistoricalPayrollDraft,
    authorization: Read,
    session: Session,
) -> dict[str, object]:
    """Stage a period entered directly in the UI; no file is required."""
    if (
        payload.period_start is None
        or payload.period_end is None
        or payload.pay_date is None
    ):
        raise HTTPException(
            status_code=422,
            detail="period start, period end, and pay date are required",
        )
    if (
        payload.period_end < payload.period_start
        or payload.pay_date < payload.period_end
    ):
        raise HTTPException(
            status_code=422, detail="pay period dates are not chronological"
        )
    employees = (
        (
            await session.execute(
                select(Employee).where(Employee.company_id == authorization.company.id)
            )
        )
        .scalars()
        .all()
    )
    by_number = {
        employee.employee_number.casefold(): employee for employee in employees
    }
    existing = (
        (
            await session.execute(
                select(HistoricalPayrollImportRow).where(
                    HistoricalPayrollImportRow.company_id == authorization.company.id,
                    HistoricalPayrollImportRow.status == "COMMITTED",
                )
            )
        )
        .scalars()
        .all()
    )
    existing_keys = {
        (str(row.employee_id), row.pay_date, row.check_number, row.gross, row.net)
        for row in existing
    }
    source_identity = {
        "contract_version": "historical-payroll-manual-entry/v1",
        "company_id": str(authorization.company.id),
        "period_start": payload.period_start.isoformat(),
        "period_end": payload.period_end.isoformat(),
        "pay_date": payload.pay_date.isoformat(),
        "source_reference": payload.source_reference,
        "lines": [line.model_dump(mode="json") for line in payload.lines],
    }
    source_sha256 = canonical_digest(source_identity)
    batch = HistoricalPayrollImportBatch(
        company_id=authorization.company.id,
        source_sha256=source_sha256,
        filename=f"manual:{payload.source_reference}",
        file_format="manual",
        entry_mode="manual",
        mapped_columns={},
        status="draft",
        counts={},
        source_totals={},
        preview_digest=source_sha256,
        created_by_user_id=authorization.user.id,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    session.add(batch)
    await session.flush()
    statuses: list[str] = []
    gross_values: list[Decimal | None] = []
    net_values: list[Decimal | None] = []
    for row_number, line in enumerate(payload.lines, start=1):
        employee = by_number.get(line.employee_number.casefold())
        errors: list[str] = []
        if employee is None:
            errors.append("employee_unmatched")
        if line.gross is None:
            errors.append("gross_missing")
        if line.net is None:
            errors.append("net_missing")
        if line.gross is not None and line.net is not None and line.net > line.gross:
            errors.append("net_exceeds_gross")
        key = (
            str(employee.id) if employee else "",
            payload.pay_date,
            line.check_number,
            line.gross,
            line.net,
        )
        duplicate = key in existing_keys
        if duplicate:
            errors.append("duplicate_existing_payroll")
        status_value = "DUPLICATE" if duplicate else ("READY" if not errors else "HELD")
        gross_values.append(line.gross)
        net_values.append(line.net)
        line_payload = line.model_dump(mode="json")
        row_digest = canonical_digest(
            {"source": source_sha256, "row_number": row_number, "line": line_payload}
        )
        tax_values = [
            line.federal_withholding,
            line.state_withholding,
            line.social_security,
            line.medicare,
        ]
        calculated_employee_taxes = (
            None
            if all(value is None for value in tax_values)
            else sum((value or Decimal(0) for value in tax_values), Decimal(0))
        )
        employee_taxes = (
            line.employee_taxes
            if line.employee_taxes is not None
            else calculated_employee_taxes
        )
        if (
            line.employee_taxes is not None
            and calculated_employee_taxes is not None
            and line.employee_taxes != calculated_employee_taxes
        ):
            errors.append("employee_taxes_mismatch")
            status_value = "HELD"
        statuses.append(status_value)
        session.add(
            HistoricalPayrollImportRow(
                company_id=authorization.company.id,
                batch_id=batch.id,
                row_number=row_number,
                row_digest=row_digest,
                employee=line.employee_name
                or (employee.display_name if employee else line.employee_number),
                employee_id=employee.id if employee else None,
                period_start=payload.period_start,
                period_end=payload.period_end,
                pay_date=payload.pay_date,
                check_number=line.check_number,
                gross=line.gross,
                net=line.net,
                employee_taxes=employee_taxes,
                deductions=line.deductions,
                employer_taxes=line.employer_taxes,
                status=status_value,
                match_reason="employee_number_match"
                if employee
                else "unresolved_employee",
                duplicate_of="existing-payroll" if duplicate else None,
                errors=sorted(set(errors)),
                source_reference=line.source_reference or payload.source_reference,
                supporting_document=line.supporting_document,
                source_payload={
                    **line_payload,
                    "period_start": payload.period_start.isoformat(),
                    "period_end": payload.period_end.isoformat(),
                    "pay_date": payload.pay_date.isoformat(),
                },
            )
        )

    def total(values: list[Decimal | None]) -> tuple[str, int]:
        unknown = sum(value is None for value in values)
        known_values = [value for value in values if value is not None]
        return (
            "UNKNOWN"
            if unknown
            else str(sum(known_values, Decimal(0)).quantize(Decimal("0.01"))),
            unknown,
        )

    batch.counts = {
        "source_rows": len(statuses),
        "ready": statuses.count("READY"),
        "held": statuses.count("HELD"),
        "duplicates": statuses.count("DUPLICATE"),
    }
    gross_total, gross_unknown = total(gross_values)
    net_total, net_unknown = total(net_values)
    batch.source_totals = {
        "gross": gross_total,
        "gross_unknown_rows": gross_unknown,
        "net": net_total,
        "net_unknown_rows": net_unknown,
    }
    await session.commit()
    return {
        "batch_id": str(batch.id),
        "status": batch.status,
        "entry_mode": "manual",
        "counts": batch.counts,
        "source_totals": batch.source_totals,
        "message": "Draft saved; no payroll or payment was created.",
    }


@router.get("/batches/{batch_id}")
async def get_import_batch(
    batch_id: UUID, authorization: Read, session: Session
) -> dict[str, object]:
    batch = await session.scalar(
        select(HistoricalPayrollImportBatch).where(
            HistoricalPayrollImportBatch.id == batch_id,
            HistoricalPayrollImportBatch.company_id == authorization.company.id,
        )
    )
    if batch is None:
        raise HTTPException(
            status_code=404, detail="historical payroll import batch not found"
        )
    rows = (
        (
            await session.execute(
                select(HistoricalPayrollImportRow)
                .where(
                    HistoricalPayrollImportRow.batch_id == batch.id,
                    HistoricalPayrollImportRow.company_id == authorization.company.id,
                )
                .order_by(HistoricalPayrollImportRow.row_number)
            )
        )
        .scalars()
        .all()
    )
    return {
        "batch_id": str(batch.id),
        "status": batch.status,
        "source_sha256": batch.source_sha256,
        "filename": batch.filename,
        "file_format": batch.file_format,
        "counts": batch.counts,
        "source_totals": batch.source_totals,
        "preview_digest": batch.preview_digest,
        "rows": [
            {
                "row_number": row.row_number,
                "employee": row.employee,
                "employee_id": str(row.employee_id) if row.employee_id else None,
                "period_start": row.period_start.isoformat()
                if row.period_start
                else None,
                "period_end": row.period_end.isoformat() if row.period_end else None,
                "pay_date": row.pay_date.isoformat() if row.pay_date else None,
                "check_number": row.check_number,
                "gross": str(row.gross) if row.gross is not None else None,
                "net": str(row.net) if row.net is not None else None,
                "status": row.status,
                "errors": row.errors,
                "duplicate_of": row.duplicate_of,
                "source_reference": row.source_reference,
                "supporting_document": row.supporting_document,
            }
            for row in rows
        ],
    }


@router.post("/batches/{batch_id}/commit")
async def commit_import(
    batch_id: UUID,
    payload: HistoricalImportCommit,
    authorization: Approve,
    session: Session,
) -> dict[str, object]:
    if payload.confirmation != COMMIT_CONFIRMATION:
        raise HTTPException(
            status_code=400,
            detail=f"type {COMMIT_CONFIRMATION} to record previously-paid evidence",
        )
    batch = await session.scalar(
        select(HistoricalPayrollImportBatch).where(
            HistoricalPayrollImportBatch.id == batch_id,
            HistoricalPayrollImportBatch.company_id == authorization.company.id,
        )
    )
    if batch is None:
        raise HTTPException(
            status_code=404, detail="historical payroll import batch not found"
        )
    if batch.status == "committed":
        return {
            "batch_id": str(batch.id),
            "status": batch.status,
            "replayed": True,
            "payments_created": 0,
        }
    if batch.status not in {"draft", "preview_ready"}:
        raise HTTPException(
            status_code=409,
            detail="only a draft or preview-ready batch can be committed",
        )
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"),
        {"identity": f"historical-payroll-import:{authorization.company.id}"},
    )
    rows = (
        (
            await session.execute(
                select(HistoricalPayrollImportRow).where(
                    HistoricalPayrollImportRow.batch_id == batch.id,
                    HistoricalPayrollImportRow.company_id == authorization.company.id,
                )
            )
        )
        .scalars()
        .all()
    )
    committed_rows = (
        (
            await session.execute(
                select(HistoricalPayrollImportRow).where(
                    HistoricalPayrollImportRow.company_id == authorization.company.id,
                    HistoricalPayrollImportRow.status == "COMMITTED",
                    HistoricalPayrollImportRow.batch_id != batch.id,
                )
            )
        )
        .scalars()
        .all()
    )
    historical_rows = (
        (
            await session.execute(
                select(HistoricalPaycheck).where(
                    HistoricalPaycheck.company_id == authorization.company.id
                )
            )
        )
        .scalars()
        .all()
    )
    existing_keys = {
        (str(row.employee_id or ""), row.pay_date, row.check_number, row.gross, row.net)
        for row in committed_rows
    }
    existing_keys.update(
        (
            str(row.native_employee_id or row.source_identity or ""),
            row.pay_date,
            row.reference,
            row.gross_wages,
            row.net_wages,
        )
        for row in historical_rows
    )
    seen_keys: set[tuple[object, ...]] = set()
    for row in rows:
        if row.status != "READY":
            continue
        key = (
            str(row.employee_id or ""),
            row.pay_date,
            row.check_number,
            row.gross,
            row.net,
        )
        if key in existing_keys or key in seen_keys:
            row.status = "DUPLICATE"
            row.duplicate_of = "commit-time-existing-payroll"
        else:
            seen_keys.add(key)
    held = [row.row_number for row in rows if row.status == "HELD"]
    if held:
        raise HTTPException(
            status_code=409,
            detail={"message": "resolve held rows before commit", "rows": held},
        )
    for row in rows:
        if row.status == "READY":
            row.status = "COMMITTED"
    batch.status = "committed"
    batch.committed_by_user_id = authorization.user.id
    batch.committed_at = datetime.now(timezone.utc)
    batch.updated_at = batch.committed_at
    await session.commit()
    committed = sum(row.status == "COMMITTED" for row in rows)
    duplicates = sum(row.status == "DUPLICATE" for row in rows)
    return {
        "batch_id": str(batch.id),
        "status": "committed",
        "committed_rows": committed,
        "duplicate_rows_not_recreated": duplicates,
        "payments_created": 0,
        "payroll_runs_created": 0,
        "accounting_entries_created": 0,
        "ytd_balances_changed": 0,
    }


@router.post("/batches/{batch_id}/reconcile")
async def reconcile_import(
    batch_id: UUID,
    payload: HistoricalPayrollReconciliationInput,
    authorization: Read,
    session: Session,
) -> dict[str, object]:
    batch = await session.scalar(
        select(HistoricalPayrollImportBatch).where(
            HistoricalPayrollImportBatch.id == batch_id,
            HistoricalPayrollImportBatch.company_id == authorization.company.id,
            HistoricalPayrollImportBatch.status == "committed",
        )
    )
    if batch is None:
        raise HTTPException(
            status_code=409,
            detail="commit the previously-paid historical evidence before reconciliation",
        )
    rows = (
        (
            await session.execute(
                select(HistoricalPayrollImportRow).where(
                    HistoricalPayrollImportRow.batch_id == batch_id,
                    HistoricalPayrollImportRow.company_id == authorization.company.id,
                    HistoricalPayrollImportRow.employee_id == payload.employee_id,
                    HistoricalPayrollImportRow.status == "COMMITTED",
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        raise HTTPException(
            status_code=404,
            detail="no committed historical rows exist for this employee",
        )

    source_totals: dict[str, Decimal | None] = {}
    unresolved: list[str] = []
    for field in _RECONCILIATION_FIELDS:
        total, unknown = _known_total([getattr(row, field) for row in rows])
        source_totals[field] = total
        if unknown:
            unresolved.append(f"{field}_unknown_in_source:{unknown}")
    source_taxable: dict[str, Decimal | None] = {}
    for category, source_key in _TAXABLE_SOURCE_KEYS.items():
        values = [
            _money_from_payload(row.source_payload.get(source_key)) for row in rows
        ]
        total, unknown = _known_total(values)
        source_taxable[category] = total
        if unknown or not any(value is not None for value in values):
            unresolved.append(f"taxable_wages_{category}_unavailable")
    mismatches: list[str] = []
    requested_totals = {
        "gross": payload.gross,
        "net": payload.net,
        "employee_taxes": payload.employee_taxes,
        "deductions": payload.deductions,
        "employer_taxes": payload.employer_taxes,
    }
    for field, requested in requested_totals.items():
        source = source_totals[field]
        if source is not None and source != requested:
            mismatches.append(f"{field}: source={source} submitted={requested}")
    for category, requested in payload.taxable_wages.items():
        source = source_taxable.get(category)
        if source is None:
            unresolved.append(f"taxable_wages_{category}_unavailable")
        elif source != requested:
            mismatches.append(
                f"taxable_wages_{category}: source={source} submitted={requested}"
            )
    if not payload.taxable_wages:
        unresolved.append("taxable_wages_not_provided")
    if not payload.opening_ytd_balances:
        unresolved.append("opening_ytd_balances_not_provided")
    if (
        payload.accounting_action == "reference_existing"
        and not payload.accounting_transaction_refs
    ):
        unresolved.append("existing_accounting_transaction_reference_required")
    status_value = "held" if unresolved or mismatches else "reviewed"
    source_json: dict[str, object] = {
        **_decimal_json(source_totals),
        "row_count": str(len(rows)),
    }
    taxable_json = _decimal_json(source_taxable)
    requested_json: dict[str, object] = {
        key: str(value) for key, value in requested_totals.items()
    }
    opening_json: dict[str, object] = {
        key: str(value) for key, value in payload.opening_ytd_balances.items()
    }
    evidence_digest = canonical_digest(
        {
            "batch_id": str(batch_id),
            "employee_id": str(payload.employee_id),
            "source_totals": source_json,
            "source_taxable_wages": taxable_json,
            "reconciled_totals": requested_json,
            "opening_ytd_balances": opening_json,
            "accounting_transaction_refs": payload.accounting_transaction_refs,
            "evidence_reference": payload.evidence_reference,
        }
    )
    reconciliation = await session.scalar(
        select(HistoricalPayrollReconciliation).where(
            HistoricalPayrollReconciliation.company_id == authorization.company.id,
            HistoricalPayrollReconciliation.batch_id == batch_id,
            HistoricalPayrollReconciliation.employee_id == payload.employee_id,
        )
    )
    if reconciliation is None:
        reconciliation = HistoricalPayrollReconciliation(
            company_id=authorization.company.id,
            batch_id=batch_id,
            employee_id=payload.employee_id,
            created_by_user_id=authorization.user.id,
            created_at=datetime.now(timezone.utc),
        )
        session.add(reconciliation)
    reconciliation.status = status_value
    reconciliation.accounting_action = payload.accounting_action
    reconciliation.source_totals = source_json
    reconciliation.reconciled_totals = requested_json
    reconciliation.taxable_wages = taxable_json
    reconciliation.opening_ytd_balances = opening_json
    reconciliation.accounting_transaction_refs = payload.accounting_transaction_refs
    reconciliation.unresolved_fields = sorted(set(unresolved))
    reconciliation.mismatch_details = mismatches
    reconciliation.evidence_digest = evidence_digest
    reconciliation.updated_at = datetime.now(timezone.utc)
    await session.commit()
    return {
        "reconciliation_id": str(reconciliation.id),
        "status": status_value,
        "source_totals": source_json,
        "source_taxable_wages": taxable_json,
        "unresolved_fields": reconciliation.unresolved_fields,
        "mismatch_details": mismatches,
        "accounting_entries_prepared": 0,
        "accounting_entries_posted": 0,
        "native_ytd_balances_changed": 0,
    }


@router.post("/reconciliations/{reconciliation_id}/approve")
async def approve_reconciliation(
    reconciliation_id: UUID,
    authorization: Approve,
    session: Session,
) -> dict[str, object]:
    reconciliation = await session.scalar(
        select(HistoricalPayrollReconciliation).where(
            HistoricalPayrollReconciliation.id == reconciliation_id,
            HistoricalPayrollReconciliation.company_id == authorization.company.id,
        )
    )
    if reconciliation is None:
        raise HTTPException(
            status_code=404, detail="historical payroll reconciliation not found"
        )
    if (
        reconciliation.status != "reviewed"
        or reconciliation.unresolved_fields
        or reconciliation.mismatch_details
    ):
        raise HTTPException(
            status_code=409,
            detail="only a fully matched reconciliation can be approved",
        )
    reconciliation.status = "reconciled"
    reconciliation.approved_by_user_id = authorization.user.id
    reconciliation.approved_at = datetime.now(timezone.utc)
    reconciliation.updated_at = reconciliation.approved_at
    await session.commit()
    return {
        "reconciliation_id": str(reconciliation.id),
        "status": "reconciled",
        "opening_ytd_balances_ready": True,
        "accounting_entries_prepared": 1
        if reconciliation.accounting_action == "prepare_internal_entry"
        else 0,
        "accounting_entries_posted": 0,
        "native_payroll_inputs_changed": 0,
        "payment_execution": "disabled",
    }


@router.post("/batches/{batch_id}/rows/{row_number}/resolve")
async def resolve_import_row(
    batch_id: UUID,
    row_number: int,
    payload: HistoricalImportRowResolution,
    authorization: Approve,
    session: Session,
) -> dict[str, object]:
    batch = await session.scalar(
        select(HistoricalPayrollImportBatch).where(
            HistoricalPayrollImportBatch.id == batch_id,
            HistoricalPayrollImportBatch.company_id == authorization.company.id,
            HistoricalPayrollImportBatch.status.in_(("draft", "preview_ready")),
        )
    )
    row = await session.scalar(
        select(HistoricalPayrollImportRow).where(
            HistoricalPayrollImportRow.batch_id == batch_id,
            HistoricalPayrollImportRow.company_id == authorization.company.id,
            HistoricalPayrollImportRow.row_number == row_number,
        )
    )
    if batch is None or row is None:
        raise HTTPException(status_code=404, detail="preview row not found")
    employee = await session.scalar(
        select(Employee).where(
            Employee.company_id == authorization.company.id,
            Employee.employee_number == payload.employee_number.strip(),
        )
    )
    if employee is None:
        raise HTTPException(
            status_code=422, detail="employee number was not found in this Company"
        )
    duplicate = await session.scalar(
        select(HistoricalPayrollImportRow.row_number).where(
            HistoricalPayrollImportRow.company_id == authorization.company.id,
            HistoricalPayrollImportRow.batch_id == batch_id,
            HistoricalPayrollImportRow.id != row.id,
            HistoricalPayrollImportRow.employee_id == employee.id,
            HistoricalPayrollImportRow.pay_date == row.pay_date,
            HistoricalPayrollImportRow.check_number == row.check_number,
            HistoricalPayrollImportRow.gross == row.gross,
            HistoricalPayrollImportRow.net == row.net,
        )
    )
    errors = [
        error
        for error in row.errors
        if error not in {"employee_unmatched", "employee_match_ambiguous"}
    ]
    row.employee_id = employee.id
    row.match_reason = "authorized_employee_number_match"
    row.errors = sorted(set(errors))
    row.duplicate_of = f"row:{duplicate}" if duplicate else None
    row.status = "DUPLICATE" if duplicate else ("READY" if not row.errors else "HELD")
    history = list(row.resolution_history or [])
    history.append(
        {
            "actor_user_id": str(authorization.user.id),
            "at": datetime.now(timezone.utc).isoformat(),
            "employee_id": str(employee.id),
            "employee_number": employee.employee_number,
            "reason": payload.reason,
        }
    )
    row.resolution_history = history
    await session.commit()
    return {
        "batch_id": str(batch_id),
        "row_number": row_number,
        "employee_id": str(employee.id),
        "status": row.status,
        "errors": row.errors,
        "duplicate_of": row.duplicate_of,
    }
