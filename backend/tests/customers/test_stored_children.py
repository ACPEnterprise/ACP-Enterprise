"""Read stored evidence with current write rules enforced only on input."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from app.customers.models import Customer, CustomerContact
from app.customers.repository import CustomerRepository
from app.customers.router import router
from app.customers.schemas import (
    ContactCreate,
    ContactResponse,
    ContactUpdate,
    ServiceLocationCreate,
    ServiceLocationResponse,
)
from app.customers.service import CustomerService
from app.database.session import get_database_session
from app.platform.permissions.dependencies import get_authorization_context
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.mark.parametrize(
    ("write", "read"),
    [
        (ContactCreate, ContactResponse),
        (ServiceLocationCreate, ServiceLocationResponse),
    ],
)
def test_stored_projection_includes_every_input_field(write, read):
    assert write.model_fields.keys() <= read.model_fields.keys()


@pytest.mark.asyncio
async def test_malformed_child_does_not_hide_the_record_or_relax_writes(monkeypatch):
    company_id, customer_id = uuid4(), uuid4()
    now = datetime.now(UTC)
    child = {
        "customer_id": customer_id,
        "created_at": now,
        "updated_at": now,
        "archived_at": None,
    }
    contact = SimpleNamespace(
        **child,
        id=uuid4(),
        first_name="Lee",
        last_name="Smith",
        title="Site lead",
        email="old invalid address",
        mobile_phone="ext 12",
        active=True,
        is_preferred=True,
        can_approve_work=False,
        notes="Use office entrance",
    )
    site = SimpleNamespace(
        **child,
        id=uuid4(),
        nickname=None,
        address="1 Lake",
        city="",
        state="FL",
        postal_code="33601",
        country="US",
        billing_address_override=False,
        sewer_septic="prior classification",
        active=True,
        is_primary=False,
    )
    other = SimpleNamespace(
        **{
            **vars(site),
            "id": uuid4(),
            "address": "2 Lake",
            "city": "Tampa",
            "sewer_septic": "sewer",
        }
    )
    customer = SimpleNamespace(
        id=customer_id,
        company_id=company_id,
        customer_number="CUS-1",
        customer_type="residential",
        status="active",
        display_name="West",
        preferred_contact_method="phone",
        primary_contact_id=contact.id,
        primary_contact=contact,
        contacts=[contact],
        locations=[site, other],
        first_name=None,
        last_name=None,
        business_name=None,
        primary_phone="7275550199",
        secondary_phone=None,
        email=None,
        is_vip=False,
        archived_at=None,
        created_at=now,
        updated_at=now,
        notes_history=[],
    )
    monkeypatch.setattr(
        CustomerRepository, "get_detail", AsyncMock(return_value=customer)
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=company_id), has_permission=lambda _: True
    )
    database = SimpleNamespace(
        scalars=AsyncMock(return_value=SimpleNamespace(all=list))
    )
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_database_session] = lambda: database
    app.dependency_overrides[get_authorization_context] = lambda: context
    path = f"/api/v1/customers/{customer_id}"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline"
    ) as client:
        response = await client.get(path)
        assert response.status_code == 200, response.text
        detail = response.json()
        assert detail["primary_phone"] == customer.primary_phone
        assert detail["preferred_contact"] is None
        assert detail["contacts"][0]["review_fields"] == ["email", "mobile_phone"]
        assert detail["contacts"][0]["notes"] == contact.notes
        assert detail["locations"][0]["review_fields"] == ["city", "sewer_septic"]
        assert detail["locations"][1]["review_fields"] == []
        for changes in (
            {"active": None},
            {"last_name": None},
            {"mobile_phone": "ext 12"},
        ):
            result = await client.patch(f"{path}/contacts/{contact.id}", json=changes)
            assert result.status_code == 422
        assert (
            await client.patch(f"{path}/locations/{site.id}", json={"city": ""})
        ).status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_pointer", [False, True])
async def test_preference_survives_notes_and_switches_atomically(
    monkeypatch, legacy_pointer
):
    company_id, customer_id = uuid4(), uuid4()
    old, new = UUID(int=2), UUID(int=1)
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        for model in (Customer, CustomerContact):
            columns = ", ".join(f'"{col.name}"' for col in model.__table__.columns)
            conn.exec_driver_sql(f'CREATE TABLE "{model.__tablename__}" ({columns})')
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX uq_customer_contacts_active_preferred "
            "ON customer_contacts(customer_id) WHERE is_preferred AND active "
            "AND archived_at IS NULL"
        )
    service = CustomerService()
    stage = Mock()
    monkeypatch.setattr(service, "_stage_event", stage)
    with Session(engine, expire_on_commit=False) as db:
        with db.begin():
            db.add(
                Customer(
                    id=customer_id,
                    company_id=company_id,
                    customer_type="residential",
                    customer_number="CUS-1",
                    display_name="Test",
                    normalized_name="test",
                    primary_contact_id=old,
                )
            )
            for key in (old, new):
                db.add(
                    CustomerContact(
                        id=key,
                        customer_id=customer_id,
                        first_name="Lee",
                        last_name="Smith",
                        email="lee@example.org",
                        active=True,
                        is_preferred=key == old and not legacy_pointer,
                    )
                )

        @asynccontextmanager
        async def transaction():
            with db.begin():
                yield

        session = SimpleNamespace(
            begin=transaction,
            add=db.add,
            scalar=AsyncMock(side_effect=db.scalar),
            scalars=AsyncMock(side_effect=db.scalars),
            flush=AsyncMock(side_effect=db.flush),
        )

        async def edit(key, **fields):
            await service.update_contact(
                session,
                context=SimpleNamespace(company=SimpleNamespace(id=company_id)),
                customer_id=customer_id,
                contact_id=key,
                data=ContactUpdate(**fields),
            )
            db.expire_all()

        await edit(old, notes="Call office")
        with db.begin():
            assert db.get(Customer, customer_id).primary_contact_id == old
        stage.side_effect = RuntimeError("event unavailable")
        with pytest.raises(RuntimeError, match="event unavailable"):
            await edit(new, is_preferred=True)
        with db.begin():
            assert db.get(Customer, customer_id).primary_contact_id == old
            assert db.get(CustomerContact, old).is_preferred == (not legacy_pointer)
            assert not db.get(CustomerContact, new).is_preferred
        stage.side_effect = None
        await edit(new, is_preferred=True)
        await edit(new, is_preferred=True)
        with db.begin():
            assert db.get(Customer, customer_id).primary_contact_id == new
            assert db.get(CustomerContact, new).is_preferred
            assert not db.get(CustomerContact, old).is_preferred
            assert db.get(CustomerContact, old).notes == "Call office"
        await edit(new, active=False)
        with db.begin():
            assert db.get(Customer, customer_id).primary_contact_id is None
            assert not db.get(CustomerContact, new).is_preferred
