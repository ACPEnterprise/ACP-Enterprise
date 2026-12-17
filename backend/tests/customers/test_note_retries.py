"""Exercise customer note retry, identity, and event boundaries offline."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from app.customers.launch import customer_launch_service
from app.customers.models import (
    Customer,
    CustomerContact,
    CustomerNote,
    ServiceLocation,
)
from app.customers.router import router
from app.database.session import get_database_session
from app.platform.permissions.dependencies import get_authorization_context
from fastapi import FastAPI
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session


@pytest.mark.asyncio
async def test_note_retry_is_scoped_and_transactional(monkeypatch):
    company, customer, staff = uuid4(), uuid4(), uuid4()
    context = SimpleNamespace(
        company=SimpleNamespace(id=company),
        user=SimpleNamespace(id=staff),
        active_branch=None,
        has_permission=lambda _: True,
    )
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_authorization_context] = lambda: context
    event = Mock()
    monkeypatch.setattr(customer_launch_service, "_event", event)
    with Session(create_engine("sqlite://"), expire_on_commit=False) as db:
        for model in (Customer, CustomerNote):
            columns = ", ".join(f'"{col.name}"' for col in model.__table__.columns)
            db.connection().exec_driver_sql(
                f'CREATE TABLE "{model.__tablename__}" ({columns}, PRIMARY KEY (id))'
            )
        db.add(
            Customer(
                id=customer,
                company_id=company,
                customer_type="residential",
                customer_number="CUS-1",
                display_name="Test",
                normalized_name="test",
            )
        )
        db.commit()

        @asynccontextmanager
        async def transaction():
            with db.begin():
                yield

        session = SimpleNamespace(
            begin=transaction,
            scalar=AsyncMock(side_effect=db.scalar),
            add=db.add,
            flush=AsyncMock(side_effect=db.flush),
        )
        app.dependency_overrides[get_database_session] = lambda: session
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://offline"
        ) as client:
            path = f"/api/v1/customers/{customer}/notes"
            payload = {"body": "  Ask for Sam  ", "request_id": str(uuid4())}
            event.side_effect = RuntimeError("event unavailable")
            assert (await client.post(path, json=payload)).status_code == 500
            with db.begin():
                assert db.scalar(select(CustomerNote)) is None
            event.reset_mock(side_effect=True)
            first = await client.post(path, json=payload)
            assert first.status_code == 201, first.text
            assert first.json()["body"] == "Ask for Sam"
            replay = await client.post(path, json={**payload, "body": "Ask for Sam"})
            # SQLite drops timezone offsets on persisted DateTime reads.
            expected = first.json()
            expected["created_at"] = expected["created_at"].removesuffix("Z")
            assert replay.json() == expected
            assert event.call_count == 1
            assert str(event.call_args.kwargs["entity_id"]) == first.json()["id"]
            assert event.call_args.kwargs["payload"] == {"customer_id": str(customer)}
            conflict = await client.post(
                path, json={**payload, "body": "Different text"}
            )
            assert conflict.status_code == 409
            assert "Sam" not in conflict.text
            assert event.call_count == 1
            context.company.id = uuid4()
            assert (await client.post(path, json=payload)).status_code == 404
            context.company.id = company
            context.user.id = uuid4()
            other = await client.post(path, json=payload)
            assert other.json()["author_user_id"] == str(context.user.id)
            assert other.json()["id"] != first.json()["id"]
            assert (
                await client.post(path, json={"body": payload["body"]})
            ).status_code == 201
            assert (
                await client.post(path, json={**payload, "request_id": str(uuid4())})
            ).status_code == 201
            assert len(db.scalars(select(CustomerNote)).all()) == event.call_count == 4


@pytest.mark.asyncio
async def test_find_customer_by_note():
    from datetime import UTC, datetime

    company = uuid4()
    context = SimpleNamespace(
        company=SimpleNamespace(id=company), user=SimpleNamespace(id=uuid4()),
        active_branch=None, has_permission=lambda _: True,
    )
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_authorization_context] = lambda: context
    with Session(create_engine("sqlite://")) as db:
        db.connection().connection.create_function("concat_ws", -1, lambda sep, *xs: sep.join(x for x in xs if x))
        for model in (Customer, CustomerNote, CustomerContact, ServiceLocation):
            columns = ", ".join(f'"{col.name}"' for col in model.__table__.columns)
            db.connection().exec_driver_sql(f'CREATE TABLE "{model.__tablename__}" ({columns})')
        expected = set()
        for owner, archived, count in [(company, False, 21), (uuid4(), False, 1), (company, True, 1)]:
            customer = uuid4()
            db.add(Customer(
                id=customer, company_id=owner, customer_type="residential",
                customer_number="CUS-1", display_name="Test", normalized_name="test",
                notes="Context private", archived_at=datetime.now(UTC) if archived else None,
            ))
            for removed in (False, True):
                parent = {"customer_id": customer, "archived_at": datetime.now(UTC) if removed else None}
                db.add(CustomerContact(**parent, notes="Context private", mobile_phone="(727) 555-0101"))
                db.add(ServiceLocation(**parent, property_notes="Context private", nickname="Depot",
                                       address="12 Main", address_line_2="Unit 2", city="Largo"))
                db.add(ServiceLocation(**parent, property_notes="Different", nickname="Home", address="34 Oak"))
            for _ in range(count):
                key = uuid4()
                if count == 21:
                    expected.add(str(key))
                db.add(CustomerNote(id=key, customer_id=customer, body="Valve_% private"))
            db.add(CustomerNote(customer_id=customer, body="Valve X"))
        db.commit()
        session = SimpleNamespace(execute=AsyncMock(side_effect=db.execute))
        app.dependency_overrides[get_database_session] = lambda: session
        path = "/api/v1/customers/notes/search"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://offline"
        ) as client:
            for page in (1, 2):
                response = await client.post(path, json={"term": " valve_% ", "page": page})
                assert response.headers["cache-control"] == "private, no-store"
                assert "private" not in response.text
                assert response.json()["has_more"] == (page == 1)
                for row in response.json()["items"]:
                    expected.remove(row["id"])
            assert not expected
            for customer_query in ("Test", "CUS-1", "7275550101"):
                result = await client.post(path, json={"customer_query": customer_query})
                assert result.json()["has_more"] and "private" not in result.text
            assert not (await client.post(path, json={"customer_query": "Other", "term": "context"})).json()["items"]
            site = {"term": "context", "customer_query": "7275550101", "location_query": "12 Main Largo"}
            result = await client.post(path, json=site)
            assert "private" not in result.text
            (row,) = result.json()["items"]
            assert row["kind"] == "location" and row["address"].startswith("Depot, 12 Main, Unit 2, Largo")
            assert (await client.post(path, json={**site, "location_query": row["id"]})).json()["items"] == [row]
            assert not (await client.post(path, json={**site, "location_query": "Home"})).json()["items"]
            assert len((await client.post(path, json={"location_query": "Unit 2"})).json()["items"]) == 1
            matches = await client.post(path, json={"term": "context", "customer_query": "7275550101"})
            assert "private" not in matches.text
            results = matches.json()["items"]
            assert sorted(row["kind"] for row in results) == ["contact", "context", "location"]
            assert len({row["customer_id"] for row in results}) == 1
            assert (await client.post(path, json={"term": " "})).status_code == 422
            context.has_permission = lambda _: False
            assert (await client.post(path, json={"term": "valve"})).status_code == 403
