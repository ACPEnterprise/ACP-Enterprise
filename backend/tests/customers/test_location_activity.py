from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from app.customers.errors import CustomerChildNotFoundError
from app.customers.repository import CustomerRepository
from app.customers.schemas import ServiceLocationCreate, ServiceLocationUpdate
from app.customers.service import CustomerService


@pytest.mark.asyncio
async def test_deactivation_clears_primary_and_protects_archived(monkeypatch):
    customer_id = uuid4()
    location = SimpleNamespace(
        id=uuid4(),
        archived_at=None,
        **ServiceLocationCreate(
            address="10 Main",
            city="Tampa",
            state="FL",
            postal_code="33602",
            is_primary=True,
        ).model_dump(),
    )
    context = SimpleNamespace(company=SimpleNamespace(id=uuid4()))
    service = CustomerService()
    session = SimpleNamespace(begin=nullcontext)
    event = Mock()
    monkeypatch.setattr(
        service,
        "_customer_for_update",
        AsyncMock(return_value=SimpleNamespace(id=customer_id)),
    )
    monkeypatch.setattr(service, "_stage_event", event)
    monkeypatch.setattr(
        CustomerRepository, "get_location", AsyncMock(return_value=location)
    )

    async def update(active):
        return await service.update_location(
            session,
            context=context,
            customer_id=customer_id,
            location_id=location.id,
            data=ServiceLocationUpdate(active=active),
        )

    await update(False)
    assert not location.active and not location.is_primary
    assert event.call_args.kwargs["payload"]["changed_fields"] == [
        "active",
        "is_primary",
    ]
    await update(True)
    assert location.active and not location.is_primary
    location.archived_at = "previous"
    with pytest.raises(CustomerChildNotFoundError):
        await update(False)
    assert location.active


def test_timeline_scope_and_location_before_paging():
    import json

    from app.customers.timeline import _event_filter
    from app.events.models import BusinessEvent
    from sqlalchemy import create_engine, select
    from sqlalchemy.dialects import postgresql

    company, first, second, owner, other, site = (uuid4() for _ in range(6))
    context = SimpleNamespace(
        company=SimpleNamespace(id=company), active_branch=SimpleNamespace(id=first),
        authorized_branch_ids={first, second}, has_permission=lambda _: False,
    )
    with create_engine("sqlite://").begin() as db:
        db.exec_driver_sql(
            "CREATE TABLE business_events (company_id,branch_id,entity_type,entity_id,payload,event_type)"
        )

        def record(label, kind, entity, customer=owner, branch=first, tenant=company):
            db.exec_driver_sql("INSERT INTO business_events VALUES (?,?,?,?,?,?)", (
                tenant.hex, branch.hex if branch else None, kind, entity.hex,
                json.dumps({"customer_id": str(customer)}), label,
            ))

        record("1", "customer", other)
        record("2", "service_location", site, branch=uuid4())
        record("3", "contact", uuid4(), branch=None)
        record("4", "service_location", uuid4())
        record("5", "service_location", site)
        record("6", "service_location", site, branch=second)
        record("7", "service_location", site, tenant=uuid4())
        record("8", "customer", owner, customer=other)
        record("9", "service_location", site)

        def read(kind=None, location=None, offset=0, limit=20):
            statement = select(BusinessEvent.event_type).where(
                _event_filter(context, owner, kind, location)
            ).order_by(BusinessEvent.event_type).offset(offset).limit(limit)
            assert "->>" in str(statement.compile(dialect=postgresql.dialect()))
            return list(db.scalars(statement))

        assert read() == ["3", "4", "5", "8", "9"]
        assert read("contact") == ["3"]
        assert read("service_location", site, 1, 1) == ["9"]
        record("file", "customer_file", uuid4())
        record("wrong", "customer_file", uuid4(), branch=second)
        record("unscoped", "customer_file", uuid4(), branch=None)
        assert read("customer_file") == ["file"]
        context.active_branch = None
        assert read("customer_file") == []
        assert read("service_location", site) == ["5", "6", "9"]
        context.authorized_branch_ids = set()
        assert read() == ["3"]


def test_timeline_isolates_malformed_change_metadata():
    from datetime import datetime, timezone

    from app.customers.timeline import customer_timeline_service as service

    owner = uuid4()
    event = SimpleNamespace(
        id=uuid4(), company_id=uuid4(), branch_id=None, correlation_id=uuid4(),
        occurred_at=datetime.now(timezone.utc), entity_type="customer", entity_id=owner,
        event_type="customer.updated",
        payload={"customer_id": str(uuid4()), "status": [{"private": "value"}],
                 "changed_fields": ["email", "email", {"private": "value"}, "display_name", "secret"]},
    )
    row = service._entry(event, None, customer_id=owner)
    assert row.metadata == {"changed_fields": ["display_name", "email"]}
    event.payload = None
    assert service._entry(event, None, customer_id=owner).metadata == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["contact", "service_location"])
async def test_switch_records_both_sides_without_repeating_events(monkeypatch, kind):
    from datetime import UTC, datetime

    from app.customers.errors import CustomerEditConflict
    from app.customers.schemas import ContactCreate, ContactUpdate
    from app.customers.timeline import customer_timeline_service
    from app.events.models import BusinessEvent

    customer_id = uuid4()
    old = SimpleNamespace(id=uuid4(), is_preferred=True, is_primary=True)
    owner = SimpleNamespace(id=customer_id, primary_contact_id=old.id)
    context = SimpleNamespace(company=SimpleNamespace(id=uuid4()), active_branch=None, user=SimpleNamespace(id=uuid4()))
    service = CustomerService()
    events = []
    session = SimpleNamespace(
        begin=nullcontext, add=events.append, flush=AsyncMock(),
        scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [old])),
    )
    monkeypatch.setattr(service, "_customer_for_update", AsyncMock(return_value=owner))
    if kind == "contact":
        selected = SimpleNamespace(id=uuid4(), archived_at=None, **ContactCreate(
            first_name="New", last_name="Contact",
        ).model_dump())
        monkeypatch.setattr(CustomerRepository, "get_contact", AsyncMock(return_value=selected))
        change = service.update_contact
        params = {"contact_id": selected.id, "data": ContactUpdate(is_preferred=True)}
        field = "is_preferred"
    else:
        selected = SimpleNamespace(id=uuid4(), archived_at=None, **ServiceLocationCreate(
            address="10 Main", city="Tampa", state="FL", postal_code="33602",
        ).model_dump())
        monkeypatch.setattr(CustomerRepository, "get_location", AsyncMock(return_value=selected))
        change = service.update_location
        params = {"location_id": selected.id, "data": ServiceLocationUpdate(is_primary=True)}
        field = "is_primary"

    version = selected.updated_at = datetime(2025, 1, 1, tzinfo=UTC)
    await change(session, context=context, customer_id=customer_id, expected_updated_at=version, **params)
    assert selected.updated_at != version
    with pytest.raises(CustomerEditConflict):
        await change(session, context=context, customer_id=customer_id, expected_updated_at=version, **params)
    assert not getattr(old, field) and getattr(selected, field)
    session.scalars.return_value = SimpleNamespace(all=lambda: [selected])
    await change(session, context=context, customer_id=customer_id, **params)
    records = [e for e in events if isinstance(e, BusinessEvent)]
    assert [e.entity_id for e in records] == [old.id, selected.id]
    assert [e.payload[field] for e in records] == [False, True]
    for event in records:
        assert event.entity_type == kind and event.payload["customer_id"] == str(customer_id)
        assert event.payload["changed_fields"] == [field]
    assert "no longer" in customer_timeline_service._summary(records[0])
    assert "set as" in customer_timeline_service._summary(records[1])


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["service_location", "contact", "customer_note", "customer_file"])
async def test_location_timeline_http_pages(monkeypatch, kind):
    import json

    from app.customers.router import router
    from app.database.session import get_database_session
    from app.events.models import BusinessEvent
    from app.platform.permissions.dependencies import get_authorization_context
    from app.platform.users.models import User
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    owner, site, branch, company = (uuid4() for _ in range(4))
    principal = SimpleNamespace(
        company=SimpleNamespace(id=company), active_branch=SimpleNamespace(id=branch),
        authorized_branch_ids={branch}, has_permission=lambda _: True, user=SimpleNamespace(id=uuid4()),
    )
    app = FastAPI()
    app.include_router(router)
    monkeypatch.setattr(CustomerRepository, "get_including_archived", AsyncMock(return_value=object()))
    with create_engine("sqlite://").begin() as conn, Session(conn) as session:
        for table in (BusinessEvent.__table__, User.__table__):
            columns = ",".join(f'"{column.name}" TEXT' for column in table.columns)
            conn.exec_driver_sql(f'CREATE TABLE "{table.name}" ({columns})')
        for index in range(6):
            conn.exec_driver_sql(
                "INSERT INTO business_events (id,company_id,branch_id,event_type,entity_type,entity_id,"
                "payload,occurred_at,correlation_id) VALUES (?,?,?,?,?,?,?,?,?)",
                (uuid4().hex, company.hex, branch.hex if index != 4 else uuid4().hex,
                 f"{kind}.updated", kind, site.hex if index != 3 else uuid4().hex,
                 json.dumps({"customer_id": str(owner if index != 5 else uuid4()), "changed_fields": ["address_line_2"]}),
                 f"2026-12-0{index + 1}T12:00:00+00:00", uuid4().hex),
            )

        async def db():
            return SimpleNamespace(scalar=AsyncMock(side_effect=session.scalar), execute=AsyncMock(side_effect=session.execute))

        async def auth():
            return principal

        app.dependency_overrides[get_database_session] = db
        app.dependency_overrides[get_authorization_context] = auth
        url = f"/api/v1/customers/{owner}/timeline"
        key = "location_id" if kind == "service_location" else "entity_id"
        params = {"page": 2, "page_size": 2, "entity_type": kind, key: str(site)}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://offline") as client:
            response = await client.get(url, params=params)
            assert response.status_code == 200, response.text
            result = response.json()
            assert result["total_count"] == 3 and result["total_pages"] == 2
            (entry,) = result["items"]
            assert entry["entity"]["id"] == str(site) and entry["timestamp"].startswith("2026-12-01")
            assert entry["metadata"]["changed_fields"] == ["address_line_2"]
            assert (await client.get(url, params={**params, "entity_type": "customer"})).status_code == 422
            conflict = {**params, "location_id": str(site), "entity_id": str(site)}
            assert (await client.get(url, params=conflict)).status_code == 422
            missing = await client.get(url, params={**params, key: str(uuid4())})
            assert missing.json()["total_count"] == 0
            principal.has_permission = lambda _: False
            assert (await client.get(url, params=params)).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["customer", "contact", "location"])
async def test_stale_edit_rejected_before_mutation(monkeypatch, kind):
    from datetime import UTC, datetime

    from app.customers.router import router
    from app.database.session import get_database_session
    from app.platform.permissions.dependencies import get_authorization_context
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    app = FastAPI()
    app.include_router(router)
    customer_id, child_id = uuid4(), uuid4()
    latest = datetime(2026, 12, 1, 10, 0, 0, 123456, tzinfo=UTC)
    owner = SimpleNamespace(id=customer_id, status="active", updated_at=latest, notes="Latest")
    child = SimpleNamespace(id=child_id, archived_at=None, updated_at=latest, active=True,
                            notes="Latest", property_notes="Latest")
    context = SimpleNamespace(company=SimpleNamespace(id=uuid4()), has_permission=lambda _: True)
    events = []
    session = SimpleNamespace(begin=nullcontext, add=events.append, flush=AsyncMock())
    app.dependency_overrides[get_database_session] = lambda: session
    app.dependency_overrides[get_authorization_context] = lambda: context
    locked = AsyncMock(return_value=owner)
    monkeypatch.setattr(CustomerRepository, "get", locked)
    url = f"/api/v1/customers/{customer_id}"
    if kind != "customer":
        locked = AsyncMock(return_value=child)
        monkeypatch.setattr(CustomerRepository, "get_" + kind, locked)
        url += f"/{kind}s/{child_id}"
    field = "property_notes" if kind == "location" else "notes"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://offline") as client:
        for version in ("2026-12-01T10:00:00.123455Z", "2026-12-01T05:00:00.123455-05:00"):
            response = await client.patch(url, params={"expected_updated_at": version}, json={field: "Draft"})
            assert response.status_code == 409, response.text
            assert "changed while you were editing" in response.json()["detail"]["message"]
            assert "Latest" not in response.text and "Draft" not in response.text
            assert locked.await_args.kwargs["for_update"] is True
        invalid = await client.patch(url, params={"expected_updated_at": "2026-12-01T10:00:00"}, json={field: "Draft"})
        assert invalid.status_code == 422
        assert owner.notes == child.notes == child.property_notes == "Latest"
        assert not events
        session.flush.assert_not_awaited()
        locked.return_value = None
        missing = await client.patch(url, params={"expected_updated_at": latest.isoformat()}, json={field: "Draft"})
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_customer_version_check_preserves_microseconds_and_business_events(monkeypatch):
    from datetime import datetime

    from app.customers.errors import CustomerEditConflict
    from app.customers.schemas import CustomerUpdateRequest
    from app.customers.update import customer_update_service
    from app.events.models import BusinessEvent

    version = datetime.fromisoformat("2026-01-01T05:00:00.123456-05:00")
    customer = SimpleNamespace(id=uuid4(), status="active", notes="Original",
                               updated_at=datetime.fromisoformat("2026-01-01T10:00:00.123456+00:00"))
    context = SimpleNamespace(company=SimpleNamespace(id=uuid4()), active_branch=None, user=SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(CustomerRepository, "get", AsyncMock(return_value=customer))
    events = []
    session = SimpleNamespace(add=events.append)
    params = {"context": context, "customer_id": customer.id, "expected_updated_at": version}
    await customer_update_service.stage_update(session, data=CustomerUpdateRequest(notes="First"), **params)
    with pytest.raises(CustomerEditConflict):
        await customer_update_service.stage_update(session, data=CustomerUpdateRequest(notes="Second"), **params)
    assert customer.notes == "First" and customer.updated_at != version
    (event,) = [row for row in events if isinstance(row, BusinessEvent)]
    assert event.payload["changed_fields"] == ["notes"]
