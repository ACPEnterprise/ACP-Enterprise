from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from app.accounting.errors import AccountingConflict
from app.accounting.opening_controls import (
    OpeningControlTransition,
    OpeningCustody,
    opening_control_service,
    preview_opening_controls,
)
from app.accounting.service import AccountingService

from tests.accounting.test_opening_controls import line, request
from tests.accounting.test_service_persistence import journal_command


@pytest.mark.asyncio
async def test_opening_application_requires_approved_amounts_and_native_accounts(
    accounting_fixture,
):
    factory, company, branch, contexts, period, accounts = accounting_fixture
    for context in contexts:
        context.active_branch = branch
    custody = OpeningCustody(
        company_id=company.id,
        branch_id=branch.id,
        currency="USD",
        authority_digest="a" * 64,
    )
    cutoff = datetime(2026, 8, 30, 12, tzinfo=timezone.utc)
    source = request(
        custody=custody,
        cutoff_at=cutoff,
        acquired_at=cutoff,
        source_as_of=cutoff,
        ar_control_balance=Decimal(0),
        ap_control_balance=Decimal(0),
        source_ar=(),
        source_ap=(),
        native_ar=(),
        native_ap=(),
        trial_balance=(
            line(str(accounts[0].id), "Bank", debit="75.25"),
            line(str(accounts[1].id), "Revenue", credit="75.25"),
        ),
    )
    digest = preview_opening_controls(source).evidence_digest
    async with factory() as session, session.begin():
        package = await opening_control_service.submit(
            session,
            context=contexts[0],
            request=source,
            expected_digest=digest,
        )
    async with factory() as session, session.begin():
        approved = await opening_control_service.approve(
            session,
            context=contexts[1],
            package_id=package.id,
            transition=OpeningControlTransition(
                expected_version=package.version, evidence_digest=digest
            ),
        )
    ledger = AccountingService()

    async def post(*, swapped=False, source_digest=digest):
        data = journal_command(
            company,
            branch,
            period,
            accounts[::-1] if swapped else accounts,
            key=str(uuid4()),
        )
        data = data.model_copy(
            update={
                "journal_type": "opening",
                "source_identity": str(uuid4()),
                "source_digest": source_digest,
            }
        )
        async with factory() as session:
            draft = await ledger.create_journal(session, context=contexts[0], data=data)
        async with factory() as session:
            prepared = await ledger.prepare_journal(
                session,
                context=contexts[0],
                journal_id=draft.id,
                expected_version=draft.version,
            )
        async with factory() as session:
            authorized = await ledger.approve_journal(
                session,
                context=contexts[1],
                journal_id=draft.id,
                expected_version=prepared.version,
                evidence_digest=digest,
                reason="Synthetic evidence",
            )
        async with factory() as session:
            return await ledger.post_journal(
                session,
                context=contexts[2],
                journal_id=draft.id,
                expected_version=authorized.version,
            )

    with pytest.raises(AccountingConflict, match="verified opening authority"):
        await post(source_digest="d" * 64)
    with pytest.raises(AccountingConflict, match="differs from the approved package"):
        await post(swapped=True)
    posted = await post()
    with pytest.raises(AccountingConflict, match="already posted"):
        await post()

    async def apply(journal_id):
        async with factory() as session, session.begin():
            return await opening_control_service.mark_applied(
                session,
                context=contexts[1],
                package_id=package.id,
                journal_id=journal_id,
                transition=OpeningControlTransition(
                    expected_version=approved.version, evidence_digest=digest
                ),
            )

    assert (await apply(posted.id)).status == "APPLIED"
    assert (await apply(posted.id)).applied_journal_id == posted.id
    with pytest.raises(AccountingConflict, match="different journal"):
        await apply(uuid4())
    approved.ar_control_balance = Decimal("0.01")
    async with factory() as session:
        with pytest.raises(AccountingConflict, match="snapshot does not tie"):
            await opening_control_service.verified_posted_journal(
                session, approved, posted.id
            )
