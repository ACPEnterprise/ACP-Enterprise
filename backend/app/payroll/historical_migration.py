"""Fail-closed admission of sealed All County paycheck history."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.employees.models import Employee
from app.qbo_source.historical_archive import (
    historical_archive_catalog,
    historical_payroll_records,
)

from .models import HistoricalPaycheck, HistoricalPayrollIdentity

EXPECTED_PAYCHECKS = 709
EXPECTED_IDENTITIES = 30
NAMESPACE = UUID("d4eddfb5-4798-4da7-9ea3-883685845f7c")
LIMITATIONS = [
    "historical_source_evidence_only",
    "no_payroll_execution_authority",
    "no_employee_tax_detail_in_source",
    "no_employer_tax_detail_in_source",
    "no_deduction_detail_in_source",
    "no_compensation_basis_or_rate_in_source",
    "no_timecard_or_commission_detail_in_source",
    "no_authoritative_ytd_detail_in_source",
    "payroll_summary_and_paycheck_history_coverage_conflict_preserved",
]


def _normalized_name(value: object) -> str:
    return " ".join(str(value or "").casefold().split())


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _money(value: object) -> Decimal | None:
    if value in {None, ""}:
        return None
    try:
        return Decimal(str(value).replace(",", "").replace("$", "")).quantize(
            Decimal("0.01")
        )
    except (InvalidOperation, ValueError) as error:
        raise ValueError("historical_paycheck_money_invalid") from error


def _date(value: object) -> date | None:
    if value in {None, ""}:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as error:
        raise ValueError("historical_paycheck_date_invalid") from error


@dataclass(frozen=True)
class IdentityPlan:
    source_identity: str
    display_name: str
    normalized_name: str
    native_employee_id: UUID | None
    resolution_state: str
    resolution_reason: str
    evidence_digest: str


@dataclass(frozen=True)
class PaycheckPlan:
    source_identity: str
    identity_source: str
    native_employee_id: UUID | None
    source_file_sha256: str
    row_sha256: str
    source_row_number: int
    pay_date: date | None
    gross_wages: Decimal | None
    net_wages: Decimal | None
    payment_method: str | None
    reference: str | None
    source_status: str | None
    migration_digest: str


@dataclass(frozen=True)
class MigrationPlan:
    identities: tuple[IdentityPlan, ...]
    paychecks: tuple[PaycheckPlan, ...]
    aggregate_gross: Decimal
    aggregate_net: Decimal
    gross_2026: Decimal
    net_2026: Decimal
    source_manifest_sha256: str


def build_plan(
    *,
    archive_root: Path,
    employees: Sequence[Employee],
) -> MigrationPlan:
    catalog = historical_archive_catalog(root=archive_root)
    result = historical_payroll_records(
        root=archive_root, query=None, offset=0, limit=EXPECTED_PAYCHECKS + 1
    )
    records = result.get("records")
    if result.get("total") != EXPECTED_PAYCHECKS or not isinstance(records, list):
        raise ValueError("historical_paycheck_count_mismatch")

    by_name: dict[str, list[Employee]] = {}
    for employee in employees:
        by_name.setdefault(_normalized_name(employee.display_name), []).append(employee)

    grouped: dict[str, list[Mapping[str, object]]] = {}
    display_names: dict[str, str] = {}
    for raw in records:
        if not isinstance(raw, Mapping):
            raise TypeError("historical_paycheck_record_invalid")
        normalized = _normalized_name(raw.get("name"))
        if not normalized:
            raise ValueError("historical_paycheck_identity_missing")
        grouped.setdefault(normalized, []).append(raw)
        display_names.setdefault(normalized, str(raw.get("name")))
    if len(grouped) != EXPECTED_IDENTITIES:
        raise ValueError("historical_payroll_identity_count_mismatch")

    identities: list[IdentityPlan] = []
    identity_by_name: dict[str, IdentityPlan] = {}
    for normalized, rows in sorted(grouped.items()):
        candidates = by_name.get(normalized, [])
        if normalized == "alex donahue":
            candidates = [item for item in candidates if item.status == "active"]
        if len(candidates) == 1:
            employee_id = candidates[0].id
            state = "MATCHED"
            reason = "exact_normalized_name_single_native_employee"
        elif not candidates:
            employee_id = None
            state = "UNRESOLVED"
            reason = "no_exact_native_employee"
        else:
            employee_id = None
            state = "QUARANTINED"
            reason = "multiple_exact_native_employees"
        source_identity = _digest(
            {"source_system": "QBO_MANUAL_PAYCHECK_HISTORY", "name": normalized}
        )
        identity = IdentityPlan(
            source_identity=source_identity,
            display_name=display_names[normalized],
            normalized_name=normalized,
            native_employee_id=employee_id,
            resolution_state=state,
            resolution_reason=reason,
            evidence_digest=_digest(
                sorted(str(item.get("row_sha256")) for item in rows)
            ),
        )
        identities.append(identity)
        identity_by_name[normalized] = identity

    paychecks: list[PaycheckPlan] = []
    for raw in records:
        identity = identity_by_name[_normalized_name(raw.get("name"))]
        material = {
            "source_identity": raw.get("source_identity"),
            "identity_source": identity.source_identity,
            "source_file_sha256": raw.get("source_file_sha256"),
            "row_sha256": raw.get("row_sha256"),
            "source_row_number": raw.get("source_row_number"),
            "pay_date": raw.get("transaction_date"),
            "gross_wages": raw.get("amount"),
            "net_wages": raw.get("net_amount"),
            "payment_method": raw.get("payment_method"),
            "reference": raw.get("reference"),
            "source_status": raw.get("status"),
        }
        paychecks.append(
            PaycheckPlan(
                source_identity=str(raw["source_identity"]),
                identity_source=identity.source_identity,
                native_employee_id=identity.native_employee_id,
                source_file_sha256=str(raw["source_file_sha256"]),
                row_sha256=str(raw["row_sha256"]),
                source_row_number=int(str(raw["source_row_number"])),
                pay_date=_date(raw.get("transaction_date")),
                gross_wages=_money(raw.get("amount")),
                net_wages=_money(raw.get("net_amount")),
                payment_method=str(raw["payment_method"])
                if raw.get("payment_method") not in {None, ""}
                else None,
                reference=str(raw["reference"])
                if raw.get("reference") not in {None, ""}
                else None,
                source_status=str(raw["status"])
                if raw.get("status") not in {None, ""}
                else None,
                migration_digest=_digest(material),
            )
        )
    gross = sum((item.gross_wages or Decimal(0) for item in paychecks), Decimal(0))
    net = sum((item.net_wages or Decimal(0) for item in paychecks), Decimal(0))
    gross_2026 = sum(
        (
            item.gross_wages or Decimal(0)
            for item in paychecks
            if item.pay_date and item.pay_date.year == 2026
        ),
        Decimal(0),
    )
    net_2026 = sum(
        (
            item.net_wages or Decimal(0)
            for item in paychecks
            if item.pay_date and item.pay_date.year == 2026
        ),
        Decimal(0),
    )
    return MigrationPlan(
        identities=tuple(identities),
        paychecks=tuple(paychecks),
        aggregate_gross=gross,
        aggregate_net=net,
        gross_2026=gross_2026,
        net_2026=net_2026,
        source_manifest_sha256=str(catalog["custody_manifest_sha256"]),
    )


async def apply_plan(
    *, session: AsyncSession, company_id: UUID, plan: MigrationPlan
) -> dict[str, object]:
    identity_ids: dict[str, UUID] = {}
    created_identities = created_paychecks = 0
    for item in plan.identities:
        row = await session.scalar(
            select(HistoricalPayrollIdentity).where(
                HistoricalPayrollIdentity.company_id == company_id,
                HistoricalPayrollIdentity.source_system
                == "QBO_MANUAL_PAYCHECK_HISTORY",
                HistoricalPayrollIdentity.source_identity == item.source_identity,
            )
        )
        if row is None:
            row = HistoricalPayrollIdentity(
                id=uuid5(NAMESPACE, f"{company_id}:identity:{item.source_identity}"),
                company_id=company_id,
                source_system="QBO_MANUAL_PAYCHECK_HISTORY",
                **item.__dict__,
            )
            session.add(row)
            created_identities += 1
        elif row.evidence_digest != item.evidence_digest:
            raise ValueError("historical_payroll_identity_evidence_drift")
        else:
            row.native_employee_id = item.native_employee_id
            row.resolution_state = item.resolution_state
            row.resolution_reason = item.resolution_reason
        identity_ids[item.source_identity] = row.id

    for item in plan.paychecks:
        row = await session.scalar(
            select(HistoricalPaycheck).where(
                HistoricalPaycheck.company_id == company_id,
                HistoricalPaycheck.source_identity == item.source_identity,
            )
        )
        if row is None:
            row = HistoricalPaycheck(
                id=uuid5(NAMESPACE, f"{company_id}:paycheck:{item.source_identity}"),
                company_id=company_id,
                historical_identity_id=identity_ids[item.identity_source],
                limitations=LIMITATIONS,
                **{
                    key: value
                    for key, value in item.__dict__.items()
                    if key != "identity_source"
                },
            )
            session.add(row)
            created_paychecks += 1
        elif row.migration_digest != item.migration_digest:
            raise ValueError("historical_paycheck_evidence_drift")
    await session.flush()
    return {
        "identities": len(plan.identities),
        "paychecks": len(plan.paychecks),
        "created_identities": created_identities,
        "created_paychecks": created_paychecks,
        "matched_identities": sum(
            item.resolution_state == "MATCHED" for item in plan.identities
        ),
        "unresolved_identities": sum(
            item.resolution_state != "MATCHED" for item in plan.identities
        ),
        "aggregate_gross": str(plan.aggregate_gross),
        "aggregate_net": str(plan.aggregate_net),
        "gross_2026": str(plan.gross_2026),
        "net_2026": str(plan.net_2026),
        "source_manifest_sha256": plan.source_manifest_sha256,
    }
