from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from app.accounting.banking import BankAuthorityService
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
async def test_prepare_derives_authenticated_user_and_membership() -> None:
    actor = context()
    account_id = uuid4()
    session = SimpleNamespace(
        scalar=AsyncMock(
            side_effect=[SimpleNamespace(id=account_id, currency="USD"), 0, None]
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
        ending_balance=Decimal("100.00"),
        book_balance=Decimal("100.00"),
        cleared_total=Decimal(0),
        outstanding_total=Decimal(0),
        cleared_transaction_ids=(),
        outstanding_items=[],
        source_evidence={"source_digest": "a" * 64, "currency": "USD"},
    )
    assert row.preparer_user_id == actor.user.id
    assert row.preparer_membership_id == actor.membership.id
    assert row.status == "ready_to_submit"
    assert row.version == 1


@pytest.mark.asyncio
async def test_prepare_digest_binds_money_and_rejects_invalid_evidence() -> None:
    actor = context()
    account_id = uuid4()

    async def prepare(
        book: str,
        *,
        source_digest: str = "a" * 64,
        account_currency: str = "USD",
        source_currency: str = "USD",
    ):
        session = SimpleNamespace(
            scalar=AsyncMock(
                side_effect=[
                    SimpleNamespace(id=account_id, currency=account_currency),
                    0,
                    None,
                ]
            ),
            flush=AsyncMock(),
            add=Mock(),
        )
        return await BankAuthorityService().prepare_reconciliation(
            session,  # type: ignore[arg-type]
            context=actor,  # type: ignore[arg-type]
            bank_account_id=account_id,
            statement_identity="fixture-statement",
            period_start=date(2026, 9, 1),
            period_end=date(2026, 9, 30),
            ending_balance=Decimal("125.00"),
            book_balance=Decimal(book),
            cleared_total=Decimal("25.00"),
            outstanding_total=Decimal(0),
            cleared_transaction_ids=(),
            outstanding_items=[],
            source_evidence={
                "source_digest": source_digest,
                "currency": source_currency,
            },
        )

    tied = await prepare("125.00")
    changed = await prepare("120.00")
    assert tied.evidence_digest != changed.evidence_digest
    eur = await prepare("125.00", account_currency="EUR", source_currency="EUR")
    assert tied.evidence_digest != eur.evidence_digest
    with pytest.raises(AccountingValidation, match="Statement currency"):
        await prepare("125.00", source_currency="EUR")
    with pytest.raises(AccountingValidation, match="SHA-256"):
        await prepare("125.00", source_digest="z" * 64)
    with pytest.raises(AccountingValidation, match="resolve to cents"):
        await prepare("125.004")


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
