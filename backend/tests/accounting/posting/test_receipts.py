from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.accounting.posting.contracts import PostingOutcome, PostingReceipt
from app.accounting.posting.receipts import DomainPostingReceiptSink


def _receipt(source_type: str) -> PostingReceipt:
    return PostingReceipt(
        company_id=uuid4(),
        branch_id=uuid4(),
        source_event_id=uuid4(),
        source_type=source_type,
        source_id=uuid4(),
        journal_id=uuid4(),
        journal_version=4,
        policy_version="source-posting-v1",
        status=PostingOutcome.POSTED,
        effective_date=date(2026, 12, 16),
        posted_at=datetime(2026, 12, 16, 12, tzinfo=timezone.utc),
    )


@pytest.mark.asyncio
async def test_manual_payment_receipt_routes_to_payment_domain() -> None:
    invoice = SimpleNamespace(record_posting_receipt=AsyncMock())
    payment = SimpleNamespace(record_posting_receipt=AsyncMock())
    accounts_payable = SimpleNamespace(record_posting_receipt=AsyncMock())
    sink = DomainPostingReceiptSink(
        SimpleNamespace(),
        invoices=invoice,
        payments=payment,
        accounts_payable=accounts_payable,
    )
    receipt = _receipt("invoice_manual_payment")

    await sink.deliver(receipt)

    payment.record_posting_receipt.assert_awaited_once()
    fact = payment.record_posting_receipt.await_args.args[1]
    assert fact.source_event_id == receipt.source_event_id
    assert fact.journal_id == receipt.journal_id
    invoice.record_posting_receipt.assert_not_awaited()
    accounts_payable.record_posting_receipt.assert_not_awaited()


def test_domain_sink_supports_only_source_domains_with_receipt_seams() -> None:
    assert DomainPostingReceiptSink.supports("invoice")
    assert DomainPostingReceiptSink.supports("invoice_manual_payment")
    assert DomainPostingReceiptSink.supports("accounts_payable_bill")
    assert not DomainPostingReceiptSink.supports("inventory_material_issue")
    assert not DomainPostingReceiptSink.supports("timekeeping_job_labor")


@pytest.mark.asyncio
async def test_ap_bill_receipt_routes_to_accounts_payable_domain() -> None:
    invoice = SimpleNamespace(record_posting_receipt=AsyncMock())
    payment = SimpleNamespace(record_posting_receipt=AsyncMock())
    accounts_payable = SimpleNamespace(record_posting_receipt=AsyncMock())
    sink = DomainPostingReceiptSink(
        SimpleNamespace(),
        invoices=invoice,
        payments=payment,
        accounts_payable=accounts_payable,
    )
    receipt = _receipt("accounts_payable_bill")

    await sink.deliver(receipt)

    accounts_payable.record_posting_receipt.assert_awaited_once()
    fact = accounts_payable.record_posting_receipt.await_args.args[1]
    assert fact.source_type == receipt.source_type
    assert fact.source_id == receipt.source_id
    assert fact.source_event_id == receipt.source_event_id
    assert fact.journal_id == receipt.journal_id
    invoice.record_posting_receipt.assert_not_awaited()
    payment.record_posting_receipt.assert_not_awaited()
