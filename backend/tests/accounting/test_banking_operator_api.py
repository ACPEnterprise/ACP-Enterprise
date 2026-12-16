import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from app.accounting.bank_statement_import import (
    legacy_statement_source_digest,
    parse_statement,
)
from app.accounting.banking import build_statement_binding, statement_binding_prefix
from app.accounting.banking_operator import (
    BankingOperatorService,
    _cash_currency,
    _controlled_cash_transfer_journals,
    _covered_reconciled_cash,
    _reconciliation_scope_blockers,
    _require_cash_journal_currency,
)
from app.accounting.banking_schemas import (
    BankImportConfirmRequest,
    BankImportPreviewRequest,
    BankReconciliationPreviewRequest,
    BankStatementParseRequest,
    BankTransactionIngest,
    CashFlowResponse,
    CashFlowSection,
)
from app.accounting.errors import AccountingConflict, AccountingValidation
from app.main import app
from fastapi.testclient import TestClient

NOW = datetime(2026, 10, 2, tzinfo=timezone.utc)


class Rows:
    def __init__(self, values: list[object]) -> None:
        self.values = values

    def all(self) -> list[object]:
        return self.values


def transaction(
    identity: str, digest: str = "a" * 64, *, currency: str = "USD"
) -> BankTransactionIngest:
    return BankTransactionIngest(
        source_system="fixture-bank",
        external_transaction_id=identity,
        source_version="v1",
        source_digest=digest,
        acquired_at=NOW,
        source_as_of=NOW,
        posted_date=date(2026, 10, 1),
        effective_date=date(2026, 10, 1),
        amount=Decimal("25.00"),
        currency=currency,
        direction="inflow",
        kind="deposit",
        description="Sanitized fixture",
    )


def preview_request(*items: BankTransactionIngest) -> BankImportPreviewRequest:
    return BankImportPreviewRequest(
        statement_identity="fixture-statement",
        period_start=date(2026, 10, 1),
        period_end=date(2026, 10, 31),
        opening_balance=Decimal("100.00"),
        ending_balance=Decimal("125.00"),
        transactions=items,
    )


def reconciliation_source_evidence(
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
    statement_identity: str = "statement",
    statement_format: str = "csv",
    period_start: date | None = None,
    period_end: date | None = None,
) -> str:
    evidence = reconciliation_source_evidence(
        preview_digest,
        statement_format=statement_format,
        period_start=period_start,
        period_end=period_end,
    )
    return build_statement_binding(
        statement_identity,
        preview_digest,
        evidence,
    )


def persisted_transaction(
    row: BankTransactionIngest, *, statement_identity: str = "fixture-statement"
) -> SimpleNamespace:
    return SimpleNamespace(
        **(
            row.model_dump()
            | {
                "group_key": (
                    row.group_key
                    or bound_statement("9" * 64, statement_identity=statement_identity)
                )
            }
        )
    )


def bank_account(
    company_id: UUID, institution_name: str, account_name: str
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        company_id=company_id,
        ledger_account_id=uuid4(),
        institution_name=institution_name,
        account_name=account_name,
        account_type="checking",
        masked_identity="•••• 1234",
        currency="USD",
        status="active",
        source_system="synthetic-statement",
        source_account_id=str(uuid4()),
        source_version="v1",
        source_digest="f" * 64,
        source_as_of=NOW,
        opening_balance=None,
        opening_balance_date=None,
    )


@pytest.mark.asyncio
async def test_bank_feed_health_is_configured_and_company_isolated() -> None:
    company_id, other_company_id = uuid4(), uuid4()
    capital_one = bank_account(company_id, "Capital One", "Operating")
    chase = bank_account(company_id, "Chase", "Corporate card")
    chase_empty = bank_account(company_id, "Chase", "New account")
    stale_transaction = SimpleNamespace(
        id=uuid4(), source_as_of=datetime(2026, 8, 30, tzinfo=timezone.utc)
    )
    current_transaction = SimpleNamespace(
        id=uuid4(), source_as_of=datetime(2026, 10, 1, 12, tzinfo=timezone.utc)
    )
    session = SimpleNamespace(
        scalars=AsyncMock(
            side_effect=[
                Rows([capital_one, chase, chase_empty]),
                Rows([stale_transaction]),
                Rows([]),
                Rows([current_transaction]),
                Rows([]),
                Rows([]),
                Rows([]),
            ]
        ),
        scalar=AsyncMock(return_value=None),
    )

    result = await BankingOperatorService(
        stale_after_hours=48, clock=lambda: NOW
    ).summaries(session, company_id=company_id)  # type: ignore[arg-type]

    by_name = {row.account.account_name: row for row in result}
    assert by_name["Operating"].feed_health == "STALE"
    assert by_name["Operating"].latest_source_as_of == datetime(
        2026, 8, 30, tzinfo=timezone.utc
    )
    assert by_name["Operating"].stale_since == datetime(2026, 9, 1, tzinfo=timezone.utc)
    assert by_name["Operating"].source_age_hours == 792
    assert by_name["Corporate card"].feed_health == "CURRENT"
    assert by_name["Corporate card"].source_age_hours == 12
    assert by_name["Corporate card"].stale_since is None
    assert by_name["New account"].feed_health == "NO_EVIDENCE"
    assert by_name["New account"].latest_source_as_of is None
    assert all(row.stale_after_hours == 48 for row in result)

    statements = [call.args[0] for call in session.scalars.await_args_list]
    statements.extend(call.args[0] for call in session.scalar.await_args_list)
    for statement in statements:
        values = tuple(statement.compile().params.values())
        assert company_id in values
        assert other_company_id not in values


@pytest.mark.asyncio
async def test_import_preview_is_non_mutating_and_classifies_new_replay_conflict() -> (
    None
):
    company_id, account_id = uuid4(), uuid4()
    account = SimpleNamespace(id=account_id, company_id=company_id, currency="USD")
    replay = transaction("replay", "b" * 64)
    existing = [
        persisted_transaction(replay),
        SimpleNamespace(
            source_system="fixture-bank",
            external_transaction_id="conflict",
            source_digest="c" * 64,
        ),
    ]
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=account),
        scalars=AsyncMock(return_value=Rows(existing)),
        add=AsyncMock(),
    )
    request = preview_request(
        transaction("new"),
        replay,
        transaction("conflict", "d" * 64),
    )
    result = await BankingOperatorService().preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=request,
    )
    assert (result.new_count, result.replay_count, result.conflict_count) == (1, 1, 1)
    assert len(result.preview_digest) == 64
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_import_preview_detects_batch_duplicates() -> None:
    company_id, account_id = uuid4(), uuid4()
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=account_id, currency="USD")),
        scalars=AsyncMock(return_value=Rows([])),
    )
    result = await BankingOperatorService().preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=preview_request(transaction("same"), transaction("same")),
    )
    assert result.duplicate_count == 2
    assert result.new_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit_identity", [False, True])
async def test_import_preview_treats_semantically_identical_v1_as_replay(
    explicit_identity: bool,
) -> None:
    company_id, account_id = uuid4(), uuid4()
    identity_column = ",Transaction ID" if explicit_identity else ""
    identity_value = ",same-id" if explicit_identity else ""
    row = parse_statement(
        BankStatementParseRequest(
            statement_identity="compatibility.csv",
            format="csv",
            content=(
                f"Posting Date,Description,Amount{identity_column}\n"
                f"01/05/2025,Compatible,10.00{identity_value}\n"
            ),
        )
    ).transactions[0]
    legacy_identity = row.related_identity or row.external_transaction_id
    prior = SimpleNamespace(
        source_system=row.source_system,
        external_transaction_id=legacy_identity,
        source_version="chase.statement.v1",
        source_digest=legacy_statement_source_digest(row),
        posted_date=row.posted_date,
        amount=row.amount,
        currency=row.currency,
        direction=row.direction,
        description=row.description,
        memo=row.memo,
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=account_id, currency="USD")),
        scalars=AsyncMock(return_value=Rows([prior])),
    )
    result = await BankingOperatorService().preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=preview_request(row),
    )
    assert result.replay_count == 1
    assert result.new_count == result.conflict_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit_identity", [False, True])
async def test_import_preview_replays_existing_v2_csv_without_digest_drift(
    explicit_identity: bool,
) -> None:
    company_id, account_id = uuid4(), uuid4()
    identity_column = ",Transaction ID" if explicit_identity else ""
    identity_value = ",same-id" if explicit_identity else ""
    row = parse_statement(
        BankStatementParseRequest(
            statement_identity="existing-v2.csv",
            format="csv",
            content=(
                f"Posting Date,Description,Amount{identity_column}\n"
                f"01/05/2025,Compatible,10.00{identity_value}\n"
            ),
        )
    ).transactions[0]
    prior = persisted_transaction(row)
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=account_id, currency="USD")),
        scalars=AsyncMock(return_value=Rows([prior])),
    )
    result = await BankingOperatorService().preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=preview_request(row),
    )
    assert result.replay_count == 1
    assert result.conflict_count == result.new_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("amount", Decimal("925.01")),
        ("posted_date", date(2025, 1, 6)),
        ("description", "Altered description"),
        ("currency", "EUR"),
        ("kind", "transfer"),
        ("state", "pending"),
        ("related_identity", "tampered-related-id"),
        ("effective_date", date(2025, 1, 5)),
        ("source_system", "fixture-bank"),
        ("source_version", "fixture.v1"),
    ],
)
async def test_import_preview_rejects_statement_row_changed_after_parse(
    field: str, value: object
) -> None:
    company_id, account_id = uuid4(), uuid4()
    parsed = parse_statement(
        BankStatementParseRequest(
            statement_identity="integrity.csv",
            format="csv",
            content=(
                "Posting Date,Description,Amount,Transaction ID\n"
                "01/05/2025,Original,25.01,source-id\n"
            ),
        )
    ).transactions[0]
    altered = parsed.model_copy(update={field: value})
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=account_id, currency="USD")),
        scalars=AsyncMock(return_value=Rows([])),
    )

    result = await BankingOperatorService().preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=preview_request(altered),
    )

    assert result.invalid_count == 1
    assert result.new_count == result.replay_count == 0


@pytest.mark.asyncio
async def test_import_preview_requires_replay_semantics_and_statement_binding() -> None:
    company_id, account_id = uuid4(), uuid4()
    row = parse_statement(
        BankStatementParseRequest(
            statement_identity="current.csv",
            format="csv",
            content=(
                "Posting Date,Description,Amount,Transaction ID\n"
                "01/05/2025,Original,25.01,source-id\n"
            ),
        )
    ).transactions[0]
    prior = persisted_transaction(row, statement_identity="different-statement")
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=account_id, currency="USD")),
        scalars=AsyncMock(return_value=Rows([prior])),
    )

    result = await BankingOperatorService().preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=preview_request(row),
    )

    assert result.conflict_count == 1
    assert result.replay_count == 0


@pytest.mark.asyncio
async def test_confirm_quarantines_fresh_preview_with_stale_row_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id, account_id = uuid4(), uuid4()
    row = (
        parse_statement(
            BankStatementParseRequest(
                statement_identity="integrity.csv",
                format="csv",
                content=(
                    "Posting Date,Description,Amount,Transaction ID\n"
                    "01/05/2025,Original,25.01,source-id\n"
                ),
            )
        )
        .transactions[0]
        .model_copy(update={"amount": Decimal("925.01")})
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=account_id, currency="USD")),
        scalars=AsyncMock(return_value=Rows([])),
    )
    service = BankingOperatorService()
    request = preview_request(row)
    preview = await service.preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=request,
    )
    ingest = AsyncMock()
    monkeypatch.setattr(
        "app.accounting.banking_operator.bank_authority_service.ingest", ingest
    )
    confirm = BankImportConfirmRequest(
        **request.model_dump(), preview_digest=preview.preview_digest
    )

    result = await service.confirm_import(
        session,  # type: ignore[arg-type]
        context=SimpleNamespace(company=SimpleNamespace(id=company_id)),  # type: ignore[arg-type]
        account_id=account_id,
        request=confirm,
    )

    assert result.persisted_count == result.replay_count == 0
    assert result.quarantined_count == 1
    ingest.assert_not_awaited()


@pytest.mark.asyncio
async def test_import_preview_rejects_unbound_v3_account_row() -> None:
    company_id, account_id = uuid4(), uuid4()
    parsed = parse_statement(
        BankStatementParseRequest(
            statement_identity="checking.ofx",
            format="ofx",
            content=(
                "<OFX><STMTRS><CURDEF>USD<ACCTID>checking-1<BANKTRANLIST>"
                "<STMTTRN><DTPOSTED>20250107<TRNAMT>10.00<FITID>one"
                "<NAME>One</STMTTRN></BANKTRANLIST></STMTRS></OFX>"
            ),
        )
    )
    row = parsed.transactions[0].model_copy(update={"group_key": None})
    session = SimpleNamespace(
        scalar=AsyncMock(
            return_value=SimpleNamespace(
                id=account_id, currency="USD", source_account_id="checking-1"
            )
        ),
        scalars=AsyncMock(return_value=Rows([])),
    )

    result = await BankingOperatorService().preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=parsed.model_copy(update={"transactions": (row,)}),
    )

    assert result.invalid_count == 1
    assert result.new_count == 0


def test_parse_statement_rejects_mixed_ofx_account_provenance() -> None:
    with pytest.raises(AccountingValidation, match="account_identity_missing"):
        parse_statement(
            BankStatementParseRequest(
                statement_identity="mixed.ofx",
                format="ofx",
                content=(
                    "<OFX><STMTRS><CURDEF>USD<ACCTID>checking-1<BANKTRANLIST>"
                    "<STMTTRN><DTPOSTED>20250107<TRNAMT>10.00<FITID>one"
                    "<NAME>One</STMTTRN></BANKTRANLIST></STMTRS>"
                    "<STMTRS><CURDEF>USD<BANKTRANLIST>"
                    "<STMTTRN><DTPOSTED>20250108<TRNAMT>11.00<FITID>two"
                    "<NAME>Two</STMTTRN></BANKTRANLIST></STMTRS></OFX>"
                ),
            )
        )


def test_parse_statement_requires_explicit_ofx_currency_provenance() -> None:
    with pytest.raises(AccountingValidation, match="currency_missing"):
        parse_statement(
            BankStatementParseRequest(
                statement_identity="missing-currency.ofx",
                format="ofx",
                content=(
                    "<OFX><STMTRS><ACCTID>checking-1<BANKTRANLIST>"
                    "<STMTTRN><DTPOSTED>20250107<TRNAMT>10.00<FITID>one"
                    "<NAME>One</STMTTRN></BANKTRANLIST></STMTRS></OFX>"
                ),
            )
        )


def _provenance_ofx(
    *,
    bank_id: str = "021000021",
    start: str = "20250101",
    end: str = "20250131",
    balance: str = "110.00",
) -> str:
    return (
        "<OFX><STMTRS><CURDEF>USD<BANKACCTFROM>"
        f"<BANKID>{bank_id}<ACCTID>checking-1</BANKACCTFROM>"
        f"<BANKTRANLIST><DTSTART>{start}<DTEND>{end}"
        "<STMTTRN><DTPOSTED>20250107<TRNAMT>10.00<FITID>one"
        "<NAME>One</STMTTRN></BANKTRANLIST>"
        f"<LEDGERBAL><BALAMT>{balance}<DTASOF>{end}</LEDGERBAL>"
        "</STMTRS></OFX>"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changed", "value"),
    [
        ("bank_id", "999999999"),
        ("start", "20250102"),
        ("end", "20250130"),
        ("balance", "111.00"),
    ],
)
async def test_ofx_provenance_changes_preview_digest(
    changed: str, value: str
) -> None:
    company_id, account_id = uuid4(), uuid4()
    original = parse_statement(
        BankStatementParseRequest(
            statement_identity="checking.ofx",
            format="ofx",
            content=_provenance_ofx(),
        )
    )
    altered = parse_statement(
        BankStatementParseRequest(
            statement_identity="checking.ofx",
            format="ofx",
            content=_provenance_ofx(**{changed: value}),
        )
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            return_value=SimpleNamespace(
                id=account_id, currency="USD", source_account_id="checking-1"
            )
        ),
        scalars=AsyncMock(return_value=Rows([])),
    )
    service = BankingOperatorService()
    first = await service.preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=original,
    )
    second = await service.preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=altered,
    )

    assert original.source_evidence != altered.source_evidence
    assert first.preview_digest != second.preview_digest


@pytest.mark.asyncio
async def test_ofx_preview_digest_ignores_acquisition_clock_only() -> None:
    company_id, account_id = uuid4(), uuid4()
    parsed = parse_statement(
        BankStatementParseRequest(
            statement_identity="checking.ofx",
            format="ofx",
            content=_provenance_ofx(),
        )
    )
    shifted = parsed.model_copy(
        update={
            "transactions": tuple(
                row.model_copy(
                    update={
                        "acquired_at": row.acquired_at + timedelta(days=1),
                        "source_as_of": row.source_as_of + timedelta(days=1),
                    }
                )
                for row in parsed.transactions
            )
        }
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            return_value=SimpleNamespace(
                id=account_id, currency="USD", source_account_id="checking-1"
            )
        ),
        scalars=AsyncMock(return_value=Rows([])),
    )
    service = BankingOperatorService()
    first = await service.preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=parsed,
    )
    second = await service.preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=shifted,
    )

    assert first.preview_digest == second.preview_digest
    assert first.source_evidence == second.source_evidence


@pytest.mark.asyncio
async def test_ofx_preview_rejects_missing_or_drifted_statement_provenance() -> None:
    company_id, account_id = uuid4(), uuid4()
    parsed = parse_statement(
        BankStatementParseRequest(
            statement_identity="checking.ofx",
            format="ofx",
            content=_provenance_ofx(),
        )
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            return_value=SimpleNamespace(
                id=account_id, currency="USD", source_account_id="checking-1"
            )
        ),
        scalars=AsyncMock(return_value=Rows([])),
    )
    service = BankingOperatorService()
    with pytest.raises(AccountingValidation, match="provenance_missing"):
        await service.preview_import(
            session,  # type: ignore[arg-type]
            company_id=company_id,
            account_id=account_id,
            request=parsed.model_copy(update={"source_evidence": {}}),
        )
    drifted = dict(parsed.source_evidence)
    drifted["ledger_balance"] = "999.00"
    with pytest.raises(AccountingValidation, match="balance_mismatch"):
        await service.preview_import(
            session,  # type: ignore[arg-type]
            company_id=company_id,
            account_id=account_id,
            request=parsed.model_copy(update={"source_evidence": drifted}),
        )


@pytest.mark.asyncio
async def test_ofx_import_provenance_round_trips_into_reconciliation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id, account_id = uuid4(), uuid4()
    account = SimpleNamespace(
        id=account_id,
        company_id=company_id,
        currency="USD",
        source_account_id="checking-1",
        ledger_account_id=uuid4(),
        opening_balance=Decimal("100.00"),
        opening_balance_provenance={"currency": "USD"},
    )
    parsed = parse_statement(
        BankStatementParseRequest(
            statement_identity="checking.ofx",
            format="ofx",
            content=_provenance_ofx(),
        )
    ).model_copy(update={"opening_balance": Decimal("100.00")})
    import_session = SimpleNamespace(
        scalar=AsyncMock(return_value=account),
        scalars=AsyncMock(return_value=Rows([])),
    )
    service = BankingOperatorService()
    preview = await service.preview_import(
        import_session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=parsed,
    )
    assert preview.source_evidence == {
        "import_preview_digest": preview.preview_digest,
        "statement_provenance": parsed.source_evidence,
        "statement_opening_balance": "100.00",
        "statement_ending_balance": "110.00",
    }

    ingest = AsyncMock()
    monkeypatch.setattr(
        "app.accounting.banking_operator.bank_authority_service.ingest", ingest
    )
    await service.confirm_import(
        import_session,  # type: ignore[arg-type]
        context=SimpleNamespace(company=SimpleNamespace(id=company_id)),  # type: ignore[arg-type]
        account_id=account_id,
        request=BankImportConfirmRequest(
            **parsed.model_dump(), preview_digest=preview.preview_digest
        ),
    )
    persisted_evidence = ingest.await_args.kwargs["evidence"]
    persisted = SimpleNamespace(
        id=uuid4(),
        currency=persisted_evidence.currency,
        amount=persisted_evidence.amount,
        direction=persisted_evidence.direction,
        group_key=persisted_evidence.group_key,
        source_digest=persisted_evidence.source_digest,
        state="posted",
        posted_date=persisted_evidence.posted_date,
    )

    def reconciliation_session() -> SimpleNamespace:
        return SimpleNamespace(
            scalar=AsyncMock(side_effect=[account, None]),
            scalars=AsyncMock(return_value=Rows([persisted])),
            execute=AsyncMock(
                side_effect=[
                    Rows(
                        [
                            (
                                SimpleNamespace(currency="USD"),
                                SimpleNamespace(
                                    debit=Decimal("110.00"), credit=Decimal(0)
                                ),
                            )
                        ]
                    ),
                    Rows([]),
                ]
            ),
        )

    request = BankReconciliationPreviewRequest(
        statement_identity="checking.ofx",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 1, 31),
        ending_balance=Decimal("110.00"),
        cleared_transaction_ids=(persisted.id,),
        source_evidence=preview.source_evidence,
    )
    result = await service.reconciliation_preview(
        reconciliation_session(),  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=request,
    )
    assert result.can_close
    assert result.source_evidence == preview.source_evidence

    for field, value in (
        ("account_identity", "checking-2"),
        ("bank_id", "999999999"),
        ("currency", "EUR"),
        ("ledger_balance", "999.00"),
        ("declared_period_start", "2025-01-02"),
        ("declared_period_end", "2025-01-30"),
        ("format", "qfx"),
    ):
        drifted = json.loads(json.dumps(preview.source_evidence))
        drifted["statement_provenance"][field] = value
        held = await service.reconciliation_preview(
            reconciliation_session(),  # type: ignore[arg-type]
            company_id=company_id,
            account_id=account_id,
            request=request.model_copy(update={"source_evidence": drifted}),
        )
        assert "STATEMENT_PROVENANCE_INVALID" in held.blocker_reasons

    wrong_opening = json.loads(json.dumps(preview.source_evidence))
    wrong_opening["statement_opening_balance"] = "300.00"
    persisted.group_key = build_statement_binding(
        "checking.ofx", preview.preview_digest, wrong_opening
    )
    held = await service.reconciliation_preview(
        reconciliation_session(),  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=request.model_copy(update={"source_evidence": wrong_opening}),
    )
    assert "STATEMENT_OPENING_BALANCE_MISMATCH" in held.blocker_reasons


def test_parse_statement_rejects_unrepresentable_description() -> None:
    description = "x" * 501
    with pytest.raises(AccountingValidation, match="text_unrepresentable"):
        parse_statement(
            BankStatementParseRequest(
                statement_identity="long.csv",
                format="csv",
                content=(
                    "Posting Date,Description,Amount,Transaction ID\n"
                    f"01/05/2025,{description},25.01,source-id\n"
                ),
            )
        )


@pytest.mark.asyncio
async def test_import_preview_quarantines_ambiguous_v1_digest_collision() -> None:
    company_id, account_id = uuid4(), uuid4()
    parsed = parse_statement(
        BankStatementParseRequest(
            statement_identity="collision.csv",
            format="csv",
            content=(
                "Posting Date,Description,Amount,Transaction ID,Details\n"
                '01/05/2025,"a|b",10.00,same-id,c\n'
            ),
        )
    )
    row = parsed.transactions[0]
    prior = SimpleNamespace(
        source_system=row.source_system,
        external_transaction_id=row.external_transaction_id,
        source_version="chase.statement.v1",
        source_digest=legacy_statement_source_digest(row),
        posted_date=row.posted_date,
        amount=row.amount,
        currency=row.currency,
        direction=row.direction,
        description="a",
        memo="b|c",
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=account_id, currency="USD")),
        scalars=AsyncMock(return_value=Rows([prior])),
    )
    result = await BankingOperatorService().preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=preview_request(row),
    )
    assert result.conflict_count == 1
    assert result.replay_count == 0


@pytest.mark.asyncio
async def test_confirm_requires_exact_preview_digest() -> None:
    company_id, account_id = uuid4(), uuid4()
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=account_id, currency="USD")),
        scalars=AsyncMock(return_value=Rows([])),
    )
    request = preview_request(transaction("new"))
    confirm = BankImportConfirmRequest(**request.model_dump(), preview_digest="0" * 64)
    context = SimpleNamespace(company=SimpleNamespace(id=company_id))
    with pytest.raises(AccountingConflict, match="changed"):
        await BankingOperatorService().confirm_import(
            session,  # type: ignore[arg-type]
            context=context,  # type: ignore[arg-type]
            account_id=account_id,
            request=confirm,
        )


def test_cash_flow_contract_preserves_tie_and_incomplete_truth() -> None:
    tied = CashFlowResponse(
        period_start=date(2026, 10, 1),
        period_end=date(2026, 10, 31),
        basis="posted_cash_movement",
        cutoff=date(2026, 10, 31),
        currency="USD",
        completeness="COMPLETE",
        beginning_cash=Decimal(100),
        operating_activities=CashFlowSection(amount=Decimal(25), journal_ids=()),
        investing_activities=CashFlowSection(amount=Decimal(0), journal_ids=()),
        financing_activities=CashFlowSection(amount=Decimal(0), journal_ids=()),
        unclassified_amount=Decimal(0),
        unclassified_journal_ids=(),
        net_change=Decimal(25),
        ending_cash=Decimal(125),
        canonical_bank_cash=Decimal(125),
        difference=Decimal(0),
        tie_status="TIED",
    )
    assert tied.beginning_cash + tied.net_change == tied.ending_cash
    partial = tied.model_copy(
        update={
            "completeness": "PARTIAL",
            "canonical_bank_cash": None,
            "difference": None,
            "tie_status": "UNAVAILABLE",
        }
    )
    assert partial.tie_status == "UNAVAILABLE"


@pytest.mark.asyncio
async def test_import_preview_rejects_transaction_currency_mismatch() -> None:
    company_id, account_id = uuid4(), uuid4()
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=account_id, currency="USD")),
        scalars=AsyncMock(return_value=Rows([])),
    )
    result = await BankingOperatorService().preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=preview_request(transaction("foreign", currency="EUR")),
    )
    assert result.invalid_count == 1
    assert result.new_count == 0
    assert result.dispositions[0].reason == (
        "Transaction currency differs from bank account."
    )


def test_cash_flow_rejects_cross_currency_aggregation_without_fx() -> None:
    accounts = (
        SimpleNamespace(currency="USD"),
        SimpleNamespace(currency="EUR"),
    )
    with pytest.raises(AccountingConflict, match="governed FX evidence"):
        _cash_currency(accounts)  # type: ignore[arg-type]


def test_reconciliation_preview_blocks_empty_duplicate_and_foreign_scope() -> None:
    transaction_id = uuid4()
    transaction = SimpleNamespace(
        id=transaction_id, currency="EUR", source_digest="z" * 64
    )
    assert "PERSISTED_STATEMENT_EVIDENCE_REQUIRED" in _reconciliation_scope_blockers(
        (),
        (),
        account_currency="USD",
        statement_identity="statement",
        outstanding_total=Decimal(0),
    )
    blockers = _reconciliation_scope_blockers(
        (transaction,),  # type: ignore[arg-type]
        (transaction_id, transaction_id),
        account_currency="USD",
        statement_identity="statement",
        outstanding_total=Decimal("5.00"),
    )
    assert "DUPLICATE_CLEARED_TRANSACTION" in blockers
    assert "CLEARED_TRANSACTION_CURRENCY_MISMATCH" in blockers
    assert "PERSISTED_TRANSACTION_EVIDENCE_INVALID" in blockers
    assert "STATEMENT_EVIDENCE_UNBOUND" in blockers
    assert "OUTSTANDING_EVIDENCE_UNAVAILABLE" in blockers


def test_reconciliation_preview_accepts_only_valid_same_statement_binding() -> None:
    transaction_id = uuid4()
    binding = bound_statement(
        "a" * 64,
        statement_format="ofx",
        period_start=date(2026, 10, 1),
        period_end=date(2026, 10, 31),
    )
    selected = (
        SimpleNamespace(
            id=transaction_id,
            currency="USD",
            group_key=binding,
            source_digest="a" * 64,
        ),
    )
    assert not _reconciliation_scope_blockers(
        selected,  # type: ignore[arg-type]
        (transaction_id,),
        account_currency="USD",
        statement_identity="statement",
        outstanding_total=Decimal(0),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("include_net_zero_pair", [False, True])
async def test_reconciliation_preview_requires_complete_statement_membership(
    include_net_zero_pair: bool,
) -> None:
    company_id, account_id = uuid4(), uuid4()
    binding = bound_statement(
        "a" * 64,
        statement_format="ofx",
        period_start=date(2026, 10, 1),
        period_end=date(2026, 10, 31),
    )
    transactions = tuple(
        SimpleNamespace(
            id=uuid4(),
            currency="USD",
            amount=amount,
            direction=direction,
            group_key=binding,
            source_digest=digest,
            state="posted",
            posted_date=date(2026, 10, 15),
        )
        for amount, direction, digest in (
            (Decimal("100.00"), "inflow", "a" * 64),
            (Decimal("25.00"), "inflow", "b" * 64),
            (Decimal("25.00"), "outflow", "c" * 64),
        )
    )
    selected = (
        tuple(row.id for row in transactions)
        if include_net_zero_pair
        else (transactions[0].id,)
    )
    account = SimpleNamespace(
        id=account_id,
        currency="USD",
        ledger_account_id=uuid4(),
        opening_balance=Decimal(0),
        opening_balance_provenance={"currency": "USD"},
    )
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[account, None]),
        scalars=AsyncMock(return_value=Rows(list(transactions))),
        execute=AsyncMock(
            side_effect=[
                Rows(
                    [
                        (
                            SimpleNamespace(currency="USD"),
                            SimpleNamespace(debit=Decimal("100.00"), credit=Decimal(0)),
                        )
                    ]
                ),
                Rows([]),
            ]
        ),
    )

    result = await BankingOperatorService().reconciliation_preview(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=BankReconciliationPreviewRequest(
            statement_identity="statement",
                period_start=date(2026, 10, 1),
                period_end=date(2026, 10, 31),
            ending_balance=Decimal("100.00"),
            cleared_transaction_ids=selected,
                source_evidence=reconciliation_source_evidence(
                    "a" * 64,
                    statement_format="ofx",
                    period_start=date(2026, 10, 1),
                    period_end=date(2026, 10, 31),
                ),
        ),
    )

    assert result.can_close is include_net_zero_pair
    assert (
        "STATEMENT_MEMBERSHIP_INCOMPLETE" in result.blocker_reasons
    ) is not include_net_zero_pair


@pytest.mark.asyncio
@pytest.mark.parametrize("malformed_binding", [False, True])
async def test_reconciliation_preview_holds_narrow_period_and_malformed_binding(
    malformed_binding: bool,
) -> None:
    company_id, account_id = uuid4(), uuid4()
    prefix = statement_binding_prefix("statement")
    transactions = tuple(
        SimpleNamespace(
            id=uuid4(),
            currency="USD",
            amount=Decimal("25.00"),
            direction="inflow",
            group_key=(
                f"{prefix}truncated"
                if malformed_binding and offset == 2
                else bound_statement("1" * 64)
            ),
            source_digest=str(offset + 1) * 64,
            state="posted",
            posted_date=date(2026, 1, 1 + offset),
        )
        for offset in range(3)
    )
    selected = tuple(
        row.id
        for row in transactions
        if not (malformed_binding and row.group_key.endswith("truncated"))
    )
    account = SimpleNamespace(
        id=account_id,
        currency="USD",
        ledger_account_id=uuid4(),
        opening_balance=Decimal(0),
        opening_balance_provenance={"currency": "USD"},
    )
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[account, None]),
        scalars=AsyncMock(return_value=Rows(list(transactions))),
        execute=AsyncMock(
            side_effect=[
                Rows(
                    [
                        (
                            SimpleNamespace(currency="USD"),
                            SimpleNamespace(debit=Decimal("75.00"), credit=Decimal(0)),
                        )
                    ]
                ),
                Rows([]),
            ]
        ),
    )

    result = await BankingOperatorService().reconciliation_preview(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=BankReconciliationPreviewRequest(
            statement_identity="statement",
            period_start=date(2026, 1, 1),
            period_end=date(2026, 1, 1),
            ending_balance=Decimal("75.00"),
            cleared_transaction_ids=selected,
                source_evidence=reconciliation_source_evidence("1" * 64),
        ),
    )

    assert not result.can_close
    expected = (
        "STATEMENT_BINDING_INVALID"
        if malformed_binding
        else "STATEMENT_PERIOD_MISMATCH"
    )
    assert expected in result.blocker_reasons


@pytest.mark.asyncio
async def test_import_preview_quarantines_overlapping_v1_v2_aliases() -> None:
    company_id, account_id = uuid4(), uuid4()
    first = transaction("new-v2").model_copy(update={"related_identity": "legacy-id"})
    second = transaction("legacy-id")
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=account_id, currency="USD")),
        scalars=AsyncMock(return_value=Rows([])),
    )
    result = await BankingOperatorService().preview_import(
        session,  # type: ignore[arg-type]
        company_id=company_id,
        account_id=account_id,
        request=preview_request(first, second),
    )
    assert result.duplicate_count == 2
    assert result.new_count == 0


@pytest.mark.asyncio
async def test_import_preview_rejects_statement_for_different_selected_account() -> (
    None
):
    company_id, account_id = uuid4(), uuid4()
    parsed = parse_statement(
        BankStatementParseRequest(
            statement_identity="checking-1.ofx",
            format="ofx",
            content=(
                "<OFX><STMTRS><CURDEF>USD<ACCTID>checking-1<BANKTRANLIST>"
                "<STMTTRN><DTPOSTED>20250107<TRNAMT>10.00<FITID>one"
                "<NAME>One</STMTTRN></BANKTRANLIST></STMTRS></OFX>"
            ),
        )
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            return_value=SimpleNamespace(
                id=account_id, currency="USD", source_account_id="checking-2"
            )
        ),
        scalars=AsyncMock(return_value=Rows([])),
    )
    with pytest.raises(AccountingValidation, match="provenance_account_mismatch"):
        await BankingOperatorService().preview_import(
            session,  # type: ignore[arg-type]
            company_id=company_id,
            account_id=account_id,
            request=parsed,
        )


def test_cash_flow_rejects_journal_currency_different_from_cash_accounts() -> None:
    rows = ((SimpleNamespace(currency="EUR"), SimpleNamespace()),)
    with pytest.raises(AccountingConflict, match="governed FX evidence"):
        _require_cash_journal_currency(rows, "USD")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_book_cash_balance_rejects_foreign_prior_journal() -> None:
    session = SimpleNamespace(
        execute=AsyncMock(
            return_value=Rows(
                [
                    (
                        SimpleNamespace(currency="EUR"),
                        SimpleNamespace(debit=Decimal("10.00"), credit=Decimal(0)),
                    )
                ]
            )
        )
    )
    with pytest.raises(AccountingConflict, match="governed FX evidence"):
        await BankingOperatorService()._book_cash_balance(
            session,
            uuid4(),
            uuid4(),
            date(2026, 10, 1),
            "USD",  # type: ignore[arg-type]
        )


def test_canonical_cash_requires_one_reconciliation_per_account_and_exact_period() -> (
    None
):
    start, end = date(2026, 10, 1), date(2026, 10, 31)
    first_id, second_id = uuid4(), uuid4()
    accounts = (SimpleNamespace(id=first_id), SimpleNamespace(id=second_id))
    first = SimpleNamespace(
        bank_account_id=first_id,
        period_start=start,
        period_end=end,
        ending_balance=Decimal("100.00"),
    )
    second = SimpleNamespace(
        bank_account_id=second_id,
        period_start=start,
        period_end=end,
        ending_balance=Decimal("250.00"),
    )
    assert _covered_reconciled_cash(
        accounts,
        (first, second),
        period_start=start,
        period_end=end,  # type: ignore[arg-type]
        book_cash_by_account={
            first_id: Decimal("100.00"),
            second_id: Decimal("250.00"),
        },
    ) == Decimal("350.00")
    assert (
        _covered_reconciled_cash(
            accounts,
            (first, first),
            period_start=start,
            period_end=end,  # type: ignore[arg-type]
            book_cash_by_account={
                first_id: Decimal("100.00"),
                second_id: Decimal("250.00"),
            },
        )
        is None
    )
    transferred_first = SimpleNamespace(
        **{**first.__dict__, "ending_balance": Decimal("50.00")}
    )
    transferred_second = SimpleNamespace(
        **{**second.__dict__, "ending_balance": Decimal("150.00")}
    )
    assert _covered_reconciled_cash(
        accounts,
        (transferred_first, transferred_second),  # type: ignore[arg-type]
        period_start=start,
        period_end=end,
        book_cash_by_account={
            first_id: Decimal("50.00"),
            second_id: Decimal("150.00"),
        },
    ) == Decimal("200.00")
    wrong_period = SimpleNamespace(
        **{**second.__dict__, "period_start": date(2026, 10, 2)}
    )
    assert (
        _covered_reconciled_cash(
            accounts,
            (first, wrong_period),  # type: ignore[arg-type]
            period_start=start,
            period_end=end,
            book_cash_by_account={
                first_id: Decimal("100.00"),
                second_id: Decimal("250.00"),
            },
        )
        is None
    )
    assert (
        _covered_reconciled_cash(
            accounts,
            (first, second),
            period_start=start,
            period_end=end,
            book_cash_by_account={
                first_id: Decimal("50.00"),
                second_id: Decimal("300.00"),
            },
        )
        is None
    )


def test_only_balanced_distinct_cash_transfer_is_excluded() -> None:
    journal_id, first_account, second_account = uuid4(), uuid4(), uuid4()
    journal = SimpleNamespace(id=journal_id, source_type="bank_transfer")
    valid = (
        (
            journal,
            SimpleNamespace(
                account_id=first_account, debit=Decimal(0), credit=Decimal("50.00")
            ),
        ),
        (
            journal,
            SimpleNamespace(
                account_id=second_account,
                debit=Decimal("50.00"),
                credit=Decimal(0),
            ),
        ),
    )
    assert _controlled_cash_transfer_journals(
        valid,
        {first_account, second_account},  # type: ignore[arg-type]
    ) == {journal_id}
    assert not _controlled_cash_transfer_journals(
        valid[:1],
        {first_account, second_account},  # type: ignore[arg-type]
    )
    same_account = (
        valid[0],
        (
            journal,
            SimpleNamespace(
                account_id=first_account, debit=Decimal("50.00"), credit=Decimal(0)
            ),
        ),
    )
    assert not _controlled_cash_transfer_journals(
        same_account,
        {first_account, second_account},  # type: ignore[arg-type]
    )


def test_operator_routes_are_default_deny_and_expose_no_reopen_or_money_movement() -> (
    None
):
    client = TestClient(app)
    paths = app.openapi()["paths"]
    required = {
        "/api/v1/accounting/banking/summary",
        "/api/v1/accounting/banking/accounts/{bank_account_id}/imports/preview",
        "/api/v1/accounting/banking/accounts/{bank_account_id}/imports/confirm",
        "/api/v1/accounting/banking/match-review",
        "/api/v1/accounting/banking/accounts/{bank_account_id}/reconciliations/preview",
        "/api/v1/accounting/banking/accounts/{bank_account_id}/reconciliations/history",
        "/api/v1/accounting/banking/cash-flow",
    }
    assert required <= paths.keys()
    for path in required:
        method = "post" if "preview" in path or "confirm" in path else "get"
        response = getattr(client, method)(
            path.replace("{bank_account_id}", str(uuid4()))
        )
        assert response.status_code in {401, 422}
    banking_paths = tuple(path for path in paths if "/accounting/banking" in path)
    assert not any("reopen" in path or "move-money" in path for path in banking_paths)
