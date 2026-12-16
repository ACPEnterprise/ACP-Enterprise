from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.customers.errors import CustomerDuplicateReviewRequired
from app.customers.launch import CustomerLaunchService
from app.customers.repository import CustomerRepository
from app.customers.schemas import CustomerIntakeCreate, DuplicateCheckRequest
from pydantic import ValidationError


@pytest.mark.asyncio
async def test_concurrent_match_interrupts_intake_after_number_lock(monkeypatch):
    company = uuid4()
    reviewed = uuid4()
    calls = []

    @asynccontextmanager
    async def transaction():
        calls.append("begin")
        try:
            yield
        except CustomerDuplicateReviewRequired:
            calls.append("rollback")
            raise

    async def number(session, company_id):
        assert company_id == company
        calls.append("lock")
        return "CUS-000001"

    async def check(session, *, context, data):
        calls.append("check")
        assert data.secondary_phone == "7275550987"
        return SimpleNamespace(
            matches=[SimpleNamespace(id=reviewed), SimpleNamespace(id=uuid4())]
        )

    monkeypatch.setattr(CustomerRepository, "next_customer_number", number)
    service = CustomerLaunchService()
    monkeypatch.setattr(service, "duplicate_check", check)
    context = SimpleNamespace(active_branch=None, company=SimpleNamespace(id=company))
    data = CustomerIntakeCreate(
        customer_type="individual",
        first_name="Sample",
        last_name="Customer",
        primary_phone="7275550101",
        secondary_phone="7275550987",
        reviewed_duplicate_ids={reviewed},
    )
    with pytest.raises(CustomerDuplicateReviewRequired):
        await service.intake(
            SimpleNamespace(begin=transaction), context=context, data=data
        )
    assert calls == ["begin", "lock", "check", "rollback"]


@pytest.mark.parametrize("field", ["phone", "secondary_phone", "email"])
def test_invalid_preflight_returns_validation_error(field):
    with pytest.raises(ValidationError):
        DuplicateCheckRequest.model_validate({field: "invalid"})


@pytest.mark.asyncio
async def test_duplicate_search_includes_secondary_and_contact_fields_only_in_company():
    from datetime import datetime, timezone

    from app.customers.models import Customer, CustomerContact, ServiceLocation
    from app.platform.company import membership_models, models
    from app.platform.permissions import models as permissions
    from app.platform.users import models as users
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    assert all((membership_models, models, permissions, users))
    engine = create_engine("sqlite://")
    company = uuid4()
    owner = uuid4()
    with Session(engine) as db:
        # Only the columns and values used by this read path are required.
        for model in (Customer, CustomerContact, ServiceLocation):
            table = model.__table__
            columns = ",".join(f'"{column.name}"' for column in table.columns)
            db.connection().exec_driver_sql(f'CREATE TABLE "{table.name}" ({columns})')
        now = datetime.now(timezone.utc)
        for key, tenant, archived in [
            (owner, company, None),
            (uuid4(), uuid4(), None),
            (uuid4(), company, now),
        ]:
            db.execute(
                Customer.__table__.insert().values(
                    id=key,
                    company_id=tenant,
                    customer_type="residential",
                    customer_number="CUS-1",
                    display_name="Sample Customer",
                    normalized_name="sample customer",
                    status="active",
                    normalized_secondary_phone="+17275550987",
                    normalized_email="local@example.org",
                    archived_at=archived,
                    preferred_contact_method="phone",
                )
            )
        db.execute(
            CustomerContact.__table__.insert().values(
                customer_id=owner, normalized_office_phone="+17275550123"
            )
        )
        db.execute(
            ServiceLocation.__table__.insert().values(
                customer_id=owner, normalized_address="10 lake road tampa fl 33602"
            )
        )

        class Offline:
            async def execute(self, statement):
                return db.execute(statement)

            async def scalars(self, statement):
                return db.scalars(statement)

        result = await CustomerLaunchService().duplicate_check(
            Offline(),
            context=SimpleNamespace(
                active_branch=None, company=SimpleNamespace(id=company)
            ),
            data=DuplicateCheckRequest(
                first_name="Sample",
                last_name="Customer",
                phone="7275550987",
                email="local@example.org",
                address_line_1="10 Lake Road",
                city="Tampa",
                state="FL",
                postal_code="33602",
            ),
        )
        (match,) = result.matches
        assert match.id == owner and match.reasons == [
            "name",
            "phone",
            "email",
            "address",
        ]
        other = await CustomerLaunchService().duplicate_check(
            Offline(),
            context=SimpleNamespace(
                active_branch=None, company=SimpleNamespace(id=company)
            ),
            data=DuplicateCheckRequest(secondary_phone="7275550123"),
        )
        assert [(row.id, row.reasons) for row in other.matches] == [(owner, ["phone"])]
