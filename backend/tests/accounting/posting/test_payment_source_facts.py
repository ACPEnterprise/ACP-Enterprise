from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from app.accounting.errors import AccountingConflict, AccountingValidation
from app.accounting.posting.source_facts import (
    PAYMENT_COMPONENT_ADJUSTMENT_CREDIT,
    PAYMENT_COMPONENT_BANK,
    PAYMENT_COMPONENT_CLEARING,
    PAYMENT_COMPONENT_FEES,
    PAYMENT_COMPONENT_RECEIPT,
    PAYMENT_COMPONENT_REFUND,
    payment_capture_fact,
    payment_refund_fact,
    payment_settlement_fact,
)
from app.events.models import BusinessEvent
from app.events.types import EventType
from app.payments.models import PaymentReceipt, Refund, Settlement

DIGEST = "a" * 64
NOW = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)


def event(record, event_type: EventType, *, amount: Decimal | None = None):
    return BusinessEvent(
        id=uuid4(),
        company_id=record.company_id,
        branch_id=getattr(record, "branch_id", None),
        user_id=uuid4(),
        entity_type=record.__class__.__name__.lower(),
        entity_id=record.id,
        event_type=event_type.value,
        occurred_at=NOW,
        payload={
            "currency": record.currency,
            "evidence_digest": record.evidence_digest,
            "amount": str(amount if amount is not None else Decimal("0.00")),
        },
    )


def test_capture_fact_is_tenant_branch_currency_bound():
    receipt = PaymentReceipt(
        id=uuid4(),
        company_id=uuid4(),
        branch_id=uuid4(),
        customer_id=uuid4(),
        intent_id=uuid4(),
        currency="USD",
        captured_amount=Decimal("125.00"),
        available_amount=Decimal("125.00"),
        applied_amount=0,
        refunded_amount=0,
        disputed_amount=0,
        evidence_digest=DIGEST,
        captured_at=NOW,
    )
    fact = payment_capture_fact(
        receipt=receipt,
        event=event(
            receipt, EventType.PAYMENT_RECEIPT_CAPTURED, amount=receipt.captured_amount
        ),
    )
    assert fact.components == {
        PAYMENT_COMPONENT_RECEIPT: Decimal("125.00"),
        PAYMENT_COMPONENT_CLEARING: Decimal("125.00"),
    }
    assert fact.branch_id == receipt.branch_id
    assert fact.currency == "USD"

    receipt.captured_at = datetime(2027, 1, 1, 3, tzinfo=timezone.utc)
    local = payment_capture_fact(
        receipt=receipt,
        event=event(
            receipt, EventType.PAYMENT_RECEIPT_CAPTURED, amount=receipt.captured_amount
        ),
        zone=ZoneInfo("America/New_York"),
    )
    assert local.effective_date == date(2026, 12, 31)
    crossed = event(
        receipt, EventType.PAYMENT_RECEIPT_CAPTURED, amount=receipt.captured_amount
    )
    crossed.company_id = uuid4()
    with pytest.raises(AccountingConflict, match="outside the source scope"):
        payment_capture_fact(receipt=receipt, event=crossed)


def test_refund_requires_succeeded_immutable_provider_evidence():
    refund = Refund(
        id=uuid4(),
        company_id=uuid4(),
        branch_id=uuid4(),
        receipt_id=uuid4(),
        amount=Decimal("20.00"),
        currency="USD",
        status="succeeded",
        reason="return",
        idempotency_key="refund-1",
        request_digest="b" * 64,
        evidence_digest=DIGEST,
        requested_by_user_id=uuid4(),
        created_at=NOW,
    )
    fact = payment_refund_fact(
        refund=refund,
        event=event(refund, EventType.PAYMENT_REFUND_SUCCEEDED, amount=refund.amount),
    )
    assert fact.components == {
        PAYMENT_COMPONENT_REFUND: Decimal("20.00"),
        PAYMENT_COMPONENT_CLEARING: Decimal("20.00"),
    }
    refund.status = "pending"
    with pytest.raises(AccountingValidation, match="succeeded refund"):
        payment_refund_fact(
            refund=refund,
            event=event(
                refund, EventType.PAYMENT_REFUND_SUCCEEDED, amount=refund.amount
            ),
        )


def test_settlement_requires_balanced_received_economics():
    settlement = Settlement(
        id=uuid4(),
        company_id=uuid4(),
        provider="square",
        merchant_account="m1",
        provider_payout_id="p1",
        currency="USD",
        settlement_date=date(2026, 12, 15),
        gross_amount=Decimal("100.00"),
        refund_amount=Decimal("10.00"),
        dispute_amount=Decimal("0.00"),
        fee_amount=Decimal("3.00"),
        adjustment_amount=Decimal("2.00"),
        net_amount=Decimal("89.00"),
        status="received",
        evidence_digest=DIGEST,
        received_at=NOW,
    )
    fact = payment_settlement_fact(
        settlement=settlement,
        event=event(settlement, EventType.PAYMENT_SETTLEMENT_RECEIVED),
    )
    assert fact.components[PAYMENT_COMPONENT_CLEARING] == Decimal("100.00")
    assert fact.components[PAYMENT_COMPONENT_BANK] == Decimal("89.00")
    assert fact.components[PAYMENT_COMPONENT_FEES] == Decimal("3.00")
    assert fact.components[PAYMENT_COMPONENT_ADJUSTMENT_CREDIT] == Decimal("2.00")
    settlement.net_amount = Decimal("88.00")
    with pytest.raises(AccountingValidation, match="balanced received"):
        payment_settlement_fact(
            settlement=settlement,
            event=event(settlement, EventType.PAYMENT_SETTLEMENT_RECEIVED),
        )
