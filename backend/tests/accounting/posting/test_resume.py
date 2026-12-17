import asyncio
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.accounting.errors import AccountingConflict, AccountingNotFound
from app.accounting.posting.contracts import (
    PostingFact,
    PostingLeg,
    PostingRule,
    PostingSide,
)
from app.accounting.posting.rules import PostingRuleRegistry
from app.accounting.posting.service import AutomatedPostingService
from app.accounting.posting.source_facts import record_posted_source_receipt
from app.accounting.posting.source_posting import SourcePostingAuthority
from app.accounting.router import create_journal, source_posting_journal
from app.accounting.schemas import SourcePostingPrepareRequest
from app.accounting.service import AccountingService
from app.platform.permissions.codes import AccountingPermission
from fastapi import HTTPException
from tests.accounting.test_service_persistence import journal_command


@pytest.mark.asyncio
async def test_resume_is_read_only_and_scoped_to_each_authority_field(
    accounting_fixture,
):
    factory, company, branch, actors, period, accounts = accounting_fixture
    source = SourcePostingPrepareRequest(
        source_type="bill",
        source_id=uuid4(),
        source_event_id=uuid4(),
        period_id=period.id,
    )
    identity = f"bill:{source.source_id}:{source.source_event_id}"
    command = journal_command(
        company, branch, period, accounts, key=str(uuid4())
    ).model_copy(
        update={
            "source_system": "acp_enterprise",
            "source_type": "bill",
            "journal_type": "automated",
            "source_identity": identity,
            "evidence_digest": "a" * 64,
        }
    )
    service = AccountingService()
    async with factory() as session:
        draft = await service.create_journal(session, context=actors[0], data=command)
        prepared = await service.prepare_journal(
            session,
            context=actors[0],
            journal_id=draft.id,
            expected_version=draft.version,
        )
    reader = actors[1]
    reader.active_branch = branch
    reader.authorized_branch_ids = frozenset({branch.id})
    async with factory() as session:
        for field, value in (
            ("period_id", uuid4()),
            ("source_id", uuid4()),
            ("source_event_id", uuid4()),
            ("source_type", "invoice"),
        ):
            with pytest.raises(HTTPException) as caught:
                await source_posting_journal(
                    source.model_copy(update={field: value}), reader, session
                )
            assert caught.value.status_code == 404
        for _ in range(2):
            result = await source_posting_journal(source, reader, session)
            assert (result.id, result.status, result.version) == (
                prepared.id,
                "prepared",
                prepared.version,
            )
            assert len(result.lines) == 2
            assert result.prepared_by_user_id == actors[0].user.id
        reader.authorized_branch_ids = frozenset()
        with pytest.raises(HTTPException) as caught:
            await source_posting_journal(source, reader, session)
        assert caught.value.status_code == 404
        authority = SourcePostingAuthority()
        authority._fact = AsyncMock(
            return_value=SimpleNamespace(
                company_id=company.id,
                branch_id=branch.id,
                source_identity=identity,
                source_type="bill",
            )
        )
        with pytest.raises(AccountingConflict, match="period"):
            await authority.prepare_source(
                session,
                context=actors[0],
                **source.model_copy(update={"period_id": uuid4()}).model_dump(),
            )


@pytest.mark.asyncio
async def test_receipt_retries_serialize_and_match_committed_journal(
    accounting_fixture,
):
    factory, company, branch, actors, period, accounts = accounting_fixture
    for actor, permission in zip(
        actors,
        (
            AccountingPermission.JOURNAL_PREPARE,
            AccountingPermission.FINANCE_APPROVE,
            AccountingPermission.JOURNAL_POST,
        ),
        strict=True,
    ):
        actor.has_permission = {permission}.__contains__
    fact = PostingFact(
        schema_version="1.0",
        company_id=company.id,
        branch_id=branch.id,
        source_id=uuid4(),
        source_event_id=uuid4(),
        source_type="invoice",
        event_type="invoice.issued",
        currency="USD",
        effective_date=date(2026, 8, 30),
        occurred_at=datetime(2026, 8, 30, tzinfo=timezone.utc),
        evidence_digest="c" * 64,
        components={"receivable": Decimal("75.25"), "sales": Decimal("75.25")},
    )
    rule = PostingRule(
        company_id=company.id,
        event_type=fact.event_type,
        version="approved-v1",
        effective_from=period.start_date,
        effective_to=None,
        approved_at=fact.occurred_at,
        approved_by_user_id=actors[1].user.id,
        legs=(
            PostingLeg(
                "receivable", accounts[0].id, PostingSide.DEBIT, "Synthetic debit"
            ),
            PostingLeg("sales", accounts[1].id, PostingSide.CREDIT, "Synthetic credit"),
        ),
    )
    service = AutomatedPostingService(rules=PostingRuleRegistry((rule,)))
    async with factory() as session:
        receipt = await service.post(
            session,
            fact=fact,
            period_id=period.id,
            preparer=actors[0],
            approver=actors[1],
            poster=actors[2],
        )

    async def record(source=fact, outcome=receipt):
        async with factory() as session:
            return await record_posted_source_receipt(
                session,
                fact=source,
                receipt=outcome,
                recorded_by_user_id=actors[2].user.id,
            )

    for mismatch in (
        {"journal_id": uuid4()},
        {"policy_version": "other"},
        {"journal_version": 1},
    ):
        with pytest.raises(AccountingConflict, match="posted source journal"):
            await record(outcome=replace(receipt, **mismatch))
    first, second = await asyncio.gather(record(), record())
    assert first.id == second.id
    with pytest.raises(AccountingConflict, match="replay"):
        await record(source=replace(fact, evidence_digest="f" * 64))


@pytest.mark.asyncio
async def test_generic_journal_cannot_bypass_source_or_reversal_workflow(
    accounting_fixture,
):
    factory, company, branch, actors, period, accounts = accounting_fixture
    command = journal_command(company, branch, period, accounts, key=str(uuid4()))
    async with factory() as session:
        for kind in ("automated", "reversal"):
            with pytest.raises(HTTPException) as error:
                await create_journal(
                    command.model_copy(update={"journal_type": kind}),
                    actors[0],
                    session,
                )
            assert error.value.status_code == 422
        ledger = AccountingService()
        draft = await ledger.create_journal(session, context=actors[0], data=command)
        draft_id, version = draft.id, draft.version
        changed = tuple(
            line.model_copy(update={"account_id": account.id})
            for line, account in zip(command.lines, reversed(accounts), strict=True)
        )
        with pytest.raises(AccountingConflict, match="replay"):
            await ledger.create_journal(
                session,
                context=actors[0],
                data=command.model_copy(update={"lines": changed}),
            )
        actors[1].authorized_branch_ids = frozenset()
        with pytest.raises(AccountingNotFound):
            await ledger.create_journal(session, context=actors[1], data=command)
        with pytest.raises(AccountingNotFound):
            await ledger.prepare_journal(
                session,
                context=actors[1],
                journal_id=draft_id,
                expected_version=version,
            )


@pytest.mark.asyncio
async def test_new_hold_after_approval_blocks_only_linked_source(accounting_fixture):
    from app.accounting.exception_governance import (
        AccountingExceptionGovernanceService,
        OperationalExceptionDraft,
        SourcePopulationDraft,
    )

    factory, company, branch, actors, period, accounts = accounting_fixture
    ledger = AccountingService()

    async def approve(source_id):
        command = journal_command(
            company, branch, period, accounts, key=str(uuid4())
        ).model_copy(
            update={
                "source_system": "acp_enterprise",
                "source_type": "invoice",
                "journal_type": "automated",
                "source_identity": f"invoice:{source_id}:{uuid4()}",
                "evidence_digest": "a" * 64,
            }
        )
        async with factory() as session:
            draft = await ledger.create_journal(
                session, context=actors[0], data=command
            )
            prepared = await ledger.prepare_journal(
                session,
                context=actors[0],
                journal_id=draft.id,
                expected_version=draft.version,
            )
            return await ledger.approve_journal(
                session,
                context=actors[1],
                journal_id=prepared.id,
                expected_version=prepared.version,
                evidence_digest="a" * 64,
                reason="Independent review",
            )

    linked = uuid4()
    held = await approve(linked)
    independent = await approve(uuid4())
    governance = AccountingExceptionGovernanceService()
    async with factory() as session, session.begin():
        population = await governance.register_population(
            session,
            company_id=company.id,
            actor_id=actors[0].user.id,
            draft=SourcePopulationDraft(
                source_system="qbo",
                population_key="history",
                version=1,
                as_of=datetime.now(timezone.utc),
                record_count=1,
                manifest_digest="a" * 64,
                evidence_digest="b" * 64,
            ),
        )
        await governance.record_exception(
            session,
            company_id=company.id,
            actor_id=actors[0].user.id,
            draft=OperationalExceptionDraft(
                population_id=population.id,
                exception_identity="invoice:17",
                family="invoice",
                classification="missing_link",
                severity="blocking",
                operation_restriction="source_identity",
                source_identity="17",
                native_identity=str(linked),
                amount=None,
                currency=None,
                description="Unverified link",
                evidence_digest="c" * 64,
            ),
        )

    async def post(journal):
        async with factory() as session:
            return await ledger.post_journal(
                session,
                context=actors[2],
                journal_id=journal.id,
                expected_version=journal.version,
            )

    with pytest.raises(
        AccountingConflict, match="active governed accounting exception"
    ):
        await post(held)
    assert (await post(independent)).status == "posted"
