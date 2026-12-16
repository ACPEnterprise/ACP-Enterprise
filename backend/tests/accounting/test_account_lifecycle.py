from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.accounting.errors import AccountingConflict, AccountingValidation
from app.accounting.models import Account
from app.accounting.schemas import AccountStatusUpdate
from app.accounting.service import AccountingService
from app.scheduling import models as scheduling_models  # noqa: F401


class Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None


class Session:
    def __init__(self, values):
        self.scalar = AsyncMock(side_effect=values)
        self.staged = []

    def begin(self):
        return Transaction()

    def add(self, value):
        self.staged.append(value)


def account(*, status: str = "active") -> Account:
    return Account(
        id=uuid4(),
        company_id=uuid4(),
        chart_version_id=uuid4(),
        code="7000",
        name="Synthetic legacy expense",
        classification="expense",
        normal_balance="debit",
        status=status,
        effective_from=date(2026, 1, 1),
    )


def context(company_id):
    return SimpleNamespace(
        company=SimpleNamespace(id=company_id),
        user=SimpleNamespace(id=uuid4()),
    )


@pytest.mark.asyncio
async def test_account_archive_is_effective_dated_and_audited() -> None:
    value = account()
    session = Session([value, None, None, None, None, None])

    result = await AccountingService().update_account_status(
        session,  # type: ignore[arg-type]
        context=context(value.company_id),
        account_id=value.id,
        data=AccountStatusUpdate(status="archived", effective_on=date(2026, 12, 31)),
    )

    assert result.status == "archived"
    assert result.effective_to == date(2026, 12, 31)
    assert len(session.staged) == 1
    assert session.staged[0].details["effective_to"] == "2026-12-31"


@pytest.mark.asyncio
async def test_account_archive_fails_closed_when_governed_dependency_remains() -> None:
    value = account()
    session = Session([value, uuid4(), None, None, None, None])

    with pytest.raises(AccountingConflict, match="active control assignment"):
        await AccountingService().update_account_status(
            session,  # type: ignore[arg-type]
            context=context(value.company_id),
            account_id=value.id,
            data=AccountStatusUpdate(
                status="archived", effective_on=date(2026, 12, 31)
            ),
        )

    assert value.status == "active"
    assert value.effective_to is None
    assert not session.staged


@pytest.mark.asyncio
async def test_account_cannot_be_archived_without_explicit_effective_date() -> None:
    value = account()
    session = Session([value])

    with pytest.raises(AccountingValidation, match="explicit effective date"):
        await AccountingService().update_account_status(
            session,  # type: ignore[arg-type]
            context=context(value.company_id),
            account_id=value.id,
            data=AccountStatusUpdate(status="archived"),
        )


@pytest.mark.asyncio
async def test_archived_account_cannot_be_reactivated() -> None:
    value = account(status="archived")
    value.effective_to = date(2026, 6, 30)
    session = Session([value])

    with pytest.raises(AccountingConflict, match="governed successor"):
        await AccountingService().update_account_status(
            session,  # type: ignore[arg-type]
            context=context(value.company_id),
            account_id=value.id,
            data=AccountStatusUpdate(status="active"),
        )


@pytest.mark.asyncio
async def test_archived_account_replay_requires_the_exact_effective_date() -> None:
    value = account(status="archived")
    value.effective_to = date(2026, 6, 30)
    session = Session([value])

    with pytest.raises(AccountingValidation, match="explicit effective date"):
        await AccountingService().update_account_status(
            session,  # type: ignore[arg-type]
            context=context(value.company_id),
            account_id=value.id,
            data=AccountStatusUpdate(status="archived"),
        )

    replay = await AccountingService().update_account_status(
        Session([value]),  # type: ignore[arg-type]
        context=context(value.company_id),
        account_id=value.id,
        data=AccountStatusUpdate(status="archived", effective_on=date(2026, 6, 30)),
    )
    assert replay is value
