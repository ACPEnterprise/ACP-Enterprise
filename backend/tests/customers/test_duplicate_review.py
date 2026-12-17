from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.customers.errors import CustomerDuplicateReviewRequired
from app.customers.launch import CustomerLaunchService
from app.customers.repository import CustomerRepository
from app.customers.schemas import CustomerIntakeCreate, DuplicateCheckRequest
from pydantic import ValidationError


@pytest.mark.asyncio
async def test_concurrent_match_interrupts_intake_after_number_lock(monkeypatch):
    company = uuid4()
    reviewed = uuid4()
    calls = []

    @asynccontextmanager
    async def transaction():
        calls.append("begin")
        try:
            yield
        except CustomerDuplicateReviewRequired:
            calls.append("rollback")
            raise

    async def number(session, company_id):
        assert company_id == company
        calls.append("lock")
        return "CUS-000001"

    async def check(session, *, context, data):
        calls.append("check")
        assert data.secondary_phone == "7275550987"
        return SimpleNamespace(
            matches=[SimpleNamespace(id=reviewed), SimpleNamespace(id=uuid4())]
        )

    monkeypatch.setattr(CustomerRepository, "next_customer_number", number)
    service = CustomerLaunchService()
    monkeypatch.setattr(service, "duplicate_check", check)
    context = SimpleNamespace(active_branch=None, company=SimpleNamespace(id=company))
    data = CustomerIntakeCreate(
        customer_type="individual",
        first_name="Sample",
        last_name="Customer",
        primary_phone="7275550101",
        secondary_phone="7275550987",
        reviewed_duplicate_ids={reviewed},
    )
    with pytest.raises(CustomerDuplicateReviewRequired):
        await service.intake(
            SimpleNamespace(begin=transaction), context=context, data=data
        )
    assert calls == ["begin", "lock", "check", "rollback"]


@pytest.mark.parametrize("field", ["phone", "secondary_phone", "email"])
def test_invalid_preflight_returns_validation_error(field):
    with pytest.raises(ValidationError):
        DuplicateCheckRequest.model_validate({field: "invalid"})


@pytest.mark.asyncio
async def test_duplicate_search_includes_secondary_and_contact_fields_only_in_company():
    from datetime import datetime, timezone

    from app.customers.models import Customer, CustomerContact, ServiceLocation
    from app.platform.company import membership_models, models
    from app.platform.permissions import models as permissions
    from app.platform.users import models as users
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    assert all((membership_models, models, permissions, users))
    engine = create_engine("sqlite://")
    company = uuid4()
    owner = uuid4()
    archived_owner = uuid4()
    with Session(engine) as db:
        # Only the columns and values used by this read path are required.
        for model in (Customer, CustomerContact, ServiceLocation):
            table = model.__table__
            columns = ",".join(f'"{column.name}"' for column in table.columns)
            db.connection().exec_driver_sql(f'CREATE TABLE "{table.name}" ({columns})')
        now = datetime.now(timezone.utc)
        for key, tenant, archived in [
            (owner, company, None),
            (uuid4(), uuid4(), None),
            (archived_owner, company, now),
        ]:
            db.execute(
                Customer.__table__.insert().values(
                    id=key,
                    company_id=tenant,
                    customer_type="residential",
                    customer_number="CUS-1",
                    display_name="Sample Customer",
                    normalized_name="sample customer",
                    business_name="Lakeside & Sons",
                    status="active",
                    normalized_secondary_phone="+17275550987",
                    normalized_email="local@example.org",
                    internal_notes="private" * 2000,
                    archived_at=archived,
                    preferred_contact_method="phone",
                )
            )
        db.execute(
            CustomerContact.__table__.insert().values(
                customer_id=owner, normalized_office_phone="+17275550123"
            )
        )
        db.execute(
            ServiceLocation.__table__.insert().values(
                customer_id=owner, normalized_address="10 lake road tampa fl 33602"
            )
        )

        class Offline:
            async def execute(self, statement):
                return db.execute(statement)

            async def scalars(self, statement):
                return db.scalars(statement)

        result = await CustomerLaunchService().duplicate_check(
            Offline(),
            context=SimpleNamespace(
                active_branch=None, company=SimpleNamespace(id=company)
            ),
            data=DuplicateCheckRequest(
                first_name="Sample",
                last_name="Customer",
                phone="7275550987",
                email="local@example.org",
                address_line_1="10 Lake Road",
                city="Tampa",
                state="FL",
                postal_code="33602",
            ),
        )
        (match,) = result.matches
        assert match.id == owner and match.reasons == [
            "name",
            "phone",
            "email",
            "address",
        ]
        assert "private" not in result.model_dump_json()
        reviewed = await CustomerLaunchService().duplicate_check(
            Offline(),
            context=SimpleNamespace(active_branch=None, company=SimpleNamespace(id=company)),
            data=DuplicateCheckRequest(
                include_archived=True, phone="7275550987", first_name="Sample",
                last_name="Customer", email="local@example.org",
            ),
        )
        assert {row.id for row in reviewed.matches} == {owner, archived_owner}
        archived_match, = [row for row in reviewed.matches if row.archived_at]
        assert archived_match.id == archived_owner
        assert archived_match.reasons == ["name", "phone", "email"]
        assert "private" not in reviewed.model_dump_json()
        business = await CustomerLaunchService().duplicate_check(
            Offline(),
            context=SimpleNamespace(active_branch=None, company=SimpleNamespace(id=company)),
            data=DuplicateCheckRequest(
                include_archived=True, first_name="New", last_name="Contact",
                business_name="Lakeside Sons",
            ),
        )
        assert {row.id for row in business.matches} == {owner, archived_owner}
        similar = await CustomerLaunchService().duplicate_check(
            Offline(),
            context=SimpleNamespace(active_branch=None, company=SimpleNamespace(id=company)),
            data=DuplicateCheckRequest(include_archived=True, first_name="Sample", last_name="Custome"),
        )
        assert [row.id for row in similar.matches] == [owner]
        other = await CustomerLaunchService().duplicate_check(
            Offline(),
            context=SimpleNamespace(
                active_branch=None, company=SimpleNamespace(id=company)
            ),
            data=DuplicateCheckRequest(secondary_phone="7275550123"),
        )
        assert [(row.id, row.reasons) for row in other.matches] == [(owner, ["phone"])]


@pytest.fixture
def intake_store(monkeypatch):
    from app.customer_migration.models import CustomerSourceIdentity
    from app.customers.models import (
        Customer,
        CustomerContact,
        CustomerNote,
        ServiceLocation,
    )
    from app.platform.company import membership_models, models
    from app.platform.idempotency.models import MutationReceipt
    from app.platform.permissions import models as permissions
    from app.platform.users import models as users
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    assert all((membership_models, models, permissions, users))
    company = uuid4()
    context = SimpleNamespace(
        active_branch=None,
        company=SimpleNamespace(id=company),
        user=SimpleNamespace(id=uuid4()),
        has_permission=lambda _: True,
    )
    service = CustomerLaunchService()
    events = []

    async def allocate(session, company_id):
        assert company_id == company
        return "CUS-000001"

    monkeypatch.setattr(CustomerRepository, "next_customer_number", allocate)
    monkeypatch.setattr(
        service,
        "_event",
        lambda session, **kwargs: events.append(kwargs["entity_type"]),
    )
    with Session(create_engine("sqlite://"), expire_on_commit=False) as db:
        for model in (
            Customer,
            CustomerContact,
            CustomerNote,
            ServiceLocation,
            CustomerSourceIdentity,
            MutationReceipt,
        ):
            table = model.__table__
            columns = ",".join(f'"{column.name}"' for column in table.columns)
            db.connection().exec_driver_sql(f'CREATE TABLE "{table.name}" ({columns})')
        db.connection().connection.driver_connection.create_function(
            "pg_advisory_xact_lock", 1, lambda key: None
        )
        db.commit()

        class Offline:
            @asynccontextmanager
            async def begin(self):
                with db.begin():
                    yield

            def add(self, model):
                db.add(model)

            async def flush(self):
                db.flush()

            async def execute(self, statement, params=None):
                return db.execute(statement, params)

            async def scalars(self, statement):
                return db.scalars(statement)

            async def scalar(self, statement):
                return db.scalar(statement)

        yield db, service, context, events, Offline()


@pytest.mark.asyncio
@pytest.mark.parametrize("person", [False, True])
async def test_intake_round_trip_without_invented_contact(intake_store, person):
    from app.customers.models import Customer

    db, service, context, events, session = intake_store
    data = CustomerIntakeCreate(
        customer_type="business",
        business_name="Sample Service",
        first_name="Test" if person else None,
        last_name="Person" if person else None,
        primary_phone="7275550101",
        secondary_phone="7275550102",
        is_vip=True,
    )
    result = await service.intake(session, context=context, data=data)
    customer = result.customer
    assert customer.business_name == "Sample Service" and customer.is_vip
    assert (
        customer.secondary_phone == "7275550102"
        and customer.primary_phone == "7275550101"
    )
    assert len(customer.contacts) == int(person)
    if person:
        assert customer.preferred_contact.last_name == "Person"
        assert events == ["customer", "contact"]
    else:
        assert customer.preferred_contact is None and events == ["customer"]
    db.rollback()
    with pytest.raises(CustomerDuplicateReviewRequired):
        await service.intake(session, context=context, data=data)
    assert db.query(Customer).count() == 1


@pytest.mark.asyncio
async def test_atomic_intake_retries_and_rechecks_the_address(
    intake_store, monkeypatch
):
    import httpx
    from app.customers import router as routes
    from app.customers.models import Customer, CustomerContact, ServiceLocation
    from app.customers.service import customer_service
    from app.database.session import get_database_session
    from app.platform.idempotency.models import MutationReceipt
    from app.platform.permissions.dependencies import get_authorization_context
    from fastapi import FastAPI

    db, service, context, events, session = intake_store
    app = FastAPI()
    app.include_router(routes.router)
    monkeypatch.setattr(routes, "customer_launch_service", service)
    app.dependency_overrides[get_database_session] = lambda: session
    app.dependency_overrides[get_authorization_context] = lambda: context
    body = {
        "customer_type": "residential",
        "first_name": "Sam",
        "last_name": "Hill",
        "primary_phone": "8135551234",
        "initial_location": {
            "address": "123 Main",
            "city": "Tampa",
            "state": "FL",
            "postal_code": "33602",
            "gps_latitude": 0.0,
        },
    }
    headers = {"Idempotency-Key": str(uuid4())}
    path = "/api/v1/customers/intake"

    def fail(*args, **kwargs):
        raise RuntimeError("Location event could not be saved")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://offline",
    ) as client:
        monkeypatch.setattr(customer_service, "_stage_event", fail)
        failed = await client.post(path, json=body, headers=headers)
        assert failed.status_code == 500
        with db.begin():
            for model in (Customer, CustomerContact, ServiceLocation, MutationReceipt):
                assert db.query(model).count() == 0
        events.clear()
        monkeypatch.setattr(
            customer_service,
            "_stage_event",
            lambda *args, **kw: events.append(kw["entity_type"]),
        )
        first = await client.post(path, json=body, headers=headers)
        assert first.status_code == 201, first.text
        assert first.headers["Idempotency-Status"] == "executed"
        record = first.json()["customer"]
        (location,) = record["locations"]
        assert location["customer_id"] == record["id"] and location["is_primary"]
        assert location["gps_latitude"] == 0.0
        replay = await client.post(path, json=body, headers=headers)
        assert replay.status_code == 201, replay.text
        assert replay.headers["Idempotency-Status"] == "replayed"
        assert replay.json()["customer"]["id"] == record["id"]
        assert replay.json()["customer"]["locations"][0]["id"] == location["id"]
        changed = {
            **body,
            "first_name": "Morgan",
            "last_name": "Jones",
            "primary_phone": "7275555555",
        }
        mismatch = await client.post(path, json=changed, headers=headers)
        assert (
            mismatch.status_code == 409
            and mismatch.json()["detail"]["code"] == "idempotency_conflict"
        )
        duplicate = await client.post(
            path, json=changed, headers={"Idempotency-Key": str(uuid4())}
        )
        assert (
            duplicate.status_code == 409
            and duplicate.json()["detail"]["code"] == "resource_state_conflict"
        )
        assert events == ["customer", "contact", "service_location"]
        for model in (Customer, CustomerContact, ServiceLocation, MutationReceipt):
            assert db.query(model).count() == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("contacts", [True, False], ids=["contacts", "locations"])
async def test_child_retry_cannot_reapply_old_preference(
    intake_store, monkeypatch, contacts
):
    import httpx
    from app.customers.router import router
    from app.customers.service import customer_service
    from app.database.session import get_database_session
    from app.platform.idempotency.models import MutationReceipt
    from app.platform.permissions.dependencies import get_authorization_context
    from fastapi import FastAPI

    db, service, context, events, session = intake_store
    parent = await service.intake(
        session,
        context=context,
        data=CustomerIntakeCreate(
            customer_type="business",
            business_name="Service",
            primary_phone="8135558888",
        ),
    )
    events.clear()
    monkeypatch.setattr(
        customer_service,
        "_stage_event",
        lambda *args, **kw: events.append((kw["event_type"].value, str(kw["entity_id"]), kw["payload"])),
    )
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_database_session] = lambda: session
    app.dependency_overrides[get_authorization_context] = lambda: context
    if contacts:
        kind = "contacts"
        flag = "is_preferred"
        original = {
            "first_name": "Sam",
            "last_name": "Hill",
            "mobile_phone": "8135551234",
            flag: True,
        }
        later = {**original, "first_name": "Jamie"}
    else:
        kind = "locations"
        flag = "is_primary"
        original = {
            "address": "123 Main",
            "city": "Tampa",
            "state": "FL",
            "postal_code": "33602",
            "gps_longitude": -82.5,
            flag: True,
        }
        later = {**original, "address": "456 Main"}
    path = f"/api/v1/customers/{parent.customer.id}/{kind}"
    headers = {"Idempotency-Key": str(uuid4())}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline"
    ) as client:
        first = await client.post(path, json=original, headers=headers)
        assert first.status_code == 201, first.text
        assert first.json()[flag]
        second = await client.post(
            path, json=later, headers={"Idempotency-Key": str(uuid4())}
        )
        assert second.status_code == 201 and second.json()[flag]
        entity = "contact" if contacts else "service_location"
        assert [(name, key) for name, key, _ in events] == [
            (f"{entity}.created", first.json()["id"]),
            (f"{entity}.updated", first.json()["id"]),
            (f"{entity}.created", second.json()["id"]),
        ]
        assert events[1][2] == {"customer_id": str(parent.customer.id), "changed_fields": [flag], flag: False}
        before_retry = list(events)
        replay = await client.post(path, json=original, headers=headers)
        assert replay.headers["Idempotency-Status"] == "replayed"
        assert replay.json()["id"] == first.json()["id"]
        assert not replay.json()[flag]
        conflict = await client.post(path, json=later, headers=headers)
        assert conflict.status_code == 409
        other = await client.post(
            f"/api/v1/customers/{uuid4()}/{kind}", json=original, headers=headers
        )
        assert other.status_code == 409
        assert events == before_retry
        assert db.query(MutationReceipt).count() == 2
