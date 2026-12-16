from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounting import router as accounting_router
from app.accounting.router import journal_detail, list_journals
from fastapi import HTTPException


class _ScalarRows:
    def __init__(self, rows: list[object]) -> None:
        self._rows = rows

    def all(self) -> list[object]:
        return self._rows


class _Session:
    def __init__(self, *journals: object) -> None:
        self.journals = list(journals)

    async def scalars(self, _query: object) -> _ScalarRows:
        return _ScalarRows(self.journals)


def _journal() -> SimpleNamespace:
    company_id = uuid4()
    return SimpleNamespace(
        id=uuid4(),
        company_id=company_id,
        period_id=uuid4(),
        journal_type="standard",
        status="draft",
        effective_date=date(2026, 11, 14),
        currency="USD",
        description="Synthetic journal",
        total_debits=Decimal("10.00"),
        total_credits=Decimal("10.00"),
        source_system="simulation",
        source_type="acceptance",
        source_identity="journal-1",
        source_digest="d" * 64,
        posting_rule_version="v1",
        prepared_by_user_id=uuid4(),
        approved_by_user_id=None,
        posted_at=None,
        reversal_of_id=None,
        version=1,
    )


def _line(branch_id: object) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        ordinal=1,
        account_id=uuid4(),
        branch_id=branch_id,
        debit=Decimal("10.00"),
        credit=Decimal("0.00"),
        description="Synthetic line",
    )


def _context(
    company_id: object, *branch_ids: object, company_wide: bool = False
) -> SimpleNamespace:
    return SimpleNamespace(
        company=SimpleNamespace(id=company_id),
        authorized_branch_ids=frozenset(branch_ids),
        active_branch=None if company_wide else SimpleNamespace(id=branch_ids[0]),
    )


@pytest.mark.asyncio
async def test_list_journals_awaits_line_queries_before_building_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    journal = _journal()

    branch_id = uuid4()
    context = _context(journal.company_id, branch_id)

    async def scoped_lines(*_args: object) -> tuple[SimpleNamespace, ...]:
        return (_line(branch_id),)

    monkeypatch.setattr(accounting_router.accounting_repository, "lines", scoped_lines)

    result = await list_journals(context, _Session(journal), limit=1)

    assert len(result) == 1
    assert result[0].id == journal.id
    assert len(result[0].lines) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("grants", "company_wide", "expected"),
    [
        ("a", False, ("a",)),
        ("ab", False, ("a", "b")),
        ("ab", True, ("a", "b", "company")),
    ],
)
async def test_list_journals_enforces_branch_and_company_wide_scope(
    monkeypatch: pytest.MonkeyPatch,
    grants: str,
    company_wide: bool,
    expected: tuple[str, ...],
) -> None:
    company_id = uuid4()
    branch_a = uuid4()
    branch_b = uuid4()
    journals = {name: _journal() for name in ("a", "b", "company")}
    for journal in journals.values():
        journal.company_id = company_id
    branches = {
        journals["a"].id: branch_a,
        journals["b"].id: branch_b,
        journals["company"].id: None,
    }

    async def lines(
        _session: object, _company_id: object, journal_id: object
    ) -> tuple[SimpleNamespace, ...]:
        return (_line(branches[journal_id]),)

    monkeypatch.setattr(accounting_router.accounting_repository, "lines", lines)
    granted = (branch_a,) if grants == "a" else (branch_a, branch_b)
    context = _context(company_id, *granted, company_wide=company_wide)

    result = await list_journals(context, _Session(*journals.values()), limit=10)

    visible = tuple(
        name
        for name, journal in journals.items()
        if journal.id in {row.id for row in result}
    )
    assert visible == expected


@pytest.mark.asyncio
async def test_journal_detail_returns_not_found_outside_branch_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    journal = _journal()
    branch_a = uuid4()
    branch_b = uuid4()

    async def find_journal(*_args: object) -> object:
        return journal

    async def lines(*_args: object) -> tuple[SimpleNamespace, ...]:
        return (_line(branch_b),)

    monkeypatch.setattr(
        accounting_router.accounting_repository, "journal", find_journal
    )
    monkeypatch.setattr(accounting_router.accounting_repository, "lines", lines)

    with pytest.raises(HTTPException) as error:
        await journal_detail(
            journal.id,
            _context(journal.company_id, branch_a),
            object(),
        )

    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_journal_detail_allows_granted_and_explicit_company_wide_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    journal = _journal()
    branch_a = uuid4()
    branch_b = uuid4()

    async def find_journal(*_args: object) -> object:
        return journal

    line_branch = branch_b

    async def lines(*_args: object) -> tuple[SimpleNamespace, ...]:
        return (_line(line_branch),)

    monkeypatch.setattr(
        accounting_router.accounting_repository, "journal", find_journal
    )
    monkeypatch.setattr(accounting_router.accounting_repository, "lines", lines)

    granted = await journal_detail(
        journal.id,
        _context(journal.company_id, branch_a, branch_b),
        object(),
    )
    assert granted.id == journal.id

    line_branch = None
    company_wide = await journal_detail(
        journal.id,
        _context(journal.company_id, branch_a, branch_b, company_wide=True),
        object(),
    )
    assert company_wide.id == journal.id

    with pytest.raises(HTTPException) as error:
        await journal_detail(
            journal.id,
            _context(journal.company_id, branch_a, branch_b),
            object(),
        )
    assert error.value.status_code == 404
