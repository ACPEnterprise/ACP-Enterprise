"""Authoritative, effective-dated accounts-receivable aging reconstruction."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID


class ARReconstructionDisposition(StrEnum):
    AVAILABLE = "AVAILABLE"
    EXCLUDED_UNISSUED = "EXCLUDED_UNISSUED"
    EXCLUDED_NOT_YET_ISSUED = "EXCLUDED_NOT_YET_ISSUED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


@dataclass(frozen=True)
class ARInvoiceFact:
    invoice_id: UUID
    company_id: UUID
    branch_id: UUID
    status: str
    issue_date: date
    due_date: date
    issued_at: datetime | None
    total_amount: Decimal
    current_open_amount: Decimal
    currency: str


@dataclass(frozen=True)
class ARLedgerFact:
    entry_id: UUID
    company_id: UUID
    branch_id: UUID
    invoice_id: UUID
    entry_type: str
    amount: Decimal
    currency: str
    source_version: int
    occurred_at: datetime


@dataclass(frozen=True)
class ARAsOfBalance:
    invoice_id: UUID
    disposition: ARReconstructionDisposition
    open_amount: Decimal | None
    reason: str | None = None


_ENTRY_TYPES = frozenset(
    {
        "obligation",
        "credit_memo",
        "write_off",
        "void",
        "payment_application",
        "application_reversal",
        "write_off_reversal",
    }
)


def _date(value: datetime) -> date:
    # ``occurred_at`` and ``issued_at`` are authoritative timezone-aware facts.
    # The Invoice's business effective date is a date, so compare their stored
    # calendar date rather than the time at which the report happens to run.
    return value.date()


def reconstruct_ar_balance(
    invoice: ARInvoiceFact,
    entries: Iterable[ARLedgerFact],
    *,
    as_of: date,
    current_date: date,
) -> ARAsOfBalance:
    """Reconstruct one Invoice balance from the immutable A/R fact stream.

    Historical reports intentionally do not consult ``Invoice.open_amount``.
    That field is a current-state projection.  It is used only as an extra tie
    when the requested cutoff is current or future.
    """

    if invoice.status in {"draft", "cancelled"}:
        return ARAsOfBalance(
            invoice.invoice_id,
            ARReconstructionDisposition.EXCLUDED_UNISSUED,
            None,
            "INVOICE_NOT_ISSUED",
        )
    if invoice.issued_at is None:
        return ARAsOfBalance(
            invoice.invoice_id,
            ARReconstructionDisposition.REVIEW_REQUIRED,
            None,
            "MISSING_ISSUE_TIMESTAMP",
        )
    if invoice.issue_date > as_of or _date(invoice.issued_at) > as_of:
        return ARAsOfBalance(
            invoice.invoice_id,
            ARReconstructionDisposition.EXCLUDED_NOT_YET_ISSUED,
            None,
            "INVOICE_ISSUED_AFTER_CUTOFF",
        )

    facts = sorted(
        (entry for entry in entries if _date(entry.occurred_at) <= as_of),
        key=lambda entry: (entry.occurred_at, entry.source_version, entry.entry_id),
    )
    obligations = [entry for entry in facts if entry.entry_type == "obligation"]
    if len(obligations) != 1:
        return ARAsOfBalance(
            invoice.invoice_id,
            ARReconstructionDisposition.REVIEW_REQUIRED,
            None,
            "MISSING_OR_DUPLICATE_OBLIGATION",
        )
    obligation = obligations[0]
    if (
        obligation.amount != invoice.total_amount
        or _date(obligation.occurred_at) != invoice.issue_date
    ):
        return ARAsOfBalance(
            invoice.invoice_id,
            ARReconstructionDisposition.REVIEW_REQUIRED,
            None,
            "OBLIGATION_DOES_NOT_MATCH_INVOICE",
        )

    balance = Decimal("0.00")
    prior_version = 0
    for entry in facts:
        if (
            entry.company_id != invoice.company_id
            or entry.branch_id != invoice.branch_id
            or entry.invoice_id != invoice.invoice_id
            or entry.currency != invoice.currency
            or entry.entry_type not in _ENTRY_TYPES
            or entry.source_version <= prior_version
        ):
            return ARAsOfBalance(
                invoice.invoice_id,
                ARReconstructionDisposition.REVIEW_REQUIRED,
                None,
                "LEDGER_LINEAGE_MISMATCH",
            )
        prior_version = entry.source_version
        balance += entry.amount
        if balance < 0 or balance > invoice.total_amount:
            return ARAsOfBalance(
                invoice.invoice_id,
                ARReconstructionDisposition.REVIEW_REQUIRED,
                None,
                "LEDGER_BALANCE_OUT_OF_RANGE",
            )

    if as_of >= current_date and balance != invoice.current_open_amount:
        return ARAsOfBalance(
            invoice.invoice_id,
            ARReconstructionDisposition.REVIEW_REQUIRED,
            None,
            "CURRENT_PROJECTION_DOES_NOT_TIE",
        )
    return ARAsOfBalance(
        invoice.invoice_id,
        ARReconstructionDisposition.AVAILABLE,
        balance,
    )
