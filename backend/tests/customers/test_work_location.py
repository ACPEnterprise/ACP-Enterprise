"""Exercise CRM service site selection with actual persisted rows and ownership."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.customers.models import Customer, CustomerContact, ServiceLocation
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


@pytest.mark.asyncio
async def test_job_lookup_matches_literal_description_and_scoped_visits(sites):
    from app.jobs.models import Job, JobAppointmentLink
    from app.jobs.query import JobQueryScope, JobSearchQuery
    from app.jobs.query_repository import JobQueryRepository
    from app.jobs.query_service import JobsQueryService
    from app.scheduling.models import Appointment
    from sqlalchemy import event
    from sqlalchemy.dialects import postgresql

    db, customer, site = sites
    for model in (Job, Appointment, JobAppointmentLink, CustomerContact):
        columns = ", ".join(f'"{col.name}"' for col in model.__table__.columns)
        db.connection().exec_driver_sql(f'CREATE TABLE "{model.__tablename__}" ({columns})')
    company, branch, job = customer.company_id, uuid4(), uuid4()
    db.execute(Job.__table__.insert().values(
        company_id=company, branch_id=branch, customer_id=customer.id, service_location_id=site.id,
        id=job, job_number="JOB-000812", internal_description="Valve_% replacement for JOB-000813",
    ))
    visits = {}
    when = datetime(2026, 9, 3, 12, tzinfo=UTC)
    for sequence, code in enumerate(("ABC", "DEF", "WRONGPERSON", "WRONGSITE", "WRONGLINK"), 1):
        owner = branch if code != "DEF" else uuid4()
        visit = visits[code] = uuid4()
        db.execute(Appointment.__table__.insert().values(
            company_id=company, branch_id=owner, id=visit, appointment_number=code,
            customer_id=uuid4() if code == "WRONGPERSON" else customer.id,
            service_location_id=uuid4() if code == "WRONGSITE" else site.id,
            status="scheduled", arrival_window_start_at=when - timedelta(days=sequence - 1),
        ))
        db.execute(JobAppointmentLink.__table__.insert().values(
            company_id=company, job_id=job, appointment_id=visit, visit_sequence=sequence,
            branch_id=uuid4() if code == "WRONGLINK" else owner,
        ))
    scope = JobQueryScope(company_id=company, authorized_branch_ids=frozenset({branch}))

    def matches(term):
        filters = JobQueryRepository._filters(scope, JobSearchQuery(search_text=term))
        return db.scalars(JobQueryRepository._base().with_only_columns(Job.id).where(*filters)).all()

    for term in ("job-000812", "valve_%", "abc"):
        assert matches(term) == [job]
    for term in ("DEF", "WRONGPERSON", "WRONGSITE", "WRONGLINK", "job_812", "valve__"):
        assert not matches(term)

    # SQLite treats LEFT as a join keyword. Adapt only this text projection.
    connection = db.connection()
    connection.connection.create_function("concat_ws", -1, lambda sep, *parts: sep.join(p for p in parts if p))
    connection.connection.create_function("first_chars", 2, lambda value, n: value[:n] if value else value)

    @event.listens_for(connection, "before_cursor_execute", retval=True)
    def adapt_left(conn, cursor, statement, parameters, context, many):
        return statement.replace("left(", "first_chars("), parameters

    async def execute(statement):
        statement.compile(dialect=postgresql.dialect())
        return db.execute(statement)

    session = SimpleNamespace(execute=execute, scalar=AsyncMock(side_effect=db.scalar))
    context = SimpleNamespace(company=SimpleNamespace(id=company), authorized_branch_ids={branch})
    service = JobsQueryService()

    async def find(**filters):
        return await service.search_jobs(session, context=context, query=JobSearchQuery(**filters))

    for key in ("WRONGPERSON", "WRONGSITE"):
        with pytest.raises(JobReferenceNotFoundError):
            await find(appointment_id=visits[key])
    assert not (await find(appointment_id=visits["DEF"])).items
    assert not (await find(appointment_id=uuid4())).items
    assert (await find(appointment_id=visits["ABC"])).items[0].id == job
    (item,) = (await find(has_appointment=True)).items
    assert item.appointment_count == 1
    assert item.earliest_appointment_start_at.replace(tzinfo=UTC) == when
    (visit,) = await JobQueryRepository.get_job_appointment_summaries(session, scope=scope, job_id=job)
    assert visit.appointment_id == visits["ABC"]
    db.execute(JobAppointmentLink.__table__.delete().where(JobAppointmentLink.appointment_id == visits["ABC"]))
    assert not (await find(has_appointment=True)).items
    (item,) = (await find(has_appointment=False)).items
    assert item.appointment_count == 0 and item.earliest_appointment_start_at is None

    import httpx
    from app.customers.router import router
    from app.database.session import get_database_session
    from app.platform.permissions.codes import CustomerPermission, JobPermission
    from app.platform.permissions.dependencies import get_authorization_context
    from fastapi import FastAPI

    site.nickname = "Shop"
    site.address_line_2 = "Suite 4"
    db.add(ServiceLocation(customer_id=customer.id, nickname="Other site", address="99 Oak"))
    db.add(CustomerContact(customer_id=customer.id, mobile_phone="7275550101"))
    db.flush()
    permissions = {JobPermission.READ, CustomerPermission.READ}
    context.has_permission = permissions.__contains__
    context.user = SimpleNamespace(id=uuid4())
    context.active_branch = SimpleNamespace(id=branch, company_id=company)
    context.can_access_branch = lambda key: key == branch
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_authorization_context] = lambda: context
    app.dependency_overrides[get_database_session] = lambda: session
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        url = "/api/v1/customers/jobs/search"
        params = {"branch_id": str(branch), "customer_query": "(727) 555-0101"}
        matched = await client.post(url, json={"branch_id": str(branch), "location_query": "Shop"})
        assert matched.json()["items"][0]["address"].startswith("Shop, 12 Maple St, Suite 4, Tampa")
        for value in ("99 Oak", "Valve", "Other site"):
            assert not (await client.post(url, json={**params, "location_query": value})).json()["items"]
        params["location_query"] = "12 Maple St Tampa"
        assert not (await client.post(url, json={**params, "term": "JOB-000813"})).json()["items"]
        for term in ("", "valve_%", "job-000812", "#JOB-000812"):
            response = await client.post(url, json={**params, "term": term})
            assert response.status_code == 200, response.text
            assert "7275550101" not in response.text and "Valve" not in response.text
            assert response.json()["items"][0]["display_name"] == "Test"
            assert response.json()["items"][0]["id"] == str(job)
            assert response.headers["cache-control"] == "private, no-store"
        assert not (await client.post(url, json={**params, "term": "other"})).json()["items"]
        assert not (await client.post(url, json={**params, "customer_query": "Other"})).json()["items"]
        assert (await client.post(url, json={**params, "branch_id": str(uuid4())})).status_code == 403
        for grant in (CustomerPermission.READ, JobPermission.READ):
            permissions.remove(grant)
            assert (await client.post(url, json=params)).status_code == 403
            permissions.add(grant)

@pytest.mark.asyncio
async def test_patch_legacy_site_in_stages_without_displacing_another_primary(sites, monkeypatch):
    import httpx
    from app.customers.router import router
    from app.customers.service import customer_service
    from app.database.session import get_database_session
    from app.platform.permissions.dependencies import get_authorization_context
    from fastapi import FastAPI

    db, customer, site = sites
    site.city = ""
    site.country = "??"
    site.property_notes = "n" * 4001
    primary = ServiceLocation(
        id=uuid4(), customer_id=customer.id, active=True, is_primary=True,
        address="20 Maple", city="Tampa", state="FL", postal_code="33602", country="US",
    )
    primary_id = primary.id
    db.add(primary)
    db.commit()
    events = []
    monkeypatch.setattr(customer_service, "_stage_event", lambda *args, **kwargs: events.append(kwargs))

    @asynccontextmanager
    async def transaction():
        with db.begin():
            yield

    session = SimpleNamespace(
        begin=transaction, scalar=AsyncMock(side_effect=db.scalar), scalars=AsyncMock(side_effect=db.scalars),
    )
    ctx = SimpleNamespace(company=SimpleNamespace(id=customer.company_id), has_permission=lambda _: True)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_database_session] = lambda: session
    app.dependency_overrides[get_authorization_context] = lambda: ctx
    path = f"/api/v1/customers/{customer.id}/locations/{site.id}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://offline") as client:
        saved = await client.patch(path, json={"nickname": " Rear ", "gate_code": " "})
        assert saved.status_code == 200, saved.text
        assert saved.json()["nickname"] == "Rear" and saved.json()["gate_code"] is None
        assert saved.json()["review_fields"] == ["city", "country", "property_notes", "sewer_septic"]
        assert events[-1]["payload"]["changed_fields"] == ["nickname"]
        assert (await client.patch(path, json={"active": False})).status_code == 200
        assert (await client.patch(path, json={"city": " Tampa "})).status_code == 200
        for bad in ({"city": ""}, {"sewer_septic": "legacy code"}, {"property_notes": "n" * 4001},
                    {"active": True}, {"active": True, "is_primary": True}):
            assert (await client.patch(path, json=bad)).status_code == 422
        assert not any(event["entity_id"] == primary_id for event in events)
        repaired = await client.patch(path, json={"country": "us", "active": True})
        assert repaired.status_code == 200 and not repaired.json()["is_primary"]
        assert repaired.json()["review_fields"] == ["property_notes", "sewer_septic"]
        promoted = await client.patch(path, json={"is_primary": True})
        assert promoted.status_code == 200 and promoted.json()["is_primary"]
        assert promoted.json()["sewer_septic"] == "legacy code"
    db.expire_all()
    assert site.city == "Tampa" and "tampa" in site.normalized_address
    assert site.property_notes == "n" * 4001 and site.active and site.is_primary
    assert not primary.is_primary and primary.active
