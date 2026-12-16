from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.payroll.accounting_posting import ADAPTER_VERSION
from app.payroll.contracts import PayrollConflictError
from app.payroll.six_cycle_accounting_evidence import (
    build_accounting_cycle_receipt,
)

SHA = "8b7791d9c5ff7237423b3c242d7982e25e2e3062"


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def evidence() -> dict[str, object]:
    company_id, run_id, event_id, journal_id, period_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    preparer, approver, poster = uuid4(), uuid4(), uuid4()
    now = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
    policy = SimpleNamespace(
        id=uuid4(),
        company_id=company_id,
        policy_version=3,
        definition_version="test",
        recognition_event="payroll_accrual",
        currency="USD",
        effective_start=date(2026, 1, 1),
        effective_end=None,
        lifecycle="approved",
        decision_evidence_digest="1" * 64,
        policy_digest="2" * 64,
        created_by_user_id=uuid4(),
        approved_by_user_id=uuid4(),
        approved_at=now,
    )
    debit_mapping = SimpleNamespace(
        id=uuid4(),
        company_id=company_id,
        mapping_version=2,
        definition_version="test",
        recognition_event="payroll_accrual",
        component="gross_wages",
        posting_side="debit",
        account_id=uuid4(),
        currency="USD",
        effective_start=date(2026, 1, 1),
        effective_end=None,
        lifecycle="approved",
        approval_evidence_digest="3" * 64,
        mapping_digest="4" * 64,
        created_by_user_id=uuid4(),
        approved_by_user_id=uuid4(),
        approved_at=now,
    )
    credit_mapping = SimpleNamespace(
        id=uuid4(),
        company_id=company_id,
        mapping_version=2,
        definition_version="test",
        recognition_event="payroll_accrual",
        component="net_pay_payable",
        posting_side="credit",
        account_id=uuid4(),
        currency="USD",
        effective_start=date(2026, 1, 1),
        effective_end=None,
        lifecycle="approved",
        approval_evidence_digest="5" * 64,
        mapping_digest="6" * 64,
        created_by_user_id=uuid4(),
        approved_by_user_id=uuid4(),
        approved_at=now,
    )
    mappings = tuple(sorted((debit_mapping, credit_mapping), key=lambda item: item.component))
    components = {"gross_wages": "1700.00", "net_pay_payable": "1700.00"}
    source_digest = digest(
        {
            "policy_id": str(policy.id),
            "policy_digest": policy.policy_digest,
            "mapping_ids": tuple(str(item.id) for item in mappings),
            "mapping_digests": tuple(item.mapping_digest for item in mappings),
            "fact_components": components,
            "source_id": str(run_id),
            "source_event_id": str(event_id),
            "event_type": "payroll.payroll_accrual",
            "effective_date": "2026-12-16",
            "currency": "USD",
            "adapter_version": ADAPTER_VERSION,
        }
    )
    mapping_set_digest = digest(tuple(item.mapping_digest for item in mappings))
    fact_digest = "7" * 64
    run = SimpleNamespace(
        id=run_id,
        company_id=company_id,
        currency="USD",
        run_digest="8" * 64,
        aggregate_gross=Decimal("1500.00"),
        aggregate_net_pay=Decimal("1200.00"),
        lifecycle="approved",
    )
    consumption = SimpleNamespace(
        id=uuid4(),
        company_id=company_id,
        recognition_event="payroll_accrual",
        source_type="payroll",
        source_id=run_id,
        source_event_id=event_id,
        source_digest=source_digest,
        fact_digest=fact_digest,
        candidate_identity="candidate",
        amount=Decimal("1700.00"),
        currency="USD",
        lifecycle="posted",
        journal_id=journal_id,
        journal_version=4,
        prepared_by_user_id=preparer,
        posted_at=now,
    )
    journal = SimpleNamespace(
        id=journal_id,
        company_id=company_id,
        period_id=period_id,
        journal_type="automated",
        status="posted",
        effective_date=date(2026, 12, 16),
        currency="USD",
        description="payroll",
        total_debits=Decimal("1700.00"),
        total_credits=Decimal("1700.00"),
        source_system="acp_enterprise",
        source_type="payroll",
        source_identity=f"payroll:{run_id}:{event_id}",
        source_digest=fact_digest,
        posting_rule_version=(
            f"payroll:{policy.policy_digest[:24]}:{mapping_set_digest[:24]}"
        ),
        client_idempotency_key="test",
        prepared_by_user_id=preparer,
        approved_by_user_id=approver,
        posted_at=now,
        version=4,
    )
    lines = (
        SimpleNamespace(
            id=uuid4(), company_id=company_id, journal_id=journal_id, ordinal=1,
            account_id=debit_mapping.account_id, branch_id=None, debit=Decimal("1700.00"),
            credit=Decimal(0), description="gross_wages",
        ),
        SimpleNamespace(
            id=uuid4(), company_id=company_id, journal_id=journal_id, ordinal=2,
            account_id=credit_mapping.account_id, branch_id=None, debit=Decimal(0),
            credit=Decimal("1700.00"), description="net_pay_payable",
        ),
    )
    return {
        "candidate_sha": SHA,
        "cycle_sequence": 1,
        "accounting_close_stage_evidence_digest": "9" * 64,
        "run": run,
        "consumption": consumption,
        "journal": journal,
        "approval": SimpleNamespace(
            id=uuid4(), company_id=company_id, journal_id=journal_id,
            approval_type="journal", approved_by_user_id=approver,
            evidence_digest=source_digest, reason="approved", approved_at=now,
        ),
        "period": SimpleNamespace(
            id=period_id, company_id=company_id, name="December",
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 31), version=2,
            status="open", created_by_user_id=uuid4(),
        ),
        "lines": lines,
        "policy": policy,
        "mappings": mappings,
        "poster_audit": SimpleNamespace(
            action="accounting.journal.posted", outcome="success",
            actor_user_id=poster, company_id=company_id,
            resource_type="accounting_journal", resource_id=journal_id,
            correlation_id=uuid4(), details={}, occurred_at=now,
        ),
        "has_posted_reversal": False,
    }


def test_builds_receipt_from_exact_posted_authority() -> None:
    receipt = build_accounting_cycle_receipt(**evidence())  # type: ignore[arg-type]

    assert receipt["schema"] == "twelvehats.payroll-accounting-cycle-evidence/v1"
    assert receipt["journal"]["status"] == "posted"
    assert len(set(receipt["actors"].values())) == 3
    unsigned = {key: value for key, value in receipt.items() if key != "evidence_digest"}
    assert receipt["evidence_digest"] == digest(unsigned)


def test_rejects_reversed_or_actor_conflicted_authority() -> None:
    reversed_evidence = evidence()
    reversed_evidence["has_posted_reversal"] = True
    with pytest.raises(PayrollConflictError, match="posted Payroll accrual"):
        build_accounting_cycle_receipt(**reversed_evidence)  # type: ignore[arg-type]

    conflicted = evidence()
    conflicted["poster_audit"].actor_user_id = conflicted["journal"].prepared_by_user_id
    with pytest.raises(PayrollConflictError, match="three distinct"):
        build_accounting_cycle_receipt(**conflicted)  # type: ignore[arg-type]
