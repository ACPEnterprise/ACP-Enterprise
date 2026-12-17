from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounting.close_controls import (
    CanonicalCloseReportEvidenceProvider,
    ReportFamily,
    compare_reports,
)
from app.accounting.operations import accounting_operation_service
from app.accounting.schemas import AccountingOperationCreate, ReversalCreate
from app.accounting.service import accounting_service as service

from tests.accounting.test_service_persistence import journal_command


@pytest.mark.asyncio
async def test_job_cost_tracks_only_posted_movements_and_reversals(accounting_fixture):
    factory, company, branch, contexts, period, accounts = accounting_fixture
    provider = CanonicalCloseReportEvidenceProvider()
    context = SimpleNamespace(
        company=company,
        user=contexts[0].user,
        authorized_branch_ids=frozenset({branch.id}),
        membership=SimpleNamespace(has_all_branch_access=True),
        has_permission=lambda _: True,
    )
    family = ReportFamily.JOB_COSTING

    async def read():
        async with factory() as session:
            return await provider._native(
                session, context=context, family=family, period=period
            )

    async def post(prepared):
        async with factory() as session:
            approved = await service.approve_journal(
                session,
                context=contexts[1],
                journal_id=prepared.id,
                expected_version=prepared.version,
                evidence_digest="3" * 64,
                reason="Synthetic approval",
            )
        async with factory() as session:
            await service.post_journal(
                session,
                context=contexts[2],
                journal_id=prepared.id,
                expected_version=approved.version,
            )

    empty = await read()
    assert empty.total == 0 and empty.lines[0].identity == "empty:job_cost"
    data = journal_command(
        company, branch, period, accounts, key=f"job-{uuid4()}"
    ).model_copy(update={"source_type": "job_cost"})
    async with factory() as session:
        cost = await accounting_operation_service.create(
            session,
            context=contexts[0],
            data=AccountingOperationCreate(
                kind="job_cost",
                reference=data.source_identity,
                amount=Decimal("75.25"),
                currency=data.currency,
                effective_date=data.effective_date,
                journal=data,
                payload={"job_id": "job-1", "cost_category": "materials"},
                provenance={"source": "synthetic", "evidence_reference": "fixture"},
            ),
        )
    assert await read() is None
    async with factory() as session:
        prepared = await service.prepare_journal(
            session, context=contexts[0], journal_id=cost.journal_id, expected_version=1
        )
    await post(prepared)
    posted = await read()
    assert posted.total == Decimal("75.25")
    assert posted.lines[0].label == "job-1"
    wrong_job = posted.model_copy(
        update={"lines": (posted.lines[0].model_copy(update={"label": "job-2"}),)}
    )
    assert compare_reports(family, posted, wrong_job).review_state == "REVIEW_REQUIRED"
    async with factory() as session:
        reversal = await service.reverse_journal(
            session,
            context=contexts[0],
            journal_id=cost.journal_id,
            data=ReversalCreate(
                effective_date=data.effective_date,
                period_id=period.id,
                client_idempotency_key=f"reverse-{uuid4()}",
                source_digest="4" * 64,
                evidence_digest="5" * 64,
                reason="Synthetic correction",
            ),
        )
    assert (await read()).total == posted.total
    await post(reversal)
    reversed_report = await read()
    assert reversed_report.total == 0
    assert sorted(line.amount for line in reversed_report.lines) == [
        Decimal("-75.25"),
        Decimal("75.25"),
    ]
    assert reversed_report.manifest_digest != posted.manifest_digest
