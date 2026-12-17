from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounting.errors import AccountingConflict, AccountingValidation
from app.accounting.posting.source_facts import (
    AP_BILL_COMPONENT_CONTROL,
    AP_BILL_MAPPING_COMPONENT_PREFIX,
    AP_DISBURSEMENT_COMPONENT_CLEARING,
    COMMISSION_COMPONENT,
    COMMISSION_COMPONENT_LIABILITY,
    COMMISSION_EVENT_TYPE,
    COMMISSION_SOURCE_TYPE,
    INVENTORY_COMPONENT_ASSET,
    INVENTORY_COMPONENT_COGS,
    INVENTORY_MATERIAL_ISSUE_SOURCE_TYPE,
    approved_bill_fact,
    commission_earning_fact,
    disbursement_application_fact,
    invoice_issued_fact,
    manual_payment_fact,
    material_issue_fact,
    vendor_credit_fact,
)
from app.events.types import EventType

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)


def test_vendor_credit_fact_binds_source_digest_and_mapping() -> None:
    company_id, credit_id, actor_id, mapping_id = uuid4(), uuid4(), uuid4(), uuid4()
    credit = SimpleNamespace(
        id=credit_id, company_id=company_id, created_by_user_id=actor_id,
        currency="USD", credit_date=date(2026, 12, 14), amount=Decimal("25.00"),
        source_digest="a" * 64, mapping_id=mapping_id,
    )
    entry = SimpleNamespace(
        company_id=company_id, source_id=credit_id, actor_user_id=actor_id,
        entry_type="credit", currency="USD", effective_date=credit.credit_date,
        amount=Decimal("-25.00"), evidence_digest="a" * 64,
    )
    event = SimpleNamespace(
        id=uuid4(), event_type=EventType.ACCOUNTS_PAYABLE_VENDOR_CREDIT_ISSUED.value,
        company_id=company_id, entity_type="accounts_payable", entity_id=credit_id,
        user_id=actor_id, occurred_at=NOW,
        payload={"credit_id": str(credit_id), "amount": "25.00"},
    )
    fact = vendor_credit_fact(credit=credit, entry=entry, event=event)
    assert fact.components == {
        AP_BILL_COMPONENT_CONTROL: Decimal("25.00"),
        f"{AP_BILL_MAPPING_COMPONENT_PREFIX}{mapping_id}": Decimal("25.00"),
    }


def test_disbursement_fact_requires_applied_relationship_and_evidence() -> None:
    company_id, branch_id, application_id, disbursement_id, bill_id, actor_id = (
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    )
    vendor_id = uuid4()
    application = SimpleNamespace(
        id=application_id, company_id=company_id, disbursement_id=disbursement_id,
        bill_id=bill_id, actor_user_id=actor_id, status="applied",
        amount=Decimal("40.00"),
    )
    disbursement = SimpleNamespace(
        id=disbursement_id, company_id=company_id, vendor_id=vendor_id,
        currency="USD", effective_date=date(2026, 12, 14), evidence_digest="b" * 64,
    )
    bill = SimpleNamespace(
        id=bill_id, company_id=company_id, vendor_id=vendor_id,
        branch_id=branch_id, currency="USD",
    )
    entry = SimpleNamespace(
        company_id=company_id, source_id=application_id, actor_user_id=actor_id,
        entry_type="disbursement", branch_id=branch_id, currency="USD",
        effective_date=disbursement.effective_date, amount=Decimal("-40.00"),
        evidence_digest="b" * 64,
    )
    event = SimpleNamespace(
        id=uuid4(), event_type=EventType.ACCOUNTS_PAYABLE_DISBURSEMENT_APPLIED.value,
        company_id=company_id, entity_type="accounts_payable",
        entity_id=application_id, user_id=actor_id, occurred_at=NOW,
        payload={
            "disbursement_application_id": str(application_id),
            "disbursement_id": str(disbursement_id), "bill_id": str(bill_id),
            "amount": "40.00", "currency": "USD",
        },
    )
    fact = disbursement_application_fact(
        application=application, disbursement=disbursement, bill=bill,
        entry=entry, event=event,
    )
    assert fact.components == {
        AP_BILL_COMPONENT_CONTROL: Decimal("40.00"),
        AP_DISBURSEMENT_COMPONENT_CLEARING: Decimal("40.00"),
    }


@pytest.mark.parametrize("status", ["approved", "credited", "partially_paid", "paid"])
def test_approved_bill_fact_reconciles_frozen_lines_to_payable_control(status) -> None:
    company_id, branch_id, bill_id, revision_id, mapping_id = (
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    )
    approver_id = uuid4()
    bill = SimpleNamespace(
        id=bill_id, company_id=company_id, branch_id=branch_id,
        status=status, current_revision=2, currency="USD",
        bill_date=date(2026, 12, 14), total_amount=Decimal("125.00"),
        approved_by_user_id=approver_id,
    )
    revision = SimpleNamespace(
        id=revision_id, company_id=company_id, bill_id=bill_id, revision=2,
        frozen_at=NOW, canonical_digest="d" * 64,
    )
    lines = (
        SimpleNamespace(
            company_id=company_id, revision_id=revision_id, branch_id=branch_id,
            mapping_id=mapping_id, net_amount=Decimal("100.00"),
            tax_amount=Decimal("5.00"),
        ),
        SimpleNamespace(
            company_id=company_id, revision_id=revision_id, branch_id=branch_id,
            mapping_id=mapping_id, net_amount=Decimal("20.00"),
            tax_amount=Decimal("0.00"),
        ),
    )
    entry = SimpleNamespace(
        company_id=company_id, source_id=bill_id, entry_type="bill",
        evidence_digest="d" * 64, branch_id=branch_id, currency="USD",
        effective_date=bill.bill_date, amount=Decimal("125.00"),
        actor_user_id=approver_id,
    )
    event = SimpleNamespace(
        id=uuid4(), event_type=EventType.ACCOUNTS_PAYABLE_BILL_APPROVED.value,
        company_id=company_id, entity_type="accounts_payable", entity_id=bill_id,
        branch_id=None, user_id=approver_id, occurred_at=NOW,
        payload={"bill_id": str(bill_id), "amount": "125.00", "currency": "USD"},
    )

    fact = approved_bill_fact(
        bill=bill, revision=revision, lines=lines, entry=entry, event=event
    )

    assert fact.components == {
        AP_BILL_COMPONENT_CONTROL: Decimal("125.00"),
        f"{AP_BILL_MAPPING_COMPONENT_PREFIX}{mapping_id}": Decimal("125.00"),
    }
    assert fact.evidence_digest == revision.canonical_digest


def test_approved_bill_fact_rejects_line_total_variance() -> None:
    company_id, branch_id, bill_id, revision_id = uuid4(), uuid4(), uuid4(), uuid4()
    approver_id = uuid4()
    bill = SimpleNamespace(
        id=bill_id, company_id=company_id, branch_id=branch_id,
        status="approved", current_revision=1, currency="USD",
        bill_date=date(2026, 12, 14), total_amount=Decimal("100.00"),
        approved_by_user_id=approver_id,
    )
    revision = SimpleNamespace(
        id=revision_id, company_id=company_id, bill_id=bill_id, revision=1,
        frozen_at=NOW, canonical_digest="e" * 64,
    )
    line = SimpleNamespace(
        company_id=company_id, revision_id=revision_id, branch_id=branch_id,
        mapping_id=uuid4(), net_amount=Decimal("99.00"), tax_amount=Decimal("0.00"),
    )
    entry = SimpleNamespace(
        company_id=company_id, source_id=bill_id, entry_type="bill",
        evidence_digest="e" * 64, branch_id=branch_id, currency="USD",
        effective_date=bill.bill_date, amount=Decimal("100.00"),
        actor_user_id=approver_id,
    )
    event = SimpleNamespace(
        id=uuid4(), event_type=EventType.ACCOUNTS_PAYABLE_BILL_APPROVED.value,
        company_id=company_id, entity_type="accounts_payable", entity_id=bill_id,
        branch_id=None, user_id=approver_id, occurred_at=NOW,
        payload={"bill_id": str(bill_id), "amount": "100.00", "currency": "USD"},
    )
    with pytest.raises(AccountingConflict, match="do not reconcile"):
        approved_bill_fact(
            bill=bill, revision=revision, lines=(line,), entry=entry, event=event
        )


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


def material_issue_and_evidence():
    company_id, branch_id, job_id = uuid4(), uuid4(), uuid4()
    issue_id, reservation_id, allocation_id, movement_id, event_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    quantity = Decimal(2)
    issue = SimpleNamespace(
        id=issue_id,
        company_id=company_id,
        branch_id=branch_id,
        reservation_id=reservation_id,
        allocation_id=allocation_id,
        issue_type="issue",
        item_id=uuid4(),
        location_id=uuid4(),
        quantity=quantity,
        stocking_unit="each",
        occurred_at=NOW,
        movement_id=movement_id,
        external_reference_type="job",
        external_reference_id=job_id,
    )
    reservation = SimpleNamespace(
        id=reservation_id,
        company_id=company_id,
        branch_id=branch_id,
        item_id=issue.item_id,
        location_id=issue.location_id,
        demand_type="job",
        demand_id=job_id,
        issued_quantity=quantity,
    )
    allocation = SimpleNamespace(
        id=allocation_id,
        company_id=company_id,
        branch_id=branch_id,
        reservation_id=reservation_id,
        item_id=issue.item_id,
        location_id=issue.location_id,
        quantity=quantity,
    )
    movement = SimpleNamespace(
        id=movement_id,
        company_id=company_id,
        branch_id=branch_id,
        item_id=issue.item_id,
        movement_type="material_issue",
        source_location_id=issue.location_id,
        destination_location_id=None,
        quantity=quantity,
        stocking_unit="each",
        provenance_type="material_issue",
        provenance_id=issue_id,
        unit_cost=Decimal("42.50"),
        currency="USD",
        valuation_method="specific_identification",
    )
    job = SimpleNamespace(id=job_id, company_id=company_id, branch_id=branch_id)
    event = SimpleNamespace(
        id=event_id,
        event_type=EventType.INVENTORY_MATERIAL_ISSUED.value,
        company_id=company_id,
        branch_id=branch_id,
        entity_type="inventory_material_issue",
        entity_id=issue_id,
        occurred_at=NOW,
        payload={
            "job_id": str(job_id),
            "item_id": str(issue.item_id),
            "location_id": str(issue.location_id),
            "quantity": "2",
            "unit": "each",
            "movement_id": str(movement_id),
        },
    )
    return issue, reservation, allocation, movement, job, event


def test_material_issue_fact_uses_only_validated_movement_valuation() -> None:
    issue, reservation, allocation, movement, job, event = material_issue_and_evidence()

    fact = material_issue_fact(
        issue=issue,
        reservation=reservation,
        allocation=allocation,
        movement=movement,
        job=job,
        event=event,
    )

    assert fact.source_type == INVENTORY_MATERIAL_ISSUE_SOURCE_TYPE
    assert fact.source_id == issue.id
    assert fact.source_event_id == event.id
    assert fact.effective_date == NOW.date()
    assert fact.currency == "USD"
    assert fact.components == {
        INVENTORY_COMPONENT_COGS: Decimal("85.00"),
        INVENTORY_COMPONENT_ASSET: Decimal("85.00"),
    }
    assert len(fact.evidence_digest) == 64


@pytest.mark.parametrize(
    ("field", "value", "message"),
    (
        ("company_id", uuid4(), "company boundaries"),
        ("branch_id", uuid4(), "branch boundaries"),
        ("external_reference_id", uuid4(), "source Job"),
        ("movement.unit_cost", None, "valuation is incomplete"),
    ),
)
def test_material_issue_fact_rejects_unbound_or_unvalued_evidence(
    field, value, message
) -> None:
    issue, reservation, allocation, movement, job, event = material_issue_and_evidence()
    target, attribute = (
        (movement, "unit_cost") if field.startswith("movement.") else (issue, field)
    )
    setattr(target, attribute, value)

    with pytest.raises((AccountingConflict, AccountingValidation), match=message):
        material_issue_fact(
            issue=issue,
            reservation=reservation,
            allocation=allocation,
            movement=movement,
            job=job,
            event=event,
        )


def test_material_issue_fact_rejects_missing_valuation_instead_of_zero() -> None:
    issue, reservation, allocation, movement, job, event = material_issue_and_evidence()
    movement.unit_cost = Decimal(0)

    with pytest.raises(AccountingValidation, match="unit cost must be positive"):
        material_issue_fact(
            issue=issue,
            reservation=reservation,
            allocation=allocation,
            movement=movement,
            job=job,
            event=event,
        )


def commission_and_evidence():
    company_id, branch_id = uuid4(), uuid4()
    commission_id, job_id, employee_id, pay_period_id, event_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    commission = SimpleNamespace(
        id=commission_id,
        company_id=company_id,
        branch_id=branch_id,
        job_id=job_id,
        employee_id=employee_id,
        pay_period_id=pay_period_id,
        amount=Decimal("125.50"),
        currency="USD",
        policy_version="commission-policy.v1",
        evidence_digest="a" * 64,
        request_digest="b" * 64,
        status="approved",
    )
    job = SimpleNamespace(
        id=job_id,
        company_id=company_id,
        branch_id=branch_id,
        status="completed",
    )
    employee = SimpleNamespace(
        id=employee_id,
        company_id=company_id,
        home_branch_id=branch_id,
    )
    pay_period = SimpleNamespace(
        id=pay_period_id,
        company_id=company_id,
        period_start=date(2026, 12, 5),
        period_end=date(2026, 12, 11),
        processing_date=date(2026, 12, 11),
        payday=date(2026, 12, 12),
    )
    event = SimpleNamespace(
        id=event_id,
        event_type=COMMISSION_EVENT_TYPE,
        company_id=company_id,
        branch_id=branch_id,
        entity_type="payroll_commission_earning_authority",
        entity_id=commission_id,
        occurred_at=NOW,
        payload={
            "commission_id": str(commission_id),
            "job_id": str(job_id),
            "employee_id": str(employee_id),
            "pay_period_id": str(pay_period_id),
            "amount": "125.50",
            "currency": "USD",
            "policy_version": "commission-policy.v1",
            "evidence_digest": "a" * 64,
            "request_digest": "b" * 64,
            "status": "approved",
        },
    )
    return commission, job, employee, pay_period, event


def test_commission_fact_uses_approved_tenant_bound_evidence() -> None:
    commission, job, employee, pay_period, event = commission_and_evidence()

    fact = commission_earning_fact(
        commission=commission,
        job=job,
        employee=employee,
        pay_period=pay_period,
        event=event,
    )

    assert fact.source_type == COMMISSION_SOURCE_TYPE
    assert fact.event_type == COMMISSION_EVENT_TYPE
    assert fact.source_id == commission.id
    assert fact.source_event_id == event.id
    assert fact.effective_date == pay_period.period_end
    assert fact.components == {
        COMMISSION_COMPONENT: Decimal("125.50"),
        COMMISSION_COMPONENT_LIABILITY: Decimal("125.50"),
    }
    assert fact.evidence_digest == commission.evidence_digest


@pytest.mark.parametrize(
    ("change", "expected_error"),
    (
        (
            lambda commission, job, employee, period, event: setattr(
                commission, "status", "draft"
            ),
            "approved commission",
        ),
        (
            lambda commission, job, employee, period, event: setattr(
                job, "company_id", uuid4()
            ),
            "company boundaries",
        ),
        (
            lambda commission, job, employee, period, event: setattr(
                employee, "home_branch_id", uuid4()
            ),
            "branch boundaries",
        ),
        (
            lambda commission, job, employee, period, event: setattr(
                period, "id", uuid4()
            ),
            "pay period",
        ),
        (
            lambda commission, job, employee, period, event: event.payload.__setitem__(
                "evidence_digest", "c" * 64
            ),
            "does not match",
        ),
        (
            lambda commission, job, employee, period, event: setattr(
                job, "status", "in_progress"
            ),
            "completed Job",
        ),
    ),
)
def test_commission_fact_rejects_unapproved_or_unbound_evidence(
    change, expected_error
) -> None:
    commission, job, employee, period, event = commission_and_evidence()
    change(commission, job, employee, period, event)

    with pytest.raises(
        (AccountingConflict, AccountingValidation), match=expected_error
    ):
        commission_earning_fact(
            commission=commission,
            job=job,
            employee=employee,
            pay_period=period,
            event=event,
        )


def test_commission_fact_rejects_missing_or_zero_evidence_value() -> None:
    commission, job, employee, period, event = commission_and_evidence()
    commission.amount = Decimal(0)

    with pytest.raises(AccountingValidation, match="must be positive"):
        commission_earning_fact(
            commission=commission,
            job=job,
            employee=employee,
            pay_period=period,
            event=event,
        )
