from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.accounting.audit_export import (
    AccountingAuditEntry,
    _digest,
    _safe_details,
    accounting_audit_export_service,
)
from app.accounting.errors import AccountingPermissionDenied, AccountingValidation


def context(*branches):
    return SimpleNamespace(
        company=SimpleNamespace(id=uuid4()),
        authorized_branch_ids=frozenset(branches),
    )


def test_safe_details_redact_secret_shaped_fields_recursively() -> None:
    result = _safe_details(
        {
            "journal_id": str(uuid4()),
            "nested": {
                "access_token": "do-not-export",
                "raw-payload": {"bank": "protected"},
                "safe_reference": "source-123",
            },
            "items": [{"private_key": "do-not-export"}],
        }
    )
    assert result["nested"] == {
        "access_token": "[redacted]",
        "raw-payload": "[redacted]",
        "safe_reference": "source-123",
    }
    assert result["items"] == [{"private_key": "[redacted]"}]
    assert "do-not-export" not in str(result)


def test_digest_is_deterministic_across_key_order() -> None:
    assert _digest({"b": 2, "a": 1}) == _digest({"a": 1, "b": 2})
    assert len(_digest({"a": 1})) == 64


def test_branch_scope_and_export_bounds_fail_closed() -> None:
    allowed, forbidden = uuid4(), uuid4()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = start + timedelta(days=30)
    with pytest.raises(AccountingPermissionDenied):
        accounting_audit_export_service._validate(
            context(allowed), forbidden, start, end, 10, 100
        )
    with pytest.raises(AccountingValidation, match="366 days"):
        accounting_audit_export_service._validate(
            context(allowed), allowed, start, start + timedelta(days=367), 10, 1000
        )
    with pytest.raises(AccountingValidation, match="safe bound"):
        accounting_audit_export_service._validate(
            context(allowed), allowed, start, end, 1001, 1000
        )


def test_naive_or_reversed_dates_are_rejected() -> None:
    branch = uuid4()
    aware = datetime(2026, 1, 2, tzinfo=timezone.utc)
    with pytest.raises(AccountingValidation, match="timezone-aware"):
        accounting_audit_export_service._validate(
            context(branch), branch, aware.replace(tzinfo=None), aware, 10, 100
        )
    with pytest.raises(AccountingValidation, match="period is invalid"):
        accounting_audit_export_service._validate(
            context(branch), branch, aware, aware - timedelta(days=1), 10, 100
        )


def audit_entry() -> AccountingAuditEntry:
    return AccountingAuditEntry(
        id=uuid4(),
        occurred_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        action="accounting.journal.posted",
        outcome="success",
        actor_user_id=None,
        branch_id=None,
        resource_type="accounting_journal",
        resource_id=None,
        reason_code=None,
        correlation_id=uuid4(),
        details={},
        journal=None,
        source=None,
        evidence_digest="a" * 64,
    )


@pytest.mark.asyncio
async def test_export_fails_closed_instead_of_sealing_a_truncated_subset(
    monkeypatch,
) -> None:
    branch = uuid4()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = start + timedelta(days=30)
    records = AsyncMock(return_value=(object(), object(), object()))
    monkeypatch.setattr(accounting_audit_export_service, "_records", records)
    with pytest.raises(AccountingValidation, match="exceeds the bounded row limit"):
        await accounting_audit_export_service.export(
            object(),  # type: ignore[arg-type]
            context=context(branch),
            branch_id=branch,
            start_at=start,
            end_at=end,
            limit=2,
            generated_at=end,
        )
    assert records.await_args.kwargs["limit"] == 3


@pytest.mark.asyncio
async def test_complete_export_binds_total_and_completeness(monkeypatch) -> None:
    branch = uuid4()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = start + timedelta(days=30)
    records = AsyncMock(return_value=(object(), object()))
    entry = audit_entry()
    monkeypatch.setattr(accounting_audit_export_service, "_records", records)
    monkeypatch.setattr(
        accounting_audit_export_service,
        "_entry",
        AsyncMock(return_value=entry),
    )
    result = await accounting_audit_export_service.export(
        object(),  # type: ignore[arg-type]
        context=context(branch),
        branch_id=branch,
        start_at=start,
        end_at=end,
        limit=2,
        generated_at=end,
    )
    assert result.complete is True
    assert result.row_count == result.total_count == 2
    assert records.await_args.kwargs["limit"] == 3


@pytest.mark.asyncio
async def test_accounting_audit_scope_includes_only_bounded_payroll_accounting() -> (
    None
):
    class Result:
        def all(self):
            return []

    class Session:
        statement = None

        async def scalars(self, statement):
            self.statement = statement
            return Result()

    session = Session()
    branch = uuid4()
    await accounting_audit_export_service._records(
        session,  # type: ignore[arg-type]
        context=context(branch),
        branch_id=branch,
        start_at=None,
        end_at=None,
        before_at=None,
        before_id=None,
        limit=10,
    )
    parameters = tuple(session.statement.compile().params.values())
    assert "payroll.accounting_" in parameters
    assert any(
        isinstance(value, (list, tuple)) and "payroll_accounting_consumption" in value
        for value in parameters
    )
