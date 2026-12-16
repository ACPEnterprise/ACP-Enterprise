from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from app.accounting.banking import (
    BankAuthorityService,
    _canonical_outstanding_items,
    _digest,
    _money_digest_value,
    _reconciliation_source_evidence,
    statement_binding_key,
    statement_binding_prefix,
)
from app.accounting.banking_router import validate_reconciliation_snapshot
from app.accounting.banking_schemas import (
    BankReconciliationPrepare,
    BankReconciliationPreviewResponse,
)
from app.accounting.errors import (
    AccountingConflict,
    AccountingNotFound,
    AccountingValidation,
)
from app.main import app
from fastapi.testclient import TestClient


def context(*, user_id=None, company_id=None):  # type: ignore[no-untyped-def]
    return SimpleNamespace(
        user=SimpleNamespace(id=user_id or uuid4()),
        company=SimpleNamespace(id=company_id or uuid4()),
        membership=SimpleNamespace(id=uuid4()),
        active_branch=None,
    )


def statement_binding(
    *,
    identity: str = "fixture-statement",
    period_start: date,
    period_end: date,
    opening_balance: Decimal | None,
    ending_balance: Decimal | None,
) -> str:
    return statement_binding_key(
        statement_identity=identity,
        preview_digest="c" * 64,
        period_start=period_start,
        period_end=period_end,
        opening_balance=opening_balance,
        ending_balance=ending_balance,
        ledger_balance_as_of=period_end,
    )


def test_authoritative_reconciliation_digest_binds_all_monetary_evidence() -> None:
    company_id, account_id = uuid4(), uuid4()
    base = {
        "company_id": company_id,
        "bank_account_id": account_id,
        "statement_identity": "statement",
        "period_start": date(2026, 9, 1),
        "period_end": date(2026, 9, 30),
        "beginning_balance": Decimal("100.00"),
        "ending_balance": Decimal("125.00"),
        "book_balance": Decimal("125.00"),
        "cleared_total": Decimal("25.00"),
        "outstanding_total": Decimal(0),
        "difference": Decimal(0),
        "currency": "USD",
        "transaction_sources": [("statement_import", "deposit-25", "b" * 64, "USD")],
    }
    original = _reconciliation_source_evidence(**base)["source_digest"]
    assert (
        _reconciliation_source_evidence(**(base | {"book_balance": Decimal("120.00")}))[
            "source_digest"
        ]
        != original
    )
    assert (
        _reconciliation_source_evidence(**(base | {"cleared_total": Decimal("50.00")}))[
            "source_digest"
        ]
        != original
    )
    assert (
        _reconciliation_source_evidence(**(base | {"currency": "EUR"}))["source_digest"]
        != original
    )
    assert (
        _reconciliation_source_evidence(**(base | {"ending_balance": Decimal(125)}))[
            "source_digest"
        ]
        == original
    )


@pytest.mark.parametrize(
    ("total", "items"),
    [
        (Decimal("1.00"), []),
        (Decimal(0), [{"identity": "caller-only", "amount": "1.00"}]),
    ],
)
def test_outstanding_items_fail_closed_without_persisted_coverage(
    total: Decimal, items: list[dict[str, object]]
) -> None:
    with pytest.raises(AccountingValidation, match="persisted authoritative coverage"):
        _canonical_outstanding_items(total, items)


def reconciliation(*, actor, state="ready_to_submit", difference=Decimal(0)):
    return SimpleNamespace(
        id=uuid4(),
        company_id=actor.company.id,
        bank_account_id=uuid4(),
        preparer_user_id=actor.user.id,
        status=state,
        difference=difference,
        outstanding_items=[],
        version=1,
        submitted_at=None,
        reviewer_user_id=None,
        closed_at=None,
    )


def revalidation_fixture(*, late_transaction: bool = False):  # type: ignore[no-untyped-def]
    actor = context()
    account_id, transaction_id = uuid4(), uuid4()
    period_start = period_end = date(2026, 9, 1)
    binding = statement_binding(
        period_start=period_start,
        period_end=period_end,
        opening_balance=Decimal("100.00"),
        ending_balance=Decimal("125.00"),
    )
    transaction = SimpleNamespace(
        id=transaction_id,
        currency="USD",
        amount=Decimal("25.00"),
        direction="inflow",
        source_system="statement_import",
        external_transaction_id="deposit-25",
        source_digest="b" * 64,
        group_key=binding,
        posted_date=period_end,
    )
    transactions = [transaction]
    if late_transaction:
        transactions.append(
            SimpleNamespace(
                id=uuid4(),
                currency="USD",
                amount=Decimal("1.00"),
                direction="inflow",
                source_system="statement_import",
                external_transaction_id="late-deposit",
                source_digest="d" * 64,
                group_key=binding,
                posted_date=period_end,
            )
        )
    source_evidence = _reconciliation_source_evidence(
        company_id=actor.company.id,
        bank_account_id=account_id,
        statement_identity="fixture-statement",
        period_start=period_start,
        period_end=period_end,
        beginning_balance=Decimal("100.00"),
        ending_balance=Decimal("125.00"),
        book_balance=Decimal("125.00"),
        cleared_total=Decimal("25.00"),
        outstanding_total=Decimal(0),
        difference=Decimal(0),
        currency="USD",
        transaction_sources=[("statement_import", "deposit-25", "b" * 64, "USD")],
    )
    source_evidence["statement_binding"] = binding
    row = SimpleNamespace(
        id=uuid4(),
        company_id=actor.company.id,
        bank_account_id=account_id,
        statement_identity="fixture-statement",
        period_start=period_start,
        period_end=period_end,
        ending_balance=Decimal("125.00"),
        book_balance=Decimal("125.00"),
        cleared_total=Decimal("25.00"),
        outstanding_total=Decimal(0),
        difference=Decimal(0),
        cleared_transaction_ids=[str(transaction_id)],
        outstanding_items=[],
        source_evidence=source_evidence,
        evidence_digest=_digest(
            {
                "account": str(account_id),
                "statement": "fixture-statement",
                "period": [period_start.isoformat(), period_end.isoformat()],
                "ending_balance": _money_digest_value(Decimal("125.00")),
                "cleared": [str(transaction_id)],
                "outstanding": [],
                "source": source_evidence,
            }
        ),
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            side_effect=[
                SimpleNamespace(
                    id=account_id,
                    currency="USD",
                    ledger_account_id=uuid4(),
                    opening_balance=Decimal("100.00"),
                ),
                None,
            ]
        ),
        scalars=AsyncMock(
            return_value=SimpleNamespace(all=Mock(return_value=tuple(transactions)))
        ),
        execute=AsyncMock(
            return_value=SimpleNamespace(
                all=Mock(
                    return_value=(
                        (
                            SimpleNamespace(currency="USD"),
                            SimpleNamespace(debit=Decimal("125.00"), credit=Decimal(0)),
                        ),
                    )
                )
            )
        ),
    )
    return actor, row, session


@pytest.mark.asyncio
async def test_transition_revalidation_accepts_unchanged_authoritative_scope() -> None:
    actor, row, session = revalidation_fixture()
    await BankAuthorityService()._validate_current_reconciliation_scope(
        session,  # type: ignore[arg-type]
        context=actor,  # type: ignore[arg-type]
        record=row,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_transition_revalidation_rejects_late_statement_transaction() -> None:
    actor, row, session = revalidation_fixture(late_transaction=True)
    with pytest.raises(AccountingConflict, match="membership changed"):
        await BankAuthorityService()._validate_current_reconciliation_scope(
            session,  # type: ignore[arg-type]
            context=actor,  # type: ignore[arg-type]
            record=row,  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("transition", ["submit", "close"])
async def test_transition_rejects_changed_scope_before_lifecycle_mutation(
    transition: str,
) -> None:
    preparer = context()
    row = reconciliation(
        actor=preparer,
        state="ready_to_submit" if transition == "submit" else "submitted_for_review",
    )
    row.version = 1 if transition == "submit" else 2
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=row), flush=AsyncMock(), add=Mock()
    )
    service = BankAuthorityService()
    service._validate_current_reconciliation_scope = AsyncMock(  # type: ignore[method-assign]
        side_effect=AccountingConflict(
            "Reconciliation statement membership changed after preparation"
        )
    )
    with pytest.raises(AccountingConflict, match="membership changed"):
        if transition == "submit":
            await service.submit_reconciliation(
                session,  # type: ignore[arg-type]
                context=preparer,  # type: ignore[arg-type]
                bank_account_id=row.bank_account_id,
                reconciliation_id=row.id,
                expected_version=row.version,
            )
        else:
            await service.close_reconciliation(
                session,  # type: ignore[arg-type]
                context=context(company_id=preparer.company.id),  # type: ignore[arg-type]
                bank_account_id=row.bank_account_id,
                reconciliation_id=row.id,
                expected_version=row.version,
            )
    assert row.status == (
        "ready_to_submit" if transition == "submit" else "submitted_for_review"
    )
    assert row.version == (1 if transition == "submit" else 2)
    session.flush.assert_not_awaited()


def test_prepare_requires_current_authoritative_preview() -> None:
    account_id = uuid4()
    data = BankReconciliationPrepare(
        statement_identity="fixture-statement",
        period_start=date(2026, 9, 1),
        period_end=date(2026, 9, 30),
        ending_balance=Decimal("150.00"),
        book_balance=Decimal("125.00"),
        cleared_total=Decimal("25.00"),
        outstanding_total=Decimal(0),
        cleared_transaction_ids=(),
        source_evidence={"source_digest": "a" * 64, "currency": "USD"},
    )
    authoritative = BankReconciliationPreviewResponse(
        bank_account_id=account_id,
        statement_identity=data.statement_identity,
        period_start=data.period_start,
        period_end=data.period_end,
        beginning_balance=Decimal("100.00"),
        ending_balance=data.ending_balance,
        book_balance=Decimal("125.00"),
        cleared_total=Decimal("25.00"),
        outstanding_total=Decimal(0),
        difference=Decimal("25.00"),
        unresolved_exceptions=0,
        can_close=False,
        blocker_reasons=("NON_ZERO_DIFFERENCE",),
    )
    with pytest.raises(AccountingConflict, match="not ready"):
        validate_reconciliation_snapshot(data, authoritative)
    ready = authoritative.model_copy(
        update={
            "ending_balance": Decimal("125.00"),
            "difference": Decimal(0),
            "can_close": True,
            "blocker_reasons": (),
        }
    )
    with pytest.raises(AccountingConflict, match="snapshot changed"):
        validate_reconciliation_snapshot(
            data.model_copy(update={"book_balance": Decimal("120.00")}), ready
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ending_balance", "source_evidence", "message"),
    [
        (Decimal("125.004"), {}, "exact cents"),
        (Decimal("10000000000000000.01"), {}, "Numeric\\(18,2\\)"),
        (Decimal("125.00"), {"source_digest": "z" * 64}, "lowercase SHA-256"),
    ],
)
async def test_prepare_rejects_imprecise_money_and_invalid_digest(
    ending_balance: Decimal,
    source_evidence: dict[str, object],
    message: str,
) -> None:
    with pytest.raises(AccountingValidation, match=message):
        await BankAuthorityService().prepare_reconciliation(
            SimpleNamespace(),  # type: ignore[arg-type]
            context=context(),  # type: ignore[arg-type]
            bank_account_id=uuid4(),
            statement_identity="statement",
            period_start=date(2026, 9, 1),
            period_end=date(2026, 9, 30),
            ending_balance=ending_balance,
            book_balance=Decimal("125.00"),
            cleared_total=Decimal("25.00"),
            outstanding_total=Decimal(0),
            cleared_transaction_ids=(uuid4(),),
            outstanding_items=[],
            source_evidence=source_evidence,
        )


@pytest.mark.asyncio
async def test_prepare_derives_authenticated_user_and_membership() -> None:
    actor = context()
    account_id = uuid4()
    transaction_id = uuid4()
    transaction = SimpleNamespace(
        id=transaction_id,
        currency="USD",
        amount=Decimal("25.00"),
        direction="inflow",
        source_system="statement_import",
        external_transaction_id="deposit-25",
        source_digest="b" * 64,
        group_key=statement_binding(
            period_start=date(2026, 9, 1),
            period_end=date(2026, 9, 1),
            opening_balance=Decimal("100.00"),
            ending_balance=Decimal("125.00"),
        ),
        posted_date=date(2026, 9, 1),
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            side_effect=[
                SimpleNamespace(
                    id=account_id,
                    currency="USD",
                    ledger_account_id=uuid4(),
                    opening_balance=Decimal("100.00"),
                    opening_balance_provenance={"currency": "USD"},
                ),
                None,
                None,
            ]
        ),
        scalars=AsyncMock(
            return_value=SimpleNamespace(all=Mock(return_value=(transaction,)))
        ),
        execute=AsyncMock(
            return_value=SimpleNamespace(
                all=Mock(
                    return_value=(
                        (
                            SimpleNamespace(currency="USD"),
                            SimpleNamespace(debit=Decimal("125.00"), credit=Decimal(0)),
                        ),
                    )
                )
            )
        ),
        flush=AsyncMock(),
        add=Mock(),
    )
    row = await BankAuthorityService().prepare_reconciliation(
        session,  # type: ignore[arg-type]
        context=actor,  # type: ignore[arg-type]
        bank_account_id=account_id,
        statement_identity="fixture-statement",
        period_start=date(2026, 9, 1),
        period_end=date(2026, 9, 1),
        ending_balance=Decimal("125.00"),
        book_balance=Decimal("999.00"),
        cleared_total=Decimal("999.00"),
        outstanding_total=Decimal(0),
        cleared_transaction_ids=(transaction_id,),
        outstanding_items=[],
        source_evidence={"source_digest": "a" * 64, "currency": "EUR"},
    )
    assert row.preparer_user_id == actor.user.id
    assert row.preparer_membership_id == actor.membership.id
    assert row.status == "ready_to_submit"
    assert row.version == 1
    assert row.book_balance == Decimal("125.00")
    assert row.cleared_total == Decimal("25.00")
    assert row.outstanding_total == Decimal(0)
    assert row.source_evidence["currency"] == "USD"
    assert row.source_evidence["source_digest"] != "a" * 64


@pytest.mark.asyncio
async def test_prepare_uses_original_scope_not_transaction_min_max() -> None:
    actor, account_id, transaction_id = context(), uuid4(), uuid4()
    transaction = SimpleNamespace(
        id=transaction_id,
        currency="USD",
        amount=Decimal("10.00"),
        direction="inflow",
        source_system="statement_import",
        external_transaction_id="jan-7",
        source_digest="b" * 64,
        group_key=statement_binding(
            period_start=date(2025, 1, 1),
            period_end=date(2025, 1, 31),
            opening_balance=Decimal(0),
            ending_balance=Decimal("10.00"),
        ),
        posted_date=date(2025, 1, 7),
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            side_effect=[
                SimpleNamespace(
                    id=account_id,
                    currency="USD",
                    ledger_account_id=uuid4(),
                    opening_balance=Decimal(0),
                    opening_balance_provenance={"currency": "USD"},
                ),
                None,
                None,
            ]
        ),
        scalars=AsyncMock(
            return_value=SimpleNamespace(all=Mock(return_value=(transaction,)))
        ),
        execute=AsyncMock(
            return_value=SimpleNamespace(
                all=Mock(
                    return_value=(
                        (
                            SimpleNamespace(currency="USD"),
                            SimpleNamespace(debit=Decimal("10.00"), credit=Decimal(0)),
                        ),
                    )
                )
            )
        ),
        flush=AsyncMock(),
        add=Mock(),
    )

    row = await BankAuthorityService().prepare_reconciliation(
        session,  # type: ignore[arg-type]
        context=actor,  # type: ignore[arg-type]
        bank_account_id=account_id,
        statement_identity="fixture-statement",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 1, 31),
        ending_balance=Decimal("10.00"),
        book_balance=Decimal("10.00"),
        cleared_total=Decimal("10.00"),
        outstanding_total=Decimal(0),
        cleared_transaction_ids=(transaction_id,),
        outstanding_items=[],
        source_evidence={"source_digest": "a" * 64, "currency": "USD"},
    )
    assert row.status == "ready_to_submit"
    assert row.period_start == date(2025, 1, 1)
    assert row.period_end == date(2025, 1, 31)


@pytest.mark.asyncio
async def test_prepare_rejects_omitted_net_zero_statement_pair() -> None:
    actor = context()
    account_id = uuid4()
    binding = statement_binding(
        period_start=date(2026, 9, 1),
        period_end=date(2026, 9, 30),
        opening_balance=Decimal(0),
        ending_balance=Decimal("100.00"),
    )
    transactions = tuple(
        SimpleNamespace(
            id=uuid4(),
            currency="USD",
            amount=amount,
            direction=direction,
            source_system="statement_import",
            external_transaction_id=identity,
            source_digest=digest,
            group_key=binding,
        )
        for amount, direction, identity, digest in (
            (Decimal("100.00"), "inflow", "base", "a" * 64),
            (Decimal("25.00"), "inflow", "net-zero-in", "b" * 64),
            (Decimal("25.00"), "outflow", "net-zero-out", "d" * 64),
        )
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            return_value=SimpleNamespace(
                id=account_id,
                currency="USD",
                ledger_account_id=uuid4(),
                opening_balance=Decimal(0),
                opening_balance_provenance={"currency": "USD"},
            )
        ),
        scalars=AsyncMock(
            return_value=SimpleNamespace(all=Mock(return_value=transactions))
        ),
    )

    with pytest.raises(AccountingConflict, match="complete governed statement"):
        await BankAuthorityService().prepare_reconciliation(
            session,  # type: ignore[arg-type]
            context=actor,  # type: ignore[arg-type]
            bank_account_id=account_id,
            statement_identity="fixture-statement",
            period_start=date(2026, 9, 1),
            period_end=date(2026, 9, 30),
            ending_balance=Decimal("100.00"),
            book_balance=Decimal("100.00"),
            cleared_total=Decimal("100.00"),
            outstanding_total=Decimal(0),
            cleared_transaction_ids=(transactions[0].id,),
            outstanding_items=[],
            source_evidence={"source_digest": "a" * 64, "currency": "USD"},
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("malformed_binding", [False, True])
async def test_prepare_holds_narrow_period_and_malformed_statement_binding(
    malformed_binding: bool,
) -> None:
    actor, account_id = context(), uuid4()
    prefix = statement_binding_prefix("fixture-statement")
    binding = statement_binding(
        period_start=date(2026, 1, 1),
        period_end=date(2026, 1, 3),
        opening_balance=Decimal(0),
        ending_balance=Decimal("75.00"),
    )
    transactions = tuple(
        SimpleNamespace(
            id=uuid4(),
            currency="USD",
            amount=Decimal("25.00"),
            direction="inflow",
            source_system="statement_import",
            external_transaction_id=f"row-{offset}",
            source_digest=str(offset + 1) * 64,
            group_key=(
                f"{prefix}truncated" if malformed_binding and offset == 2 else binding
            ),
            posted_date=date(2026, 1, 1 + offset),
        )
        for offset in range(3)
    )
    selected = tuple(
        row.id
        for row in transactions
        if not (malformed_binding and row.group_key.endswith("truncated"))
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            return_value=SimpleNamespace(
                id=account_id,
                currency="USD",
                ledger_account_id=uuid4(),
                opening_balance=Decimal(0),
                opening_balance_provenance={"currency": "USD"},
            )
        ),
        scalars=AsyncMock(
            return_value=SimpleNamespace(all=Mock(return_value=transactions))
        ),
    )

    message = (
        "malformed persisted binding"
        if malformed_binding
        else "governed statement period"
    )
    error = AccountingValidation if malformed_binding else AccountingConflict
    with pytest.raises(error, match=message):
        await BankAuthorityService().prepare_reconciliation(
            session,  # type: ignore[arg-type]
            context=actor,  # type: ignore[arg-type]
            bank_account_id=account_id,
            statement_identity="fixture-statement",
            period_start=date(2026, 1, 1),
            period_end=date(2026, 1, 1),
            ending_balance=Decimal("75.00"),
            book_balance=Decimal("75.00"),
            cleared_total=Decimal("75.00"),
            outstanding_total=Decimal(0),
            cleared_transaction_ids=selected,
            outstanding_items=[],
            source_evidence={"source_digest": "a" * 64, "currency": "USD"},
        )


@pytest.mark.asyncio
async def test_prepare_rejects_persisted_transaction_currency_mismatch() -> None:
    actor = context()
    account_id = uuid4()
    transaction_id = uuid4()
    session = SimpleNamespace(
        scalar=AsyncMock(
            return_value=SimpleNamespace(
                id=account_id,
                currency="USD",
                ledger_account_id=uuid4(),
                opening_balance=None,
                opening_balance_provenance={},
            )
        ),
        scalars=AsyncMock(
            return_value=SimpleNamespace(
                all=Mock(
                    return_value=(SimpleNamespace(id=transaction_id, currency="EUR"),)
                )
            )
        ),
    )
    with pytest.raises(AccountingConflict, match="currency differs"):
        await BankAuthorityService().prepare_reconciliation(
            session,  # type: ignore[arg-type]
            context=actor,  # type: ignore[arg-type]
            bank_account_id=account_id,
            statement_identity="foreign-statement",
            period_start=date(2026, 9, 1),
            period_end=date(2026, 9, 30),
            ending_balance=Decimal("100.00"),
            book_balance=Decimal("100.00"),
            cleared_total=Decimal(0),
            outstanding_total=Decimal(0),
            cleared_transaction_ids=(transaction_id,),
            outstanding_items=[],
            source_evidence={"source_digest": "a" * 64, "currency": "EUR"},
        )


@pytest.mark.asyncio
async def test_prepare_rejects_repeated_cleared_transaction_identity() -> None:
    actor, account_id, transaction_id = context(), uuid4(), uuid4()
    transaction = SimpleNamespace(id=transaction_id, currency="USD")
    session = SimpleNamespace(
        scalar=AsyncMock(
            return_value=SimpleNamespace(
                id=account_id,
                currency="USD",
                ledger_account_id=uuid4(),
                opening_balance=None,
                opening_balance_provenance={},
            )
        ),
        scalars=AsyncMock(
            return_value=SimpleNamespace(all=Mock(return_value=(transaction,)))
        ),
    )
    with pytest.raises(AccountingValidation, match="must not be repeated"):
        await BankAuthorityService().prepare_reconciliation(
            session,  # type: ignore[arg-type]
            context=actor,  # type: ignore[arg-type]
            bank_account_id=account_id,
            statement_identity="statement",
            period_start=date(2026, 9, 1),
            period_end=date(2026, 9, 30),
            ending_balance=Decimal("100.00"),
            book_balance=Decimal("100.00"),
            cleared_total=Decimal(0),
            outstanding_total=Decimal(0),
            cleared_transaction_ids=(transaction_id, transaction_id),
            outstanding_items=[],
            source_evidence={},
        )


@pytest.mark.asyncio
async def test_prepare_recomputes_nonzero_difference_from_persisted_books() -> None:
    actor = context()
    account_id, transaction_id = uuid4(), uuid4()
    transaction = SimpleNamespace(
        id=transaction_id,
        currency="USD",
        amount=Decimal("25.00"),
        direction="inflow",
        source_system="statement_import",
        external_transaction_id="deposit-25",
        source_digest="b" * 64,
        group_key=statement_binding(
            period_start=date(2026, 9, 1),
            period_end=date(2026, 9, 1),
            opening_balance=Decimal("100.00"),
            ending_balance=Decimal("150.00"),
        ),
        posted_date=date(2026, 9, 1),
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            side_effect=[
                SimpleNamespace(
                    id=account_id,
                    currency="USD",
                    ledger_account_id=uuid4(),
                    opening_balance=Decimal("100.00"),
                    opening_balance_provenance={"currency": "USD"},
                ),
                None,
                None,
            ]
        ),
        scalars=AsyncMock(
            return_value=SimpleNamespace(all=Mock(return_value=(transaction,)))
        ),
        execute=AsyncMock(
            return_value=SimpleNamespace(
                all=Mock(
                    return_value=(
                        (
                            SimpleNamespace(currency="USD"),
                            SimpleNamespace(debit=Decimal("125.00"), credit=Decimal(0)),
                        ),
                    )
                )
            )
        ),
        flush=AsyncMock(),
        add=Mock(),
    )
    row = await BankAuthorityService().prepare_reconciliation(
        session,  # type: ignore[arg-type]
        context=actor,  # type: ignore[arg-type]
        bank_account_id=account_id,
        statement_identity="fixture-statement",
        period_start=date(2026, 9, 1),
        period_end=date(2026, 9, 1),
        ending_balance=Decimal("150.00"),
        book_balance=Decimal("150.00"),
        cleared_total=Decimal("25.00"),
        outstanding_total=Decimal(0),
        cleared_transaction_ids=(transaction_id,),
        outstanding_items=[],
        source_evidence={"source_digest": "a" * 64, "currency": "USD"},
    )
    assert row.status == "draft"
    assert row.difference == Decimal("25.00")


@pytest.mark.asyncio
async def test_prepare_rejects_foreign_opening_balance_provenance() -> None:
    actor = context()
    account_id = uuid4()
    session = SimpleNamespace(
        scalar=AsyncMock(
            return_value=SimpleNamespace(
                id=account_id,
                currency="USD",
                ledger_account_id=uuid4(),
                opening_balance=Decimal("100.00"),
                opening_balance_provenance={"currency": "EUR"},
            )
        )
    )
    with pytest.raises(AccountingValidation, match="Opening balance currency"):
        await BankAuthorityService().prepare_reconciliation(
            session,  # type: ignore[arg-type]
            context=actor,  # type: ignore[arg-type]
            bank_account_id=account_id,
            statement_identity="foreign-opening",
            period_start=date(2026, 9, 1),
            period_end=date(2026, 9, 30),
            ending_balance=Decimal("100.00"),
            book_balance=Decimal("100.00"),
            cleared_total=Decimal(0),
            outstanding_total=Decimal(0),
            cleared_transaction_ids=(),
            outstanding_items=[],
            source_evidence={},
        )


@pytest.mark.asyncio
async def test_authenticated_preparer_submission_is_persisted_and_replay_safe() -> None:
    actor = context()
    row = reconciliation(actor=actor)
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=row), flush=AsyncMock(), add=Mock()
    )
    service = BankAuthorityService()
    service._validate_current_reconciliation_scope = AsyncMock()  # type: ignore[method-assign]
    result = await service.submit_reconciliation(
        session,  # type: ignore[arg-type]
        context=actor,  # type: ignore[arg-type]
        bank_account_id=row.bank_account_id,
        reconciliation_id=row.id,
        expected_version=1,
    )
    assert result.status == "submitted_for_review"
    assert result.version == 2
    assert result.submitted_at is not None
    replay = await service.submit_reconciliation(
        session,  # type: ignore[arg-type]
        context=actor,  # type: ignore[arg-type]
        bank_account_id=row.bank_account_id,
        reconciliation_id=row.id,
        expected_version=1,
    )
    assert replay is result


@pytest.mark.asyncio
async def test_submission_requires_zero_difference_and_no_blocker() -> None:
    actor = context()
    row = reconciliation(actor=actor, difference=Decimal("0.01"))
    session = SimpleNamespace(scalar=AsyncMock(return_value=row))
    with pytest.raises(AccountingConflict, match="zero difference"):
        service = BankAuthorityService()
        service._validate_current_reconciliation_scope = AsyncMock()  # type: ignore[method-assign]
        await service.submit_reconciliation(
            session,  # type: ignore[arg-type]
            context=actor,  # type: ignore[arg-type]
            bank_account_id=row.bank_account_id,
            reconciliation_id=row.id,
            expected_version=1,
        )
    row.difference = Decimal(0)
    row.outstanding_items = [{"state": "unresolved"}]
    with pytest.raises(AccountingConflict, match="blocking exceptions"):
        service = BankAuthorityService()
        service._validate_current_reconciliation_scope = AsyncMock()  # type: ignore[method-assign]
        await service.submit_reconciliation(
            session,  # type: ignore[arg-type]
            context=actor,  # type: ignore[arg-type]
            bank_account_id=row.bank_account_id,
            reconciliation_id=row.id,
            expected_version=1,
        )


@pytest.mark.asyncio
async def test_distinct_authenticated_reviewer_closes_once_and_preparer_cannot() -> (
    None
):
    preparer = context()
    row = reconciliation(actor=preparer, state="submitted_for_review")
    row.submitted_at = datetime.now(timezone.utc)
    row.version = 2
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=row), flush=AsyncMock(), add=Mock()
    )
    service = BankAuthorityService()
    service._validate_current_reconciliation_scope = AsyncMock()  # type: ignore[method-assign]
    with pytest.raises(AccountingConflict, match="self-close"):
        await service.close_reconciliation(
            session,  # type: ignore[arg-type]
            context=preparer,  # type: ignore[arg-type]
            bank_account_id=row.bank_account_id,
            reconciliation_id=row.id,
            expected_version=2,
        )
    reviewer = context(company_id=preparer.company.id)
    closed = await service.close_reconciliation(
        session,  # type: ignore[arg-type]
        context=reviewer,  # type: ignore[arg-type]
        bank_account_id=row.bank_account_id,
        reconciliation_id=row.id,
        expected_version=2,
    )
    assert closed.status == "closed"
    assert closed.reviewer_user_id == reviewer.user.id
    assert closed.version == 3
    assert closed.closed_at is not None
    replay = await service.close_reconciliation(
        session,  # type: ignore[arg-type]
        context=context(company_id=preparer.company.id),  # type: ignore[arg-type]
        bank_account_id=row.bank_account_id,
        reconciliation_id=row.id,
        expected_version=2,
    )
    assert replay is closed


@pytest.mark.asyncio
async def test_stale_and_cross_company_reconciliation_are_rejected() -> None:
    actor = context()
    row = reconciliation(actor=actor, state="submitted_for_review")
    row.version = 2
    session = SimpleNamespace(scalar=AsyncMock(return_value=row))
    reviewer = context(company_id=actor.company.id)
    service = BankAuthorityService()
    service._validate_current_reconciliation_scope = AsyncMock()  # type: ignore[method-assign]
    with pytest.raises(AccountingConflict, match="stale"):
        await service.close_reconciliation(
            session,  # type: ignore[arg-type]
            context=reviewer,  # type: ignore[arg-type]
            bank_account_id=row.bank_account_id,
            reconciliation_id=row.id,
            expected_version=1,
        )
    session.scalar = AsyncMock(return_value=None)
    with pytest.raises(AccountingNotFound):
        await service.close_reconciliation(
            session,  # type: ignore[arg-type]
            context=context(),  # type: ignore[arg-type]
            bank_account_id=row.bank_account_id,
            reconciliation_id=row.id,
            expected_version=2,
        )


def test_handoff_routes_require_auth_and_never_accept_actor_ids() -> None:
    paths = app.openapi()["paths"]
    prepare = (
        "/api/v1/accounting/banking/accounts/{bank_account_id}/reconciliations/prepare"
    )
    submit = (
        "/api/v1/accounting/banking/accounts/{bank_account_id}/reconciliations/"
        "{reconciliation_id}/submit"
    )
    close = (
        "/api/v1/accounting/banking/accounts/{bank_account_id}/reconciliations/"
        "{reconciliation_id}/close"
    )
    assert {prepare, submit, close} <= paths.keys()
    schemas = app.openapi()["components"]["schemas"]
    assert "preparer_user_id" not in schemas["BankReconciliationPrepare"]["properties"]
    assert set(schemas["BankReconciliationTransition"]["properties"]) == {
        "expected_version"
    }
    client = TestClient(app)
    for route in (prepare, submit, close):
        rendered = route.replace("{bank_account_id}", str(uuid4())).replace(
            "{reconciliation_id}", str(uuid4())
        )
        assert client.post(rendered, json={}).status_code == 401
