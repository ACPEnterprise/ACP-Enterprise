from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounting.errors import AccountingConflict, AccountingValidation
from app.accounting.schemas import AccountStatusUpdate
from app.accounting.service import AccountingService


class Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class RecordingSession:
    def __init__(self, scalars: list[object | None]) -> None:
        self.scalars = list(scalars)
        self.statements = []
        self.added = []

    def begin(self) -> Transaction:
        return Transaction()

    async def scalar(self, statement):
        self.statements.append(statement)
        return self.scalars.pop(0)

    def add(self, value) -> None:
        self.added.append(value)


def context():
    return SimpleNamespace(
        company=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
    )


def account(*, status: str = "active", effective_to: date | None = None):
    return SimpleNamespace(
        id=uuid4(),
        company_id=uuid4(),
        status=status,
        effective_from=date(2025, 1, 1),
        effective_to=effective_to,
    )


@pytest.mark.asyncio
async def test_archive_requires_explicit_governed_effective_date() -> None:
    row = account()
    session = RecordingSession([row])

    with pytest.raises(AccountingValidation, match="explicit effective date"):
        await AccountingService().update_account_status(
            session,
            context=context(),
            account_id=row.id,
            data=AccountStatusUpdate(status="archived"),
        )

    assert row.status == "active"
    assert session.statements[0]._for_update_arg is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("hits", "message"),
    [
        ([uuid4(), None, None, None, None], "active control assignment"),
        ([None, uuid4(), None, None, None], "approved posting rule"),
        ([None, None, uuid4(), None, None], "unposted journal line"),
        ([None, None, None, uuid4(), None], "future posted journal line"),
        ([None, None, None, None, uuid4()], "active bank account mapping"),
    ],
)
async def test_archive_rejects_each_governed_dependency(hits, message: str) -> None:
    row = account()
    ctx = context()
    row.company_id = ctx.company.id
    session = RecordingSession([row, *hits])

    with pytest.raises(AccountingConflict, match=message):
        await AccountingService().update_account_status(
            session,
            context=ctx,
            account_id=row.id,
            data=AccountStatusUpdate(
                status="archived", effective_on=date(2026, 12, 16)
            ),
        )

    assert row.status == "active"
    assert len(session.statements) == 6


@pytest.mark.asyncio
async def test_clean_archive_preserves_explicit_temporal_history_and_audits(
    monkeypatch,
) -> None:
    row = account()
    ctx = context()
    row.company_id = ctx.company.id
    cutoff = date(2026, 12, 16)
    session = RecordingSession([row, None, None, None, None, None])
    audits = []
    monkeypatch.setattr(
        AccountingService,
        "_audit",
        staticmethod(lambda *args, **kwargs: audits.append((args, kwargs))),
    )

    result = await AccountingService().update_account_status(
        session,
        context=ctx,
        account_id=row.id,
        data=AccountStatusUpdate(status="archived", effective_on=cutoff),
    )

    assert result is row
    assert row.status == "archived"
    assert row.effective_to == cutoff
    assert len(audits) == 1
    assert audits[0][0][-1] == {
        "prior_status": "active",
        "status": "archived",
        "prior_effective_to": None,
        "effective_to": "2026-12-16",
    }


@pytest.mark.asyncio
async def test_archived_account_cannot_be_reactivated_by_rewriting_history() -> None:
    cutoff = date(2026, 12, 16)
    row = account(status="archived", effective_to=cutoff)
    session = RecordingSession([row])

    with pytest.raises(AccountingConflict, match="governed successor"):
        await AccountingService().update_account_status(
            session,
            context=context(),
            account_id=row.id,
            data=AccountStatusUpdate(status="active"),
        )

    assert row.status == "archived"
    assert row.effective_to == cutoff


@pytest.mark.asyncio
async def test_archive_replay_must_match_existing_effective_date() -> None:
    cutoff = date(2026, 12, 16)
    row = account(status="archived", effective_to=cutoff)

    replayed = await AccountingService().update_account_status(
        RecordingSession([row]),
        context=context(),
        account_id=row.id,
        data=AccountStatusUpdate(status="archived", effective_on=cutoff),
    )
    assert replayed is row

    with pytest.raises(AccountingConflict, match="does not match"):
        await AccountingService().update_account_status(
            RecordingSession([row]),
            context=context(),
            account_id=row.id,
            data=AccountStatusUpdate(
                status="archived", effective_on=date(2026, 12, 17)
            ),
        )
