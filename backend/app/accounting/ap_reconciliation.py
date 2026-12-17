"""Tenant-scoped reconciliation of the native A/P subledger to its GL control."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.models import ControlAccountAssignment, Journal, JournalLine
from app.accounts_payable.models import (
    APSubledgerEntry,
    CreditApplication,
    Disbursement,
    DisbursementApplication,
    VendorBill,
    VendorCredit,
)


class ApBillFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    bill_id: UUID
    branch_id: UUID
    currency: str
    total_amount: Decimal
    vendor_id: UUID | None = None
    bill_date: date | None = None


class ApEntryFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    vendor_id: UUID | None = None
    effective_date: date | None = None
    entry_id: UUID
    branch_id: UUID | None
    entry_type: str
    amount: Decimal
    currency: str
    source_id: UUID


class ApApplicationFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    application_id: UUID
    bill_id: UUID
    source_id: UUID
    kind: Literal["credit", "disbursement"]
    status: str
    amount: Decimal


class ApSourceFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    vendor_id: UUID | None = None
    branch_id: UUID | None = None
    effective_date: date | None = None
    source_id: UUID
    kind: Literal["credit", "disbursement"]
    currency: str
    amount: Decimal


class ApControlLineFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    line_id: UUID
    branch_id: UUID | None
    currency: str
    debit: Decimal
    credit: Decimal


class ApSourceArchiveBoundary(BaseModel):
    included_in_native_balance: Literal[False] = False
    authority: Literal["READ_ONLY_SOURCE_ARCHIVE"] = "READ_ONLY_SOURCE_ARCHIVE"
    disclosure: str = (
        "Historical QuickBooks source archive amounts are excluded from native A/P "
        "arithmetic; governed opening-state admission is required before they affect "
        "native balances."
    )


class ApReconciliationProjection(BaseModel):
    company_id: UUID
    branch_id: UUID | None
    included_branch_ids: tuple[UUID, ...]
    as_of: date
    currency: str | None
    state: Literal["RECONCILED", "VARIANCE", "INCOMPLETE_EVIDENCE"]
    native_subledger_balance: Decimal | None
    native_control_balance: Decimal | None
    variance: Decimal | None
    bill_count: int
    entry_count: int
    application_count: int
    control_line_count: int
    evidence_exceptions: tuple[str, ...]
    operational_restriction: Literal["NONE", "AFFECTED_AP_OPERATIONS_HELD"]
    external_payment_action: Literal[False] = False
    source_archive: ApSourceArchiveBoundary = ApSourceArchiveBoundary()


def _valid_entry_date(entry: ApEntryFact, issued: date | None) -> bool:
    if issued is None or entry.effective_date is None:
        return entry.effective_date == issued
    if entry.entry_type in {"bill_reversal", "disbursement_reversal"}:
        return entry.effective_date >= issued
    return entry.effective_date == issued


def _application_matches(
    bill: ApBillFact, source: ApSourceFact, entries: list[ApEntryFact]
) -> bool:
    if bill.vendor_id != source.vendor_id:
        return False
    if source.branch_id is not None and source.branch_id != bill.branch_id:
        return False
    for entry in entries:
        if entry.branch_id != bill.branch_id or entry.vendor_id != bill.vendor_id:
            return False
        if (
            source.kind == "disbursement"
            and entry.effective_date != source.effective_date
        ):
            return False
        for earliest in (bill.bill_date, source.effective_date):
            if earliest is not None and (
                entry.effective_date is None or entry.effective_date < earliest
            ):
                return False
    return True


def reconcile_native_ap(
    *,
    company_id: UUID,
    branch_id: UUID | None,
    included_branch_ids: frozenset[UUID],
    as_of: date,
    chart_currency: str,
    control_account_count: int,
    bills: tuple[ApBillFact, ...],
    entries: tuple[ApEntryFact, ...],
    applications: tuple[ApApplicationFact, ...],
    sources: tuple[ApSourceFact, ...],
    control_lines: tuple[ApControlLineFact, ...],
) -> ApReconciliationProjection:
    """Build an exact native A/P projection; never infer around missing evidence."""
    exceptions: list[str] = []
    if control_account_count != 1:
        exceptions.append(
            "AP_CONTROL_ASSIGNMENT_MISSING"
            if control_account_count == 0
            else "AP_CONTROL_ASSIGNMENT_AMBIGUOUS"
        )

    bill_ids = [row.bill_id for row in bills]
    if len(set(bill_ids)) != len(bill_ids):
        exceptions.append("DUPLICATE_BILL_EVIDENCE")
    entry_ids = [row.entry_id for row in entries]
    entry_sources = [(row.entry_type, row.source_id) for row in entries]
    if len(set(entry_ids)) != len(entry_ids) or len(set(entry_sources)) != len(
        entry_sources
    ):
        exceptions.append("DUPLICATE_AP_ENTRY_EVIDENCE")
    application_ids = [row.application_id for row in applications]
    if len(set(application_ids)) != len(application_ids):
        exceptions.append("DUPLICATE_AP_APPLICATION_EVIDENCE")
    source_keys = [(row.kind, row.source_id) for row in sources]
    if len(set(source_keys)) != len(source_keys):
        exceptions.append("DUPLICATE_AP_SOURCE_EVIDENCE")

    known_bills = set(bill_ids)
    obligations = Counter(row.source_id for row in entries if row.entry_type == "bill")
    if any(obligations[bill_id] != 1 for bill_id in known_bills):
        exceptions.append("BILL_OBLIGATION_EVIDENCE_INCOMPLETE")
    bill_amounts = {row.bill_id: row.total_amount for row in bills}
    if any(
        row.entry_type == "bill" and row.amount != bill_amounts.get(row.source_id)
        for row in entries
    ):
        exceptions.append("BILL_OBLIGATION_AMOUNT_CONFLICT")
    if any(
        row.entry_type == "bill_reversal"
        and row.amount != -bill_amounts.get(row.source_id, Decimal("NaN"))
        for row in entries
    ):
        exceptions.append("BILL_REVERSAL_AMOUNT_CONFLICT")
    if any(
        row.entry_type in {"bill", "bill_reversal"} and row.source_id not in known_bills
        for row in entries
    ):
        exceptions.append("ORPHAN_AP_ENTRY_EVIDENCE")

    known_applications = {(row.kind, row.application_id) for row in applications}
    required_applications = {
        ("credit", row.source_id)
        for row in entries
        if row.entry_type in {"credit_application", "credit_unapplication"}
    } | {
        ("disbursement", row.source_id)
        for row in entries
        if row.entry_type == "disbursement"
    }
    if required_applications - known_applications:
        exceptions.append("ORPHAN_AP_APPLICATION_EVIDENCE")
    if known_applications - required_applications:
        exceptions.append("AP_APPLICATION_ENTRY_EVIDENCE_MISSING")
    if any(row.bill_id not in known_bills for row in applications):
        exceptions.append("AP_APPLICATION_BILL_EVIDENCE_MISSING")
    if any(
        row.status not in {"applied", "unapplied", "reversed"} for row in applications
    ):
        exceptions.append("AP_APPLICATION_STATUS_EVIDENCE_AMBIGUOUS")

    known_sources = {(row.kind, row.source_id) for row in sources}
    if any((row.kind, row.source_id) not in known_sources for row in applications):
        exceptions.append("AP_APPLICATION_SOURCE_EVIDENCE_MISSING")
    required_sources = {
        ("credit", row.source_id) for row in entries if row.entry_type == "credit"
    } | {
        ("disbursement", row.source_id)
        for row in entries
        if row.entry_type == "disbursement_reversal"
    }
    if required_sources - known_sources:
        exceptions.append("ORPHAN_AP_SOURCE_EVIDENCE")
    credit_source_ids = {row.source_id for row in sources if row.kind == "credit"}
    credited_entry_ids = {
        row.source_id for row in entries if row.entry_type == "credit"
    }
    if credit_source_ids - credited_entry_ids:
        exceptions.append("CREDIT_ENTRY_EVIDENCE_MISSING")

    entries_by_application: dict[UUID, list[ApEntryFact]] = defaultdict(list)
    for entry in entries:
        if entry.entry_type in {
            "credit_application",
            "credit_unapplication",
            "disbursement",
        }:
            entries_by_application[entry.source_id].append(entry)
    bills_by_id = {row.bill_id: row for row in bills}
    sources_by_id = {(row.kind, row.source_id): row for row in sources}
    for entry in entries:
        if entry.entry_type in {"bill", "bill_reversal"}:
            obligation = bills_by_id.get(entry.source_id)
            if obligation is None:
                continue  # Already identified as an orphan.
            if (
                entry.vendor_id != obligation.vendor_id
                or entry.branch_id != obligation.branch_id
                or not _valid_entry_date(entry, obligation.bill_date)
            ):
                exceptions.append("AP_OBLIGATION_SCOPE_OR_DATE_CONFLICT")
        elif entry.entry_type in {"credit", "disbursement_reversal"}:
            kind = "credit" if entry.entry_type == "credit" else "disbursement"
            origin = sources_by_id.get((kind, entry.source_id))
            if origin and (
                entry.vendor_id != origin.vendor_id
                or (
                    origin.branch_id is not None and entry.branch_id != origin.branch_id
                )
                or not _valid_entry_date(entry, origin.effective_date)
            ):
                exceptions.append("AP_SOURCE_SCOPE_OR_DATE_CONFLICT")
    applied: dict[tuple[str, UUID], Decimal] = defaultdict(Decimal)
    for application in applications:
        application_entries = entries_by_application[application.application_id]
        bill = bills_by_id.get(application.bill_id)
        key = (application.kind, application.source_id)
        source = sources_by_id.get(key)
        if (
            bill
            and source
            and not _application_matches(bill, source, application_entries)
        ):
            exceptions.append("AP_APPLICATION_SCOPE_OR_DATE_CONFLICT")
        # Use markers effective by the cutoff, independent of later status changes.
        markers = {row.entry_type: row for row in application_entries}
        if application.kind == "credit" and "credit_unapplication" in markers:
            original = markers.get("credit_application")
            removed = markers["credit_unapplication"]
            if original is None or (
                original.effective_date is not None
                and removed.effective_date is not None
                and removed.effective_date < original.effective_date
            ):
                exceptions.append("AP_CREDIT_APPLICATION_SEQUENCE_CONFLICT")
        else:
            applied[key] += application.amount
        if application.kind == "disbursement":
            if any(
                row.entry_type != "disbursement" or row.amount != -application.amount
                for row in application_entries
            ):
                exceptions.append("AP_APPLICATION_AMOUNT_CONFLICT")
        elif any(
            row.entry_type not in {"credit_application", "credit_unapplication"}
            or row.amount != 0
            for row in application_entries
        ):
            exceptions.append("AP_APPLICATION_AMOUNT_CONFLICT")

    source_amounts = {(row.kind, row.source_id): row.amount for row in sources}
    if any(
        row.entry_type == "credit"
        and row.amount != -source_amounts.get(("credit", row.source_id), Decimal("NaN"))
        for row in entries
    ):
        exceptions.append("AP_SOURCE_AMOUNT_CONFLICT")
    if any(
        key in source_amounts and amount > source_amounts[key]
        for key, amount in applied.items()
    ):
        exceptions.append("AP_APPLICATION_EXCEEDS_SOURCE")
    if any(
        row.entry_type == "disbursement_reversal"
        and row.amount != applied[("disbursement", row.source_id)]
        for row in entries
    ):
        exceptions.append("AP_SOURCE_AMOUNT_CONFLICT")
    if (
        any(not row.total_amount.is_finite() or row.total_amount < 0 for row in bills)
        or any(not row.amount.is_finite() for row in entries)
        or any(not row.amount.is_finite() or row.amount <= 0 for row in applications)
        or any(not row.amount.is_finite() or row.amount <= 0 for row in sources)
    ):
        exceptions.append("AP_AMOUNT_EVIDENCE_INVALID")

    currencies = {
        *(row.currency for row in bills),
        *(row.currency for row in entries),
        *(row.currency for row in sources),
        *(row.currency for row in control_lines),
    }
    if any(currency != chart_currency for currency in currencies):
        exceptions.append("MULTI_CURRENCY_OR_CHART_CURRENCY_CONFLICT")
    if branch_id is not None and any(row.branch_id != branch_id for row in bills):
        exceptions.append("BRANCH_SCOPE_EVIDENCE_CONFLICT")
    if branch_id is not None and any(row.branch_id != branch_id for row in entries):
        exceptions.append("BRANCH_SCOPE_EVIDENCE_CONFLICT")
    if branch_id is not None and any(
        row.branch_id != branch_id for row in control_lines
    ):
        exceptions.append("BRANCH_SCOPE_CONTROL_CONFLICT")

    if exceptions:
        return ApReconciliationProjection(
            company_id=company_id,
            branch_id=branch_id,
            included_branch_ids=tuple(sorted(included_branch_ids, key=str)),
            as_of=as_of,
            currency=None,
            state="INCOMPLETE_EVIDENCE",
            native_subledger_balance=None,
            native_control_balance=None,
            variance=None,
            bill_count=len(bills),
            entry_count=len(entries),
            application_count=len(applications),
            control_line_count=len(control_lines),
            evidence_exceptions=tuple(sorted(set(exceptions))),
            operational_restriction="AFFECTED_AP_OPERATIONS_HELD",
        )

    subledger = sum((row.amount for row in entries), Decimal("0.00"))
    # A/P is a credit-normal liability.
    control = sum((row.credit - row.debit for row in control_lines), Decimal("0.00"))
    variance = control - subledger
    state: Literal["RECONCILED", "VARIANCE"] = (
        "RECONCILED" if variance == 0 else "VARIANCE"
    )
    return ApReconciliationProjection(
        company_id=company_id,
        branch_id=branch_id,
        included_branch_ids=tuple(sorted(included_branch_ids, key=str)),
        as_of=as_of,
        currency=chart_currency,
        state=state,
        native_subledger_balance=subledger,
        native_control_balance=control,
        variance=variance,
        bill_count=len(bills),
        entry_count=len(entries),
        application_count=len(applications),
        control_line_count=len(control_lines),
        evidence_exceptions=(),
        operational_restriction=(
            "NONE" if state == "RECONCILED" else "AFFECTED_AP_OPERATIONS_HELD"
        ),
    )


class ApReconciliationService:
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
    ) -> ApReconciliationProjection:
        branches = frozenset({branch_id}) if branch_id else authorized_branch_ids
        cutoff = datetime.combine(
            as_of, time.max, tzinfo=ZoneInfo(company_timezone)
        ).astimezone(timezone.utc)
        assignments = tuple(
            (
                await session.scalars(
                    select(ControlAccountAssignment).where(
                        ControlAccountAssignment.company_id == company_id,
                        ControlAccountAssignment.control_role == "accounts_payable",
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
        bills = tuple(
            (
                await session.scalars(
                    select(VendorBill).where(
                        VendorBill.company_id == company_id,
                        VendorBill.branch_id.in_(branches),
                        VendorBill.bill_date <= as_of,
                        VendorBill.status.in_(
                            (
                                "approved",
                                "posted",
                                "partially_paid",
                                "paid",
                                "credited",
                                "reversed",
                            )
                        ),
                    )
                )
            ).all()
        )
        entries = tuple(
            (
                await session.scalars(
                    select(APSubledgerEntry).where(
                        APSubledgerEntry.company_id == company_id,
                        APSubledgerEntry.effective_date <= as_of,
                        or_(
                            APSubledgerEntry.branch_id.is_(None),
                            APSubledgerEntry.branch_id.in_(branches),
                        ),
                    )
                )
            ).all()
        )
        credit_apps = tuple(
            (
                await session.scalars(
                    select(CreditApplication).where(
                        CreditApplication.company_id == company_id,
                        CreditApplication.occurred_at <= cutoff,
                        CreditApplication.bill_id.in_({row.id for row in bills}),
                    )
                )
            ).all()
        )
        disbursement_apps = tuple(
            (
                await session.scalars(
                    select(DisbursementApplication)
                    .outerjoin(
                        Disbursement,
                        and_(
                            Disbursement.company_id
                            == DisbursementApplication.company_id,
                            Disbursement.id == DisbursementApplication.disbursement_id,
                        ),
                    )
                    .where(
                        DisbursementApplication.company_id == company_id,
                        or_(
                            Disbursement.effective_date <= as_of,
                            Disbursement.id.is_(None),
                        ),
                        DisbursementApplication.bill_id.in_({row.id for row in bills}),
                    )
                )
            ).all()
        )
        credits = tuple(
            (
                await session.scalars(
                    select(VendorCredit).where(
                        VendorCredit.company_id == company_id,
                        VendorCredit.credit_date <= as_of,
                    )
                )
            ).all()
        )
        disbursements = tuple(
            (
                await session.scalars(
                    select(Disbursement).where(
                        Disbursement.company_id == company_id,
                        Disbursement.branch_id.in_(branches),
                        Disbursement.effective_date <= as_of,
                    )
                )
            ).all()
        )
        control_rows: tuple[tuple[JournalLine, Journal], ...] = ()
        if len(control_ids) == 1:
            result = await session.execute(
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
            control_rows = tuple((line, journal) for line, journal in result.all())
        return reconcile_native_ap(
            company_id=company_id,
            branch_id=branch_id,
            included_branch_ids=branches,
            as_of=as_of,
            chart_currency=chart_currency,
            control_account_count=len(control_ids),
            bills=tuple(
                ApBillFact(
                    bill_id=row.id,
                    branch_id=row.branch_id,
                    currency=row.currency,
                    total_amount=row.total_amount,
                    vendor_id=row.vendor_id,
                    bill_date=row.bill_date,
                )
                for row in bills
            ),
            entries=tuple(
                ApEntryFact(
                    entry_id=row.id,
                    vendor_id=row.vendor_id,
                    effective_date=row.effective_date,
                    branch_id=row.branch_id,
                    entry_type=row.entry_type,
                    amount=row.amount,
                    currency=row.currency,
                    source_id=row.source_id,
                )
                for row in entries
            ),
            applications=tuple(
                [
                    ApApplicationFact(
                        application_id=row.id,
                        bill_id=row.bill_id,
                        source_id=row.credit_id,
                        kind="credit",
                        status=row.status,
                        amount=row.amount,
                    )
                    for row in credit_apps
                ]
                + [
                    ApApplicationFact(
                        application_id=row.id,
                        bill_id=row.bill_id,
                        source_id=row.disbursement_id,
                        kind="disbursement",
                        status=row.status,
                        amount=row.amount,
                    )
                    for row in disbursement_apps
                ]
            ),
            sources=tuple(
                [
                    ApSourceFact(
                        source_id=row.id,
                        kind="credit",
                        vendor_id=row.vendor_id,
                        effective_date=row.credit_date,
                        currency=row.currency,
                        amount=row.amount,
                    )
                    for row in credits
                ]
                + [
                    ApSourceFact(
                        source_id=row.id,
                        kind="disbursement",
                        vendor_id=row.vendor_id,
                        branch_id=row.branch_id,
                        effective_date=row.effective_date,
                        currency=row.currency,
                        amount=row.amount,
                    )
                    for row in disbursements
                ]
            ),
            control_lines=tuple(
                ApControlLineFact(
                    line_id=line.id,
                    branch_id=line.branch_id,
                    currency=journal.currency,
                    debit=line.debit,
                    credit=line.credit,
                )
                for line, journal in control_rows
            ),
        )


ap_reconciliation_service = ApReconciliationService()
