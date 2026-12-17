"""Exercise the scoped CRM consent query with in-memory event rows."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.customers.launch import CustomerLaunchService
from app.customers.repository import CustomerRepository
from app.customers.schemas import ConsentChannel
from app.events.types import EventType
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.mark.asyncio
async def test_channel_filter_precedes_limit_and_keeps_customer_scope(monkeypatch):
    company, customer = uuid4(), uuid4()
    context = SimpleNamespace(company=SimpleNamespace(id=company), active_branch=None)
    monkeypatch.setattr(
        CustomerRepository, "get", AsyncMock(return_value=SimpleNamespace(id=customer))
    )

    with Session(create_engine("sqlite://")) as session:
        conn = session.connection()
        conn.exec_driver_sql(
            """CREATE TABLE business_events (
            id, company_id, branch_id, user_id, entity_id, entity_type,
            event_type, payload, correlation_id, occurred_at, created_at)"""
        )
        for index, (company_id, owner, channel) in enumerate(
            (
                (company, customer, "email"),
                (company, customer, "sms"),
                (company, customer, "sms"),
                (company, uuid4(), "email"),
                (uuid4(), customer, "email"),
            )
        ):
            conn.exec_driver_sql(
                "INSERT INTO business_events VALUES (?,?,NULL,NULL,?,?,?,?,?,?,?)",
                (
                    uuid4().hex,
                    company_id.hex,
                    owner.hex,
                    "customer",
                    EventType.CUSTOMER_CONSENT_RECORDED.value,
                    json.dumps(
                        {
                            "channel": channel,
                            "decision": "withdrawn",
                            "source": str(index),
                        }
                    ),
                    uuid4().hex,
                    f"2026-01-0{index + 1} 10:00:00",
                    "2026-01-01 00:00:00",
                ),
            )
        database = SimpleNamespace(scalars=AsyncMock(side_effect=session.scalars))
        service = CustomerLaunchService()

        async def read(**options):
            rows = await service.list_consents(
                database, context=context, customer_id=customer, limit=1, **options
            )
            return [row.source for row in rows]

        assert await read() == ["2"]
        assert await read(offset=1) == ["1"]
        assert await read(channel=ConsentChannel.EMAIL) == ["0"]
        assert await read(channel=ConsentChannel.EMAIL, offset=1) == []
