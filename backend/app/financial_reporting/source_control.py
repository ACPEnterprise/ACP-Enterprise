"""Read-only tie between a versioned independent ledger and posted movements."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.models import (
    AccountingOperationalException,
    AccountingSourcePopulation,
)
from app.core.config import settings
from app.financial_reporting.repository import (
    LedgerLineFact,
    ReportingContextFact,
    ReportingQualityFact,
)

CONTROL = "accounting-ledger-control/v1"


def _verify_files(
    root: Path,
    pin: str,
    raw_digest: str,
    version: int,
    chart: ReportingContextFact,
    branch_id: UUID | None,
    as_of: date,
    lines: tuple[LedgerLineFact, ...],
) -> str:
    directory = root / "ledger-controls-v1"
    manifest = directory / f"{pin}.json"
    raw = directory / f"{raw_digest}.raw"
    if (
        not root.is_absolute()
        or root.is_symlink()
        or directory.is_symlink()
        or any(path.is_symlink() or not path.is_file() for path in (manifest, raw))
        or raw.stat().st_size == 0
    ):
        return "unavailable"
    with raw.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != raw_digest:
            return "invalid_source"
    with manifest.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != pin:
            return "invalid_manifest"

    # Compare the entire canonical byte sequence by digest. No lossy JSON
    # decoding, decimal tolerance, row coalescing or netting of differences.
    movements = [
        {
            "source_system": line.source_system,
            "source_type": line.source_type,
            "source_identity": line.source_identity,
            "source_digest": line.source_digest,
            "posting_rule_version": line.posting_rule_version,
            "ordinal": line.ordinal,
            "branch_id": str(line.branch_id) if line.branch_id else None,
            "effective_date": line.effective_date.isoformat(),
            "account_id": str(line.account_id),
            "code": line.account_code,
            "classification": line.classification,
            "normal_balance": line.normal_balance,
            "debit": format(line.debit, ".4f"),
            "credit": format(line.credit, ".4f"),
        }
        for line in sorted(
            lines,
            key=lambda row: (
                row.source_system,
                row.source_type,
                row.source_identity,
                row.ordinal,
            ),
        )
    ]
    if any(
        line.debit != Decimal(format(line.debit, ".4f"))
        or line.credit != Decimal(format(line.credit, ".4f"))
        for line in lines
    ):
        return "unsupported_precision"
    document = {
        "contract": CONTROL,
        "version": version,
        "raw_sha256": raw_digest,
        "company_id": str(chart.company_id),
        "branch_id": str(branch_id) if branch_id else None,
        "chart_version_id": str(chart.chart_version_id),
        "currency": chart.currency,
        "basis": chart.accounting_basis,
        "timezone": chart.company_timezone,
        "through": as_of.isoformat(),
        "movements": movements,
    }
    payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    return "matched" if hashlib.sha256(payload).hexdigest() == pin else "difference"


async def source_quality(
    session: AsyncSession,
    *,
    fact: ReportingQualityFact,
    chart: ReportingContextFact,
    branch_id: UUID | None,
    as_of: date,
    lines: tuple[LedgerLineFact, ...],
) -> ReportingQualityFact:
    key = f"{chart.company_id}/{branch_id or 'all'}/{as_of.isoformat()}"
    pin = settings.accounting_ledger_control_pins.get(key)
    if pin is None:
        return fact
    unavailable = replace(fact, control_state="unavailable")
    root = settings.qbo_production_evidence_root
    if not root or not re.fullmatch("[0-9a-f]{64}", pin):
        return unavailable
    try:
        cutoff = datetime.combine(as_of, time.max, ZoneInfo(chart.company_timezone))
    except (ValueError, ZoneInfoNotFoundError):
        return unavailable
    population = await session.scalar(
        select(AccountingSourcePopulation)
        .where(
            AccountingSourcePopulation.company_id == chart.company_id,
            AccountingSourcePopulation.source_system == CONTROL,
            AccountingSourcePopulation.population_key == key,
        )
        .order_by(AccountingSourcePopulation.version.desc())
        .limit(1)
    )
    if (
        population is None
        or population.status != "sealed"
        or population.manifest_digest != pin
        or not re.fullmatch("[0-9a-f]{64}", population.evidence_digest)
        or population.as_of != cutoff
    ):
        return unavailable
    relevant = replace(
        fact,
        control_digest=pin,
        control_version=population.version,
        control_state="difference",
    )
    if population.record_count != len(lines) or not lines:
        return relevant
    holds = (
        await session.execute(
            select(
                AccountingOperationalException.population_id,
                AccountingOperationalException.operation_restriction,
                AccountingOperationalException.family,
                AccountingOperationalException.source_identity,
                AccountingOperationalException.native_identity,
            ).where(
                AccountingOperationalException.company_id == chart.company_id,
                AccountingOperationalException.status.in_(
                    ("open", "held", "recommended")
                ),
            )
        )
    ).all()
    identities = {(row.source_type, row.source_identity) for row in lines}
    families = {row.source_type for row in lines}
    native_ids = {str(pk) for row in lines for pk in (row.journal_id, row.line_id)}
    for owner, restriction, family, identity, native in holds:
        if (
            owner == population.id
            or (restriction == "family" and family in families)
            or (
                restriction == "source_identity"
                and ((family, identity) in identities or native in native_ids)
            )
        ):
            return replace(relevant, control_state="held")
    try:
        state = await asyncio.to_thread(
            _verify_files,
            Path(root),
            pin,
            population.evidence_digest,
            population.version,
            chart,
            branch_id,
            as_of,
            lines,
        )
    except OSError:
        state = "unavailable"
    return replace(relevant, control_state=state)
