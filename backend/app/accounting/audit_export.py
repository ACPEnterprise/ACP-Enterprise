"""Bounded, tenant-safe Accounting audit drill-through and export."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.audit.models import AuditRecord
from app.platform.permissions.authorization import AuthorizationContext

from .errors import AccountingPermissionDenied, AccountingValidation
from .models import (
    AccountingSourcePostingReceipt,
    Journal,
    JournalLine,
    PostingSource,
)

MAX_PAGE_SIZE = 100
MAX_EXPORT_SIZE = 1000
MAX_WINDOW = timedelta(days=366)
SENSITIVE_KEY_PARTS = frozenset(
    {
        "password",
        "secret",
        "token",
        "credential",
        "authorization",
        "cookie",
        "private_key",
        "protected_payload",
        "raw_payload",
    }
)


class AuditModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AccountingAuditLine(AuditModel):
    id: UUID
    ordinal: int
    account_id: UUID
    branch_id: UUID | None
    debit: str
    credit: str
    description: str


class AccountingAuditJournal(AuditModel):
    id: UUID
    status: str
    effective_date: str
    currency: str
    total_debits: str
    total_credits: str
    source_system: str
    source_type: str
    source_identity: str
    source_digest: str
    posting_rule_version: str
    reversal_of_id: UUID | None
    lines: tuple[AccountingAuditLine, ...]


class AccountingAuditSource(AuditModel):
    source_system: str
    source_type: str
    source_identity: str
    source_digest: str
    posting_rule_version: str
    correlation_id: UUID | None
    receipt_id: UUID | None
    receipt_status: str | None
    source_event_id: UUID | None
    fact_digest: str | None


class AccountingAuditEntry(AuditModel):
    id: UUID
    occurred_at: datetime
    action: str
    outcome: str
    actor_user_id: UUID | None
    branch_id: UUID | None
    resource_type: str
    resource_id: UUID | None
    reason_code: str | None
    correlation_id: UUID
    details: dict[str, object]
    journal: AccountingAuditJournal | None
    source: AccountingAuditSource | None
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class AccountingAuditPage(AuditModel):
    entries: tuple[AccountingAuditEntry, ...]
    next_before_at: datetime | None
    next_before_id: UUID | None
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class AccountingAuditExport(AuditModel):
    format: str
    generated_at: datetime
    period_start: datetime
    period_end: datetime
    branch_id: UUID | None
    row_count: int
    total_count: int
    complete: bool
    entries: tuple[AccountingAuditEntry, ...]
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _safe_value(value: object, *, depth: int = 0) -> object:
    if depth > 4:
        return "[depth-limited]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:500]
    if isinstance(value, dict):
        safe: dict[str, object] = {}
        for raw_key, child in sorted(value.items(), key=lambda item: str(item[0])):
            key = str(raw_key)[:100]
            normalized = key.lower().replace("-", "_")
            safe[key] = (
                "[redacted]"
                if any(part in normalized for part in SENSITIVE_KEY_PARTS)
                else _safe_value(child, depth=depth + 1)
            )
        return safe
    if isinstance(value, (list, tuple)):
        return [_safe_value(item, depth=depth + 1) for item in value[:100]]
    return str(value)[:500]


def _safe_details(value: dict[str, object]) -> dict[str, object]:
    result = _safe_value(value)
    if not isinstance(result, dict):
        raise AccountingValidation("Audit details projection is invalid")
    return result


def _journal_reference(record: AuditRecord) -> UUID | None:
    if record.resource_type in {"accounting_journal", "journal"}:
        return record.resource_id
    candidate = record.details.get("journal_id")
    try:
        return UUID(str(candidate)) if candidate else None
    except ValueError:
        return None


class AccountingAuditExportService:
    async def page(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        branch_id: UUID | None,
        start_at: datetime | None,
        end_at: datetime | None,
        before_at: datetime | None,
        before_id: UUID | None,
        limit: int,
    ) -> AccountingAuditPage:
        self._validate(context, branch_id, start_at, end_at, limit, MAX_PAGE_SIZE)
        records = await self._records(
            session,
            context=context,
            branch_id=branch_id,
            start_at=start_at,
            end_at=end_at,
            before_at=before_at,
            before_id=before_id,
            limit=limit,
        )
        entries = tuple(
            [
                await self._entry(
                    session, context=context, branch_id=branch_id, record=record
                )
                for record in records
            ]
        )
        last = entries[-1] if len(entries) == limit else None
        canonical = [entry.model_dump(mode="json") for entry in entries]
        return AccountingAuditPage(
            entries=entries,
            next_before_at=last.occurred_at if last else None,
            next_before_id=last.id if last else None,
            evidence_digest=_digest(canonical),
        )

    async def export(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        branch_id: UUID | None,
        start_at: datetime,
        end_at: datetime,
        limit: int,
        generated_at: datetime,
    ) -> AccountingAuditExport:
        self._validate(context, branch_id, start_at, end_at, limit, MAX_EXPORT_SIZE)
        records = await self._records(
            session,
            context=context,
            branch_id=branch_id,
            start_at=start_at,
            end_at=end_at,
            before_at=None,
            before_id=None,
            limit=limit + 1,
        )
        if len(records) > limit:
            raise AccountingValidation(
                "Audit export exceeds the bounded row limit; use paginated audit "
                "readback or a narrower period"
            )
        entries = tuple(
            [
                await self._entry(
                    session, context=context, branch_id=branch_id, record=record
                )
                for record in records
            ]
        )
        manifest = {
            "format": "accounting-audit-json-v1",
            "period_start": start_at.isoformat(),
            "period_end": end_at.isoformat(),
            "branch_id": str(branch_id) if branch_id else None,
            "row_count": len(entries),
            "total_count": len(entries),
            "complete": True,
            "entries": [entry.model_dump(mode="json") for entry in entries],
        }
        return AccountingAuditExport(
            format="accounting-audit-json-v1",
            generated_at=generated_at,
            period_start=start_at,
            period_end=end_at,
            branch_id=branch_id,
            row_count=len(entries),
            total_count=len(entries),
            complete=True,
            entries=entries,
            evidence_digest=_digest(manifest),
        )

    @staticmethod
    def _validate(
        context: AuthorizationContext,
        branch_id: UUID | None,
        start_at: datetime | None,
        end_at: datetime | None,
        limit: int,
        maximum: int,
    ) -> None:
        if branch_id is not None and branch_id not in context.authorized_branch_ids:
            raise AccountingPermissionDenied("Branch access is required")
        if limit < 1 or limit > maximum:
            raise AccountingValidation("Audit row limit is outside the safe bound")
        for value in (start_at, end_at):
            if value is not None and value.tzinfo is None:
                raise AccountingValidation("Audit timestamps must be timezone-aware")
        if start_at is not None and end_at is not None:
            if start_at >= end_at:
                raise AccountingValidation("Audit period is invalid")
            if end_at - start_at > MAX_WINDOW:
                raise AccountingValidation("Audit period exceeds 366 days")

    async def _records(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        branch_id: UUID | None,
        start_at: datetime | None,
        end_at: datetime | None,
        before_at: datetime | None,
        before_id: UUID | None,
        limit: int,
    ) -> tuple[AuditRecord, ...]:
        query = select(AuditRecord).where(
            AuditRecord.company_id == context.company.id,
            or_(
                AuditRecord.action.startswith("accounting."),
                AuditRecord.action.startswith("qbo.accounting."),
                AuditRecord.resource_type.startswith("accounting_"),
                AuditRecord.action.startswith("payroll_accounting_"),
                AuditRecord.action.startswith("payroll.accounting_"),
                AuditRecord.resource_type.in_(
                    (
                        "payroll_accounting_policy",
                        "payroll_accounting_mapping",
                        "payroll_accounting_fact",
                        "payroll_accounting_consumption",
                    )
                ),
            ),
        )
        if branch_id is not None:
            query = query.where(
                or_(AuditRecord.branch_id.is_(None), AuditRecord.branch_id == branch_id)
            )
        else:
            query = query.where(
                or_(
                    AuditRecord.branch_id.is_(None),
                    AuditRecord.branch_id.in_(context.authorized_branch_ids),
                )
            )
        if start_at is not None:
            query = query.where(AuditRecord.occurred_at >= start_at)
        if end_at is not None:
            query = query.where(AuditRecord.occurred_at < end_at)
        if before_at is not None:
            if before_id is None:
                query = query.where(AuditRecord.occurred_at < before_at)
            else:
                query = query.where(
                    or_(
                        AuditRecord.occurred_at < before_at,
                        (AuditRecord.occurred_at == before_at)
                        & (AuditRecord.id < before_id),
                    )
                )
        return tuple(
            (
                await session.scalars(
                    query.order_by(
                        AuditRecord.occurred_at.desc(), AuditRecord.id.desc()
                    ).limit(limit)
                )
            ).all()
        )

    async def _entry(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        branch_id: UUID | None,
        record: AuditRecord,
    ) -> AccountingAuditEntry:
        journal_id = _journal_reference(record)
        journal_view = None
        source_view = None
        if journal_id is not None:
            journal = await session.scalar(
                select(Journal).where(
                    Journal.company_id == context.company.id, Journal.id == journal_id
                )
            )
            if journal is not None:
                allowed = (
                    (branch_id,)
                    if branch_id is not None
                    else tuple(context.authorized_branch_ids)
                )
                lines = tuple(
                    (
                        await session.scalars(
                            select(JournalLine)
                            .where(
                                JournalLine.company_id == context.company.id,
                                JournalLine.journal_id == journal.id,
                                or_(
                                    JournalLine.branch_id.is_(None),
                                    JournalLine.branch_id.in_(allowed),
                                ),
                            )
                            .order_by(JournalLine.ordinal)
                        )
                    ).all()
                )
                if lines:
                    journal_view = AccountingAuditJournal(
                        id=journal.id,
                        status=journal.status,
                        effective_date=journal.effective_date.isoformat(),
                        currency=journal.currency,
                        total_debits=str(
                            sum((line.debit for line in lines), start=Decimal(0))
                        ),
                        total_credits=str(
                            sum((line.credit for line in lines), start=Decimal(0))
                        ),
                        source_system=journal.source_system,
                        source_type=journal.source_type,
                        source_identity=journal.source_identity,
                        source_digest=journal.source_digest,
                        posting_rule_version=journal.posting_rule_version,
                        reversal_of_id=journal.reversal_of_id,
                        lines=tuple(
                            AccountingAuditLine(
                                id=line.id,
                                ordinal=line.ordinal,
                                account_id=line.account_id,
                                branch_id=line.branch_id,
                                debit=str(line.debit),
                                credit=str(line.credit),
                                description=line.description,
                            )
                            for line in lines
                        ),
                    )
                    posting = await session.scalar(
                        select(PostingSource).where(
                            PostingSource.company_id == context.company.id,
                            PostingSource.journal_id == journal.id,
                        )
                    )
                    receipt = await session.scalar(
                        select(AccountingSourcePostingReceipt).where(
                            AccountingSourcePostingReceipt.company_id
                            == context.company.id,
                            AccountingSourcePostingReceipt.journal_id == journal.id,
                        )
                    )
                    source_view = AccountingAuditSource(
                        source_system=(
                            posting.source_system if posting else journal.source_system
                        ),
                        source_type=(
                            posting.source_type if posting else journal.source_type
                        ),
                        source_identity=(
                            posting.source_identity
                            if posting
                            else journal.source_identity
                        ),
                        source_digest=(
                            posting.source_digest if posting else journal.source_digest
                        ),
                        posting_rule_version=(
                            posting.posting_rule_version
                            if posting
                            else journal.posting_rule_version
                        ),
                        correlation_id=posting.correlation_id if posting else None,
                        receipt_id=receipt.id if receipt else None,
                        receipt_status=receipt.status if receipt else None,
                        source_event_id=receipt.source_event_id if receipt else None,
                        fact_digest=receipt.fact_digest if receipt else None,
                    )
        canonical: dict[str, Any] = {
            "id": str(record.id),
            "occurred_at": record.occurred_at.isoformat(),
            "action": record.action,
            "outcome": record.outcome,
            "actor_user_id": str(record.actor_user_id)
            if record.actor_user_id
            else None,
            "branch_id": str(record.branch_id) if record.branch_id else None,
            "resource_type": record.resource_type,
            "resource_id": str(record.resource_id) if record.resource_id else None,
            "reason_code": record.reason_code,
            "correlation_id": str(record.correlation_id),
            "details": _safe_details(record.details),
            "journal": journal_view.model_dump(mode="json") if journal_view else None,
            "source": source_view.model_dump(mode="json") if source_view else None,
        }
        return AccountingAuditEntry(
            **canonical,
            evidence_digest=_digest(canonical),
        )


accounting_audit_export_service = AccountingAuditExportService()
