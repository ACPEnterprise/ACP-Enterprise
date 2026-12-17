from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID


@dataclass(frozen=True)
class AgingEntryFact:
    entry_type: str
    source_id: UUID
    effective_date: date
    amount: Decimal
    vendor_id: UUID | None = None
    branch_id: UUID | None = None
    currency: str | None = None


@dataclass(frozen=True)
class AgingApplicationFact:
    id: UUID
    bill_id: UUID
    amount: Decimal
    occurred_date: date
    disbursement_id: UUID | None = None
    disbursement_total_applied: Decimal | None = None


@dataclass(frozen=True)
class AgingBillFact:
    id: UUID
    total_amount: Decimal
    current_open_amount: Decimal


@dataclass(frozen=True)
class AgingBalance:
    open_amount: Decimal | None
    evidence_status: str
    evidence_issues: tuple[str, ...]


def entries_for_bill_scope(
    entries: tuple[AgingEntryFact, ...],
    *,
    vendor_id: UUID,
    branch_id: UUID,
    currency: str,
) -> tuple[AgingEntryFact, ...]:
    return tuple(
        entry
        for entry in entries
        if entry.vendor_id == vendor_id
        and entry.currency == currency
        and entry.branch_id in {None, branch_id}
    )


def reconstruct_bill_open_amount(
    *,
    bill: AgingBillFact,
    entries: tuple[AgingEntryFact, ...],
    credit_applications: tuple[AgingApplicationFact, ...],
    disbursement_applications: tuple[AgingApplicationFact, ...],
    as_of: date,
    current_date: date,
) -> AgingBalance:
    """Reconstruct one bill from immutable effective-dated AP evidence.

    Mutable application status and ``VendorBill.open_amount`` are deliberately not
    used for a historical cutoff.  They are only a present-state tie-out.
    """

    relevant = tuple(entry for entry in entries if entry.effective_date <= as_of)
    issues: list[str] = []

    issue_entries = tuple(
        entry
        for entry in relevant
        if entry.entry_type == "bill" and entry.source_id == bill.id
    )
    if len(issue_entries) != 1:
        return AgingBalance(
            open_amount=None,
            evidence_status="unavailable",
            evidence_issues=("authoritative_bill_obligation_missing",),
        )
    obligation = issue_entries[0].amount
    if obligation != bill.total_amount:
        issues.append("bill_obligation_total_mismatch")
    balance = obligation

    reversed_bill = False
    for entry in relevant:
        if entry.entry_type == "bill_reversal" and entry.source_id == bill.id:
            if (
                reversed_bill
                or entry.amount != -obligation
                or entry.effective_date < issue_entries[0].effective_date
            ):
                issues.append("bill_reversal_evidence_conflict")
            reversed_bill = True
            balance += entry.amount
        if entry.entry_type == "correction":
            if entry.source_id == bill.id:
                balance += entry.amount
            else:
                issues.append("unallocated_correction_requires_review")

    for application in credit_applications:
        application_entries = tuple(
            entry
            for entry in relevant
            if entry.source_id == application.id
            and entry.entry_type in {"credit_application", "credit_unapplication"}
        )
        applied = tuple(
            entry
            for entry in application_entries
            if entry.entry_type == "credit_application"
        )
        unapplied = tuple(
            entry
            for entry in application_entries
            if entry.entry_type == "credit_unapplication"
        )
        if application.occurred_date <= as_of and not applied:
            issues.append("credit_application_evidence_missing")
            continue
        if (
            len(applied) > 1
            or len(unapplied) > 1
            or application.bill_id != bill.id
            or application.amount <= 0
            or any(entry.amount != 0 for entry in application_entries)
            or (applied and applied[0].effective_date != application.occurred_date)
            or (
                unapplied
                and (
                    not applied
                    or unapplied[0].effective_date < applied[0].effective_date
                )
            )
        ):
            issues.append("credit_application_evidence_conflict")
            continue
        if applied:
            balance -= application.amount
        if unapplied:
            balance += application.amount

    reversal_by_disbursement: dict[UUID, AgingEntryFact] = {}
    for entry in relevant:
        if entry.entry_type == "disbursement_reversal":
            if entry.source_id in reversal_by_disbursement:
                issues.append("disbursement_reversal_evidence_conflict")
            reversal_by_disbursement[entry.source_id] = entry
    for application in disbursement_applications:
        applied = tuple(
            entry
            for entry in relevant
            if entry.entry_type == "disbursement" and entry.source_id == application.id
        )
        if application.occurred_date <= as_of and not applied:
            issues.append("disbursement_application_evidence_missing")
            continue
        if (
            len(applied) > 1
            or application.bill_id != bill.id
            or application.amount <= 0
            or (
                applied
                and (
                    applied[0].amount != -application.amount
                    or applied[0].effective_date != application.occurred_date
                    or applied[0].effective_date < issue_entries[0].effective_date
                )
            )
        ):
            issues.append("disbursement_application_evidence_conflict")
            continue
        if applied:
            balance += applied[0].amount
        if application.disbursement_id is None:
            issues.append("disbursement_identity_missing")
            continue
        reversal = reversal_by_disbursement.get(application.disbursement_id)
        if reversal:
            expected = application.disbursement_total_applied
            if (
                not applied
                or reversal.effective_date < applied[0].effective_date
                or reversal.amount
                != (expected if expected is not None else application.amount)
            ):
                issues.append("disbursement_reversal_evidence_conflict")
                continue
            balance += application.amount

    if balance < 0 or balance > bill.total_amount:
        issues.append("reconstructed_balance_out_of_bounds")
    if as_of >= current_date and balance != bill.current_open_amount:
        issues.append("current_open_amount_tie_failed")

    return AgingBalance(
        open_amount=balance,
        evidence_status="review_required" if issues else "complete",
        evidence_issues=tuple(sorted(set(issues))),
    )
