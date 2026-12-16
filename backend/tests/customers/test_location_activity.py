from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from app.customers.errors import CustomerChildNotFoundError
from app.customers.repository import CustomerRepository
from app.customers.schemas import ServiceLocationCreate, ServiceLocationUpdate
from app.customers.service import CustomerService


@pytest.mark.asyncio
async def test_deactivation_clears_primary_and_protects_archived(monkeypatch):
    customer_id = uuid4()
    location = SimpleNamespace(
        id=uuid4(),
        archived_at=None,
        **ServiceLocationCreate(
            address="10 Main",
            city="Tampa",
            state="FL",
            postal_code="33602",
            is_primary=True,
        ).model_dump(),
    )
    context = SimpleNamespace(company=SimpleNamespace(id=uuid4()))
    service = CustomerService()
    session = SimpleNamespace(begin=nullcontext)
    event = Mock()
    monkeypatch.setattr(
        service,
        "_customer_for_update",
        AsyncMock(return_value=SimpleNamespace(id=customer_id)),
    )
    monkeypatch.setattr(service, "_stage_event", event)
    monkeypatch.setattr(
        CustomerRepository, "get_location", AsyncMock(return_value=location)
    )

    async def update(active):
        return await service.update_location(
            session,
            context=context,
            customer_id=customer_id,
            location_id=location.id,
            data=ServiceLocationUpdate(active=active),
        )

    await update(False)
    assert not location.active and not location.is_primary
    assert event.call_args.kwargs["payload"]["changed_fields"] == [
        "active",
        "is_primary",
    ]
    await update(True)
    assert location.active and not location.is_primary
    location.archived_at = "previous"
    with pytest.raises(CustomerChildNotFoundError):
        await update(False)
    assert location.active
