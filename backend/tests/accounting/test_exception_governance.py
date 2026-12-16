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
