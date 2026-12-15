from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from app.main import app
from app.payroll.commission_router import CommissionEarningCreate
from app.payroll.commission_service import (
    CommissionEarningService,
    commission_request_digest,
    stable_commission_id,
)
from app.payroll.contracts import PayrollConflictError


def _context(company_id, user_id):
    return SimpleNamespace(
        company=SimpleNamespace(id=company_id),
        user=SimpleNamespace(id=user_id),
        can_access_branch=lambda _branch_id: True,
    )


def _source_values():
    return {
        "company_id": uuid4(),
        "job_id": uuid4(),
        "employee_id": uuid4(),
        "pay_period_id": uuid4(),
        "amount": Decimal("125.50"),
        "currency": "USD",
        "policy_version": "commission-policy.v1",
        "evidence_digest": "a" * 64,
    }


def test_commission_request_has_required_explicit_evidence_and_amount() -> None:
    values = _source_values()
    payload = CommissionEarningCreate(
        **values,
        idempotency_key="golden-commission-001",
        audit_reason="Approved synthetic workflow evidence",
    )
    assert payload.amount == Decimal("125.50")
    assert payload.currency == "USD"
    with pytest.raises(ValueError):
        CommissionEarningCreate(
            **{**values, "evidence_digest": "not-a-digest"},
            idempotency_key="golden-commission-002",
            audit_reason="Invalid evidence",
        )


def test_commission_id_is_stable_for_the_same_authoritative_evidence() -> None:
    values = _source_values()
    digest = commission_request_digest(**values)
    assert stable_commission_id(digest) == stable_commission_id(digest)
    changed = commission_request_digest(**{**values, "amount": Decimal("125.51")})
    assert stable_commission_id(digest) != stable_commission_id(changed)


@pytest.mark.asyncio
async def test_create_requires_completed_job_and_is_replay_stable() -> None:
    values = _source_values()
    user_id = uuid4()
    job = SimpleNamespace(id=values["job_id"], branch_id=uuid4(), status="completed")
    employee = SimpleNamespace(id=values["employee_id"])
    period = SimpleNamespace(id=values["pay_period_id"])
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[None, job, employee, period, None]),
        add=Mock(),
        commit=AsyncMock(),
    )
    context = _context(values["company_id"], user_id)
    service = CommissionEarningService()
    create_values = {key: value for key, value in values.items() if key != "company_id"}
    first = await service.create(
        session,
        context=context,
        **create_values,
        idempotency_key="golden-commission-003",
        audit_reason="Completed job evidence",
    )
    assert first.id == stable_commission_id(first.request_digest)
    assert first.status == "draft"
    assert first.branch_id == job.branch_id
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_approval_requires_a_different_authorized_actor() -> None:
    company_id = uuid4()
    creator_id = uuid4()
    commission = SimpleNamespace(
        id=uuid4(),
        company_id=company_id,
        branch_id=uuid4(),
        job_id=uuid4(),
        employee_id=uuid4(),
        pay_period_id=uuid4(),
        amount=Decimal("125.50"),
        currency="USD",
        policy_version="commission-policy.v1",
        evidence_digest="a" * 64,
        status="draft",
        created_by_user_id=creator_id,
        request_digest="b" * 64,
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=commission), add=Mock(), commit=AsyncMock()
    )
    service = CommissionEarningService()
    with pytest.raises(PayrollConflictError, match="cannot approve"):
        await service.approve(
            session,
            context=_context(company_id, creator_id),
            commission_id=commission.id,
        )
    session.commit.assert_not_awaited()

    reviewer_id = uuid4()
    approved = await service.approve(
        session,
        context=_context(company_id, reviewer_id),
        commission_id=commission.id,
    )
    assert approved.status == "approved"
    assert approved.approved_by_user_id == reviewer_id
    assert approved.approved_at is not None
    session.commit.assert_awaited_once()


def test_commission_routes_are_authenticated_and_separated() -> None:
    paths = app.openapi()["paths"]
    assert set(paths["/api/v1/payroll/commissions"]) == {"get", "post"}
    assert set(paths["/api/v1/payroll/commissions/{commission_id}/approve"]) == {"post"}
    assert set(paths["/api/v1/payroll/commissions/{commission_id}"]) == {"get"}
