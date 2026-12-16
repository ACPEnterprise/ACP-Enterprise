from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounts_payable.service import AccountsPayableService


class CapturingSession:
    def __init__(self, rows: tuple[object, ...] = ()) -> None:
        self.rows = rows
        self.statements: list[object] = []

    async def scalars(self, statement):  # type: ignore[no-untyped-def]
        self.statements.append(statement)
        return iter(self.rows)


@pytest.mark.asyncio
async def test_bill_readback_fails_closed_without_authorized_branches() -> None:
    session = CapturingSession((SimpleNamespace(id=uuid4()),))
    result = await AccountsPayableService().list_bills(
        session,  # type: ignore[arg-type]
        uuid4(),
        (),
    )
    assert result == ()
    assert session.statements == []


@pytest.mark.asyncio
async def test_bill_readback_query_binds_company_and_authorized_branches() -> None:
    company_id = uuid4()
    branch_ids = (uuid4(), uuid4())
    session = CapturingSession()
    result = await AccountsPayableService().list_bills(
        session,  # type: ignore[arg-type]
        company_id,
        branch_ids,
    )
    assert result == ()
    assert len(session.statements) == 1
    compiled = session.statements[0].compile()
    rendered = str(compiled)
    assert "ap_bills.company_id =" in rendered
    assert "ap_bills.branch_id IN" in rendered
    assert company_id in compiled.params.values()
    assert list(branch_ids) in compiled.params.values()


@pytest.mark.asyncio
async def test_vendor_readback_query_binds_company_scope() -> None:
    company_id = uuid4()
    session = CapturingSession()
    result = await AccountsPayableService().list_vendors(
        session,  # type: ignore[arg-type]
        company_id,
    )
    assert result == ()
    compiled = session.statements[0].compile()
    assert "ap_vendors.company_id =" in str(compiled)
    assert company_id in compiled.params.values()
