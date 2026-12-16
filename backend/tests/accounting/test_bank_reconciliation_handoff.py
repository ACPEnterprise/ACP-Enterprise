from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from app.accounting.banking import (
    BankAuthorityService,
    _canonical_outstanding_items,
    _reconciliation_source_evidence,
    build_statement_binding,
    statement_binding_prefix,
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


def statement_evidence(
    preview_digest: str,
    *,
    statement_format: str = "csv",
    period_start: date | None = None,
    period_end: date | None = None,
) -> dict[str, object]:
    return {
        "import_preview_digest": preview_digest,
        "statement_provenance": {
            "contract": "chase.statement.provenance.v1",
            "format": statement_format,
            "raw_content_sha256": "f" * 64,
            "declared_period_start": (
                period_start.isoformat() if period_start is not None else None
            ),
            "declared_period_end": (
                period_end.isoformat() if period_end is not None else None
            ),
        },
    }


def bound_statement(
    preview_digest: str,
    *,
    statement_format: str = "csv",
    period_start: date | None = None,
    period_end: date | None = None,
) -> str:
    evidence = statement_evidence(
        preview_digest,
        statement_format=statement_format,
        period_start=period_start,
        period_end=period_end,
    )
    return build_statement_binding(
        "fixture-statement",
        preview_digest,
        evidence,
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
        group_key=bound_statement(
            "c" * 64,
            statement_format="ofx",
            period_start=date(2026, 9, 1),
            period_end=date(2026, 9, 30),
        ),
        posted_date=date(2026, 9, 15),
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
        period_end=date(2026, 9, 30),
        ending_balance=Decimal("125.00"),
        book_balance=Decimal("999.00"),
        cleared_total=Decimal("999.00"),
        outstanding_total=Decimal(0),
        cleared_transaction_ids=(transaction_id,),
        outstanding_items=[],
        source_evidence=statement_evidence(
            "c" * 64,
            statement_format="ofx",
            period_start=date(2026, 9, 1),
            period_end=date(2026, 9, 30),
        ),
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
async def test_prepare_rejects_statement_opening_balance_drift() -> None:
    actor, account_id, transaction_id = context(), uuid4(), uuid4()
    evidence = statement_evidence("c" * 64)
    evidence["statement_opening_balance"] = "300.00"
    transaction = SimpleNamespace(
        id=transaction_id,
        currency="USD",
        amount=Decimal("10.00"),
        direction="inflow",
        source_system="statement_import",
        external_transaction_id="deposit-10",
        source_digest="b" * 64,
        group_key=build_statement_binding(
            "fixture-statement", "c" * 64, evidence
        ),
        posted_date=date(2026, 9, 15),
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
                            SimpleNamespace(debit=Decimal("110.00"), credit=Decimal(0)),
                        ),
                    )
                )
            )
        ),
    )

    with pytest.raises(AccountingConflict, match="opening balance"):
        await BankAuthorityService().prepare_reconciliation(
            session,  # type: ignore[arg-type]
            context=actor,  # type: ignore[arg-type]
            bank_account_id=account_id,
            statement_identity="fixture-statement",
            period_start=date(2026, 9, 15),
            period_end=date(2026, 9, 15),
            ending_balance=Decimal("110.00"),
            book_balance=Decimal("110.00"),
            cleared_total=Decimal("10.00"),
            outstanding_total=Decimal(0),
            cleared_transaction_ids=(transaction_id,),
            outstanding_items=[],
            source_evidence=evidence,
        )


@pytest.mark.asyncio
async def test_prepare_rejects_omitted_net_zero_statement_pair() -> None:
    actor = context()
    account_id = uuid4()
    binding = bound_statement("c" * 64)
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
            source_evidence=statement_evidence("1" * 64),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("malformed_binding", [False, True])
async def test_prepare_holds_narrow_period_and_malformed_statement_binding(
    malformed_binding: bool,
) -> None:
    actor, account_id = context(), uuid4()
    prefix = statement_binding_prefix("fixture-statement")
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
                f"{prefix}truncated"
                if malformed_binding and offset == 2
                else bound_statement("1" * 64)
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
                source_evidence=statement_evidence("1" * 64),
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
        group_key=bound_statement("c" * 64),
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
        source_evidence=statement_evidence("c" * 64),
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
        await BankAuthorityService().submit_reconciliation(
            session,  # type: ignore[arg-type]
            context=actor,  # type: ignore[arg-type]
            bank_account_id=row.bank_account_id,
            reconciliation_id=row.id,
            expected_version=1,
        )
    row.difference = Decimal(0)
    row.outstanding_items = [{"state": "unresolved"}]
    with pytest.raises(AccountingConflict, match="blocking exceptions"):
        await BankAuthorityService().submit_reconciliation(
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
    with pytest.raises(AccountingConflict, match="self-close"):
        await BankAuthorityService().close_reconciliation(
            session,  # type: ignore[arg-type]
            context=preparer,  # type: ignore[arg-type]
            bank_account_id=row.bank_account_id,
            reconciliation_id=row.id,
            expected_version=2,
        )
    reviewer = context(company_id=preparer.company.id)
    closed = await BankAuthorityService().close_reconciliation(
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
    replay = await BankAuthorityService().close_reconciliation(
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
    with pytest.raises(AccountingConflict, match="stale"):
        await BankAuthorityService().close_reconciliation(
            session,  # type: ignore[arg-type]
            context=reviewer,  # type: ignore[arg-type]
            bank_account_id=row.bank_account_id,
            reconciliation_id=row.id,
            expected_version=1,
        )
    session.scalar = AsyncMock(return_value=None)
    with pytest.raises(AccountingNotFound):
        await BankAuthorityService().close_reconciliation(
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
