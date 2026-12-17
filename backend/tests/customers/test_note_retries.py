"""Exercise customer note retry, identity, and event boundaries offline."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from app.customers.launch import customer_launch_service
from app.customers.models import Customer, CustomerNote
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
