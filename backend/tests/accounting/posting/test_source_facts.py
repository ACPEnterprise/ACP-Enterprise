from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounting.errors import AccountingConflict, AccountingValidation
from app.accounting.posting.source_facts import (
    ACCOUNTS_PAYABLE_BILL_SOURCE_TYPE,
    ACCOUNTS_PAYABLE_CASH_COMPONENT,
    ACCOUNTS_PAYABLE_CONTROL_COMPONENT,
    ACCOUNTS_PAYABLE_CREDIT_APPLICATION_SOURCE_TYPE,
    ACCOUNTS_PAYABLE_DISBURSEMENT_APPLICATION_SOURCE_TYPE,
    COMMISSION_COMPONENT,
    COMMISSION_COMPONENT_LIABILITY,
    COMMISSION_EVENT_TYPE,
    COMMISSION_SOURCE_TYPE,
    INVENTORY_COMPONENT_ASSET,
    INVENTORY_COMPONENT_COGS,
    INVENTORY_MATERIAL_ISSUE_SOURCE_TYPE,
    accounts_payable_bill_fact,
    accounts_payable_credit_application_fact,
    accounts_payable_disbursement_application_fact,
    commission_earning_fact,
    invoice_issued_fact,
    manual_payment_fact,
    material_issue_fact,
)
from app.events.types import EventType

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)


def approved_bill_evidence():
    company_id, branch_id, bill_id, revision_id, mapping_id, event_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    preparer_id, approver_id = uuid4(), uuid4()
    bill = SimpleNamespace(
        id=bill_id,
        company_id=company_id,
        branch_id=branch_id,
        vendor_id=uuid4(),
        bill_date=date(2026, 12, 14),
        currency="USD",
        status="approved",
        accounting_status="pending",
        total_amount=Decimal("87.40"),
        source_digest="a" * 64,
        current_revision=1,
        prepared_by_user_id=preparer_id,
        approved_by_user_id=approver_id,
        approval_event_id=event_id,
    )
    revision = SimpleNamespace(
        id=revision_id,
        company_id=company_id,
        bill_id=bill_id,
        revision=1,
        canonical_digest="b" * 64,
        frozen_at=NOW,
    )
    line = SimpleNamespace(
        company_id=company_id,
        revision_id=revision_id,
        mapping_id=mapping_id,
        branch_id=branch_id,
        net_amount=Decimal("80.00"),
        tax_amount=Decimal("7.40"),
    )
    mapping = SimpleNamespace(
        id=mapping_id,
        company_id=company_id,
        account_id=uuid4(),
        effective_from=date(2026, 1, 1),
        effective_to=None,
    )
    control = SimpleNamespace(
        company_id=company_id,
        account_id=uuid4(),
        control_role="accounts_payable",
        qualifier="",
        effective_from=date(2026, 1, 1),
        effective_to=None,
    )
    event = SimpleNamespace(
        id=event_id,
        event_type=EventType.ACCOUNTS_PAYABLE_BILL_APPROVED.value,
        company_id=company_id,
        branch_id=None,
        entity_type="accounts_payable",
        entity_id=bill_id,
        user_id=approver_id,
        occurred_at=NOW,
        payload={
            "bill_id": str(bill_id),
            "amount": "87.40",
            "currency": "USD",
        },
    )
    return bill, revision, (line,), (mapping,), control, event


def test_ap_bill_fact_binds_frozen_lines_mapping_and_control_account() -> None:
    bill, revision, lines, mappings, control, event = approved_bill_evidence()

    fact = accounts_payable_bill_fact(
        bill=bill,
        revision=revision,
        lines=lines,
        mappings=mappings,
        control=control,
        event=event,
    )

    mapping_component = f"ap_mapping:{mappings[0].id}"
    assert fact.source_type == ACCOUNTS_PAYABLE_BILL_SOURCE_TYPE
    assert fact.components == {
        mapping_component: Decimal("87.40"),
        ACCOUNTS_PAYABLE_CONTROL_COMPONENT: Decimal("87.40"),
    }
    assert fact.account_bindings == {
        mapping_component: mappings[0].account_id,
        ACCOUNTS_PAYABLE_CONTROL_COMPONENT: control.account_id,
    }
    assert fact.evidence_digest == revision.canonical_digest
    assert len(fact.canonical_digest()) == 64

    original_digest = fact.canonical_digest()
    revision.canonical_digest = "c" * 64
    changed_evidence = accounts_payable_bill_fact(
        bill=bill,
        revision=revision,
        lines=lines,
        mappings=mappings,
        control=control,
        event=event,
    )
    assert changed_evidence.canonical_digest() != original_digest
    revision.canonical_digest = "b" * 64
    mappings[0].account_id = uuid4()
    changed_account = accounts_payable_bill_fact(
        bill=bill,
        revision=revision,
        lines=lines,
        mappings=mappings,
        control=control,
        event=event,
    )
    assert changed_account.canonical_digest() != original_digest


@pytest.mark.parametrize(
    ("change", "message"),
    (
        (lambda bill, revision, lines, mappings, control, event: setattr(
            event, "id", uuid4()
        ), "not bound"),
        (lambda bill, revision, lines, mappings, control, event: setattr(
            lines[0], "net_amount", Decimal("81.00")
        ), "reconcile"),
        (lambda bill, revision, lines, mappings, control, event: setattr(
            control, "qualifier", "other"
        ), "primary AP control"),
    ),
)
def test_ap_bill_fact_rejects_unbound_financial_evidence(change, message) -> None:
    bill, revision, lines, mappings, control, event = approved_bill_evidence()
    change(bill, revision, lines, mappings, control, event)

    with pytest.raises((AccountingConflict, AccountingValidation), match=message):
        accounts_payable_bill_fact(
            bill=bill,
            revision=revision,
            lines=lines,
            mappings=mappings,
            control=control,
            event=event,
        )


def test_ap_credit_application_fact_reverses_bound_expense_and_ap_control() -> None:
    bill, _revision, _lines, mappings, control, _event = approved_bill_evidence()
    bill.accounting_status = "posted"
    application_id, credit_id, event_id = uuid4(), uuid4(), uuid4()
    application = SimpleNamespace(
        id=application_id,
        company_id=bill.company_id,
        credit_id=credit_id,
        bill_id=bill.id,
        amount=Decimal("7.40"),
        status="applied",
        actor_user_id=uuid4(),
        application_event_id=event_id,
    )
    credit = SimpleNamespace(
        id=credit_id,
        company_id=bill.company_id,
        vendor_id=bill.vendor_id,
        currency=bill.currency,
        amount=Decimal("7.40"),
        credit_date=bill.bill_date,
        mapping_id=mappings[0].id,
        source_digest="d" * 64,
    )
    event = SimpleNamespace(
        id=event_id,
        event_type=EventType.ACCOUNTS_PAYABLE_VENDOR_CREDIT_APPLIED.value,
        company_id=bill.company_id,
        branch_id=None,
        entity_type="accounts_payable",
        entity_id=application.id,
        user_id=application.actor_user_id,
        occurred_at=NOW,
        payload={
            "credit_id": str(credit.id),
            "bill_id": str(bill.id),
            "amount": "7.40",
        },
    )

    fact = accounts_payable_credit_application_fact(
        application=application,
        credit=credit,
        bill=bill,
        mapping=mappings[0],
        control=control,
        event=event,
    )

    assert fact.source_type == ACCOUNTS_PAYABLE_CREDIT_APPLICATION_SOURCE_TYPE
    assert fact.components == {
        ACCOUNTS_PAYABLE_CONTROL_COMPONENT: Decimal("7.40"),
        f"ap_mapping:{mappings[0].id}": Decimal("7.40"),
    }
    assert len(fact.evidence_digest) == 64
    event.payload["amount"] = "8.00"
    with pytest.raises(AccountingConflict, match="does not match"):
        accounts_payable_credit_application_fact(
            application=application,
            credit=credit,
            bill=bill,
            mapping=mappings[0],
            control=control,
            event=event,
        )


def test_ap_disbursement_application_fact_binds_ap_and_cash_controls() -> None:
    bill, _revision, _lines, _mappings, payable, _event = approved_bill_evidence()
    bill.accounting_status = "posted"
    bill.vendor_id = uuid4()
    application_id, disbursement_id, event_id = uuid4(), uuid4(), uuid4()
    application = SimpleNamespace(
        id=application_id,
        company_id=bill.company_id,
        disbursement_id=disbursement_id,
        bill_id=bill.id,
        amount=Decimal("80.00"),
        status="applied",
        actor_user_id=uuid4(),
        application_event_id=event_id,
    )
    disbursement = SimpleNamespace(
        id=disbursement_id,
        company_id=bill.company_id,
        branch_id=bill.branch_id,
        vendor_id=bill.vendor_id,
        currency=bill.currency,
        amount=Decimal("80.00"),
        effective_date=bill.bill_date,
        evidence_digest="e" * 64,
        status="recorded",
    )
    cash = SimpleNamespace(
        company_id=bill.company_id,
        account_id=uuid4(),
        control_role="bank_cash",
        qualifier="",
        effective_from=date(2026, 1, 1),
        effective_to=None,
    )
    event = SimpleNamespace(
        id=event_id,
        event_type=EventType.ACCOUNTS_PAYABLE_DISBURSEMENT_APPLIED.value,
        company_id=bill.company_id,
        branch_id=None,
        entity_type="accounts_payable",
        entity_id=application.id,
        user_id=application.actor_user_id,
        occurred_at=NOW,
        payload={
            "application_id": str(application.id),
            "disbursement_id": str(disbursement.id),
            "bill_id": str(bill.id),
            "amount": "80.00",
            "currency": "USD",
            "evidence_digest": "e" * 64,
        },
    )

    fact = accounts_payable_disbursement_application_fact(
        application=application,
        disbursement=disbursement,
        bill=bill,
        payable_control=payable,
        cash_control=cash,
        event=event,
    )

    assert fact.source_type == ACCOUNTS_PAYABLE_DISBURSEMENT_APPLICATION_SOURCE_TYPE
    assert fact.components == {
        ACCOUNTS_PAYABLE_CONTROL_COMPONENT: Decimal("80.00"),
        ACCOUNTS_PAYABLE_CASH_COMPONENT: Decimal("80.00"),
    }
    assert fact.account_bindings[ACCOUNTS_PAYABLE_CASH_COMPONENT] == cash.account_id
    event.payload["evidence_digest"] = "f" * 64
    with pytest.raises(AccountingConflict, match="digest"):
        accounts_payable_disbursement_application_fact(
            application=application,
            disbursement=disbursement,
            bill=bill,
            payable_control=payable,
            cash_control=cash,
            event=event,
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
