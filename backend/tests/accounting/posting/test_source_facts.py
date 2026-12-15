from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounting.errors import AccountingConflict, AccountingValidation
from app.accounting.posting.source_facts import (
    invoice_issued_fact,
    manual_payment_fact,
)
from app.events.types import EventType

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)


def invoice_and_event():
    company_id, branch_id, invoice_id, customer_id, event_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    invoice = SimpleNamespace(
        company_id=company_id,
        branch_id=branch_id,
        id=invoice_id,
        customer_id=customer_id,
        currency="USD",
        subtotal_amount=Decimal("100.00"),
        discount_amount=Decimal("10.00"),
        tax_amount=Decimal("9.00"),
        total_amount=Decimal("99.00"),
        issue_date=date(2026, 12, 14),
        calculation_digest="a" * 64,
        status="issued",
    )
    event = SimpleNamespace(
        id=event_id,
        event_type=EventType.INVOICE_ISSUED.value,
        company_id=company_id,
        branch_id=branch_id,
        entity_type="invoice",
        entity_id=invoice_id,
        occurred_at=NOW,
        payload={
            "invoice_id": str(invoice_id),
            "customer_id": str(customer_id),
            "currency": "USD",
            "subtotal": "100.00",
            "discount": "10.00",
            "tax": "9.00",
            "total": "99.00",
            "calculation_digest": "a" * 64,
        },
    )
    return invoice, event


def test_invoice_fact_is_derived_from_authoritative_event_and_amounts() -> None:
    invoice, event = invoice_and_event()

    fact = invoice_issued_fact(invoice=invoice, event=event)

    assert fact.source_event_id == event.id
    assert fact.source_identity == f"invoice:{invoice.id}:{event.id}"
    assert fact.components == {
        "accounts_receivable_control": Decimal("99.00"),
        "sales_revenue": Decimal("90.00"),
        "sales_tax_payable": Decimal("9.00"),
    }
    assert fact.evidence_digest == invoice.calculation_digest
    assert len(fact.canonical_digest()) == 64
    assert (
        fact.canonical_digest()
        == invoice_issued_fact(invoice=invoice, event=event).canonical_digest()
    )


def test_invoice_fact_rejects_mismatched_source_evidence() -> None:
    invoice, event = invoice_and_event()
    event.payload["total"] = "100.00"

    with pytest.raises(AccountingConflict, match="does not match"):
        invoice_issued_fact(invoice=invoice, event=event)


def test_manual_payment_fact_requires_explicit_receipt_event_binding() -> None:
    invoice, _ = invoice_and_event()
    payment = SimpleNamespace(
        id=uuid4(),
        company_id=invoice.company_id,
        branch_id=invoice.branch_id,
        invoice_id=invoice.id,
        amount=Decimal("40.00"),
        currency="USD",
        payment_method="cash",
        occurred_at=NOW,
        accounting_state="not_posted",
        evidence_digest="b" * 64,
    )
    event = SimpleNamespace(
        id=uuid4(),
        event_type=EventType.INVOICE_MANUAL_PAYMENT_RECORDED.value,
        company_id=invoice.company_id,
        branch_id=invoice.branch_id,
        entity_type="invoice",
        entity_id=invoice.id,
        occurred_at=NOW,
        payload={
            "invoice_id": str(invoice.id),
            "manual_payment_receipt_id": str(payment.id),
            "manual_payment_amount": "40.00",
            "manual_payment_method": "cash",
            "currency": "USD",
            "manual_payment_evidence_digest": "b" * 64,
        },
    )

    fact = manual_payment_fact(invoice=invoice, payment=payment, event=event)

    assert fact.source_type == "invoice_manual_payment"
    assert fact.source_id == payment.id
    assert fact.source_event_id == event.id
    assert fact.components == {
        "payment_clearing": Decimal("40.00"),
        "accounts_receivable_control": Decimal("40.00"),
    }


def test_manual_payment_fact_rejects_mismatched_evidence_digest() -> None:
    invoice, _ = invoice_and_event()
    payment = SimpleNamespace(
        id=uuid4(),
        company_id=invoice.company_id,
        branch_id=invoice.branch_id,
        invoice_id=invoice.id,
        amount=Decimal("40.00"),
        currency="USD",
        payment_method="cash",
        occurred_at=NOW,
        accounting_state="not_posted",
        evidence_digest="b" * 64,
    )
    event = SimpleNamespace(
        id=uuid4(),
        event_type=EventType.INVOICE_MANUAL_PAYMENT_RECORDED.value,
        company_id=invoice.company_id,
        branch_id=invoice.branch_id,
        entity_type="invoice",
        entity_id=invoice.id,
        occurred_at=NOW,
        payload={
            "invoice_id": str(invoice.id),
            "manual_payment_receipt_id": str(payment.id),
            "manual_payment_amount": "40.00",
            "manual_payment_method": "cash",
            "currency": "USD",
            "manual_payment_evidence_digest": "c" * 64,
        },
    )

    with pytest.raises(AccountingConflict, match="digest"):
        manual_payment_fact(invoice=invoice, payment=payment, event=event)


def test_invoice_fact_rejects_non_issued_event() -> None:
    invoice, event = invoice_and_event()
    event.event_type = EventType.INVOICE_CREATED.value

    with pytest.raises(AccountingValidation, match="invoice.issued"):
        invoice_issued_fact(invoice=invoice, event=event)
