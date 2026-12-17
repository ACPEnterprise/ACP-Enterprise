"""Exercise CRM service site selection with actual persisted rows and ownership."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.customers.models import Customer, ServiceLocation
from app.estimates.repository import EstimateRepository
from app.jobs.commands import CreateJob
from app.jobs.errors import JobReferenceNotFoundError
from app.jobs.service import JobService
from app.scheduling.errors import SchedulingNotFoundError
from app.scheduling.repository import SchedulingRepository
from app.scheduling.service import CreateAppointmentCommand, SchedulingService
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture
def sites():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        for model in (Customer, ServiceLocation):
            columns = ", ".join(f'"{col.name}"' for col in model.__table__.columns)
            conn.exec_driver_sql(f'CREATE TABLE "{model.__tablename__}" ({columns})')
    with Session(engine, expire_on_commit=False) as db:
        customer = Customer(
            id=uuid4(),
            company_id=uuid4(),
            customer_type="residential",
            customer_number="CUS-1",
            display_name="Test",
            normalized_name="test",
            status="active",
        )
        site = ServiceLocation(
            id=uuid4(),
            customer_id=customer.id,
            active=True,
            address="12 Maple St",
            city="Tampa",
            state="FL",
            postal_code="33602",
            country="US",
            sewer_septic="legacy code",
        )
        db.add_all([customer, site])
        db.commit()
        yield db, customer, site
    engine.dispose()


async def check_routes(db, customer, site, expected):
    session = SimpleNamespace(execute=AsyncMock(side_effect=db.execute))
    ctx = SimpleNamespace(company=SimpleNamespace(id=customer.company_id))
    ids = {"customer_id": customer.id, "service_location_id": site.id}
    assert (
        await EstimateRepository.location_belongs_to_customer(
            session,
            company_id=customer.company_id,
            customer_id=customer.id,
            location_id=site.id,
        )
        is expected
    )
    assert (
        await SchedulingRepository.references_are_schedulable(
            session, company_id=customer.company_id, **ids
        )
        is expected
    )
    jobs = JobService()
    if expected:
        await jobs._require_customer_reference(session, context=ctx, **ids)
    else:
        with pytest.raises(JobReferenceNotFoundError):
            await jobs._require_customer_reference(session, context=ctx, **ids)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("city", "  "),
        ("address", "\t"),
        ("state", ""),
        ("postal_code", " "),
        ("country", "??"),
        ("active", False),
        ("customer_id", uuid4()),
    ],
)
async def test_only_the_selected_site_must_be_usable(sites, field, bad):
    db, customer, site = sites
    original = getattr(site, field)
    setattr(site, field, bad)
    db.commit()
    await check_routes(db, customer, site, False)
    setattr(site, field, original)
    db.commit()
    # An unrelated legacy waste-system code never suppresses a usable site.
    await check_routes(db, customer, site, True)


@pytest.mark.asyncio
async def test_import_keeps_ownership_checks_without_requiring_a_current_address(sites):
    db, customer, site = sites
    session = SimpleNamespace(execute=AsyncMock(side_effect=db.execute))
    site.city = " "
    db.commit()
    ids = {
        "customer_id": customer.id,
        "service_location_id": site.id,
        "migration": True,
    }
    ctx = SimpleNamespace(company=SimpleNamespace(id=customer.company_id))
    await JobService()._require_customer_reference(session, context=ctx, **ids)
    assert await SchedulingRepository.references_are_schedulable(
        session, company_id=customer.company_id, **ids
    )
    ctx.company.id = uuid4()
    with pytest.raises(JobReferenceNotFoundError):
        await JobService()._require_customer_reference(session, context=ctx, **ids)
    assert not await SchedulingRepository.references_are_schedulable(
        session, company_id=ctx.company.id, **ids
    )


@pytest.mark.asyncio
async def test_new_job_requires_current_address_even_after_estimate_selection(sites):
    db, customer, site = sites
    session = SimpleNamespace(execute=AsyncMock(side_effect=db.execute))
    ids = {
        "company_id": customer.company_id,
        "customer_id": customer.id,
        "location_id": site.id,
    }
    check = EstimateRepository.location_belongs_to_customer
    customer.status = "prospect"
    db.commit()
    assert await check(session, **ids)
    assert not await check(session, **ids, for_job=True)
    customer.status = "active"
    db.commit()
    assert await check(session, **ids, for_job=True)
    # The caller still holds an earlier ORM snapshot.
    db.execute(ServiceLocation.__table__.update().values(postal_code=""))
    assert site.postal_code == "33602"
    assert not await check(session, **ids, for_job=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", ["site", "customer"])
async def test_archived_records_remain_ineligible(sites, owner):

    db, customer, site = sites
    record = site if owner == "site" else customer
    record.archived_at = datetime.now(UTC)
    db.commit()
    await check_routes(db, customer, site, False)


@pytest.mark.asyncio
async def test_invalid_address_stops_before_new_job_or_capacity_writes(
    sites, monkeypatch
):
    db, customer, site = sites
    site.address = "\t"
    db.commit()
    branch_id = uuid4()
    ctx = SimpleNamespace(
        company=SimpleNamespace(id=customer.company_id),
        can_access_branch=lambda key: key == branch_id,
    )

    @asynccontextmanager
    async def transaction():
        with db.begin():
            yield

    session = SimpleNamespace(
        execute=AsyncMock(side_effect=db.execute), begin=transaction
    )
    ids = {
        "branch_id": branch_id,
        "customer_id": customer.id,
        "service_location_id": site.id,
    }
    jobs = JobService()
    make_job = AsyncMock()
    monkeypatch.setattr(jobs, "_create", make_job)
    with pytest.raises(JobReferenceNotFoundError):
        await jobs.create_job(session, context=ctx, command=CreateJob(**ids))
    make_job.assert_not_awaited()

    repo = SchedulingRepository()
    monkeypatch.setattr(
        repo, "get_appointment_for_update", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        repo,
        "get_schedulable_branch",
        AsyncMock(return_value=SimpleNamespace(id=branch_id, timezone="UTC")),
    )
    scheduling = SchedulingService(repository=repo)
    reserve = AsyncMock()
    monkeypatch.setattr(scheduling, "_reserve_capacity", reserve)
    start = datetime(2030, 6, 3, 14, tzinfo=UTC)
    command = CreateAppointmentCommand(
        **ids,
        arrival_window_start_at=start,
        arrival_window_end_at=start + timedelta(hours=2),
        expected_duration_minutes=60,
    )
    with pytest.raises(SchedulingNotFoundError, match="Service Location"):
        await scheduling.create_appointment(session, context=ctx, command=command)
    reserve.assert_not_awaited()


def test_job_lookup_matches_literal_description_and_scoped_visits(sites):
    from app.jobs.models import Job, JobAppointmentLink
    from app.jobs.query import JobQueryScope, JobSearchQuery
    from app.jobs.query_repository import JobQueryRepository
    from app.scheduling.models import Appointment

    db, customer, site = sites
    for model in (Job, Appointment, JobAppointmentLink):
        columns = ", ".join(f'"{col.name}"' for col in model.__table__.columns)
        db.connection().exec_driver_sql(f'CREATE TABLE "{model.__tablename__}" ({columns})')
    company, branch, job = customer.company_id, uuid4(), uuid4()
    db.execute(Job.__table__.insert().values(
        company_id=company, branch_id=branch, customer_id=customer.id, service_location_id=site.id,
        id=job, job_number="JOB-812", internal_description="Valve_% replacement",
    ))
    for code, owner in [("ABC", branch), ("DEF", uuid4())]:
        visit = uuid4()
        db.execute(Appointment.__table__.insert().values(
            company_id=company, branch_id=owner, id=visit, appointment_number=code,
        ))
        db.execute(JobAppointmentLink.__table__.insert().values(
            company_id=company, job_id=job, appointment_id=visit,
        ))
    scope = JobQueryScope(company_id=company, authorized_branch_ids=frozenset({branch}))

    def matches(term):
        filters = JobQueryRepository._filters(scope, JobSearchQuery(search_text=term))
        return db.scalars(JobQueryRepository._base().with_only_columns(Job.id).where(*filters)).all()

    for term in ("job-812", "valve_%", "abc"):
        assert matches(term) == [job]
    for term in ("DEF", "job_812", "valve__"):
        assert not matches(term)
