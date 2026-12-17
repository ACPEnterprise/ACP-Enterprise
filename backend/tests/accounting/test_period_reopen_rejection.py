from contextlib import AbstractAsyncContextManager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.accounting.errors import AccountingConflict
from app.accounting.schemas import PeriodTransitionRequest
from app.accounting.service import AccountingService


class Transaction(AbstractAsyncContextManager[None]):
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_args: object) -> None:
        return None


class Session:
    def __init__(self, pending: object) -> None:
        self.scalar = AsyncMock(return_value=pending)

    def begin(self) -> Transaction:
        return Transaction()


def context(*, company_id: object, user_id: object) -> SimpleNamespace:
    return SimpleNamespace(
        company=SimpleNamespace(id=company_id), user=SimpleNamespace(id=user_id)
    )


@pytest.mark.asyncio
async def test_reopen_rejection_is_terminal_evidenced_and_versioned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = AccountingService()
    company_id = uuid4()
    requester_id = uuid4()
    rejector_id = uuid4()
    period = SimpleNamespace(
        id=uuid4(), company_id=company_id, status="closed", version=7, updated_at=None
    )
    pending = SimpleNamespace(
        id=uuid4(),
        requested_by_user_id=requester_id,
        approved_by_user_id=None,
        rejected_by_user_id=None,
        rejection_reason=None,
        rejection_evidence_digest=None,
        rejected_at=None,
    )
    monkeypatch.setattr(service, "_locked_period", AsyncMock(return_value=period))
    monkeypatch.setattr(service, "_audit", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(service, "_event", lambda *_args, **_kwargs: None)

    result = await service.reject_reopen(
        Session(pending),  # type: ignore[arg-type]
        context=context(company_id=company_id, user_id=rejector_id),  # type: ignore[arg-type]
        period_id=period.id,
        data=PeriodTransitionRequest(
            expected_version=7,
            reason="Source evidence did not support reopening",
            evidence_digest="a" * 64,
        ),
    )

    assert result is period
    assert period.status == "closed"
    assert period.version == 8
    assert pending.rejected_by_user_id == rejector_id
    assert pending.rejection_reason == "Source evidence did not support reopening"
    assert pending.rejection_evidence_digest == "a" * 64
    assert pending.rejected_at == period.updated_at


@pytest.mark.asyncio
async def test_reopen_requester_cannot_reject_own_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = AccountingService()
    company_id = uuid4()
    requester_id = uuid4()
    period = SimpleNamespace(id=uuid4(), status="closed", version=2)
    pending = SimpleNamespace(requested_by_user_id=requester_id)
    monkeypatch.setattr(service, "_locked_period", AsyncMock(return_value=period))

    with pytest.raises(AccountingConflict, match="must be distinct"):
        await service.reject_reopen(
            Session(pending),  # type: ignore[arg-type]
            context=context(company_id=company_id, user_id=requester_id),  # type: ignore[arg-type]
            period_id=period.id,
            data=PeriodTransitionRequest(
                expected_version=2,
                reason="No",
                evidence_digest="b" * 64,
            ),
        )
