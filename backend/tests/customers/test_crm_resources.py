from contextlib import asynccontextmanager
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from app.customers.files import (
    LIMIT,
    archives,
    captions,
    files,
    job_links,
    links,
    router,
)
from app.customers.models import Customer, CustomerContact
from app.database.session import get_database_session
from app.events.models import BusinessEvent
from app.platform.permissions.codes import CustomerPermission, JobPermission
from app.platform.permissions.dependencies import get_authorization_context
from fastapi import FastAPI
from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session

PDF = b"%PDF-1.4\nfixture\n%%EOF"


class Offline:
    def __init__(self, session):
        self.session = session

    @asynccontextmanager
    async def begin(self):
        with self.session.begin():
            yield

    def add(self, record):
        self.session.add(record)

    async def execute(self, query):
        return self.session.execute(query)

    async def scalar(self, query):
        return self.session.scalar(query)


@pytest.fixture
def fixture():
    engine = create_engine("sqlite://")
    company, branch, first, second = uuid4(), uuid4(), uuid4(), uuid4()
    permissions = {CustomerPermission.READ, CustomerPermission.MANAGE}
    active = SimpleNamespace(id=branch, company_id=company)
    context = SimpleNamespace(
        company=SimpleNamespace(id=company),
        active_branch=active,
        authorized_branch_ids={branch},
        user=SimpleNamespace(id=uuid4()),
        has_permission=permissions.__contains__,
    )
    app = FastAPI()
    from app.customers.payment_activity import router as activity
    from app.customers.router import router as customer_router
    from app.platform.users.models import User

    app.include_router(customer_router)
    app.include_router(activity)
    app.include_router(router)

    async def db():
        with Session(engine) as session:
            yield Offline(session)

    async def auth():
        return context

    app.dependency_overrides[get_database_session] = db
    app.dependency_overrides[get_authorization_context] = auth
    with engine.begin() as conn:
        for model in (Customer, CustomerContact, BusinessEvent, User):
            columns = ", ".join(f'"{col.name}"' for col in model.__table__.columns)
            conn.exec_driver_sql(f'CREATE TABLE "{model.__tablename__}" ({columns})')
        conn.connection.create_function("concat_ws", -1, lambda sep, *xs: sep.join(x for x in xs if x))
        for key in (first, second):
            conn.exec_driver_sql(
                "INSERT INTO customers (id, company_id, archived_at, customer_number, display_name) VALUES (?,?,NULL,?,?)",
                (key.hex, company.hex, "CUS-" + key.hex[:8], "Sample"),
            )
        conn.exec_driver_sql(
            "CREATE TABLE service_locations (id, customer_id, active, archived_at)"
        )
        files.create(conn)
        links.create(conn)
        captions.create(conn)
        archives.create(conn)
    with engine.connect() as conn:
        yield SimpleNamespace(
            client=httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://offline"
            ),
            first=first,
            second=second,
            url=f"/{first}/files",
            other=f"/{second}/files",
            params={"branch_id": str(branch)},
            context=context,
            permissions=permissions,
            conn=conn,
        )
    engine.dispose()


def headers(data=PDF):
    return {
        "Content-Type": "application/octet-stream",
        "X-File-Name": "proposal%20copy.pdf",
        "X-Content-SHA256": sha256(data).hexdigest(),
    }


@pytest.mark.asyncio
async def test_customer_file_roundtrip(fixture):
    f = fixture
    async with f.client as client:
        result = await client.post(
            f.url, params=f.params, headers=headers(), content=PDF
        )
        assert result.status_code == 201, result.text
        duplicate = await client.post(
            f.url,
            params=f.params,
            headers={**headers(), "X-File-Name": "copy.pdf"},
            content=PDF,
        )
        assert duplicate.status_code == 200 and duplicate.json() == result.json()
        assert result.json()["filename"] == "proposal copy.pdf"
        page = await client.get(f.url, params=f.params)
        assert page.json() == {"items": [result.json()], "has_more": False}
        assert "content" not in page.json()["items"][0]
        path = "/" + result.json()["id"]
        f.permissions.remove(CustomerPermission.MANAGE)
        assert (
            await client.post(f.url, params=f.params, headers=headers(), content=PDF)
        ).status_code == 403
        response = await client.get(f.url + path, params=f.params)
        assert response.content == PDF
        assert "attachment;" in response.headers["Content-Disposition"]
        assert "no-store" in response.headers["Cache-Control"]
        assert (await client.get(f.other + path, params=f.params)).status_code == 404
        assert (
            await client.get(f.url + path, params={"branch_id": str(uuid4())})
        ).status_code == 403
        original = f.context.active_branch.id
        new = uuid4()
        f.context.active_branch.id = new
        f.context.authorized_branch_ids = {new}
        assert (
            await client.get(f.url + path, params={"branch_id": str(new)})
        ).status_code == 404
        f.context.active_branch.id = original
        f.context.authorized_branch_ids = {original}
        f.conn.execute(
            update(files).values(content=PDF.replace(b"fixture", b"altered"))
        )
        f.conn.commit()
        assert (await client.get(f.url + path, params=f.params)).status_code == 409
        f.conn.exec_driver_sql("UPDATE customers SET archived_at=1")
        f.conn.commit()
        assert (await client.get(f.url, params=f.params)).status_code == 404
        f.permissions.clear()
        assert (await client.get(f.url, params=f.params)).status_code == 403


@pytest.mark.asyncio
async def test_denials(fixture):
    f = fixture
    async with f.client as client:
        for patch, code in [
            ({"X-File-Name": "..%2Fbad.pdf"}, 415),
            ({"X-File-Name": "x%0D%0A.pdf"}, 415),
            ({"X-File-Name": "x.jpeg"}, 415),
            ({"Content-Length": str(LIMIT + 1)}, 413),
            ({"X-Content-SHA256": "0" * 64}, 422),
        ]:
            result = await client.post(
                f.url, params=f.params, headers={**headers(), **patch}, content=PDF
            )
            assert result.status_code == code
        assert (await client.get(f.url, params=f.params)).json()["items"] == []
        f.context.company.id = uuid4()
        f.context.active_branch.company_id = f.context.company.id
        assert (
            await client.post(f.url, params=f.params, headers=headers(), content=PDF)
        ).status_code == 404


@pytest.mark.asyncio
async def test_photo_and_pagination(fixture):
    from base64 import b64decode

    data = b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    f = fixture
    async with f.client as client:
        result = await client.post(
            f.url,
            params=f.params,
            headers={**headers(data), "X-File-Name": "caf%C3%A9.png"},
            content=data,
        )
        assert result.status_code == 201
        assert result.json()["media_type"] == "image/png"
        photo = await client.get(f.url + "/" + result.json()["id"], params=f.params)
        assert photo.content == data
        assert "caf%C3%A9.png" in photo.headers["content-disposition"]
        for i in range(20):
            pdf = PDF.replace(b"fixture", str(i).encode())
            assert (
                await client.post(
                    f.url, params=f.params, headers=headers(pdf), content=pdf
                )
            ).status_code == 201
        page = (await client.get(f.url, params=f.params)).json()
        assert len(page["items"]) == 20 and page["has_more"]
        last = (await client.get(f.url, params={**f.params, "page": 2})).json()
        assert last == {"items": [result.json()], "has_more": False}

        # Filter the whole collection, including files beyond the first page.
        match = await client.get(f.url, params={**f.params, "filename": " CAFé.PNG "})
        assert match.json() == last
        photos = await client.get(f.url, params={**f.params, "category": "photos"})
        assert photos.json() == last
        documents = await client.get(
            f.url, params={**f.params, "category": "documents"}
        )
        assert len(documents.json()["items"]) == 20
        assert not documents.json()["has_more"]
        combined = await client.get(
            f.url, params={**f.params, "category": "documents", "filename": "caf"}
        )
        assert combined.json() == {"items": [], "has_more": False}
        invalid = await client.get(f.url, params={**f.params, "category": "unknown"})
        assert invalid.status_code == 422
        for value in ("%", "_", "absent"):
            empty = await client.get(f.url, params={**f.params, "filename": value})
            assert empty.json() == {"items": [], "has_more": False}
        other = await client.get(f.other, params={**f.params, "filename": "proposal"})
        assert other.json() == {"items": [], "has_more": False}
        too_long = await client.get(f.url, params={**f.params, "filename": "x" * 181})
        assert too_long.status_code == 422


def test_postgres_migration_offline():
    from io import StringIO
    from pathlib import Path
    from runpy import run_path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = (
        Path(__file__).resolve().parents[2]
        / "alembic/versions/b8512f7ac469_customer_files.py"
    )
    migration = run_path(str(path))
    out = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": out}
    )
    with Operations.context(context):
        migration["upgrade"]()
        location_migration = run_path(
            str(path.with_name("d35f9743c2a8_customer_file_locations.py"))
        )
        assert location_migration["down_revision"] == migration["revision"]
        location_migration["upgrade"]()
        caption_migration = run_path(
            str(path.with_name("f6912854dc71_customer_file_captions.py"))
        )
        assert caption_migration["down_revision"] == location_migration["revision"]
        caption_migration["upgrade"]()
        archive_migration = run_path(
            str(path.with_name("713f84cd5e62_customer_file_archives.py"))
        )
        assert archive_migration["down_revision"] == caption_migration["revision"]
        archive_migration["upgrade"]()
        job_migration = run_path(str(path.with_name("e27a30c16bd9_customer_file_jobs.py")))
        assert job_migration["down_revision"] == archive_migration["revision"]
        job_migration["upgrade"]()
        job_migration["downgrade"]()
        archive_migration["downgrade"]()
        caption_migration["downgrade"]()
        location_migration["downgrade"]()
        migration["downgrade"]()
    sql = out.getvalue()
    # A role restricted to one branch must never mistake hidden rows for
    # an empty table. Hold the lock until the guarded drop in the same transaction.
    start = 0
    for table in (
        "customer_file_jobs", "customer_file_archives", "customer_file_captions",
        "customer_file_locations", "customer_files",
    ):
        end = sql.index(f"DROP TABLE {table};", start)
        guard = sql[start:end]
        steps = (
            f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE",
            "current_setting('row_security')",
            "set_config('row_security', 'off', true)",
            f"IF EXISTS (SELECT 1 FROM {table})",
            "RAISE EXCEPTION",
            "set_config('row_security', prior_rls, true)",
        )
        for step in steps:
            assert step in guard, (table, step)
            guard = guard.split(step, 1)[1]
        start = end + len(f"DROP TABLE {table};")
    assert sql.count("DROP TABLE customer_file") == 5
    assert "ALTER TABLE customer_file_jobs FORCE ROW LEVEL SECURITY" in sql
    assert "REFERENCES jobs (company_id, branch_id, id)" in sql
    assert sql.index("IF EXISTS (SELECT 1 FROM customer_file_jobs)") < sql.index("DROP TABLE customer_file_jobs")
    assert "ALTER TABLE customer_file_locations FORCE ROW LEVEL SECURITY" in sql
    assert "REFERENCES service_locations (id, customer_id)" in sql
    assert "REFERENCES customer_files (company_id, branch_id, customer_id, id)" in sql
    assert "ALTER TABLE customer_file_captions FORCE ROW LEVEL SECURITY" in sql
    assert "DROP TABLE customer_file_captions" in sql
    assert "ALTER TABLE customer_file_archives FORCE ROW LEVEL SECURITY" in sql
    assert "set_config('row_security', 'off', true)" in sql
    assert sql.index("IF EXISTS (SELECT 1 FROM customer_file_archives)") < sql.index("DROP TABLE customer_file_archives")
    assert "DROP TABLE customer_file_locations" in sql
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert sql.count("acp_rls_branch_allowed(branch_id)") == 10
    assert sql.count("company_id = acp_rls_company_id()") == 10
    assert "content BYTEA NOT NULL" in sql
    assert (
        "FOREIGN KEY(company_id, customer_id) REFERENCES customers (company_id, id)"
        in sql
    )
    assert (
        "FOREIGN KEY(company_id, branch_id) REFERENCES branches (company_id, id)" in sql
    )


@pytest.mark.asyncio
async def test_receipt_history(fixture):
    from app.platform.permissions.codes import InvoicePermission, PaymentPermission

    f = fixture
    run = f.conn.exec_driver_sql
    for table, fields in (
        ("payment_receipts", "customer_id"),
        ("payment_refunds", "receipt_id,amount,status,created_at"),
        ("invoices", "customer_id,invoice_number"),
        (
            "invoice_manual_payment_receipts",
            "customer_id,invoice_id,payment_method,amount",
        ),
        (
            "ar_ledger_entries",
            "customer_id,invoice_id,source_id,entry_type,amount,occurred_at",
        ),
    ):
        run(f"CREATE TABLE {table} (id,company_id,branch_id,currency,{fields})")
    branch = f.context.active_branch.id.hex
    company = f.context.company.id.hex
    owner = (company, branch, "USD")
    customer = f.first.hex
    invoice, manual, receipt = [uuid4() for i in range(3)]
    date = "2026-01-01 13:30:00"
    run(
        "INSERT INTO invoices VALUES(?,?,?,?,?,?)",
        (invoice.hex, *owner, customer, "INV-000111"),
    )
    run(
        "INSERT INTO payment_receipts VALUES(?,?,?,?,?)",
        (receipt.hex, *owner, customer),
    )
    run(
        "INSERT INTO invoice_manual_payment_receipts VALUES(?,?,?,?,?,?,?,?)",
        (manual.hex, *owner, customer, invoice.hex, "check", 120.50),
    )
    for key, kind, amount in (
        (manual, "payment_application", -120.5),
        (receipt, "payment_application", -55),
        (receipt, "application_reversal", 5),
    ):
        run(
            "INSERT INTO ar_ledger_entries VALUES(?,?,?,?,?,?,?,?,?,?)",
            (uuid4().hex, *owner, customer, invoice.hex, key.hex, kind, amount, date),
        )
    for tenant in (
        owner,
        (company, uuid4().hex, "USD"),
        (company, branch, "EUR"),
        (uuid4().hex, branch, "USD"),
    ):
        run(
            "INSERT INTO payment_refunds VALUES(?,?,?,?,?,?,?,?)",
            (uuid4().hex, *tenant, receipt.hex, 10.03, "reconciliation_required", date),
        )
    f.conn.commit()
    url = f"/{f.first}/payment-activity/"
    async with f.client as client:
        assert (await client.get(url + "refunds")).status_code == 403
        f.permissions.add(PaymentPermission.READ)
        assert (await client.get(url + "applications")).status_code == 403
        refund = (await client.get(url + "refunds")).json()["items"]
        assert (
            len(refund) == 1
            and refund[0]["needs_review"]
            and refund[0]["amount"] == "10.03"
        )
        assert refund[0]["receipt_id"] == str(receipt)
        assert (await client.get(f"/{f.second}/payment-activity/refunds")).json()[
            "items"
        ] == []
        f.permissions.add(InvoicePermission.READ)
        entries = (await client.get(url + "applications")).json()["items"]
        assert len(entries) == 3 and not any(item["needs_review"] for item in entries)
        by_amount = {item["amount"]: item for item in entries}
        assert (
            by_amount["120.50"]["payment_method"] == "check"
            and by_amount["120.50"]["receipt_id"] is None
        )
        assert by_amount["5.00"]["status"] == "application_reversal"
        assert by_amount["55.00"]["receipt_id"] == str(receipt)
        run("UPDATE invoices SET customer_id=?", (f.second.hex,))
        f.conn.commit()
        entries = (await client.get(url + "applications")).json()["items"]
        assert all(
            item["needs_review"] and not item["receipt_id"] and not item["invoice_id"]
            for item in entries
        )
        f.context.authorized_branch_ids.clear()
        assert (await client.get(url + "applications")).json()["items"] == []


@pytest.mark.asyncio
async def test_customer_file_retry_after_interruption(fixture):
    """Resend an unacknowledged upload and verify independently stored same-name files."""
    f = fixture
    newer = PDF.replace(b"fixture", b"updated")
    async with f.client as client:

        async def send(data):
            return await client.post(
                f.url, params=f.params, headers=headers(data), content=data
            )

        first = await send(PDF)
        second = await send(newer)
        assert first.status_code == second.status_code == 201
        original, replacement = first.json(), second.json()
        assert original["filename"] == replacement["filename"]
        assert original["id"] != replacement["id"]
        resumed = await send(PDF)
        assert resumed.status_code == 200 and resumed.json() == original
        listing = await client.get(f.url, params=f.params)
        assert {item["id"] for item in listing.json()["items"]} == {
            original["id"],
            replacement["id"],
        }

        f.conn.execute(
            update(files)
            .where(files.c.sha256 == original["sha256"])
            .values(content=newer)
        )
        f.conn.commit()
        assert (await send(PDF)).status_code == 409
        assert (
            await client.get(f.url + "/" + original["id"], params=f.params)
        ).status_code == 409
        good = await client.get(f.url + "/" + replacement["id"], params=f.params)
        assert good.content == newer
        assert good.headers["X-Content-SHA256"] == sha256(newer).hexdigest()
        assert (await send(newer)).json() == replacement


def add_site(f, customer, active=True):
    site = uuid4()
    f.conn.exec_driver_sql(
        "INSERT INTO service_locations VALUES (?,?,?,NULL)",
        (site.hex, customer.hex, active),
    )
    f.conn.commit()
    return str(site)


@pytest.mark.asyncio
async def test_site_file_links(fixture):
    f = fixture
    first = add_site(f, f.first)
    second = add_site(f, f.first)
    async with f.client as client:

        async def upload(site):
            return await client.post(
                f.url,
                params={**f.params, "location_id": site},
                headers=headers(),
                content=PDF,
            )

        saved = await upload(first)
        assert saved.status_code == 201
        assert saved.json()["location_ids"] == [first]
        duplicate = await upload(second)
        assert duplicate.status_code == 200
        assert duplicate.json()["id"] == saved.json()["id"]
        assert duplicate.json()["location_ids"] == sorted([first, second])
        assert (await upload(second)).json() == duplicate.json()
        path = f.url + "/" + saved.json()["id"]
        selected = {**f.params, "location_id": [first, second]}
        assert (await client.get(path, params=selected)).content == PDF
        assert (await client.get(path, params={**selected, "location_id": [first, first]})).status_code == 422
        link = path + "/locations/" + second
        for _ in range(2):
            removed = await client.delete(link, params=f.params)
            assert removed.json() == {**saved.json(), "archive_version": 2}
        params = {
            **f.params,
            "location_id": second,
            "filename": "proposal",
            "category": "documents",
        }
        assert (await client.get(f.url, params=params)).json()["items"] == []
        stale = await client.get(path, params={**selected, "expected_version": 2})
        assert stale.status_code == 404 and PDF not in stale.content
        assert (await client.get(path, params={**f.params, "location_id": first})).content == PDF
        for _ in range(2):
            added = await client.put(link, params=f.params)
            assert added.json() == {**duplicate.json(), "archive_version": 3}
        assert (await client.get(f.url, params=params)).json()["items"] == [
            added.json()
        ]
        assert (await client.get(f.url, params=f.params)).json()["items"] == [
            added.json()
        ]
        assert (await client.get(path, params=f.params)).content == PDF


@pytest.mark.asyncio
async def test_site_file_scope(fixture):
    f = fixture
    site = add_site(f, f.first)
    wrong = add_site(f, f.second)
    inactive = add_site(f, f.first, False)
    async with f.client as client:
        for location, active in ((site, True), (inactive, False)):
            listing = await client.get(f.url, params={**f.params, "location_id": location})
            assert listing.json() == {
                "items": [], "has_more": False, "location_id": location, "location_active": active,
            }
        for invalid in (wrong, inactive):
            response = await client.post(
                f.url,
                params={**f.params, "location_id": invalid},
                headers=headers(),
                content=PDF,
            )
            assert response.status_code == 404
        assert (await client.get(f.url, params=f.params)).json()["items"] == []
        assert (
            await client.get(f.url, params={**f.params, "location_id": wrong})
        ).status_code == 404
        file = (
            await client.post(f.url, params=f.params, headers=headers(), content=PDF)
        ).json()
        path = "/" + file["id"] + "/locations/"
        assert (
            await client.put(f.other + path + wrong, params=f.params)
        ).status_code == 404
        assert (
            await client.put(f.url + path + wrong, params=f.params)
        ).status_code == 404
        assert (
            await client.put(f.url + path + inactive, params=f.params)
        ).status_code == 404
        link = f.url + path + site
        assert (
            await client.put(link, params={"branch_id": str(uuid4())})
        ).status_code == 403
        f.permissions.remove(CustomerPermission.MANAGE)
        for method in (client.put, client.delete):
            assert (await method(link, params=f.params)).status_code == 403
        assert (await client.get(f.url, params=f.params)).json()["items"][0][
            "location_ids"
        ] == []


@pytest.mark.asyncio
async def test_site_file_rollback(fixture):
    f = fixture
    site = add_site(f, f.first)
    f.conn.exec_driver_sql(
        "CREATE TRIGGER reject_site BEFORE INSERT ON customer_file_locations BEGIN SELECT RAISE(ABORT, 'failed'); END"
    )
    f.conn.commit()
    from sqlalchemy.exc import IntegrityError

    async with f.client as client:
        with pytest.raises(IntegrityError):
            await client.post(
                f.url,
                params={**f.params, "location_id": site},
                headers=headers(),
                content=PDF,
            )
        assert (await client.get(f.url, params=f.params)).json()["items"] == []


@pytest.mark.asyncio
async def test_branch_file_search(fixture):
    f = fixture
    async with f.client as client:
        for i in range(21):
            data = PDF.replace(b"fixture", str(i).encode())
            saved = await client.post(
                f.url if i else f.other,
                params=f.params,
                headers=headers(data),
                content=data,
            )
            assert saved.status_code == 201
            if i == 0:
                oldest = saved.json()
        path = "/files/search"
        params = {**f.params, "filename": " PROPOSAL "}
        first = await client.get(path, params=params)
        assert first.headers["cache-control"] == "private, no-store"
        assert len(first.json()["items"]) == 20 and first.json()["has_more"]
        assert "sha256" not in first.text and "content" not in first.text
        second = (await client.get(path, params={**params, "page": 2})).json()
        assert not second["has_more"] and len(second["items"]) == 1
        item = second["items"][0]
        assert item["id"] == oldest["id"] and item["customer_id"] == str(f.second)
        assert item["customer_number"] == "CUS-" + f.second.hex[:8]
        f.conn.exec_driver_sql(
            "INSERT INTO customer_contacts (customer_id, first_name, last_name, phone) VALUES (?,?,?,?)",
            (f.second.hex, "Taylor", "Wells", "727-555-0157"),
        )
        f.conn.commit()
        for term in (str(f.second), item["customer_number"], "Wells, Taylor", "(727) 555-0157"):
            scoped = await client.get(path, params={**f.params, "customer_query": term})
            assert scoped.status_code == 200, scoped.text
            assert scoped.json()["items"] == [item] and not scoped.json()["has_more"]
            assert scoped.json()["customer_query"] == term
        exact = {**f.params, "file_id": item["id"]}
        assert (await client.get(f.url, params=exact)).json()["items"] == []
        assert (await client.get(f.other, params=exact)).json()["items"] == [oldest]
        assert (await client.get(path, params={**f.params, "filename": "%"})).json()[
            "items"
        ] == []
        assert (
            await client.get(path, params={**f.params, "filename": " "})
        ).status_code == 422
        assert (
            await client.get(path, params={**params, "branch_id": str(uuid4())})
        ).status_code == 403
        f.conn.exec_driver_sql(
            "UPDATE customers SET archived_at = 1 WHERE id = ?", (f.second.hex,)
        )
        f.conn.commit()
        assert not (await client.get(path, params=params)).json()["has_more"]
        f.permissions.clear()
        assert (await client.get(path, params=params)).status_code == 403


@pytest.mark.asyncio
async def test_site_file_move(fixture):
    from sqlalchemy.exc import IntegrityError

    f = fixture
    old, new, retained, stale = (add_site(f, f.first) for _ in range(4))
    foreign, inactive = add_site(f, f.second), add_site(f, f.first, False)
    async with f.client as client:
        saved = (await client.post(
            f.url, params={**f.params, "location_id": old}, headers=headers(), content=PDF,
        )).json()
        path = f.url + "/" + saved["id"]
        locations = path + "/locations/"
        before = (await client.put(locations + retained, params=f.params)).json()
        f.conn.exec_driver_sql("UPDATE service_locations SET active=0 WHERE id=?", (old.replace("-", ""),))
        f.conn.commit()

        async def move(source=old, destination=new, params=None):
            return await client.put(
                locations + source + "/move", params=params or f.params,
                json={"destination_id": destination},
            )

        assert (await move(destination=old)).status_code == 422
        assert (await move(destination=inactive)).status_code == 404
        assert (await move(destination=foreign)).status_code == 404
        assert (await move(source=foreign)).status_code == 404
        assert (await move(source=stale)).status_code == 409
        assert (await move(params={"branch_id": str(uuid4())})).status_code == 403
        f.permissions.remove(CustomerPermission.MANAGE)
        assert (await move()).status_code == 403
        f.permissions.add(CustomerPermission.MANAGE)
        f.conn.exec_driver_sql(
            "CREATE TRIGGER reject_remove BEFORE DELETE ON customer_file_locations "
            "BEGIN SELECT RAISE(ABORT, 'failed'); END"
        )
        f.conn.commit()
        with pytest.raises(IntegrityError):
            await move()
        assert (await client.get(f.url, params=f.params)).json()["items"] == [before]
        f.conn.exec_driver_sql("DROP TRIGGER reject_remove")
        f.conn.commit()
        for _ in range(2):
            result = await move()
            assert result.headers["cache-control"] == "private, no-store"
            assert result.json() == {**saved, "location_ids": sorted([new, retained]), "archive_version": 2}
        old_read = await client.get(path, params={**f.params, "expected_version": before["archive_version"]})
        assert old_read.status_code == 404 and PDF not in old_read.content
        assert (await client.get(path, params={**f.params, "expected_version": 2})).content == PDF
        assert (await move(destination=stale)).status_code == 409
        assert (await move(source=new, destination=retained)).json()["location_ids"] == [retained]
        assert (await client.get(path, params=f.params)).content == PDF


@pytest.mark.asyncio
async def test_files_without_location(fixture):
    from base64 import b64decode

    f = fixture
    site = add_site(f, f.first)
    png = b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    async with f.client as client:
        for url in (f.url, f.other):
            saved = await client.post(url, params=f.params, headers=headers(), content=PDF)
            assert saved.status_code == 201
            if url == f.url:
                document = saved.json()
            else:
                other = saved.json()
        photo = (await client.post(
            f.url, params=f.params, content=png, headers={**headers(png), "X-File-Name": "site.png"},
        )).json()

        async def matches(path="/files/search", **filters):
            result = await client.get(path, params={**f.params, "without_location": True, **filters})
            assert result.status_code == 200, result.text
            return result.json()["items"]

        assert {row["id"] for row in await matches()} == {document["id"], other["id"], photo["id"]}
        assert await matches(f.url, category="documents") == [document]
        assert await matches(f.url, category="photos") == [photo]
        assert await matches(category="photos", filename="proposal") == []
        assert (await matches(category="photos"))[0]["media_type"] == "image/png"
        assert (await client.get(f.url, params={
            **f.params, "location_id": site, "without_location": True,
        })).status_code == 422
        path = f.url + "/" + document["id"]
        unlinked = {**f.params, "without_location": True}
        assert (await client.get(path, params=unlinked)).content == PDF
        assert (await client.get(path, params={**unlinked, "location_id": site})).status_code == 422
        assert (await client.get(path, params={**f.params, "location_id": site})).status_code == 404
        link = path + "/locations/" + site
        assert (await client.put(link, params=f.params)).status_code == 200
        f.conn.exec_driver_sql("UPDATE service_locations SET active=0")
        f.conn.commit()
        assert (await client.get(path, params=unlinked)).status_code == 404
        assert (await client.get(path, params={**f.params, "location_id": site})).content == PDF
        (item,) = await matches(category="documents")
        assert item["id"] == other["id"] and item["has_location"] is False
        assert await matches(f.url) == [photo]
        assert {row["id"] for row in await matches(
            category="documents", without_location=False
        ) if row["has_location"]} == {document["id"]}
        assert (await client.delete(link, params=f.params)).status_code == 200
        assert await matches(f.url, category="documents") == [{**document, "archive_version": 2}]
        assert (await client.get("/files/search", params={
            "branch_id": str(uuid4()), "without_location": True,
        })).status_code == 403
        f.permissions.clear()
        assert (await client.get("/files/search", params={
            **f.params, "without_location": True,
        })).status_code == 403


def enable_site_search(f):
    f.conn.connection.create_function("concat_ws", -1, lambda sep, *xs: sep.join(x for x in xs if x))
    for column in ("nickname", "address_line_1", "address_line_2", "city", "state", "postal_code", "normalized_address"):
        f.conn.exec_driver_sql(f"ALTER TABLE service_locations ADD COLUMN {column} TEXT")


@pytest.mark.asyncio
async def test_branch_file_location_search(fixture):
    f = fixture
    primary, second, unrelated = [add_site(f, f.first) for _ in range(3)]
    enable_site_search(f)
    for site, number, name in [(primary, 14, "Pump"), (second, 19, "Depot"), (unrelated, 42, "Office")]:
        f.conn.exec_driver_sql(
            "UPDATE service_locations SET nickname=?,address_line_1=?,address_line_2='Unit 2',"
            "city='Largo',state='FL',postal_code='33770',normalized_address=? WHERE id=?",
            (name, f"{number} Oak Rd", f"{number} oak rd unit 2 largo fl 33770", site.replace("-", "")),
        )
    f.conn.commit()
    async with f.client as client:
        async def search(location, **filters):
            response = await client.get("/files/search", params={**f.params, "location": location, **filters})
            assert response.status_code == 200, response.text
            return response.json()

        for i in range(21):
            data = PDF.replace(b"fixture", str(i).encode())
            response = await client.post(
                f.url, params={**f.params, "location_id": primary}, headers=headers(data), content=data,
            )
            assert response.status_code == 201
            if not i:
                first = response.json()["id"]
        newest = response.json()["id"]
        path = f"{f.url}/{newest}/locations/{second}"
        assert (await client.put(path, params=f.params)).status_code == 200
        f.conn.exec_driver_sql("UPDATE service_locations SET active=0 WHERE nickname='Depot'")
        f.conn.commit()
        page = await search("oak", category="documents", filename="proposal")
        assert page["has_more"] and len(page["items"]) == 20
        assert len({item["id"] for item in page["items"]}) == 20
        assert set(page["items"][0]["matching_location_ids"]) == {primary, second}
        assert sorted(page["items"][0]["matching_locations"]) == [
            "Depot, 19 Oak Rd, Unit 2, Largo, FL, 33770", "Pump, 14 Oak Rd, Unit 2, Largo, FL, 33770",
        ]
        last = await search("14 Oak Largo", page=2)
        assert not last["has_more"] and [item["id"] for item in last["items"]] == [first]
        assert not (await search("depot", customer_query="Office"))["items"]
        assert not (await search("depot", customer_query=str(f.second)))["items"]
        (item,) = (await search("depot", customer_query="Sample"))["items"]
        assert item["id"] == newest and len(item["matching_locations"]) == 1
        assert item["matching_location_ids"] == [second]
        for record, location, visible in [(first, primary, True), (first, second, False), (newest, second, True)]:
            selection = await client.get(f.url, params={**f.params, "file_id": record, "location_id": location})
            assert selection.status_code == 200 and selection.json()["location_id"] == location
            assert selection.json()["location_active"] is (location == primary)
            assert [row["id"] for row in selection.json()["items"]] == ([record] if visible else [])
            assert not selection.json()["has_more"]
        assert (await search(second))["items"] == [item]
        assert not (await search(unrelated))["items"]
        assert "sha256" not in item and "content" not in item
        exact = {**f.params, "file_id": newest, "page": 1}
        (details,) = (await client.get(f.url, params=exact)).json()["items"]
        for key in ("customer_id", "branch_id", "id", "filename", "created_at", "caption", "media_type", "size_bytes"):
            assert details[key] == item[key]
        assert details["archived"] is False and second in details["location_ids"]
        body = await client.get(f"{f.url}/{newest}", params=f.params)
        assert body.status_code == 200 and sha256(body.content).hexdigest() == details["sha256"]
        version = details["archive_version"]
        for archived in (True, False):
            change = await client.put(f"{f.url}/{newest}/archive", params=f.params, json={
                "archived": archived, "version": version, "sha256": details["sha256"],
            })
            assert change.status_code == 200
            version = change.json()["archive_version"]
            (match,) = (await search("oak", archived_only=archived, filename=newest))["items"]
            labels = dict(zip(match["matching_location_ids"], match["matching_locations"], strict=True))
            assert set(labels) == {primary, second}
            assert labels[primary].startswith("Pump, ") and labels[second].startswith("Depot, ")
            for site_id in (primary, second, unrelated):
                scoped = {**exact, "location_id": site_id, "archived_only": archived}
                listing = (await client.get(f.url, params=scoped)).json()
                assert listing["location_id"] == site_id and listing["location_active"] == (site_id != second)
                assert [row["id"] for row in listing["items"]] == ([] if site_id == unrelated else [newest])
                assert not (await client.get(f.url, params={**scoped, "archived_only": not archived})).json()["items"]
        # Twenty newer partial matches cannot move the exact file to page two.
        f.conn.exec_driver_sql("UPDATE customer_files SET filename = 'old-proposal copy.pdf' WHERE id <> ?",
                               (first.replace("-", ""),))
        f.conn.commit()
        ranked = await search("oak", filename="PROPOSAL COPY.pdf")
        assert ranked["has_more"] and ranked["items"][0]["id"] == first
        assert set(ranked["items"][1]["matching_location_ids"]) == {primary, second}
        tail = await search("oak", filename="proposal copy.pdf", page=2)
        ids = [row["id"] for row in ranked["items"] + tail["items"]]
        assert len(ids) == len(set(ids)) == 21 and not tail["has_more"]
        direct = await client.get(f.url, params={**f.params, "filename": "proposal copy.pdf"})
        assert direct.json()["items"][0]["id"] == first
        assert not (await search("office"))["items"]
        assert not (await search("Oak", category="photos"))["items"]
        assert not (await search("Oak", filename="missing"))["items"]
        assert (await client.get("/files/search", params={
            **f.params, "location": "Oak", "without_location": True,
        })).status_code == 422
        assert (await client.delete(path, params=f.params)).status_code == 200
        assert not (await search("Depot"))["items"]
        (moved,) = (await client.get(f.url, params=exact)).json()["items"]
        assert moved["location_ids"] == [primary] and second not in moved["location_ids"]
        f.conn.exec_driver_sql("UPDATE service_locations SET customer_id=?", (f.second.hex,))
        f.conn.commit()
        assert not (await search("oak"))["items"]


@pytest.mark.asyncio
async def test_file_caption(fixture):
    f = fixture
    async with f.client as client:
        async def upload():
            return (await client.post(
                f.url, params=f.params, headers=headers(), content=PDF
            )).json()

        original = await upload()
        path = f.url + "/" + original["id"]
        assert original["caption"] == "" and original["caption_version"] == 0

        async def save(text, version):
            return await client.put(
                path + "/caption", params=f.params,
                json={"sha256": original["sha256"], "caption": text, "version": version},
            )

        caption = "Fence permit 10%_complete"
        first = await save(" " + caption + " ", 0)
        assert first.status_code == 200, first.text
        assert first.headers["cache-control"] == "private, no-store"
        assert (await save(caption, 0)).json() == first.json()
        assert (await save("other", 0)).status_code == 409
        current = await upload()
        assert current == {**original, "caption": caption, "caption_version": 1, "archive_version": 1}
        for term in ("FENCE", "%_", original["id"][:8].upper(), original["id"]):
            params = {**f.params, "filename": term, "without_location": True}
            assert (await client.get(f.url, params=params)).json()["items"] == [current]
            match, = (await client.get("/files/search", params=params)).json()["items"]
            assert match["caption"] == caption and match["id"] == current["id"]
            assert "content" not in match and "sha256" not in match
        assert (await save("Amended permit", 1)).json()["caption_version"] == 2
        assert (await save("", 2)).json()["caption_version"] == 3
        assert (await save("stale", 0)).status_code == 409
        assert (await upload()) == {**original, "caption_version": 3, "archive_version": 3}
        assert not (await client.get(
            "/files/search", params={**f.params, "filename": "permit"}
        )).json()["items"]
        assert (await client.get(path, params=f.params)).content == PDF


@pytest.mark.asyncio
async def test_caption_scope(fixture):
    f = fixture
    async with f.client as client:
        item = (await client.post(
            f.url, params=f.params, headers=headers(), content=PDF
        )).json()

        async def save(url=f.url, params=None, **changes):
            return await client.put(
                url + "/" + item["id"] + "/caption", params=params or f.params,
                json={"sha256": item["sha256"], "caption": "Test", "version": 0, **changes},
            )

        assert (await save(url=f.other)).status_code == 404
        assert (await save(params={"branch_id": str(uuid4())})).status_code == 403
        assert (await save(sha256="a" * 64)).status_code == 409
        for invalid in ["x" * 501, "bad\x00value", "a\nb"]:
            assert (await save(caption=invalid)).status_code == 422
        for permission in (CustomerPermission.READ, CustomerPermission.MANAGE):
            f.permissions.remove(permission)
            assert (await save()).status_code == 403
            f.permissions.add(permission)
        assert (await client.get(f.url, params=f.params)).json()["items"] == [item]
        f.conn.exec_driver_sql("UPDATE customers SET archived_at=1")
        f.conn.commit()
        assert (await save()).status_code == 404


@pytest.mark.asyncio
async def test_archive_file(fixture):
    f = fixture
    site = add_site(f, f.first)
    other_site = add_site(f, f.first)
    async with f.client as client:
        original = (await client.post(
            f.url, params={**f.params, "location_id": site}, headers=headers(), content=PDF,
        )).json()
        path = f.url + "/" + original["id"]
        assert original["archived"] is False and original["archive_version"] == 0
        caption = {"sha256": original["sha256"], "version": 0, "caption": "Pool permit"}
        assert (await client.put(path + "/caption", params=f.params, json=caption)).status_code == 200
        params = {**f.params, "archived_only": True}

        async def change(state, version, base=path, digest=original["sha256"]):
            return await client.put(base + "/archive", params=f.params, json={
                "sha256": digest, "version": version, "archived": state,
            })

        assert (await change(True, 0, f.other + "/" + original["id"])).status_code == 404
        assert (await change(True, 0, digest="b" * 64)).status_code == 409
        assert (await change(True, 0)).status_code == 409  # Caption was edited.
        saved = await change(True, 1)
        assert saved.status_code == 200 and saved.headers["cache-control"] == "private, no-store"
        assert saved.json()["archived"] and saved.json()["archive_version"] == 2
        assert (await change(True, 1)).json() == saved.json()
        assert (await client.get(path, params=f.params)).status_code == 404
        assert (await client.get(f.url, params={**f.params, "file_id": original["id"]})).json()["items"] == []
        assert (await client.get("/files/search", params={**f.params, "filename": "permit"})).json()["items"] == []
        directory = "/files/search"
        for filters in ({}, {"filename": "permit"}, {"category": "documents"}, {"filename": original["id"]}):
            page = await client.get(directory, params={**params, **filters})
            assert page.status_code == 200 and page.json()["archived_only"] is True
            assert page.headers["cache-control"] == "private, no-store"
            (match,) = page.json()["items"]
            assert match["id"] == original["id"] and match["caption"] == "Pool permit"
            assert "sha256" not in match and "content" not in match
        assert not (await client.get(directory, params={**params, "without_location": True})).json()["items"]
        assert (await client.get(directory, params={**params, "branch_id": str(uuid4())})).status_code == 403
        assert (await client.get(f.url, params={**params, "filename": "permit"})).json()["items"] == [saved.json()]
        scoped = {**params, "file_id": original["id"], "location_id": site}
        assert (await client.get(f.url, params=scoped)).json()["items"] == [saved.json()]
        assert (await client.get(f.url, params={**scoped, "location_id": other_site})).json()["items"] == []
        assert (await client.put(path + "/caption", params=f.params, json=caption)).status_code == 404
        assert (await client.delete(path + "/locations/" + site, params=f.params)).status_code == 404
        duplicate = await client.post(
            f.url, params={**f.params, "location_id": other_site}, headers=headers(), content=PDF,
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"] == {"code": "FILE_ARCHIVED", "file_id": original["id"]}
        f.permissions.remove(CustomerPermission.MANAGE)
        assert (await client.get(directory, params=params)).status_code == 403
        assert (await client.get(f.url, params=params)).status_code == 403
        assert (await change(False, 2)).status_code == 403
        f.permissions.add(CustomerPermission.MANAGE)
        assert (await change(False, 0)).status_code == 409
        restored = await change(False, 2)
        assert (await client.get(f.url, params=scoped)).json()["items"] == []
        active = {**scoped, "archived_only": False}
        assert (await client.get(f.url, params=active)).json()["items"] == [restored.json()]
        assert restored.json() == {**original, "archive_version": 3, "caption": "Pool permit", "caption_version": 1}
        assert (await change(True, 1)).status_code == 409
        assert (await client.get(path, params=f.params)).content == PDF
        assert (await client.get(directory, params=params)).json()["items"] == []
        assert (await client.get(f.url, params=params)).json()["items"] == []
        assert (await change(True, 3)).status_code == 200
        f.conn.execute(update(files).values(content=PDF.replace(b"fixture", b"altered")))
        f.conn.commit()
        assert (await change(False, 4)).status_code == 409
        assert (await client.get(path, params=f.params)).status_code == 404


@pytest.mark.asyncio
async def test_job_file_links(fixture):
    f = fixture
    site = add_site(f, f.first)
    enable_site_search(f)
    f.conn.exec_driver_sql("UPDATE service_locations SET nickname='Depot'")
    company, branch = f.context.company.id, f.context.active_branch.id
    ids = [uuid4() for _ in range(5)]
    f.conn.exec_driver_sql("CREATE TABLE jobs (id, company_id, branch_id, customer_id, job_number)")
    job_links.create(f.conn)
    for i, key in enumerate(ids):
        f.conn.exec_driver_sql("INSERT INTO jobs VALUES (?,?,?,?,?)", (
            key.hex, (uuid4() if i == 2 else company).hex, (uuid4() if i == 3 else branch).hex,
            (f.second if i == 4 else f.first).hex, f"JOB-{i+1:06d}",
        ))
    f.conn.commit()
    job, sibling, *invalid = map(str, ids)
    params = {**f.params, "job_id": job}
    only = {**params, "job_only": True}
    async with f.client as client:
        assert (await client.get(f.url, params=only)).status_code == 403
        assert (await client.post(f.url, params=params, headers=headers(), content=PDF)).status_code == 403
        f.permissions.add(JobPermission.READ)
        assert (await client.get(f.url, params={**f.params, "job_only": True})).status_code == 422
        for wrong in invalid:
            denied = {**params, "job_id": wrong}
            assert (await client.get(f.url, params=denied)).status_code == 404
            assert (await client.post(f.url, params=denied, headers=headers(), content=PDF)).status_code == 404
        assert not (await client.get(f.url, params=f.params)).json()["items"]
        from sqlalchemy.exc import IntegrityError

        f.conn.exec_driver_sql(
            "CREATE TRIGGER reject_job BEFORE INSERT ON customer_file_jobs BEGIN SELECT RAISE(ABORT, 'failed'); END"
        )
        f.conn.commit()
        with pytest.raises(IntegrityError):
            await client.post(f.url, params={**params, "location_id": site}, headers=headers(), content=PDF)
        assert not (await client.get(f.url, params=f.params)).json()["items"]
        assert f.conn.exec_driver_sql("SELECT count(*) FROM customer_file_locations").scalar() == 0
        f.conn.exec_driver_sql("DROP TRIGGER reject_job")
        f.conn.commit()
        for expected in (201, 200):
            saved = await client.post(f.url, params={**params, "location_id": site}, headers=headers(), content=PDF)
            assert saved.status_code == expected, saved.text
            item = saved.json()
            assert item["linked_job_id"] == job and item["location_ids"] == [site]
        search = {**f.params, "filename": "job-000001", "category": "documents"}
        (hit,) = (await client.get("/files/search", params=search)).json()["items"]
        assert hit["id"] == item["id"] and hit["matching_job_id"] == job
        by_id = {**search, "filename": job.upper()}
        assert (await client.get("/files/search", params=by_id)).json()["items"] == [hit]
        for key in [sibling, *invalid]:
            assert not (await client.get("/files/search", params={**search, "filename": key})).json()["items"]
        assert not (await client.get("/files/search", params={**search, "filename": "JOB-000002"})).json()["items"]
        path = f.url + "/" + item["id"]
        association = path + "/jobs/" + sibling
        initial = {**params, "expected_version": item["archive_version"]}
        assert (await client.get(path, params=initial)).content == PDF
        for wrong in (sibling, *invalid):
            response = await client.get(path, params={**initial, "job_id": wrong})
            assert response.status_code == 404 and PDF not in response.content
        f.conn.exec_driver_sql("UPDATE jobs SET customer_id=? WHERE id=?", (f.second.hex, ids[0].hex))
        f.conn.commit()
        assert (await client.get(path, params=initial)).status_code == 404
        assert (await client.get(path, params=f.params)).content == PDF
        f.conn.exec_driver_sql("UPDATE jobs SET customer_id=? WHERE id=?", (f.first.hex, ids[0].hex))
        f.conn.commit()
        assert "linked_job_id" not in (await client.get(f.url, params=f.params)).json()["items"][0]
        assert (await client.get(f.url, params=only)).json()["items"] == [item]
        other = {**only, "job_id": sibling, "location_id": site}
        assert not (await client.get(f.url, params=other)).json()["items"]
        for wrong in invalid:
            assert (await client.put(path + "/jobs/" + wrong, params=f.params)).status_code == 404
        for _ in range(2):
            linked = await client.put(association, params=f.params)
            assert linked.json()["linked_job_id"] == sibling
        assert (await client.get(f.url, params=other)).json()["items"] == [linked.json()]
        sibling_search = {**search, "filename": sibling.replace("-", ""), "location": site}
        (second_hit,) = (await client.get("/files/search", params=sibling_search)).json()["items"]
        assert second_hit["id"] == item["id"] and second_hit["matching_job_id"] == sibling
        assert second_hit["matching_location_ids"] == [site]
        f.permissions.remove(CustomerPermission.MANAGE)
        assert (await client.delete(association, params=f.params)).status_code == 403
        assert (await client.get(f.url, params=other)).json()["job_id"] == sibling
        f.permissions.add(CustomerPermission.MANAGE)
        assert linked.json()["archive_version"] == 1
        assert (await client.get(path, params=initial)).status_code == 404
        current = {**initial, "job_id": sibling, "expected_version": 1}
        assert (await client.get(path, params={**current, "location_id": site})).content == PDF
        wrong_site = await client.get(path, params={**current, "location_id": str(uuid4())})
        assert wrong_site.status_code == 404 and PDF not in wrong_site.content
        for version in (0, 1):
            changed = await client.put(path + "/archive", params=f.params, json={
                "version": linked.json()["archive_version"] + version, "sha256": item["sha256"], "archived": not version,
            })
            assert changed.status_code == 200
            assert bool((await client.get(f.url, params=other)).json()["items"]) == bool(version)
            directory = {**search, "archived_only": True}
            archived_matches = await client.get("/files/search", params=directory)
            assert archived_matches.status_code == 200 and archived_matches.json()["archived_only"]
            if not version:
                assert archived_matches.json()["items"] == [hit]
                by_id_archive = {**by_id, "archived_only": True}
                assert (await client.get("/files/search", params=by_id_archive)).json()["items"] == [hit]
                assert not (await client.get("/files/search", params=by_id)).json()["items"]
                assert (await client.get(path, params=f.params)).status_code == 404
                f.permissions.remove(JobPermission.READ)
                assert not (await client.get("/files/search", params=directory)).json()["items"]
                assert not (await client.get("/files/search", params=by_id_archive)).json()["items"]
                f.permissions.add(JobPermission.READ)
                assert (await client.put(association, params=f.params)).status_code == 404
            else:
                assert not archived_matches.json()["items"]
                assert (await client.get("/files/search", params=search)).json()["items"] == [hit]
        for _ in range(2):
            assert (await client.delete(association, params=f.params)).status_code == 200
        assert not (await client.get(f.url, params=other)).json()["items"]
        assert (await client.get(path, params={**f.params, "job_id": sibling})).status_code == 404
        assert not (await client.get("/files/search", params=sibling_search)).json()["items"]
        assert (await client.get("/files/search", params=by_id)).json()["items"] == [hit]
        assert (await client.get(f.url, params=only)).json()["items"][0]["location_ids"] == [site]
        assert (await client.get(path, params=f.params)).content == PDF
        f.permissions.remove(JobPermission.READ)
        assert not (await client.get("/files/search", params=search)).json()["items"]
        assert (await client.put(association, params=f.params)).status_code == 403
        assert (await client.get(f.url, params=only)).status_code == 403
        assert (await client.get(path, params=params)).status_code == 403
        assert (await client.get(path, params=f.params)).content == PDF


@pytest.mark.asyncio
async def test_file_job_directory(fixture):
    f = fixture
    company, branch = f.context.company.id, f.context.active_branch.id
    f.conn.exec_driver_sql("CREATE TABLE jobs (id, company_id, branch_id, customer_id, job_number)")
    job_links.create(f.conn)
    ids = [uuid4() for _ in range(25)]
    for i, key in enumerate(ids):
        f.conn.exec_driver_sql("INSERT INTO jobs VALUES (?,?,?,?,?)", (
            key.hex, (uuid4() if i == 22 else company).hex, (uuid4() if i == 23 else branch).hex,
            (f.second if i == 24 else f.first).hex, f"JOB-{i+1:06d}",
        ))
    f.conn.commit()
    async with f.client as client:
        saved = (await client.post(f.url, params=f.params, headers=headers(), content=PDF)).json()
        path = f.url + "/" + saved["id"] + "/jobs"
        async def by_id(key, **extra):
            return await client.get(path, params={**f.params, "job_id": str(key), **extra})

        assert (await by_id(ids[0])).status_code == 403
        assert (await client.get(path, params=f.params)).status_code == 403
        f.permissions.add(JobPermission.READ)
        assert (await client.get(path, params={"branch_id": str(uuid4())})).status_code == 403
        assert (await client.get(f.other + "/" + saved["id"] + "/jobs", params=f.params)).status_code == 404
        assert (await client.get(path, params=f.params)).json()["items"] == []
        for i in range(21):
            assert (await client.put(path + "/" + str(ids[i]), params=f.params)).status_code == 200
        response = await client.get(path, params=f.params)
        assert response.headers["cache-control"] == "private, no-store"
        first = response.json()
        assert first["file_id"] == saved["id"] and first["archive_version"] == 21 and not first["archived"]
        assert first["customer_id"] == str(f.first) and first["branch_id"] == str(branch)
        assert len(first["items"]) == 20 and first["has_more"] and first["page"] == 1
        assert "content" not in response.text and "sha256" not in response.text
        second = (await client.get(path, params={**f.params, "page": 2})).json()
        assert second["page"] == 2 and not second["has_more"]
        assert second["items"] == [{"id": str(ids[0]), "job_number": "JOB-000001", "linked": True}]
        assert {row["id"] for row in first["items"]} == {str(key) for key in ids[1:21]}

        async def find(number):
            return await client.get(path, params={**f.params, "job_number": number})

        exact = (await by_id(str(ids[0]).upper())).json()
        assert exact["items"] == second["items"] and exact["job_id"] == str(ids[0])
        assert not exact["job_number"] and not exact["has_more"]
        assert (await by_id(ids[21].hex)).json()["items"] == (await find("JOB-000022")).json()["items"]
        for other_id in ids[22:]:
            assert (await by_id(other_id)).json()["items"] == []
        assert (await by_id(ids[0], page=2)).status_code == 422
        assert (await by_id(ids[0], job_number="JOB-000002")).status_code == 422
        assert (await by_id("partial")).status_code == 422
        assert (await find("job-000001")).json()["items"] == second["items"]
        assert (await find("JOB-000022")).json()["items"] == [
            {"id": str(ids[21]), "job_number": "JOB-000022", "linked": False}
        ]
        for other in ("JOB-000023", "JOB-000024", "JOB-000025"):
            assert (await find(other)).json()["items"] == []
        assert (await find("JOB-00%")).status_code == 422
        f.permissions.remove(CustomerPermission.MANAGE)
        assert (await client.get(path, params=f.params)).json()["items"] == first["items"]
        f.permissions.add(CustomerPermission.MANAGE)
        changed = await client.put(f.url + "/" + saved["id"] + "/archive", params=f.params, json={
            "sha256": saved["sha256"], "version": first["archive_version"], "archived": True,
        })
        assert changed.status_code == 200
        archived = (await client.get(path, params=f.params)).json()
        assert archived["archived"] and archived["archive_version"] == 22 and archived["items"] == first["items"]
        assert (await find("JOB-000022")).json()["items"] == []
        assert (await by_id(ids[21])).json()["items"] == []
        assert (await by_id(ids[0])).json()["items"] == second["items"]
        f.permissions.remove(CustomerPermission.MANAGE)
        assert (await client.get(path, params=f.params)).status_code == 404


@pytest.mark.asyncio
async def test_archive_stale_links(fixture):
    f = fixture
    site, other = [add_site(f, f.first) for _ in range(2)]
    job = uuid4()
    f.conn.exec_driver_sql("CREATE TABLE jobs (id, company_id, branch_id, customer_id, job_number)")
    f.conn.exec_driver_sql("INSERT INTO jobs VALUES (?,?,?,?,?)", (
        job.hex, f.context.company.id.hex, f.context.active_branch.id.hex, f.first.hex, "JOB-000042",
    ))
    job_links.create(f.conn)
    f.conn.commit()
    f.permissions.add(JobPermission.READ)
    async with f.client as client:
        original = (await client.post(f.url, params=f.params, headers=headers(), content=PDF)).json()
        path = f.url + "/" + original["id"]
        job_url = path + "/jobs/" + str(job)
        location_url = path + "/locations/" + site

        async def archive(version):
            return await client.put(path + "/archive", params=f.params, json={
                "version": version, "sha256": original["sha256"], "archived": True,
            })

        async def assert_stale(version):
            rejected = await archive(version)
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["detail"]["code"] == "FILE_REVIEW_CHANGED"
            assert (await client.get(path, params=f.params)).content == PDF
            (current,) = (await client.get(f.url, params=f.params)).json()["items"]
            assert current["archive_version"] == version + 1 and current["archived"] is False

        for version, method, url in (
            (0, client.put, job_url), (1, client.delete, job_url),
            (2, client.put, location_url), (3, client.delete, location_url),
        ):
            for _ in range(2):
                assert (await method(url, params=f.params)).status_code == 200
            await assert_stale(version)
        for _ in range(2):
            duplicate = await client.post(
                f.url, params={**f.params, "job_id": str(job), "location_id": site},
                headers=headers(), content=PDF,
            )
            assert duplicate.status_code == 200
        await assert_stale(4)
        for _ in range(2):
            moved = await client.put(location_url + "/move", params=f.params, json={"destination_id": other})
            assert moved.status_code == 200
        await assert_stale(5)
        assert (await client.put(path + "/caption", params=f.params, json={
            "sha256": original["sha256"], "version": 0, "caption": "Updated work order",
        })).status_code == 200
        await assert_stale(6)
        accepted = await archive(7)
        assert accepted.status_code == 200 and accepted.json()["archive_version"] == 8
        assert (await archive(7)).json() == accepted.json()


@pytest.mark.asyncio
async def test_customer_file_activity(fixture):
    from sqlalchemy.exc import IntegrityError

    f = fixture
    site, destination = [add_site(f, f.first) for _ in range(2)]
    job = uuid4()
    f.conn.exec_driver_sql("CREATE TABLE jobs (id, company_id, branch_id, customer_id, job_number)")
    f.conn.exec_driver_sql("INSERT INTO jobs VALUES (?,?,?,?,?)", (
        job.hex, f.context.company.id.hex, f.context.active_branch.id.hex, f.first.hex, "JOB-000042",
    ))
    f.conn.exec_driver_sql('INSERT INTO users (id, display_name) VALUES (?,?)', (f.context.user.id.hex, "File operator"))
    job_links.create(f.conn)
    f.conn.commit()
    f.permissions.add(JobPermission.READ)
    async with f.client as client:
        async def timeline(customer=f.first, **params):
            response = await client.get(f"/api/v1/customers/{customer}/timeline", params=params)
            assert response.status_code == 200, response.text
            return response.json()

        for status in (201, 200):
            response = await client.post(f.url, params={
                **f.params, "location_id": site, "job_id": str(job),
            }, headers=headers(), content=PDF)
            assert response.status_code == status, response.text
        item = response.json()
        path = f.url + "/" + item["id"]
        assert (await timeline())["total_count"] == 3
        for _ in range(2):
            assert (await client.put(path + "/caption", params=f.params, json={
                "caption": "Private description", "version": 0, "sha256": item["sha256"],
            })).status_code == 200
            assert (await client.put(path + "/locations/" + site + "/move", params=f.params, json={
                "destination_id": destination,
            })).status_code == 200
        for _ in range(2):
            assert (await client.delete(path + "/locations/" + destination, params=f.params)).status_code == 200
            assert (await client.delete(path + "/jobs/" + str(job), params=f.params)).status_code == 200
        for archive, version in [(True, 4), (False, 5)]:
            for _ in range(2):
                assert (await client.put(path + "/archive", params=f.params, json={
                    "version": version, "sha256": item["sha256"], "archived": archive,
                })).status_code == 200
        history = await timeline(entity_type="customer_file")
        assert history["total_count"] == 9
        assert [row["summary"] for row in history["items"]] == [
            "Customer file restored", "Customer file archived", "File removed from a job",
            "File removed from a service location", "File moved between service locations",
            "File caption updated", "File linked to a job", "File linked to a service location", "Customer file uploaded",
        ]
        for row in history["items"]:
            assert row["entity"] == {"type": "customer_file", "id": item["id"]}
            assert row["metadata"] == {"customer_id": str(f.first)}
            assert row["branch_id"] == f.params["branch_id"]
            assert row["actor"]["display_name"] == "File operator"
        for private in ("Private description", item["filename"], item["sha256"], site, str(job)):
            assert private not in str(history)
        assert (await timeline(f.second))["total_count"] == 0
        f.permissions.remove(JobPermission.READ)
        limited = await timeline(entity_type="customer_file", page_size=2, page=2)
        assert limited["total_count"] == 7
        assert [row["summary"] for row in limited["items"]] == [
            "File removed from a service location", "File moved between service locations",
        ]
        assert (await timeline())["total_count"] == 7
        f.conn.exec_driver_sql(
            "CREATE TRIGGER reject_activity BEFORE INSERT ON business_events BEGIN SELECT RAISE(ABORT, 'failed'); END"
        )
        f.conn.commit()
        with pytest.raises(IntegrityError):
            await client.put(path + "/locations/" + site, params=f.params)
        (unchanged,) = (await client.get(f.url, params=f.params)).json()["items"]
        assert unchanged["location_ids"] == [] and unchanged["archive_version"] == 6


@pytest.mark.asyncio
async def test_file_metadata_isolation(fixture):
    from uuid import UUID

    f = fixture
    async with f.client as client:
        saved = []
        for i in range(21):
            data = PDF.replace(b"fixture", str(i).encode())
            result = await client.post(f.url, params=f.params, headers=headers(data), content=data)
            assert result.status_code == 201
            saved.append(result.json())
        for index, change in ((1, {"sha256": "broken"}), (2, {"filename": "wrong.jpg"})):
            f.conn.execute(update(files).where(files.c.id == UUID(saved[index]["id"])).values(**change))
        f.conn.commit()
        for url in (f.url, "/files/search"):
            params = {**f.params, "category": "documents"}
            page = await client.get(url, params=params)
            assert page.status_code == 200 and "no-store" in page.headers["cache-control"]
            assert page.json()["withheld"] == 2 and page.json()["has_more"]
            assert [item["id"] for item in page.json()["items"]] == [item["id"] for item in reversed(saved[3:])]
            assert "wrong.jpg" not in page.text and "broken" not in page.text
            if url == "/files/search":
                assert "sha256" not in page.text
            older = (await client.get(url, params={**params, "page": 2})).json()
            assert not older["has_more"] and "withheld" not in older
            assert [item["id"] for item in older["items"]] == [saved[0]["id"]]
        for item in saved[1:3]:
            exact = await client.get(f.url, params={**f.params, "file_id": item["id"]})
            assert exact.json() == {"items": [], "withheld": 1, "has_more": False}
            assert (await client.get(f.url + "/" + item["id"], params=f.params)).status_code == 409
        assert (await client.get(f.url + "/" + saved[0]["id"], params=f.params)).content == PDF.replace(b"fixture", b"0")
        uploaded = await client.post(f.url, params=f.params, headers=headers(), content=PDF)
        assert uploaded.status_code == 201


@pytest.mark.asyncio
async def test_archived_upload_retry_destinations(fixture):
    f = fixture
    first, second = add_site(f, f.first), add_site(f, f.first)
    job = uuid4()
    f.conn.exec_driver_sql("CREATE TABLE jobs (id, company_id, branch_id, customer_id, job_number)")
    job_links.create(f.conn)
    f.conn.exec_driver_sql("INSERT INTO jobs VALUES (?,?,?,?,?)", (
        job.hex, f.context.company.id.hex, f.context.active_branch.id.hex, f.first.hex, "JOB-000010",
    ))
    f.conn.commit()
    f.permissions.add(JobPermission.READ)
    target = {**f.params, "location_id": second, "job_id": str(job)}
    async with f.client as client:
        original = (await client.post(
            f.url, params={**f.params, "location_id": first}, headers=headers(), content=PDF,
        )).json()
        path = f.url + "/" + original["id"]
        change = {"sha256": original["sha256"], "version": original["archive_version"], "archived": True}
        archived = (await client.put(path + "/archive", params=f.params, json=change)).json()
        renamed = {**headers(), "X-File-Name": "new.pdf"}
        duplicate = await client.post(f.url, params=target, headers=renamed, content=PDF)
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"] == {"code": "FILE_ARCHIVED", "file_id": original["id"]}
        restored = await client.put(path + "/archive", params=f.params, json={
            **change, "archived": False, "version": archived["archive_version"],
        })
        assert restored.json()["location_ids"] == [first]
        only = {**f.params, "job_id": str(job), "job_only": True}
        assert not (await client.get(f.url, params=only)).json()["items"]
        missing = await client.post(f.url, params={**target, "job_id": str(uuid4())}, headers=renamed, content=PDF)
        assert missing.status_code == 404
        assert not (await client.get(f.url, params={**f.params, "location_id": second})).json()["items"]
        for _ in range(2):
            retry = await client.post(f.url, params=target, headers=renamed, content=PDF)
            assert retry.status_code == 200
            item = retry.json()
            assert item["id"] == original["id"] and item["filename"] == original["filename"]
            assert item["location_ids"] == sorted([first, second]) and item["linked_job_id"] == str(job)
        assert (await client.get(f.url, params=only)).json()["items"] == [item]
        assert len((await client.get(f.url, params=f.params)).json()["items"]) == 1
        assert (await client.get(path, params=f.params)).content == PDF


@pytest.mark.asyncio
async def test_customer_lifecycle_versions(fixture):
    f = fixture
    path = f"/api/v1/customers/{f.first}"
    original = {"expected_updated_at": "2026-01-01T12:00:00.123456Z"}
    stale = {"expected_updated_at": "2026-01-01T12:00:00.123455Z"}
    f.conn.exec_driver_sql(
        "UPDATE customers SET updated_at=?,status='active' WHERE id=?",
        ("2026-01-01 12:00:00.123456", f.first.hex),
    )
    f.conn.commit()
    async with f.client as client:
        upload = await client.post(f.url, params=f.params, headers=headers(), content=PDF)
        file_path = f.url + "/" + upload.json()["id"]
        status = await client.patch(path + "/status", params=stale, json={"status": "inactive"})
        assert status.status_code == 409
        conflict = await client.post(path + "/archive", params=stale)
        assert conflict.status_code == 409
        assert (await client.get(file_path, params=f.params)).content == PDF
        archived = await client.post(path + "/archive", params=original)
        assert archived.status_code == 200, archived.text
        assert archived.json()["archived"] and archived.json()["customer_id"] == str(f.first)
        assert archived.json()["company_id"] == str(f.context.company.id)
        assert (await client.post(path + "/archive", params=original)).json() == archived.json()
        activity = await client.get(path + "/timeline", params={"entity_type": "customer"})
        assert activity.status_code == 200, activity.text
        (event,) = activity.json()["items"]
        assert event["summary"] == "Customer archived" and event["customer_id"] == str(f.first)
        assert (await client.post(path + "/restore", params=original)).status_code == 409
        assert (await client.get(file_path, params=f.params)).status_code == 404
        # SQLite returns a naive UTC value after the session expires on commit.
        current = {"expected_updated_at": archived.json()["updated_at"].removesuffix("Z") + "Z"}
        restored = await client.post(path + "/restore", params=current)
        assert restored.status_code == 200, restored.text
        assert not restored.json()["archived"] and restored.json()["archived_at"] is None
        assert (await client.post(path + "/restore", params=current)).json() == restored.json()
        activity = await client.get(path + "/timeline", params={"entity_type": "customer"})
        assert [e["summary"] for e in activity.json()["items"]] == ["Customer restored", "Customer archived"]
        assert (await client.post(path + "/archive", params=original)).status_code == 409
        assert (await client.get(file_path, params=f.params)).content == PDF
        f.permissions.remove(CustomerPermission.MANAGE)
        assert (await client.post(path + "/restore", params=current)).status_code == 403
    events = f.conn.exec_driver_sql(
        "SELECT event_type FROM business_events WHERE entity_type='customer' ORDER BY occurred_at"
    ).scalars().all()
    assert events == ["customer.archived", "customer.restored"]
