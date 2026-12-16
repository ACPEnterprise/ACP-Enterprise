"""Tenant-scoped reconciliation of the native A/R subledger to its GL control."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.models import (
    ControlAccountAssignment,
    Journal,
    JournalLine,
)
from app.invoicing.models import ARLedgerEntry, Invoice


class ArInvoiceFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    invoice_id: UUID
    branch_id: UUID
    currency: str
    total_amount: Decimal


class ArEntryFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    entry_id: UUID
    invoice_id: UUID
    branch_id: UUID
    entry_type: str
    amount: Decimal
    currency: str
    source_id: UUID
    source_version: int


class ArControlLineFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    line_id: UUID
    branch_id: UUID | None
    currency: str
    debit: Decimal
    credit: Decimal


class SourceArchiveBoundary(BaseModel):
    included_in_native_balance: Literal[False] = False
    authority: Literal["READ_ONLY_SOURCE_ARCHIVE"] = "READ_ONLY_SOURCE_ARCHIVE"
    disclosure: str = (
        "Historical source archive amounts are excluded from native A/R arithmetic; "
        "governed opening-state admission is required before they affect native balances."
    )


class ArReconciliationProjection(BaseModel):
    company_id: UUID
    branch_id: UUID | None
    included_branch_ids: tuple[UUID, ...]
    as_of: date
    currency: str | None
    state: Literal["RECONCILED", "VARIANCE", "INCOMPLETE_EVIDENCE"]
    native_subledger_balance: Decimal | None
    native_control_balance: Decimal | None
    variance: Decimal | None
    invoice_count: int
    entry_count: int
    control_line_count: int
    evidence_exceptions: tuple[str, ...]
    operational_restriction: Literal["NONE", "AFFECTED_AR_OPERATIONS_HELD"]
    source_archive: SourceArchiveBoundary = SourceArchiveBoundary()


def reconcile_native_ar(
    *,
    company_id: UUID,
    branch_id: UUID | None,
    included_branch_ids: frozenset[UUID],
    as_of: date,
    chart_currency: str,
    control_account_count: int,
    invoices: tuple[ArInvoiceFact, ...],
    entries: tuple[ArEntryFact, ...],
    control_lines: tuple[ArControlLineFact, ...],
) -> ArReconciliationProjection:
    """Build an exact A/R control projection, failing closed on incomplete evidence."""
    exceptions: list[str] = []
    if control_account_count != 1:
        exceptions.append(
            "AR_CONTROL_ASSIGNMENT_MISSING"
            if control_account_count == 0
            else "AR_CONTROL_ASSIGNMENT_AMBIGUOUS"
        )

    invoice_ids = [row.invoice_id for row in invoices]
    if len(set(invoice_ids)) != len(invoice_ids):
        exceptions.append("DUPLICATE_INVOICE_EVIDENCE")

    entry_ids = [row.entry_id for row in entries]
    entry_sources = [
        (row.entry_type, row.source_id, row.source_version) for row in entries
    ]
    if len(set(entry_ids)) != len(entry_ids) or len(set(entry_sources)) != len(
        entry_sources
    ):
        exceptions.append("DUPLICATE_AR_ENTRY_EVIDENCE")

    known_invoice_ids = set(invoice_ids)
    if any(row.invoice_id not in known_invoice_ids for row in entries):
        exceptions.append("ORPHAN_AR_ENTRY_EVIDENCE")

    obligations = Counter(
        row.invoice_id for row in entries if row.entry_type == "obligation"
    )
    if any(obligations[invoice_id] != 1 for invoice_id in known_invoice_ids):
        exceptions.append("INVOICE_OBLIGATION_EVIDENCE_INCOMPLETE")
    invoice_amounts = {row.invoice_id: row.total_amount for row in invoices}
    if any(
        row.entry_type == "obligation"
        and row.amount != invoice_amounts.get(row.invoice_id)
        for row in entries
    ):
        exceptions.append("INVOICE_OBLIGATION_AMOUNT_CONFLICT")
    if any(
        not row.total_amount.is_finite() or row.total_amount < 0 for row in invoices
    ) or any(not row.amount.is_finite() for row in entries):
        exceptions.append("AR_AMOUNT_EVIDENCE_INVALID")
    currencies = {
        *(row.currency for row in invoices),
        *(row.currency for row in entries),
        *(row.currency for row in control_lines),
    }
    if any(currency != chart_currency for currency in currencies):
        exceptions.append("MULTI_CURRENCY_OR_CHART_CURRENCY_CONFLICT")

    if branch_id is not None and any(
        row.branch_id != branch_id for row in (*invoices, *entries)
    ):
        exceptions.append("BRANCH_SCOPE_EVIDENCE_CONFLICT")
    if branch_id is not None and any(
        row.branch_id != branch_id for row in control_lines
    ):
        exceptions.append("BRANCH_SCOPE_CONTROL_CONFLICT")

    if exceptions:
        return ArReconciliationProjection(
            company_id=company_id,
            branch_id=branch_id,
            included_branch_ids=tuple(sorted(included_branch_ids, key=str)),
            as_of=as_of,
            currency=None,
            state="INCOMPLETE_EVIDENCE",
            native_subledger_balance=None,
            native_control_balance=None,
            variance=None,
            invoice_count=len(invoices),
            entry_count=len(entries),
            control_line_count=len(control_lines),
            evidence_exceptions=tuple(sorted(set(exceptions))),
            operational_restriction="AFFECTED_AR_OPERATIONS_HELD",
        )

    subledger = sum((row.amount for row in entries), Decimal("0.00"))
    control = sum((row.debit - row.credit for row in control_lines), Decimal("0.00"))
    variance = control - subledger
    state = "RECONCILED" if variance == 0 else "VARIANCE"
    return ArReconciliationProjection(
        company_id=company_id,
        branch_id=branch_id,
        included_branch_ids=tuple(sorted(included_branch_ids, key=str)),
        as_of=as_of,
        currency=chart_currency,
        state=state,
        native_subledger_balance=subledger,
        native_control_balance=control,
        variance=variance,
        invoice_count=len(invoices),
        entry_count=len(entries),
        control_line_count=len(control_lines),
        evidence_exceptions=(),
        operational_restriction=(
            "NONE" if state == "RECONCILED" else "AFFECTED_AR_OPERATIONS_HELD"
        ),
    )


class ArReconciliationService:
    async def project(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        authorized_branch_ids: frozenset[UUID],
        as_of: date,
        chart_currency: str,
        company_timezone: str,
        branch_id: UUID | None,
    ) -> ArReconciliationProjection:
        branches = (
            frozenset({branch_id}) if branch_id is not None else authorized_branch_ids
        )
        cutoff = datetime.combine(
            as_of, time.max, tzinfo=ZoneInfo(company_timezone)
        ).astimezone(timezone.utc)

        assignments = tuple(
            (
                await session.scalars(
                    select(ControlAccountAssignment).where(
                        ControlAccountAssignment.company_id == company_id,
                        ControlAccountAssignment.control_role == "accounts_receivable",
                        ControlAccountAssignment.effective_from <= as_of,
                        or_(
                            ControlAccountAssignment.effective_to.is_(None),
                            ControlAccountAssignment.effective_to >= as_of,
                        ),
                    )
                )
            ).all()
        )
        control_ids = {row.account_id for row in assignments}
        invoice_rows = tuple(
            (
                await session.scalars(
                    select(Invoice).where(
                        Invoice.company_id == company_id,
                        Invoice.branch_id.in_(branches),
                        Invoice.issued_at.is_not(None),
                        Invoice.issued_at <= cutoff,
                    )
                )
            ).all()
        )
        entry_rows = tuple(
            (
                await session.scalars(
                    select(ARLedgerEntry).where(
                        ARLedgerEntry.company_id == company_id,
                        ARLedgerEntry.branch_id.in_(branches),
                        ARLedgerEntry.occurred_at <= cutoff,
                    )
                )
            ).all()
        )
        control_rows = ()
        if len(control_ids) == 1:
            control_rows = tuple(
                (
                    await session.execute(
                        select(JournalLine, Journal)
                        .join(
                            Journal,
                            and_(
                                Journal.company_id == JournalLine.company_id,
                                Journal.id == JournalLine.journal_id,
                            ),
                        )
                        .where(
                            JournalLine.company_id == company_id,
                            JournalLine.account_id == next(iter(control_ids)),
                            Journal.status == "posted",
                            Journal.effective_date <= as_of,
                            or_(
                                JournalLine.branch_id.is_(None),
                                JournalLine.branch_id.in_(branches),
                            ),
                        )
                    )
                ).all()
            )

        return reconcile_native_ar(
            company_id=company_id,
            branch_id=branch_id,
            included_branch_ids=branches,
            as_of=as_of,
            chart_currency=chart_currency,
            control_account_count=len(control_ids),
            invoices=tuple(
                ArInvoiceFact(
                    invoice_id=row.id,
                    branch_id=row.branch_id,
                    currency=row.currency,
                    total_amount=row.total_amount,
                )
                for row in invoice_rows
            ),
            entries=tuple(
                ArEntryFact(
                    entry_id=row.id,
                    invoice_id=row.invoice_id,
                    branch_id=row.branch_id,
                    entry_type=row.entry_type,
                    amount=row.amount,
                    currency=row.currency,
                    source_id=row.source_id,
                    source_version=row.source_version,
                )
                for row in entry_rows
            ),
            control_lines=tuple(
                ArControlLineFact(
                    line_id=line.id,
                    branch_id=line.branch_id,
                    currency=journal.currency,
                    debit=line.debit,
                    credit=line.credit,
                )
                for line, journal in control_rows
            ),
        )


ar_reconciliation_service = ArReconciliationService()
