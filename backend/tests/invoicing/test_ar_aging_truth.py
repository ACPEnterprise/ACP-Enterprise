from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from app.invoicing.ar_aging import (
    ARAsOfBalance,
    ARInvoiceFact,
    ARLedgerFact,
    ARReconstructionDisposition,
    reconstruct_ar_balance,
)
from app.invoicing.schemas import ReceivablesSummary
from app.invoicing.service import InvoiceService

COMPANY_ID = UUID("00000000-0000-0000-0000-000000000001")
BRANCH_ID = UUID("00000000-0000-0000-0000-000000000002")
INVOICE_ID = UUID("00000000-0000-0000-0000-000000000003")


def _at(day: int) -> datetime:
    return datetime(2026, 1, day, 12, tzinfo=timezone.utc)


def _invoice(**overrides) -> ARInvoiceFact:
    values = {
        "invoice_id": INVOICE_ID,
        "company_id": COMPANY_ID,
        "branch_id": BRANCH_ID,
        "status": "paid",
        "issue_date": date(2026, 1, 1),
        "due_date": date(2026, 1, 31),
        "issued_at": _at(1),
        "total_amount": Decimal("100.00"),
        "current_open_amount": Decimal("0.00"),
        "currency": "USD",
    }
    values.update(overrides)
    return ARInvoiceFact(**values)


def _entry(
    entry_type: str,
    amount: str,
    day: int,
    version: int,
    **overrides,
) -> ARLedgerFact:
    values = {
        "entry_id": uuid4(),
        "company_id": COMPANY_ID,
        "branch_id": BRANCH_ID,
        "invoice_id": INVOICE_ID,
        "entry_type": entry_type,
        "amount": Decimal(amount),
        "currency": "USD",
        "source_version": version,
        "occurred_at": _at(day),
    }
    values.update(overrides)
    return ARLedgerFact(**values)


def _balance(
    invoice: ARInvoiceFact, entries: tuple[ARLedgerFact, ...], as_of: date
) -> ARAsOfBalance:
    return reconstruct_ar_balance(
        invoice, entries, as_of=as_of, current_date=date(2026, 1, 20)
    )


def test_draft_and_future_issued_invoices_are_excluded() -> None:
    draft = _balance(
        _invoice(status="draft", issued_at=None), (), date(2026, 1, 20)
    )
    future = _balance(
        _invoice(issue_date=date(2026, 1, 21), issued_at=_at(21)),
        (),
        date(2026, 1, 20),
    )
    assert draft.disposition == ARReconstructionDisposition.EXCLUDED_UNISSUED
    assert future.disposition == ARReconstructionDisposition.EXCLUDED_NOT_YET_ISSUED


def test_later_payment_does_not_rewrite_historical_open_balance() -> None:
    entries = (
        _entry("obligation", "100.00", 1, 2),
        _entry("payment_application", "-100.00", 15, 3),
    )
    historical = _balance(_invoice(), entries, date(2026, 1, 10))
    current = _balance(_invoice(), entries, date(2026, 1, 20))
    assert historical.open_amount == Decimal("100.00")
    assert current.open_amount == Decimal("0.00")


def test_payment_reversal_is_effective_only_after_its_date() -> None:
    invoice = _invoice(current_open_amount=Decimal("100.00"), status="issued")
    entries = (
        _entry("obligation", "100.00", 1, 2),
        _entry("payment_application", "-60.00", 5, 3),
        _entry("application_reversal", "60.00", 10, 4),
    )
    before = _balance(invoice, entries, date(2026, 1, 8))
    after = _balance(invoice, entries, date(2026, 1, 20))
    assert before.open_amount == Decimal("40.00")
    assert after.open_amount == Decimal("100.00")


@pytest.mark.parametrize(
    ("entries", "reason"),
    [
        ((), "MISSING_OR_DUPLICATE_OBLIGATION"),
        ((_entry("obligation", "99.00", 1, 2),), "OBLIGATION_DOES_NOT_MATCH_INVOICE"),
    ],
)
def test_missing_or_inconsistent_authority_is_held(entries, reason) -> None:
    result = _balance(_invoice(), entries, date(2026, 1, 10))
    assert result.disposition == ARReconstructionDisposition.REVIEW_REQUIRED
    assert result.open_amount is None
    assert result.reason == reason


def test_current_projection_must_tie_reconstructed_authority() -> None:
    result = _balance(
        _invoice(current_open_amount=Decimal("50.00"), status="partially_paid"),
        (_entry("obligation", "100.00", 1, 2),),
        date(2026, 1, 20),
    )
    assert result.disposition == ARReconstructionDisposition.REVIEW_REQUIRED
    assert result.reason == "CURRENT_PROJECTION_DOES_NOT_TIE"


class _ScalarRows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Session:
    def __init__(self, invoices, entries):
        self._results = iter((invoices, entries))

    async def scalar(self, _statement):
        return "America/New_York"

    async def scalars(self, _statement):
        return _ScalarRows(next(self._results))


def _model_invoice(invoice_id: UUID, currency: str):
    return SimpleNamespace(
        id=invoice_id,
        company_id=COMPANY_ID,
        branch_id=BRANCH_ID,
        status="issued",
        issue_date=date(2026, 1, 1),
        due_date=date(2026, 1, 1),
        issued_at=_at(1),
        total_amount=Decimal("100.00"),
        open_amount=Decimal("100.00"),
        currency=currency,
    )


def _model_entry(invoice_id: UUID, currency: str):
    return SimpleNamespace(
        id=uuid4(),
        company_id=COMPANY_ID,
        branch_id=BRANCH_ID,
        invoice_id=invoice_id,
        entry_type="obligation",
        amount=Decimal("100.00"),
        currency=currency,
        source_version=2,
        occurred_at=_at(1),
    )


@pytest.mark.asyncio
async def test_mixed_currencies_never_produce_a_consolidated_amount() -> None:
    usd_id, cad_id = uuid4(), uuid4()
    session = _Session(
        (_model_invoice(usd_id, "USD"), _model_invoice(cad_id, "CAD")),
        (_model_entry(usd_id, "USD"), _model_entry(cad_id, "CAD")),
    )
    result = await InvoiceService().receivables_summary(
        session,  # type: ignore[arg-type]
        COMPANY_ID,
        frozenset({BRANCH_ID}),
        as_of=date(2026, 1, 20),
    )
    assert result["evidence_state"] == "CONFLICTING_CURRENCIES"
    assert result["total_open_amount"] is None
    assert all(bucket["amount"] is None for bucket in result["buckets"])
    ReceivablesSummary.model_validate(result)


@pytest.mark.asyncio
async def test_unreconstructable_invoice_makes_summary_review_required() -> None:
    session = _Session((_model_invoice(INVOICE_ID, "USD"),), ())
    result = await InvoiceService().receivables_summary(
        session,  # type: ignore[arg-type]
        COMPANY_ID,
        frozenset({BRANCH_ID}),
        as_of=date(2026, 1, 20),
    )
    assert result["evidence_state"] == "REVIEW_REQUIRED"
    assert result["reconstruction_hold_count"] == 1
    assert result["total_open_amount"] is None
    ReceivablesSummary.model_validate(result)
