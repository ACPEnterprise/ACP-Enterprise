"""Execute the production directory predicate against small in-memory fixtures."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from app.customers.models import Customer, CustomerContact, ServiceLocation
from app.customers.repository import _directory_match
from app.customers.router import (
    CustomerReadContext,
    get_database_session,
    router,
    search_customers,
)
from app.customers.schemas import CustomerSearchQuery
from fastapi import FastAPI
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import sqlite
from sqlalchemy.orm import Session


@pytest.mark.parametrize(
    ("query", "ids"),
    [
        ("(727) 555-0123", [1]),
        ("+1 813 555 0456", [1]),
        ("dispatch1@EXAMPLE.ORG", [1]),
        ("María Chen", [1]),
        ("Maria Chen", [1]),
        ("Chen, Maria", [1]),
        ("Chen María", [1]),
        ("555 Lake Largo", [2]),
        ("89 Bay Drive, Bay City", [2]),
        ("555 Lake Bay City", []),
        ("Largo Lake", [2]),
        ("55 Lake Largo", []),
        ("55 Lake Rd", []),
        ("55 Lake", []),
        ("555 Lake Road", [2]),
        ("555 Lake Road, Largo", [2]),
        ("89 Bay Dr, Unit 4", [2]),
        ("89 Bay Dr Largo", []),
        ("612 Birch Street", []),
        ("612 Birch St", []),
        ("612 Birch Court St Petersburg", [2]),
        ("Lake % Largo", []),
        ("555 Lake Rd, Largo", [2]),
        ("555 Missing Street", []),
        ("pump HOUSE", [2]),
        ("A_1", [2]),
        ("%", []),
        ("727.555.9876", [2]),
        ("secondary@example.org", [2]),
        ("+1 (321) 555-0987", [2]),
        ("3215550", [2]),
        ("850-555-9870", [2]),
        ("555 9870", [2]),
        ("850 Lake", []),
        ("98", []),
    ],
)
def test_matches(query, ids):
    with closing(sqlite3.connect(":memory:")) as db:
        db.create_function(
            "concat_ws", -1, lambda sep, *parts: sep.join(p for p in parts if p)
        )
        db.executescript("""
        CREATE TABLE customers (id, company_id, customer_number, display_name, legal_name, business_name, email, normalized_email, first_name,last_name,normalized_name,normalized_primary_phone,normalized_secondary_phone,primary_phone,secondary_phone);
        CREATE TABLE customer_contacts(customer_id,first_name,last_name,email,normalized_email,normalized_phone,normalized_office_phone,title,relationship_or_role,phone,office_phone);
        CREATE TABLE service_locations(customer_id,address_line_1,address_line_2,city,postal_code,normalized_address,nickname);
        INSERT INTO customers (id,company_id,customer_number,first_name,last_name,normalized_name,email,normalized_primary_phone,normalized_secondary_phone) VALUES
          (1,1,'AB1','María','Chen','maria chen','dispatch1@example.org','+17275550123','8135550456'),
          (2,1,'A_1',NULL,NULL,NULL,NULL,NULL,NULL),
          (3,2,'A_1','María','Chen','maria chen','dispatch1@example.org','+17275550123','8135550456');
        INSERT INTO service_locations VALUES (2,'555 Lake Rd',NULL,'Largo',NULL,'555 lake rd largo','Pump House');
        INSERT INTO service_locations VALUES (2,'89 Bay Drive','Unit 4','Bay City',NULL,'89 bay drive unit 4 bay city','Office');
        INSERT INTO service_locations VALUES (2,'612 Birch Ct.',NULL,'St Petersburg',NULL,'612 birch ct st petersburg','Depot');
        INSERT INTO customer_contacts (customer_id,normalized_office_phone,email) VALUES (2,'+17275559876','secondary@example.org');
        UPDATE customers SET secondary_phone='(321) 555-0987',normalized_secondary_phone='' WHERE id=2;
        UPDATE customer_contacts SET phone='+1 (850) 555.9870' WHERE customer_id=2;
        """)
        statement = select(Customer.__table__.c.id).where(
            Customer.__table__.c.company_id == 1, _directory_match(query)
        )
        compiled = statement.compile(dialect=sqlite.dialect())
        result = db.execute(
            str(compiled), tuple(compiled.params[name] for name in compiled.positiontup)
        )
        assert [row[0] for row in result] == ids


@pytest.mark.asyncio
async def test_directory_returns_only_matching_sites_without_changing_primary():
    company = uuid4()
    context = SimpleNamespace(company=SimpleNamespace(id=company))
    with Session(create_engine("sqlite://"), expire_on_commit=False) as db:
        conn = db.connection()
        conn.connection.create_function(
            "concat_ws", -1, lambda sep, *parts: sep.join(p for p in parts if p)
        )
        for model in (Customer, CustomerContact, ServiceLocation):
            columns = ", ".join(f'"{col.name}"' for col in model.__table__.columns)
            conn.exec_driver_sql(f'CREATE TABLE "{model.__tablename__}" ({columns})')

        for owner in (uuid4(), company):
            customer = Customer(
                id=uuid4(),
                company_id=owner,
                customer_number="CUS-1",
                customer_type="residential",
                display_name="West",
                notes="do not project" * 1000,
                normalized_name="west",
                primary_phone="7275550123",
                secondary_phone="(321) 555-0934",
                email="office@example.com",
                is_vip=True,
            )
            db.add(customer)
            db.add(
                CustomerContact(
                    customer_id=customer.id,
                    first_name="Jess",
                    last_name="Smith",
                    title="Site lead",
                    relationship_or_role="Tenant",
                    mobile_phone="(813) 555.8765",
                    office_phone="7275550125",
                    normalized_office_phone="+17275550125",
                    is_preferred=True,
                    email="invalid address",
                    notes="private contact note",
                )
            )
            db.add(
                CustomerContact(
                    customer_id=customer.id,
                    first_name="Lee",
                    last_name="Smith",
                    active=False,
                    email="former@example.com",
                )
            )
            for index, nickname in enumerate(("Home", "Pump house", "Old pump house")):
                db.add(
                    ServiceLocation(
                        customer_id=customer.id,
                        nickname=nickname,
                        address=f"{index} Lake Rd",
                        address_line_2=f"Unit {index}",
                        city="Largo",
                        state="FL",
                        postal_code="33770",
                        active=index != 2,
                        is_primary=index == 0,
                        normalized_address=f"{index} lake rd unit {index} largo fl 33770",
                        gate_code="do not project",
                    )
                )
        db.commit()
        session = SimpleNamespace(
            scalar=AsyncMock(side_effect=db.scalar),
            scalars=AsyncMock(side_effect=db.scalars),
        )

        async def lookup(query):
            result = await search_customers(
                CustomerSearchQuery(query=query), context, session
            )
            assert result.total_count == 1
            item = result.items[0]
            assert item.id == customer.id
            assert item.primary_location.nickname == "Home"
            assert item.primary_phone == "7275550123" and item.is_vip
            assert item.email == "office@example.com"
            assert "do not project" not in result.model_dump_json()
            return [(site.nickname, site.active) for site in item.matching_locations]

        assert await lookup("pump HOUSE") == [
            ("Pump house", True),
            ("Old pump house", False),
        ]
        assert await lookup("Unit 2") == [("Old pump house", False)]
        assert await lookup("0 Lake Rd, Unit 0") == [("Home", True)]
        assert await lookup("1 Lake Rd, Largo") == [("Pump house", True)]
        assert await lookup("1 Lake Largo") == [("Pump house", True)]
        assert await lookup("2 Lake 33770") == [("Old pump house", False)]
        assert await lookup("West") == []
        assert await lookup(str(customer.id)) == []
        assert await lookup(None) == []
        for term, names in (
            ("Smith", ["Jess", "Lee"]),
            ("Smith, Jess", ["Jess"]),
            ("Smith Lee", ["Lee"]),
            ("(727) 555-0125", ["Jess"]),
            ("tenant", ["Jess"]),
            ("site lead", ["Jess"]),
            ("former@example.com", ["Lee"]),
            ("West", []),
        ):
            result = await search_customers(
                CustomerSearchQuery(query=term), context, session
            )
            (item,) = result.items
            assert item.preferred_contact is None
            assert [row.first_name for row in item.matching_contacts] == names
            assert all(row.customer_id == customer.id for row in item.matching_contacts)
            assert all(
                row.active == (row.first_name == "Jess")
                for row in item.matching_contacts
            )
            assert "private contact note" not in result.model_dump_json()
            assert "invalid address" not in result.model_dump_json()

        for query, customer_channels, contact_channels in (
            ("+1 321 555 0934", ["secondary_phone"], []),
            ("555-012", ["primary_phone"], [["office_phone"]]),
            ("(813) 555", [], [["mobile_phone"]]),
            ("former@example.com", [], [["email"]]),
            ("office@", ["email"], []),
            ("site lead", [], [[]]),
            ("West", [], []),
            (None, [], []),
        ):
            result = await search_customers(CustomerSearchQuery(query=query), context, session)
            (item,) = result.items
            assert item.matching_channels == customer_channels
            assert [row.matching_channels for row in item.matching_contacts] == contact_channels
            assert "8765" not in result.model_dump_json()
            assert "former@example.com" not in result.model_dump_json()

        async def filtered(**criteria):
            return await search_customers(CustomerSearchQuery(**criteria), context, session)

        home, pump, old = sorted(customer.locations, key=lambda site: site.address)
        jess = next(row for row in customer.contacts if row.first_name == "Jess")
        assert await lookup(str(pump.id).upper()) == [("Pump house", True)]
        assert await lookup(str(old.id)) == [("Old pump house", False)]
        assert not (await filtered(query=str(old.id), has_active_service_locations=True)).items
        assert not (await filtered(query=str(pump.id), location_query="Home")).items
        narrowed = await filtered(query=str(pump.id), location_query="Lake")
        assert [site.id for site in narrowed.items[0].matching_locations] == [pump.id]
        exact = await filtered(query=str(jess.id), location_query=str(old.id))
        (record,) = exact.items
        assert record.id == customer.id and record.primary_location.id == home.id
        assert [contact.id for contact in record.matching_contacts] == [jess.id]
        assert [site.id for site in record.matching_locations] == [old.id]
        assert not (await filtered(query=str(uuid4()))).items
        other = db.scalar(select(Customer).where(Customer.company_id != company))
        for foreign in (other.id, other.contacts[0].id, other.locations[0].id):
            assert not (await filtered(query=str(foreign))).items

        combined = await filtered(query="Smith", location_query="pump house", is_vip=True)
        (item,) = combined.items
        assert [c.first_name for c in item.matching_contacts] == ["Jess", "Lee"]
        assert [s.nickname for s in item.matching_locations] == ["Pump house", "Old pump house"]
        assert item.primary_location.nickname == "Home"
        active = await filtered(location_query="pump house", has_active_service_locations=True)
        assert [s.nickname for s in active.items[0].matching_locations] == ["Pump house"]
        assert not (await filtered(query="Smith", location_query="Old pump", has_active_service_locations=True)).items
        assert not (await filtered(query="Smith", location_query="Elsewhere")).items
        assert not (await filtered(query="West", is_vip=False)).items
        assert not (await filtered(location_query="pump house", has_active_service_locations=False)).items
        assert (await filtered(query="555-012", location_query="Unit 2")).items[0].matching_channels == ["primary_phone"]
        preferred = next(contact for contact in customer.contacts if contact.first_name == "Jess")
        preferred.is_preferred = False
        customer.primary_contact_id = preferred.id
        db.commit()
        assert (await filtered(has_preferred_contact=True)).total_count == 1
        assert not (await filtered(has_preferred_contact=False)).items
        preferred.active = False
        db.commit()
        assert not (await filtered(has_preferred_contact=True)).items
        assert (await filtered(has_preferred_contact=False)).total_count == 1

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_database_session] = lambda: session
        app.dependency_overrides[get_args(CustomerReadContext)[1].dependency] = lambda: context
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            params = {
                "query": "West",
                "location_query": "pump house",
                "has_preferred_contact": "false",
                "has_active_service_locations": "true",
                "is_vip": "true",
                "sort_by": "updated_at",
                "sort_direction": "desc",
            }
            path = "/api/v1/customers/search"
            response = await client.get(path, params=params)
            assert response.status_code == 200, response.text
            (row,) = response.json()["items"]
            assert row["id"] == str(customer.id)
            assert [site["nickname"] for site in row["matching_locations"]] == ["Pump house"]
            assert "do not project" not in response.text
            page = await client.get(path, params={**params, "page": 2})
            assert page.json()["total_count"] == 1 and page.json()["items"] == []
            excluded = await client.get(path, params={**params, "is_vip": "false"})
            assert excluded.json()["total_count"] == 0
            invalid = await client.get(path, params={"location_query": "x" * 301})
            assert invalid.status_code == 422

            assert row["primary_phone"] == "7275550123"
            assert row["secondary_phone"] == "(321) 555-0934"
            assert row["email"] == "office@example.com"
            # A preferred contact is not a customer-level channel. Preserve
            # its own contact details while omitting unset roster fields.
            customer.primary_phone = customer.secondary_phone = customer.email = None
            preferred.active = True
            preferred.is_preferred = True
            preferred.email = "dispatch.team@example.com"
            db.commit()
            roster = await client.get(path, params={"query": "West"})
            assert roster.status_code == 200, roster.text
            (contact_only,) = roster.json()["items"]
            assert not {"primary_phone", "secondary_phone", "email"} & contact_only.keys()
            assert contact_only["preferred_contact"]["mobile_phone"] == "(813) 555.8765"
            assert contact_only["preferred_contact"]["email"] == "dispatch.team@example.com"
            preferred.active = False
            preferred.is_preferred = False
            customer.archived_at = datetime.now(UTC)
            db.commit()
            assert (await client.get(path, params=params)).json()["items"] == []
            review = await client.get(path, params={
                "record_state": "archived", "query": "Smith", "location_query": "pump house",
            })
            assert review.status_code == 200, review.text
            (archived,) = review.json()["items"]
            assert archived["id"] == str(customer.id) and archived["company_id"] == str(company)
            assert archived["archived_at"] and archived["updated_at"]
            assert archived["primary_location"]["nickname"] == "Home"
            assert [site["active"] for site in archived["matching_locations"]] == [True, False]
            assert [contact["first_name"] for contact in archived["matching_contacts"]] == ["Jess", "Lee"]
            assert all(contact["customer_id"] == archived["id"] for contact in archived["matching_contacts"])
            assert "do not project" not in review.text and "private contact note" not in review.text
