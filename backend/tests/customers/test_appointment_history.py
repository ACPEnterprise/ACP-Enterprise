from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from app.customers.appointment_history import router
from app.customers.models import Customer, CustomerContact, ServiceLocation
from app.database.session import get_database_session
from app.platform.permissions.codes import CustomerPermission, SchedulingPermission
from app.platform.permissions.dependencies import get_authorization_context
from app.scheduling.models import Appointment
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql


@pytest.fixture
def history():
    engine = create_engine("sqlite://")
    company, branch, customer, site, wrong = [uuid4() for _ in range(5)]
    permissions = {CustomerPermission.READ, SchedulingPermission.READ}
    context = SimpleNamespace(
        user=SimpleNamespace(id=uuid4()),
        company=SimpleNamespace(id=company),
        active_branch=SimpleNamespace(id=branch, company_id=company),
        authorized_branch_ids={branch},
        has_permission=permissions.__contains__,
    )
    app = FastAPI()
    app.include_router(router)
    with engine.begin() as conn:
        conn.connection.create_function(
            "concat_ws", -1, lambda sep, *args: sep.join(filter(None, args))
        )
        for model in (Customer, CustomerContact, ServiceLocation, Appointment):
            columns = ",".join(f'"{col.name}"' for col in model.__table__.columns)
            conn.exec_driver_sql(f"CREATE TABLE {model.__tablename__} ({columns})")
        conn.exec_driver_sql(
            "INSERT INTO customers(id,company_id,display_name,customer_number) VALUES(?,?,?,?)",
            (customer.hex, company.hex, "Ada", "CUS-100001"),
        )
        conn.exec_driver_sql(
            "INSERT INTO service_locations(id,customer_id,active,address_line_1,city) VALUES(?,?,0,?,?)",
            [
                (site.hex, customer.hex, "12 Oak", "Boston"),
                (wrong.hex, uuid4().hex, "Private", "Elsewhere"),
            ],
        )
        conn.exec_driver_sql(
            "INSERT INTO customer_contacts(customer_id, phone) VALUES(?,?)", (customer.hex, "7275550101")
        )
        for index in range(24):
            conn.exec_driver_sql(
                """INSERT INTO appointments(id,company_id,branch_id,customer_id,service_location_id,
                   appointment_number,status,arrival_window_start_at,arrival_window_end_at,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    uuid4().hex,
                    (uuid4() if index == 23 else company).hex,
                    (uuid4() if index == 22 else branch).hex,
                    customer.hex,
                    (wrong if index == 21 else site).hex,
                    f"APT-{index:06d}",
                    "draft" if index == 21 else "completed",
                    None if index == 21 else f"1999-01-{index + 1:02d} 09:00:00",
                    None if index == 21 else f"1999-01-{index + 1:02d} 10:00:00",
                    "2026-01-01 12:00:00",
                ),
            )

        async def execute(statement):
            statement.compile(dialect=postgresql.dialect())
            return conn.execute(statement)

        app.dependency_overrides[get_database_session] = lambda: SimpleNamespace(
            execute=execute
        )
        app.dependency_overrides[get_authorization_context] = lambda: context

        async def search(**body):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://offline"
            ) as client:
                return await client.post("/appointments/search", json=body)

        yield SimpleNamespace(
            search=search,
            customer=str(customer),
            site=str(site),
            wrong=str(wrong),
            branch=str(branch),
            permissions=permissions,
        )


@pytest.mark.asyncio
async def test_site_pages(history):
    scope = {
        "customer_id": history.customer,
        "service_location_id": history.site,
        "status": "completed",
    }
    first = await history.search(**scope)
    assert first.headers["cache-control"] == "private, no-store"
    assert first.json()["has_more"] and len(first.json()["items"]) == 20
    last = (await history.search(**scope, page=2)).json()
    assert not last["has_more"]
    assert [r["appointment_number"] for r in first.json()["items"] + last["items"]] == [
        f"APT-{i:06d}" for i in reversed(range(21))
    ]


@pytest.mark.asyncio
async def test_missing_site_ownership(history):
    result = (
        await history.search(customer_id=history.customer, status="unscheduled")
    ).json()
    (row,) = result["items"]
    assert row["service_location_id"] is None and row["address"] == ""
    assert row["appointment_number"] == "APT-000021"
    assert not (
        await history.search(
            customer_id=history.customer, service_location_id=history.wrong
        )
    ).json()["items"]


@pytest.mark.asyncio
async def test_directory(history):
    params = {"branch_id": history.branch, "location_query": "12 Oak Boston"}
    assert (await history.search(**params)).json()["has_more"]
    assert (await history.search(branch_id=history.branch, location_query=history.site)).json()["has_more"]
    assert not (await history.search(branch_id=history.branch, location_query=history.wrong)).json()["items"]
    last = (await history.search(**params, customer_query="Ada", page=2)).json()
    assert [item["appointment_number"] for item in last["items"]] == ["APT-000000"]
    assert not (await history.search(**params, term="APT-000021")).json()["items"]
    assert not (await history.search(branch_id=history.branch, location_query="Private")).json()["items"]
    for term in ("Ada", "(727) 555-0101"):
        result = await history.search(branch_id=history.branch, customer_query=term)
        assert result.json()["has_more"]
        result = await history.search(branch_id=history.branch, customer_query=term, term="APT-000001")
        assert len(result.json()["items"]) == 1
    assert not (await history.search(branch_id=history.branch, customer_query="Other", term="Oak")).json()["items"]
    for term in ["apt-000001", "12 Oak, Boston", "Ada", "cus-100001"]:
        result = (await history.search(branch_id=history.branch, term=term)).json()
        assert any(r["address"] == "12 Oak, Boston" for r in result["items"])
    for term in ["%", "_", "Private", "APT-000022", "APT-000023"]:
        assert not (await history.search(branch_id=history.branch, term=term)).json()[
            "items"
        ]


@pytest.mark.asyncio
async def test_scope(history):
    assert (await history.search(term="Ada")).status_code == 422
    assert (await history.search(branch_id=history.branch, term=" ")).status_code == 422
    assert (await history.search(branch_id=str(uuid4()), term="Ada")).status_code == 403
    for permission in list(history.permissions):
        history.permissions.remove(permission)
        assert (await history.search(customer_id=history.customer)).status_code == 403
        history.permissions.add(permission)
