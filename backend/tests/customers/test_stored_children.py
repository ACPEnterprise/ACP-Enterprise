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
from app.customers.search import customer_search_service
from app.customers.service import CustomerService, customer_service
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
    author = uuid4()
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
        notes_history=[
            SimpleNamespace(id=uuid4(), customer_id=customer_id, author_user_id=user_id,
                            body="Rear entry", created_at=now)
            for user_id in (author, uuid4(), None)
        ],
    )
    monkeypatch.setattr(
        CustomerRepository, "get_detail", AsyncMock(return_value=customer)
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=company_id), has_permission=lambda _: True
    )
    database = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [(author, "José")])),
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
        assert len(detail["note_history"]) == 3
        for note in detail["note_history"]:
            expected = "José" if note["author_user_id"] == str(author) else None
            assert note["author_display_name"] == expected
        database.execute.assert_awaited_once()
        assert detail["primary_phone"] == customer.primary_phone
        assert detail["preferred_contact"] is None
        assert detail["contacts"][0]["review_fields"] == ["email", "mobile_phone"]
        assert detail["contacts"][0]["notes"] == contact.notes
        assert detail["locations"][0]["review_fields"] == ["city", "sewer_septic"]
        assert detail["locations"][1]["review_fields"] == []
        assert "withheld_children" not in detail

        def copy_row(row, **changes):
            return SimpleNamespace(**{**vars(row), **changes})

        hidden = copy_row(contact, id=uuid4(), first_name="Hidden", email=None)
        customer.primary_contact_id = hidden.id
        customer.primary_contact = hidden
        customer.contacts.extend([
            hidden, copy_row(hidden, last_name=None),
            copy_row(contact, id=uuid4(), customer_id=uuid4(), first_name="Foreign"),
        ])
        customer.locations.extend([
            copy_row(site, id=uuid4(), address=None),
            copy_row(site, id=uuid4(), customer_id=uuid4(), address="Foreign"),
        ])
        customer.notes_history.extend([
            copy_row(customer.notes_history[0], id=uuid4(), created_at=None, body="Hidden"),
            copy_row(customer.notes_history[0], id=uuid4(), customer_id=uuid4(), body="Foreign"),
        ])
        partial = await client.get(path)
        assert partial.status_code == 200, partial.text
        visible = partial.json()
        assert visible["withheld_children"] == {"contacts": 3, "locations": 2, "notes": 2}
        for field in ("contacts", "locations", "note_history", "active_service_locations"):
            assert visible[field] == detail[field]
        monkeypatch.setattr(
            customer_search_service, "search", AsyncMock(return_value=([customer], 1))
        )
        directory = await client.get("/api/v1/customers/search")
        assert directory.status_code == 200, directory.text
        item = directory.json()["items"][0]
        assert item["withheld_children"] == {"contacts": 3, "locations": 2}
        assert item["primary_location"]["id"] == str(site.id)
        for payload in (item, visible):
            assert payload["primary_contact_id"] is None
            assert payload["preferred_contact"] is None
            assert payload["primary_phone"] == customer.primary_phone
            assert str(hidden.id) not in str(payload)
            assert "Foreign" not in str(payload) and "Hidden" not in str(payload)
        for section, excluded in (("contacts", 3), ("locations", 2)):
            rows = getattr(customer, section)
            monkeypatch.setattr(customer_service, f"list_{section}", AsyncMock(return_value=rows))
            response = await client.get(f"{path}/{section}")
            assert response.status_code == 200
            assert response.headers["X-Withheld-Count"] == str(excluded)
            assert response.json() == detail[section]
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


@pytest.mark.asyncio
async def test_contact_patch_preserves_flagged_fields_until_individually_corrected(monkeypatch):
    company, owner, primary, second = (uuid4() for _ in range(4))
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        for model in (Customer, CustomerContact):
            columns = ", ".join(f'"{col.name}"' for col in model.__table__.columns)
            conn.exec_driver_sql(f'CREATE TABLE "{model.__tablename__}" ({columns})')
    events = Mock()
    monkeypatch.setattr(customer_service, "_stage_event", events)
    with Session(engine, expire_on_commit=False) as db:
        with db.begin():
            db.add_all([
                Customer(id=owner, company_id=company, customer_type="residential",
                         customer_number="CUS-1", display_name="Test", normalized_name="test",
                         primary_contact_id=primary),
                CustomerContact(id=primary, customer_id=owner, first_name="A", last_name="West",
                                is_preferred=True, active=True, email="a@example.org"),
                CustomerContact(id=second, customer_id=owner, first_name="B", last_name="",
                                active=True, mobile_phone="ext 12", email="old address",
                                can_approve_work=True, title="  Lead  "),
            ])

        @asynccontextmanager
        async def transaction():
            with db.begin():
                yield

        session = SimpleNamespace(
            begin=transaction, scalar=AsyncMock(side_effect=db.scalar),
            scalars=AsyncMock(side_effect=db.scalars), flush=AsyncMock(side_effect=db.flush),
        )
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_database_session] = lambda: session
        context = SimpleNamespace(company=SimpleNamespace(id=company), has_permission=lambda _: True)
        app.dependency_overrides[get_authorization_context] = lambda: context
        path = f"/api/v1/customers/{owner}/contacts/{second}"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://offline") as client:
            saved = await client.patch(path, json={"notes": " Ring bell "})
            assert saved.status_code == 200, saved.text
            assert saved.json()["notes"] == "Ring bell" and saved.json()["title"] == "  Lead  "
            assert saved.json()["review_fields"] == ["email", "last_name", "mobile_phone"]
            assert events.call_args.kwargs["payload"]["changed_fields"] == ["notes"]
            assert (await client.patch(path, json={"can_approve_work": False})).status_code == 200
            for invalid in ({"email": "bad"}, {"mobile_phone": "123"}, {"last_name": " "},
                            {"can_approve_work": True}, {"is_preferred": True}):
                assert (await client.patch(path, json=invalid)).status_code == 422
            assert (await client.patch(path, json={"active": False})).status_code == 200
            assert (await client.patch(path, json={"active": True})).status_code == 422
            corrected = await client.patch(path, json={"email": "B@example.org"})
            assert corrected.json()["review_fields"] == ["last_name", "mobile_phone"]
            assert corrected.json()["mobile_phone"] == "ext 12"
            assert (await client.patch(path, json={"last_name": "West"})).status_code == 200
            with db.begin():
                assert db.get(Customer, owner).primary_contact_id == primary
                assert db.get(CustomerContact, primary).is_preferred
                assert not db.get(CustomerContact, second).can_approve_work
            restored = await client.patch(path, json={
                "mobile_phone": "(727) 555-0101", "active": True, "is_preferred": True,
            })
            assert restored.status_code == 200 and restored.json()["review_fields"] == []
        db.expire_all()
        repaired = db.get(CustomerContact, second)
        assert repaired.normalized_mobile_phone == "+17275550101"
        assert repaired.normalized_email == "b@example.org"
        assert db.get(Customer, owner).primary_contact_id == second
        assert not db.get(CustomerContact, primary).is_preferred
    engine.dispose()


@pytest.mark.asyncio
async def test_note_author_scope():
    company, customer, author, outside, unrelated = (uuid4() for _ in range(5))
    with create_engine("sqlite://").begin() as conn, Session(conn) as session:
        for table in ("users(id,display_name)", "memberships(user_id,company_id)",
                      "customers(id,company_id)", "customer_notes(author_user_id,customer_id)"):
            conn.exec_driver_sql(f"CREATE TABLE {table}")
        conn.exec_driver_sql("INSERT INTO customers VALUES (?,?)", (customer.hex, company.hex))
        for user in (author, outside, unrelated):
            conn.exec_driver_sql("INSERT INTO users VALUES (?,?)", (user.hex, "Staff"))
            conn.exec_driver_sql("INSERT INTO memberships VALUES (?,?)",
                                 (user.hex, company.hex if user != outside else uuid4().hex))
            conn.exec_driver_sql("INSERT INTO customer_notes VALUES (?,?)",
                                 (user.hex, customer.hex if user != unrelated else uuid4().hex))
        db = SimpleNamespace(execute=AsyncMock(side_effect=session.execute))
        names = await CustomerRepository.note_authors(db, company_id=company, customer_id=customer)
        assert names == {author: "Staff"}
