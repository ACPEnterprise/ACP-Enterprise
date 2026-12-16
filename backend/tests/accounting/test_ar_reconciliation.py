from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from app.accounting.ar_reconciliation import (
    ArControlLineFact,
    ArEntryFact,
    ArInvoiceFact,
    reconcile_native_ar,
)


def invoice(invoice_id: UUID, branch_id: UUID, currency: str = "USD") -> ArInvoiceFact:
    return ArInvoiceFact(
        invoice_id=invoice_id,
        branch_id=branch_id,
        currency=currency,
        total_amount=Decimal("125.00"),
    )


def entry(
    invoice_id: UUID,
    branch_id: UUID,
    amount: str,
    entry_type: str,
    *,
    source_id: UUID | None = None,
    currency: str = "USD",
) -> ArEntryFact:
    return ArEntryFact(
        entry_id=uuid4(),
        invoice_id=invoice_id,
        branch_id=branch_id,
        entry_type=entry_type,
        amount=Decimal(amount),
        currency=currency,
        source_id=source_id or uuid4(),
        source_version=1,
    )


def control(branch_id: UUID, balance: str, currency: str = "USD") -> ArControlLineFact:
    amount = Decimal(balance)
    return ArControlLineFact(
        line_id=uuid4(),
        branch_id=branch_id,
        currency=currency,
        debit=max(amount, Decimal(0)),
        credit=max(-amount, Decimal(0)),
    )


def project(
    invoices: tuple[ArInvoiceFact, ...],
    entries: tuple[ArEntryFact, ...],
    controls: tuple[ArControlLineFact, ...],
    *,
    branch_id: UUID,
    control_account_count: int = 1,
):
    return reconcile_native_ar(
        company_id=uuid4(),
        branch_id=branch_id,
        included_branch_ids=frozenset({branch_id}),
        as_of=date(2026, 12, 16),
        chart_currency="USD",
        control_account_count=control_account_count,
        invoices=invoices,
        entries=entries,
        control_lines=controls,
    )


def test_reconciles_issued_invoice_payment_and_refund_reversal() -> None:
    branch_id, invoice_id = uuid4(), uuid4()
    entries = (
        entry(invoice_id, branch_id, "125.00", "obligation"),
        entry(invoice_id, branch_id, "-100.00", "payment_application"),
        entry(invoice_id, branch_id, "100.00", "application_reversal"),
    )

    result = project(
        (invoice(invoice_id, branch_id),),
        entries,
        (control(branch_id, "125.00"),),
        branch_id=branch_id,
    )

    assert result.state == "RECONCILED"
    assert result.included_branch_ids == (branch_id,)
    assert result.native_subledger_balance == Decimal("125.00")
    assert result.native_control_balance == Decimal("125.00")
    assert result.variance == 0
    assert result.operational_restriction == "NONE"
    assert result.source_archive.included_in_native_balance is False


def test_reports_exact_unexplained_control_variance_and_holds_ar_operations() -> None:
    branch_id, invoice_id = uuid4(), uuid4()
    result = project(
        (invoice(invoice_id, branch_id),),
        (entry(invoice_id, branch_id, "125.00", "obligation"),),
        (control(branch_id, "100.00"),),
        branch_id=branch_id,
    )

    assert result.state == "VARIANCE"
    assert result.variance == Decimal("-25.00")
    assert result.operational_restriction == "AFFECTED_AR_OPERATIONS_HELD"


def test_matching_control_cannot_hide_invoice_obligation_amount_conflict() -> None:
    branch_id, invoice_id = uuid4(), uuid4()
    result = project(
        (invoice(invoice_id, branch_id),),
        (entry(invoice_id, branch_id, "99.00", "obligation"),),
        (control(branch_id, "99.00"),),
        branch_id=branch_id,
    )

    assert result.state == "INCOMPLETE_EVIDENCE"
    assert result.evidence_exceptions == ("INVOICE_OBLIGATION_AMOUNT_CONFLICT",)
    assert result.native_subledger_balance is None
    assert result.operational_restriction == "AFFECTED_AR_OPERATIONS_HELD"


def test_missing_invoice_obligation_fails_closed_without_presenting_balances() -> None:
    branch_id, invoice_id = uuid4(), uuid4()
    result = project((invoice(invoice_id, branch_id),), (), (), branch_id=branch_id)

    assert result.state == "INCOMPLETE_EVIDENCE"
    assert result.native_subledger_balance is None
    assert result.native_control_balance is None
    assert result.variance is None
    assert result.evidence_exceptions == ("INVOICE_OBLIGATION_EVIDENCE_INCOMPLETE",)


def test_duplicate_source_fact_fails_closed() -> None:
    branch_id, invoice_id, source_id = uuid4(), uuid4(), uuid4()
    entries = (
        entry(invoice_id, branch_id, "125.00", "obligation", source_id=source_id),
        entry(invoice_id, branch_id, "-25.00", "obligation", source_id=source_id),
    )
    result = project(
        (invoice(invoice_id, branch_id),), entries, (), branch_id=branch_id
    )

    assert result.state == "INCOMPLETE_EVIDENCE"
    assert "DUPLICATE_AR_ENTRY_EVIDENCE" in result.evidence_exceptions
    assert "INVOICE_OBLIGATION_EVIDENCE_INCOMPLETE" in result.evidence_exceptions


def test_multi_currency_and_ambiguous_control_assignment_fail_closed() -> None:
    branch_id, invoice_id = uuid4(), uuid4()
    result = project(
        (invoice(invoice_id, branch_id, "CAD"),),
        (entry(invoice_id, branch_id, "125.00", "obligation", currency="CAD"),),
        (),
        branch_id=branch_id,
        control_account_count=2,
    )

    assert result.state == "INCOMPLETE_EVIDENCE"
    assert result.currency is None
    assert result.evidence_exceptions == (
        "AR_CONTROL_ASSIGNMENT_AMBIGUOUS",
        "MULTI_CURRENCY_OR_CHART_CURRENCY_CONFLICT",
    )


def test_branch_projection_rejects_unallocated_company_control_line() -> None:
    branch_id, invoice_id = uuid4(), uuid4()
    unallocated = control(branch_id, "125.00").model_copy(update={"branch_id": None})
    result = project(
        (invoice(invoice_id, branch_id),),
        (entry(invoice_id, branch_id, "125.00", "obligation"),),
        (unallocated,),
        branch_id=branch_id,
    )

    assert result.state == "INCOMPLETE_EVIDENCE"
    assert result.evidence_exceptions == ("BRANCH_SCOPE_CONTROL_CONFLICT",)
