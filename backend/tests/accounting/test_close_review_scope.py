from datetime import datetime, timezone
from uuid import uuid4

import pytest
from app.accounting.close_controls import AccountingCloseControlService
from app.accounting.models import OpeningControlException, OpeningControlPackage
from app.qbo_source.application_models import (
    QboNativeApplicationRecord,
    QboNativeReviewItem,
)


@pytest.mark.asyncio
async def test_period_close_isolated_from_historical_review_cards(accounting_fixture):
    factory, company, branch, contexts, period, _ = accounting_fixture
    context = contexts[0]
    service = AccountingCloseControlService()
    now = datetime.now(timezone.utc)
    async with factory() as session, session.begin():
        for label, cutoff in (
            ("old", datetime(2026, 7, 31, 12, tzinfo=timezone.utc)),
            ("current", datetime(2026, 9, 1, 3, 59, tzinfo=timezone.utc)),
            ("future", datetime(2026, 9, 1, 4, tzinfo=timezone.utc)),
        ):
            package = OpeningControlPackage(
                company_id=company.id,
                realm_id="synthetic",
                package_identity=label,
                source_version="1",
                cutoff_at=cutoff,
                cutoff_timezone=company.timezone,
                acquired_at=now,
                source_as_of=cutoff,
                source_manifest_digest="a" * 64,
                evidence_digest="b" * 64,
                status="REVIEW_REQUIRED",
                total_debits=10,
                total_credits=10,
                prepared_by_user_id=context.user.id,
            )
            session.add(package)
            await session.flush()
            session.add(
                OpeningControlException(
                    company_id=company.id,
                    package_id=package.id,
                    exception_identity=label,
                    control_family="opening_equity",
                    disposition="REVIEW_REQUIRED",
                    source_digest="c" * 64,
                    explanation="Synthetic opening discrepancy",
                )
            )
        for label, source_date, superseded in (
            ("prior", "2026-07-31", False),
            ("start", "2026-08-01", False),
            ("end", "2026-08-31", False),
            ("later", "2026-09-01", False),
            ("undated", None, False),
            ("superseded", "2026-08-15", True),
        ):
            record = QboNativeApplicationRecord(
                id=uuid4(),
                company_id=company.id,
                branch_id=branch.id,
                realm_id="synthetic",
                source_family="invoice",
                provider_record_id=label,
                source_digest="d" * 64,
                evidence_digest="e" * 64,
                acquired_at=now,
                disposition="QUARANTINED",
                reason_code="missing_link",
                explanation="Synthetic source record",
                applied_by_user_id=context.user.id,
                superseded_at=now if superseded else None,
            )
            session.add(record)
            await session.flush()
            session.add(
                QboNativeReviewItem(
                    company_id=company.id,
                    application_record_id=record.id,
                    source_family=record.source_family,
                    provider_record_id=label,
                    source_date=source_date,
                    exact_conflict="Missing link",
                )
            )

    async with factory() as session:
        full = await service.review_queue(session, context=context)
        assert len(full.items) == 9
        readiness = await service.readiness(session, context=context, period=period)
        assert readiness.accountant_review_blocker_count == 3
        blocking = set(readiness.accountant_review_blocker_references)
        assert {
            item.display_identity
            for item in full.items
            if f"{item.source_domain}:{item.source_reference}" in blocking
        } == {"start", "end", "current"}
        assert readiness.overall_readiness == "BLOCKED"
        assert readiness.report_comparison_readiness == "NOT_READY"
