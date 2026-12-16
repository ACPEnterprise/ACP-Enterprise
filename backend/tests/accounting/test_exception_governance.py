from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounting.errors import AccountingConflict, AccountingValidation
from app.accounting.exception_governance import (
    AccountingExceptionGovernanceService,
    OperationalExceptionDraft,
    SourcePopulationDraft,
)
from app.events.schemas import BusinessEventCreate
from app.events.types import EventType
from app.platform.audit.service import AuditEntry


def test_versioned_population_has_no_hardcoded_record_count() -> None:
    service = AccountingExceptionGovernanceService()
    for count in (0, 131, 20_702, 20_748, 5_000_000):
        service._validate_population(
            SourcePopulationDraft(
                source_system="qbo",
                population_key="all-county-accounting",
                version=7,
                as_of=datetime(2026, 12, 16, tzinfo=timezone.utc),
                record_count=count,
                manifest_digest="a" * 64,
                evidence_digest="b" * 64,
            )
        )


def test_exception_restriction_is_explicit_and_bounded() -> None:
    service = AccountingExceptionGovernanceService()
    service._validate_exception(
        OperationalExceptionDraft(
            population_id=uuid4(),
            exception_identity="payment:73",
            family="payment",
            classification="missing_native_link",
            severity="blocking",
            operation_restriction="source_identity",
            source_identity="qbo:payment:73",
            native_identity=None,
            amount=Decimal("100.00"),
            currency="USD",
            description="Held pending authoritative customer or invoice evidence.",
            evidence_digest="c" * 64,
        )
    )

    period_id = uuid4()
    service._validate_exception(
        OperationalExceptionDraft(
            population_id=uuid4(),
            exception_identity="period:2026-11",
            family="period_close",
            classification="unresolved_variance",
            severity="blocking",
            operation_restriction="period_close",
            source_identity=None,
            native_identity=None,
            amount=Decimal("1.00"),
            currency="USD",
            description="The exact accounting period remains held.",
            evidence_digest="e" * 64,
            period_id=period_id,
        )
    )
    with pytest.raises(AccountingValidation, match="requires a period identity"):
        service._validate_exception(
            OperationalExceptionDraft(
                population_id=uuid4(),
                exception_identity="period:unscoped",
                family="period_close",
                classification="unresolved_variance",
                severity="blocking",
                operation_restriction="period_close",
                source_identity=None,
                native_identity=None,
                amount=None,
                currency=None,
                description="Unscoped close blockers are invalid.",
                evidence_digest="f" * 64,
            )
        )
    with pytest.raises(AccountingValidation, match="requires a source identity"):
        service._validate_exception(
            OperationalExceptionDraft(
                population_id=uuid4(),
                exception_identity="payment:held",
                family="payment",
                classification="missing_native_link",
                severity="blocking",
                operation_restriction="source_identity",
                source_identity=None,
                native_identity=None,
                amount=None,
                currency=None,
                description="Held.",
                evidence_digest="d" * 64,
            )
        )


class ScalarSession:
    def __init__(self, row):
        self.row = row

    async def scalar(self, statement):
        return self.row


class RecordingSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, row: object) -> None:
        self.added.append(row)


def test_exception_transition_stages_scoped_audit_and_business_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id = uuid4()
    actor_id = uuid4()
    period_id = uuid4()
    row = SimpleNamespace(
        id=uuid4(),
        company_id=company_id,
        population_id=uuid4(),
        period_id=period_id,
        exception_identity="period:2026-11:variance",
        family="period_close",
        classification="unresolved_variance",
        severity="blocking",
        operation_restriction="period_close",
        status="recommended",
        version=2,
    )
    session = RecordingSession()
    audit_entries: list[AuditEntry] = []
    events: list[BusinessEventCreate] = []
    monkeypatch.setattr(
        "app.accounting.exception_governance.AuditService.stage",
        lambda _session, entry: audit_entries.append(entry),
    )
    monkeypatch.setattr(
        "app.accounting.exception_governance.BusinessEventService.stage",
        lambda _session, event: events.append(event),
    )

    AccountingExceptionGovernanceService._stage_transition(
        session,  # type: ignore[arg-type]
        row=row,  # type: ignore[arg-type]
        actor_id=actor_id,
        action="accounting.operational_exception.recommended",
        event_type=EventType.ACCOUNTING_OPERATIONAL_EXCEPTION_RECOMMENDED,
        prior_status="open",
        evidence_digest="a" * 64,
    )

    audit = audit_entries[0]
    event = events[0]
    assert audit.company_id == event.company_id == company_id
    assert audit.actor_user_id == event.user_id == actor_id
    assert audit.resource_id == event.entity_id == row.id
    assert audit.details["period_id"] == event.payload["period_id"] == str(period_id)
    assert audit.details["evidence_digest"] == event.payload["evidence_digest"]


@pytest.mark.asyncio
async def test_resolution_requires_independent_finance_actor() -> None:
    actor_id = uuid4()
    row = SimpleNamespace(
        version=2,
        status="recommended",
        created_by_user_id=actor_id,
        recommended_by_user_id=uuid4(),
    )
    with pytest.raises(AccountingConflict, match="independent approver"):
        await AccountingExceptionGovernanceService().resolve(
            ScalarSession(row),  # type: ignore[arg-type]
            company_id=uuid4(),
            exception_id=uuid4(),
            actor_id=actor_id,
            expected_version=2,
            disposition="resolved",
            resolution="Accepted source-backed link.",
            evidence_digest="e" * 64,
        )
