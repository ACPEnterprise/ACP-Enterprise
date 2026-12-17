from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.estimates.router import list_estimates
from app.estimates.schemas import EstimateSummary
from app.estimates.service import estimate_service


@pytest.mark.asyncio
async def test_estimate_pipeline_is_company_and_branch_scoped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id, branch_id, customer_id = uuid4(), uuid4(), uuid4()
    item = EstimateSummary(
        id=uuid4(),
        branch_id=branch_id,
        customer_id=customer_id,
        service_location_id=None,
        estimate_number="EST-000001",
        status="draft",
        acceptance_status="not_requested",
        version=1,
        proposal_title="Synthetic service proposal",
        currency="USD",
        total_amount=Decimal("125.00"),
        expires_at=None,
        updated_at=datetime.now(UTC),
    )
    listing = AsyncMock(return_value=(item,))
    count = AsyncMock(return_value=137)
    monkeypatch.setattr(estimate_service.repository, "list_summaries", listing)
    monkeypatch.setattr(estimate_service.repository, "count_summaries", count)
    context = SimpleNamespace(
        company=SimpleNamespace(id=company_id),
        authorized_branches=(SimpleNamespace(id=branch_id),),
    )
    session = AsyncMock()

    result = await list_estimates(
        context=context,
        session=session,
        customer_id=customer_id,
        status_filter="draft",
        limit=50,
        offset=100,
    )

    assert result.total == 137
    assert result.items == (item,)
    listing.assert_awaited_once_with(
        session,
        company_id=company_id,
        branch_ids=frozenset({branch_id}),
        customer_id=customer_id,
        service_location_id=None,
        status="draft",
        limit=50,
        offset=100,
    )
    count.assert_awaited_once_with(
        session,
        company_id=company_id,
        branch_ids=frozenset({branch_id}),
        customer_id=customer_id,
        service_location_id=None,
        status="draft",
    )


@pytest.mark.asyncio
async def test_customer_site_history_counts_only_visible_current_revisions():
    from app.estimates.models import Estimate, EstimateRevision
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    company, branch, customer, site = (uuid4() for _ in range(4))
    context = SimpleNamespace(
        company=SimpleNamespace(id=company), authorized_branches=[SimpleNamespace(id=branch)],
    )
    engine = create_engine("sqlite://")
    with Session(engine) as db:
        conn = db.connection()
        for model in (Estimate, EstimateRevision):
            names = ", ".join(column.name for column in model.__table__.columns)
            conn.exec_driver_sql(f"CREATE TABLE {model.__tablename__} ({names})")
        for i in range(7):
            estimate, revision = uuid4(), uuid4()
            conn.exec_driver_sql(
                "INSERT INTO estimate_proposals (id, company_id, branch_id, customer_id, "
                "service_location_id, estimate_number, status, acceptance_status, current_revision_id, "
                "version, updated_at) VALUES (?,?,?,?,?,?,'draft','not_requested',?,1,?)",
                (
                    estimate.hex, company.hex, (uuid4() if i == 2 else branch).hex,
                    (uuid4() if i == 3 else customer).hex, (uuid4() if i == 4 else site).hex,
                    f"EST-{i}", revision.hex, f"2026-01-0{i+1} 00:00:00",
                ),
            )
            if i != 5:
                conn.exec_driver_sql(
                    "INSERT INTO estimate_revisions (id, company_id, estimate_id, proposal_title, "
                    "currency, total_amount) VALUES (?,?,?,'Site history','USD',10)",
                    (revision.hex, company.hex, (uuid4() if i == 6 else estimate).hex),
                )

        class Offline:
            async def execute(self, statement):
                return db.execute(statement)

            async def scalar(self, statement):
                return db.scalar(statement)

        for offset, expected in enumerate(("EST-1", "EST-0")):
            result = await list_estimates(
                context=context, session=Offline(), customer_id=customer, service_location_id=site,
                status_filter=None, limit=1, offset=offset,
            )
            assert result.total == 2
            assert [item.estimate_number for item in result.items] == [expected]
    engine.dispose()
