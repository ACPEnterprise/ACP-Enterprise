"""Exercise customer admission across commits with synthetic scoped SQLite rows."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from app.customer_import.models import (
    CustomerImportAuditEvent,
    CustomerImportBatch,
    CustomerImportRow,
)
from app.customer_import.router import (
    _match_existing,
    admit_customer_import,
    audit_service,
    get_customer_import_batch,
    stage_customer_import,
)
from app.customer_migration.models import CustomerMigrationRun, CustomerSourceIdentity
from app.customers.models import Customer, CustomerContact, ServiceLocation
from app.customers.repository import CustomerRepository
from app.customers.service import CustomerService
from app.operational_migration.models import HcpMigrationMasterRun
from fastapi import HTTPException, Response
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session


@pytest.fixture
def admission():
    with Session(create_engine("sqlite://"), expire_on_commit=False) as db:
        connection = db.connection()
        # No PostgreSQL locks or tenant policies are exercised here.
        connection.connection.create_function("hashtext", 1, lambda _: 1)
        connection.connection.create_function("pg_advisory_xact_lock", 1, lambda _: 1)
        for model in (
            CustomerImportBatch,
            CustomerImportRow,
            CustomerImportAuditEvent,
            CustomerMigrationRun,
            CustomerSourceIdentity,
            Customer,
            CustomerContact,
            ServiceLocation,
            HcpMigrationMasterRun,
        ):
            columns = ", ".join(
                f'"{column.name}"' for column in model.__table__.columns
            )
            unique = (
                ", UNIQUE(batch_id, event_key)"
                if model is CustomerImportAuditEvent
                else ""
            )
            if model is CustomerImportRow:
                unique = ", UNIQUE(batch_id, source_identity_key)"
            connection.exec_driver_sql(
                f'CREATE TABLE "{model.__tablename__}" ({columns}{unique})'
            )
        context = SimpleNamespace(
            company=SimpleNamespace(id=uuid4()),
            active_branch=SimpleNamespace(id=uuid4()),
            user=SimpleNamespace(id=uuid4()),
        )
        owner = {
            "company_id": context.company.id,
            "branch_id": context.active_branch.id,
        }
        batch = CustomerImportBatch(
            **owner,
            id=uuid4(),
            source_provider="file",
            source_namespace="file",
            source_sha256="a" * 64,
            ready_count=2,
            held_count=0,
            duplicate_count=0,
            row_count=2,
            rejected_count=0,
        )
        db.add(batch)
        for index in (1, 2):
            db.add(
                CustomerImportRow(
                    **owner,
                    batch_id=batch.id,
                    row_number=index,
                    source_record_id=str(index),
                    disposition="ready",
                    payload={
                        "display_name": f"Customer {index}",
                        "email": "shared@example.com",
                        "phone": f"727555010{index}",
                        "address": f"{index} Oak Street",
                        "city": "Tampa",
                        "state": "FL",
                        "postal_code": "33601",
                    },
                )
            )
        db.commit()
        methods = ("scalar", "scalars", "execute", "flush", "commit", "get")

        @asynccontextmanager
        async def nested():
            with db.begin_nested():
                yield

        session = SimpleNamespace(
            begin_nested=nested,
            add=db.add,
            **{name: AsyncMock(side_effect=getattr(db, name)) for name in methods},
        )

        async def page():
            db.expire_all()
            return await admit_customer_import(batch.id, context, session, limit=1)

        yield db, batch, page, context, session


@pytest.mark.asyncio
async def test_resume_preserves_identity_evidence_and_totals(admission, monkeypatch):
    db, batch, page, *_ = admission
    create = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(CustomerService, "stage_migrated_customer", create)
    first = await page()
    assert (first.status, first.held, first.processed) == ("paused", 1, 1)
    final = await page()
    create.assert_not_called()
    assert (final.status, final.held, final.processed) == ("completed", 2, 2)
    assert batch.ready_count == 0 and batch.held_count == 2
    assert await page() == final
    assert len(db.scalars(select(CustomerImportAuditEvent)).all()) == 2
    assert db.scalars(select(CustomerImportRow.attempt_count)).all() == [1, 1]


@pytest.mark.asyncio
async def test_legacy_paused_batch_resumes_without_replaying_prior_rows(admission):
    db, batch, page, *_ = admission
    db.add(
        CustomerSourceIdentity(
            company_id=batch.company_id,
            branch_id=batch.branch_id,
            customer_id=uuid4(),
            source_system="file:file",
            source_customer_id="1",
            first_run_id=uuid4(),
        )
    )
    db.commit()
    assert (await page()).replayed == 1
    event = db.scalars(select(CustomerImportAuditEvent)).one()
    event.event_key = f"admit:{batch.migration_run_id}"
    db.commit()
    final = await page()
    assert (final.status, final.replayed, final.held, final.processed) == (
        "completed",
        1,
        1,
        2,
    )
    assert await page() == final


@pytest.mark.asyncio
async def test_missing_page_receipt_stops_only_that_batch(admission):
    db, _, page, *_ = admission
    await page()
    db.delete(db.scalars(select(CustomerImportAuditEvent)).one())
    db.commit()
    with pytest.raises(HTTPException) as error:
        await page()
    assert error.value.status_code == 409
    assert sorted(db.scalars(select(CustomerImportRow.attempt_count))) == [0, 1]


@pytest.mark.asyncio
async def test_staging_keeps_repeated_source_rows_and_unrelated_customers(
    admission, monkeypatch
):
    db, _, _, context, session = admission
    monkeypatch.setattr(audit_service, "stage", Mock())
    body = b"ID,Name\nsame,Original\nsame,Copy\nsame,Another\nother,Independent\n"
    result = await stage_customer_import(context, session, Response(), body)
    assert (result.source_rows, result.ready, result.duplicates) == (4, 2, 2)
    rows = db.scalars(
        select(CustomerImportRow)
        .where(CustomerImportRow.batch_id == result.batch_id)
        .order_by(CustomerImportRow.row_number)
    ).all()
    assert [row.source_record_id for row in rows] == ["same", "same", "same", "other"]
    assert [row.disposition for row in rows] == [
        "ready",
        "duplicate",
        "duplicate",
        "ready",
    ]
    assert rows[0].source_identity_key == "file:file:same"
    assert rows[-1].source_identity_key == "file:file:other"
    replay = await stage_customer_import(context, session, Response(), body)
    assert replay.reused and replay.batch_id == result.batch_id
    db.add(
        CustomerSourceIdentity(
            company_id=context.company.id,
            branch_id=context.active_branch.id,
            customer_id=uuid4(),
            source_system="file:file",
            source_customer_id="other",
            first_run_id=uuid4(),
        )
    )
    db.commit()
    final = await admit_customer_import(result.batch_id, context, session)
    assert (final.status, final.replayed, final.held) == ("completed", 1, 1)
    assert rows[0].reason_code == "duplicate_source_identity_in_file"
    assert rows[-1].processed
    response = Response()
    first = await get_customer_import_batch(
        result.batch_id,
        context,
        session,
        response,
        review_only=True,
        limit=2,
    )
    assert response.headers["Cache-Control"] == "private, no-store"
    assert first.has_more and [row.row_number for row in first.rows] == [2, 3]
    last = await get_customer_import_batch(
        result.batch_id,
        context,
        session,
        response,
        review_only=True,
        offset=2,
        limit=2,
    )
    assert not last.has_more and [row.row_number for row in last.rows] == [4]
    assert all(row.source_record_id == "same" for row in first.rows + last.rows)
    context.active_branch.id = uuid4()
    with pytest.raises(HTTPException) as denied:
        await get_customer_import_batch(result.batch_id, context, session, response)
    assert denied.value.status_code == 404


@pytest.mark.asyncio
async def test_new_customer_is_searchable_even_without_named_contact(
    admission, monkeypatch
):
    db, batch, page, _, session = admission
    monkeypatch.setattr(
        CustomerRepository, "next_customer_number", AsyncMock(return_value="CUS-1")
    )
    monkeypatch.setattr(CustomerService, "_stage_event", Mock())
    source = db.scalars(
        select(CustomerImportRow).where(CustomerImportRow.row_number == 1)
    ).one()
    source.payload = {
        **source.payload,
        "email": "Office@Example.com",
        "company_name": "Oak Services",
    }
    db.commit()
    result = await page()
    assert result.created == 1
    db.expire_all()
    customer = db.scalars(select(Customer)).one()
    assert customer.business_name == "Oak Services"
    assert customer.email == "Office@Example.com"
    assert customer.normalized_email == "office@example.com"
    assert customer.primary_phone == "7275550101"
    assert customer.normalized_primary_phone == "+17275550101"
    assert db.scalars(select(ServiceLocation.customer_id)).one() == customer.id
    assert db.scalars(select(CustomerSourceIdentity.customer_id)).one() == customer.id
    same = {"email": "office@example.com", "phone": "(727) 555-0101"}
    assert await _match_existing(session, batch.company_id, same) == (
        customer.id,
        False,
    )
    assert await _match_existing(session, uuid4(), same) == (None, False)
    customer.archived_at = customer.created_at
    db.commit()
    assert await _match_existing(session, batch.company_id, same) == (None, True)


@pytest.mark.asyncio
async def test_failed_location_rolls_back_only_its_customer(admission, monkeypatch):
    db, batch, _, context, session = admission
    monkeypatch.setattr(
        CustomerRepository,
        "next_customer_number",
        AsyncMock(side_effect=["CUS-1", "CUS-2"]),
    )
    # The first location event fails after both customer and location flush.
    monkeypatch.setattr(
        CustomerService,
        "_stage_event",
        Mock(side_effect=[None, ValueError("private canary"), None, None]),
    )
    source = db.scalars(
        select(CustomerImportRow).where(CustomerImportRow.row_number == 1)
    ).one()
    source.payload = {**source.payload, "email": "different@example.com"}
    db.commit()
    result = await admit_customer_import(batch.id, context, session)
    assert (result.created, result.held, result.processed) == (1, 1, 2)
    db.expire_all()
    assert source.reason_code == "invalid_customer_fields"
    customer = db.scalars(select(Customer)).one()
    assert customer.customer_number == "CUS-2"
    assert db.scalars(select(ServiceLocation.customer_id)).one() == customer.id
    assert db.scalars(select(CustomerSourceIdentity.customer_id)).one() == customer.id
