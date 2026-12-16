from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounting.operational_holds import active_operational_hold
from app.accounts_payable.errors import APConflict
from app.accounts_payable.service import AccountsPayableService
from app.invoicing.errors import InvoiceConflict
from app.invoicing.service import InvoiceService
from app.payments.errors import PaymentConflict
from app.payments.service import PaymentService
from sqlalchemy.sql import visitors
from sqlalchemy.sql.elements import BindParameter


class ScalarSession:
    def __init__(self, *rows):
        self.rows = list(rows)
        self.statements = []

    async def scalar(self, statement):
        self.statements.append(statement)
        return self.rows.pop(0)


@pytest.mark.asyncio
async def test_hold_query_is_tenant_bounded_and_exact() -> None:
    company_id, hold_id = uuid4(), uuid4()
    session = ScalarSession(hold_id)
    result = await active_operational_hold(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        families=("invoice", "invoice", ""),
        source_identities=("qbo:invoice:17",),
        native_identities=(str(uuid4()),),
    )
    assert result == hold_id
    statement_nodes = tuple(visitors.iterate(session.statements[0]))
    bound_values = tuple(
        node.value for node in statement_nodes if isinstance(node, BindParameter)
    )
    assert company_id in bound_values
    assert any(
        isinstance(value, (list, tuple)) and tuple(value) == ("invoice",)
        for value in bound_values
    )
    assert any(
        isinstance(value, (list, tuple)) and "qbo:invoice:17" in value
        for value in bound_values
    )
    column_names = {
        getattr(node, "name", None)
        for node in statement_nodes
        if getattr(getattr(node, "table", None), "name", None)
        == "accounting_operational_exceptions"
    }
    assert {
        "company_id",
        "status",
        "source_identity",
        "native_identity",
    } <= column_names


@pytest.mark.asyncio
async def test_invoice_mutation_helper_blocks_active_hold_and_allows_unaffected() -> (
    None
):
    company_id, branch_id, invoice_id = uuid4(), uuid4(), uuid4()
    invoice = SimpleNamespace(
        id=invoice_id,
        company_id=company_id,
        branch_id=branch_id,
        invoice_number="INV-000017",
    )
    spec = SimpleNamespace(
        company_id=company_id, branch_id=branch_id, invoice_id=invoice_id
    )
    held = ScalarSession(invoice, uuid4())
    selected = await InvoiceService._required(held, spec, lock=True)  # type: ignore[arg-type]
    with pytest.raises(InvoiceConflict, match="governed accounting exception"):
        await InvoiceService._assert_invoice_operation_allowed(
            held,
            selected,  # type: ignore[arg-type]
        )
    selection_values = tuple(
        node.value
        for node in visitors.iterate(held.statements[0])
        if isinstance(node, BindParameter)
    )
    assert {company_id, branch_id, invoice_id} <= set(selection_values)

    allowed = ScalarSession(invoice, None)
    selected = await InvoiceService._required(allowed, spec, lock=True)  # type: ignore[arg-type]
    await InvoiceService._assert_invoice_operation_allowed(
        allowed,
        selected,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_ap_bill_mutation_helper_blocks_only_active_scoped_hold() -> None:
    company_id, branch_id, bill_id = uuid4(), uuid4(), uuid4()
    bill = SimpleNamespace(
        id=bill_id,
        company_id=company_id,
        branch_id=branch_id,
        bill_number="BILL-000017",
        source_identity="qbo:bill:17",
    )
    held = ScalarSession(bill, uuid4())
    selected = await AccountsPayableService()._bill(
        held,  # type: ignore[arg-type]
        company_id,
        bill_id,
        lock=True,
        branch_ids=frozenset({branch_id}),
    )
    with pytest.raises(APConflict, match="governed accounting exception"):
        await AccountsPayableService()._assert_bill_operation_allowed(
            held,
            selected,  # type: ignore[arg-type]
        )

    allowed = ScalarSession(bill, None)
    selected = await AccountsPayableService()._bill(
        allowed,  # type: ignore[arg-type]
        company_id,
        bill_id,
        lock=True,
        branch_ids=frozenset({branch_id}),
    )
    await AccountsPayableService()._assert_bill_operation_allowed(
        allowed,
        selected,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_payment_receipt_mutation_helper_blocks_active_hold() -> None:
    company_id, branch_id, receipt_id = uuid4(), uuid4(), uuid4()
    receipt = SimpleNamespace(id=receipt_id, company_id=company_id, branch_id=branch_id)
    service = PaymentService(SimpleNamespace(), "synthetic-merchant")  # type: ignore[arg-type]
    held = ScalarSession(receipt, uuid4())
    selected = await service._receipt(
        held,
        company_id,
        branch_id,
        receipt_id,
        True,  # type: ignore[arg-type]
    )
    with pytest.raises(PaymentConflict, match="governed accounting exception"):
        await service._assert_operation_allowed(
            held,  # type: ignore[arg-type]
            company_id=company_id,
            families=("payment", "accounts_receivable_control"),
            native_identities=(str(selected.id),),
        )

    allowed = ScalarSession(receipt, None)
    selected = await service._receipt(
        allowed,
        company_id,
        branch_id,
        receipt_id,
        True,  # type: ignore[arg-type]
    )
    await service._assert_operation_allowed(
        allowed,  # type: ignore[arg-type]
        company_id=company_id,
        families=("payment", "accounts_receivable_control"),
        native_identities=(str(selected.id),),
    )
