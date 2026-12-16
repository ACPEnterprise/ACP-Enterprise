from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounting.errors import AccountingConflict
from app.accounting.posting.source_facts import (
    AP_BILL_COMPONENT_CONTROL,
    AP_BILL_MAPPING_COMPONENT_PREFIX,
    AP_BILL_REVERSAL_SOURCE_TYPE,
    AP_DISBURSEMENT_COMPONENT_CLEARING,
    AP_DISBURSEMENT_REVERSAL_SOURCE_TYPE,
    bill_reversal_fact,
    disbursement_reversal_fact,
)
from app.accounting.posting.source_posting import SOURCE_RULE_PAIRS
from app.events.types import EventType

NOW = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)


def test_bill_reversal_requires_posted_original_and_preserves_line_mapping() -> None:
    company, branch, bill_id, revision_id, mapping, actor = (uuid4() for _ in range(6))
    bill = SimpleNamespace(
        id=bill_id,
        company_id=company,
        branch_id=branch,
        status="reversed",
        accounting_status="reversed",
        open_amount=Decimal("0.00"),
        total_amount=Decimal("80.00"),
        currency="USD",
    )
    revision = SimpleNamespace(id=revision_id, canonical_digest="a" * 64)
    lines = (
        SimpleNamespace(
            company_id=company,
            revision_id=revision_id,
            branch_id=branch,
            mapping_id=mapping,
            net_amount=Decimal("75.00"),
            tax_amount=Decimal("5.00"),
        ),
    )
    entry = SimpleNamespace(
        company_id=company,
        source_id=bill_id,
        entry_type="bill_reversal",
        branch_id=branch,
        currency="USD",
        amount=Decimal("-80.00"),
        actor_user_id=actor,
        evidence_digest="b" * 64,
        effective_date=date(2026, 12, 16),
    )
    receipt = SimpleNamespace(
        company_id=company,
        source_type="bill",
        source_id=bill_id,
        status="posted",
        journal_id=uuid4(),
        journal_version=4,
    )
    event = SimpleNamespace(
        id=uuid4(),
        event_type=EventType.ACCOUNTS_PAYABLE_BILL_REVERSED.value,
        company_id=company,
        entity_type="accounts_payable",
        entity_id=bill_id,
        user_id=actor,
        occurred_at=NOW,
        payload={"bill_id": str(bill_id), "reason_digest": "b" * 64},
    )
    fact = bill_reversal_fact(
        bill=bill,
        revision=revision,
        lines=lines,
        entry=entry,
        original_receipt=receipt,
        event=event,
    )
    assert fact.source_type == AP_BILL_REVERSAL_SOURCE_TYPE
    assert fact.components == {
        AP_BILL_COMPONENT_CONTROL: Decimal("80.00"),
        f"{AP_BILL_MAPPING_COMPONENT_PREFIX}{mapping}": Decimal("80.00"),
    }

    receipt.status = "reconciliation_required"
    with pytest.raises(AccountingConflict, match="posted original"):
        bill_reversal_fact(
            bill=bill,
            revision=revision,
            lines=lines,
            entry=entry,
            original_receipt=receipt,
            event=event,
        )


def test_disbursement_reversal_requires_every_original_application_receipt() -> None:
    company, branch, disbursement_id, actor = (uuid4() for _ in range(4))
    applications = tuple(
        SimpleNamespace(
            id=uuid4(),
            company_id=company,
            disbursement_id=disbursement_id,
            status="reversed",
            amount=amount,
        )
        for amount in (Decimal("20.00"), Decimal("30.00"))
    )
    disbursement = SimpleNamespace(
        id=disbursement_id,
        company_id=company,
        branch_id=branch,
        status="reversed",
        available_amount=Decimal("0.00"),
        currency="USD",
        evidence_digest="c" * 64,
    )
    entry = SimpleNamespace(
        company_id=company,
        source_id=disbursement_id,
        entry_type="disbursement_reversal",
        branch_id=branch,
        currency="USD",
        actor_user_id=actor,
        evidence_digest="d" * 64,
        amount=Decimal("50.00"),
        effective_date=date(2026, 12, 16),
    )
    receipts = tuple(
        SimpleNamespace(
            company_id=company,
            source_type="disbursement",
            source_id=row.id,
            status="posted",
            journal_id=uuid4(),
            journal_version=2,
        )
        for row in applications
    )
    event = SimpleNamespace(
        id=uuid4(),
        event_type=EventType.ACCOUNTS_PAYABLE_DISBURSEMENT_REVERSED.value,
        company_id=company,
        entity_type="accounts_payable",
        entity_id=disbursement_id,
        user_id=actor,
        occurred_at=NOW,
        payload={"disbursement_id": str(disbursement_id), "reason_digest": "d" * 64},
    )
    fact = disbursement_reversal_fact(
        disbursement=disbursement,
        applications=applications,
        entry=entry,
        original_receipts=receipts,
        event=event,
    )
    assert fact.source_type == AP_DISBURSEMENT_REVERSAL_SOURCE_TYPE
    assert fact.components == {
        AP_BILL_COMPONENT_CONTROL: Decimal("50.00"),
        AP_DISBURSEMENT_COMPONENT_CLEARING: Decimal("50.00"),
    }
    with pytest.raises(AccountingConflict, match="Every reversed application"):
        disbursement_reversal_fact(
            disbursement=disbursement,
            applications=applications,
            entry=entry,
            original_receipts=receipts[:1],
            event=event,
        )


def test_allocation_only_events_are_not_gl_source_rule_pairs() -> None:
    assert (
        "vendor_credit_application",
        "accounts_payable.vendor_credit_applied",
    ) not in SOURCE_RULE_PAIRS
    assert all("unappl" not in event for _, event in SOURCE_RULE_PAIRS)
