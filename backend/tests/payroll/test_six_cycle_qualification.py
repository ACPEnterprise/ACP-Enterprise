"""Pure contract tests for the native Payroll six-cycle evidence seal."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import NAMESPACE_DNS, uuid5

import pytest
from app.payroll.six_cycle_qualification import QualificationFailure, qualify

SHA = "8b7791d9c5ff7237423b3c242d7982e25e2e3062"
COMPANY_ID = str(uuid5(NAMESPACE_DNS, "six-cycle-company"))


def identity(label: str) -> str:
    return str(uuid5(NAMESPACE_DNS, label))


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def passed(
    label: str,
    *,
    ordinal: int | None = None,
    minute: int = 0,
    observation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    evidence = dict(observation) if observation is not None else {"observation": label}
    value: dict[str, Any] = {
        "status": "PASS",
        "observed_at": datetime(
            2026, 12, 16, 12, minute, tzinfo=timezone.utc
        ).isoformat(),
        "evidence": evidence,
        "evidence_digest": digest(evidence),
    }
    if ordinal is not None:
        value["ordinal"] = ordinal
    return value


def cycle(sequence: int) -> dict[str, Any]:
    period_start = date(2026, 10, 5) + timedelta(days=(sequence - 1) * 7)
    period_end = period_start + timedelta(days=6)
    pay_date = period_end + timedelta(days=3)
    run_id = identity(f"synthetic-run-{sequence}")
    stages = {
        stage: passed(f"{sequence}:{stage}", ordinal=ordinal, minute=ordinal)
        for ordinal, stage in enumerate(
            (
                "assemble",
                "calculate",
                "review",
                "approve",
                "close",
                "paper_check",
                "pay_statement",
                "accounting_close",
                "historical_reconciliation",
            ),
            start=1,
        )
    }
    source_digest = "a" * 64
    fact_digest = "b" * 64
    journal_id = identity(f"journal-{sequence}")
    source_receipt: dict[str, Any] = {
        "schema": "twelvehats.payroll-accounting-cycle-evidence/v1",
        "source": "native_accounting_posted_evidence",
        "candidate_sha": SHA,
        "cycle_sequence": sequence,
        "stage": "accounting_close",
        "accounting_close_stage_evidence_digest": stages["accounting_close"][
            "evidence_digest"
        ],
        "company_id": COMPANY_ID,
        "branch_id": None,
        "payroll_run_id": run_id,
        "payroll_run_digest": "c" * 64,
        "currency": "USD",
        "payroll_gross": "1500.00",
        "payroll_net": "1200.00",
        "total_debits": "1700.00",
        "total_credits": "1700.00",
        "consumption": {
            "id": identity(f"consumption-{sequence}"),
            "source_event_id": identity(f"source-event-{sequence}"),
            "source_digest": source_digest,
            "fact_digest": fact_digest,
            "lifecycle": "posted",
            "journal_id": journal_id,
            "journal_version": 4,
            "posted_at": "2026-12-16T12:08:00+00:00",
        },
        "journal": {
            "id": journal_id,
            "version": 4,
            "status": "posted",
            "period_id": identity(f"period-{sequence}"),
            "period_version": 1,
            "effective_date": pay_date.isoformat(),
            "posted_at": "2026-12-16T12:08:00+00:00",
            "source_identity": f"payroll:{run_id}",
            "source_digest": fact_digest,
            "posting_rule_version": "payroll:test:test",
            "line_evidence_digest": "d" * 64,
        },
        "policy": {
            "id": identity(f"policy-{sequence}"),
            "version": 1,
            "digest": "e" * 64,
            "decision_evidence_digest": "f" * 64,
        },
        "mappings": [
            {
                "id": identity(f"mapping-{sequence}-debit"),
                "version": 1,
                "component": "gross_wages",
                "side": "debit",
                "account_id": identity(f"account-{sequence}-debit"),
                "digest": "1" * 64,
                "approval_evidence_digest": "2" * 64,
            },
            {
                "id": identity(f"mapping-{sequence}-credit"),
                "version": 1,
                "component": "net_pay_payable",
                "side": "credit",
                "account_id": identity(f"account-{sequence}-credit"),
                "digest": "3" * 64,
                "approval_evidence_digest": "4" * 64,
            },
        ],
        "approval": {
            "id": identity(f"approval-{sequence}"),
            "evidence_digest": source_digest,
            "approved_at": "2026-12-16T12:07:00+00:00",
        },
        "actors": {
            "preparer": identity(f"accounting-preparer-{sequence}"),
            "approver": identity(f"accounting-approver-{sequence}"),
            "poster": identity(f"accounting-poster-{sequence}"),
        },
    }
    source_receipt["evidence_digest"] = digest(source_receipt)
    tenant_observation = {
        "candidate_sha": SHA,
        "run_id": run_id,
        "company_id": COMPANY_ID,
        "branch_id": None,
    }
    value: dict[str, Any] = {
        "sequence": sequence,
        "serving_sha": SHA,
        "fixture": "SYNTHETIC_DISPOSABLE_PAYROLL",
        "run_id": run_id,
        "company_id": COMPANY_ID,
        "branch_id": None,
        "reviewer_actor_id": f"disposable-reviewer-{sequence}",
        "approver_actor_id": f"disposable-approver-{sequence}",
        "pay_period": {
            "start": period_start.isoformat(),
            "end": period_end.isoformat(),
            "pay_date": pay_date.isoformat(),
        },
        "stages": stages,
        "controls": {
            control: passed(
                f"{sequence}:{control}",
                observation=(
                    tenant_observation
                    if control in {"tenant_isolation", "authenticated_browser"}
                    else None
                ),
            )
            for control in (
                "idempotent_replay",
                "concurrency",
                "tenant_isolation",
                "permission_negative",
                "restart_persistence",
                "authenticated_browser",
            )
        },
        "reconciliation": {
            "employees": [
                {
                    "employee_evidence_id": f"employee-{sequence}-a",
                    "gross": "1000.00",
                    "net": "800.00",
                    "variance": "0.00",
                },
                {
                    "employee_evidence_id": f"employee-{sequence}-b",
                    "gross": "500.00",
                    "net": "400.00",
                    "variance": "0.00",
                },
            ],
            "company_gross": "1500.00",
            "company_net": "1200.00",
            "accounting_variance": "0.00",
            "accounting_source_receipt": source_receipt,
        },
    }
    value["cycle_digest"] = digest(value)
    return value


def evidence() -> dict[str, Any]:
    cycles = [cycle(index) for index in range(1, 7)]
    review_observation = {
        "candidate_sha": SHA,
        "cycle_digests": [item["cycle_digest"] for item in cycles],
    }
    return {
        "schema": "twelvehats.payroll-six-cycle-evidence/v1",
        "candidate_sha": SHA,
        "cycles": cycles,
        "independent_review": {
            "reviewer_id": "disposable-independent-reviewer",
            "status": "PASS",
            "observed_at": "2026-12-16T13:00:00+00:00",
            "evidence": review_observation,
            "evidence_digest": digest(review_observation),
        },
    }


def resign(item: dict[str, Any]) -> None:
    item.pop("cycle_digest", None)
    item["cycle_digest"] = digest(item)


def test_qualifies_six_exact_sha_zero_variance_cycles() -> None:
    receipt = qualify(evidence(), expected_sha=SHA)

    assert receipt["status"] == "PASS"
    assert receipt["cycle_count"] == 6
    assert receipt["protected_or_live_acceptance"] is False
    assert len(receipt["qualification_digest"]) == 64
    assert receipt["external_actions"] == {
        "payment_execution": "not_performed",
        "tax_filing": "not_performed",
        "automatic_accounting_posting": "not_performed",
    }


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda value: value["cycles"].pop(), "exactly six"),
        (lambda value: value.update(candidate_sha="0" * 40), "candidate SHA"),
        (
            lambda value: value["cycles"][0].update(sequence=2),
            "consecutive",
        ),
        (
            lambda value: value["cycles"][0].update(
                approver_actor_id=value["cycles"][0]["reviewer_actor_id"]
            ),
            "not distinct",
        ),
        (
            lambda value: value["cycles"][0]["controls"]["tenant_isolation"].update(
                status="FAIL"
            ),
            "did not PASS",
        ),
        (
            lambda value: value["cycles"][0]["reconciliation"].update(
                accounting_variance="0.01"
            ),
            "accounting variance",
        ),
        (
            lambda value: value["cycles"][0]["reconciliation"].update(
                company_net="1199.99"
            ),
            "do not tie",
        ),
        (
            lambda value: value["cycles"][0]["stages"]["calculate"].update(
                evidence_digest="f" * 64
            ),
            "digest does not match",
        ),
        (
            lambda value: value["cycles"][0]["stages"]["calculate"].update(ordinal=9),
            "invalid lifecycle ordinal",
        ),
        (
            lambda value: value["cycles"][0]["reconciliation"]["employees"].append(
                deepcopy(value["cycles"][0]["reconciliation"]["employees"][0])
            ),
            "duplicate employee",
        ),
        (
            lambda value: value["cycles"][0]["reconciliation"]["employees"][0].update(
                gross="-1.00"
            ),
            "negative monetary",
        ),
        (
            lambda value: value["cycles"][0]["reconciliation"][
                "accounting_source_receipt"
            ].update(total_credits="1699.99"),
            "receipt digest is invalid",
        ),
        (
            lambda value: value["cycles"][1]["pay_period"].update(start="2026-10-13"),
            "seven-day pay period",
        ),
    ],
)
def test_rejects_incomplete_or_inconsistent_evidence(
    mutation: Callable[[dict[str, Any]], None], message: str
) -> None:
    payload = evidence()
    mutation(payload)
    for item in payload["cycles"]:
        resign(item)

    with pytest.raises(QualificationFailure, match=message):
        qualify(payload, expected_sha=SHA)


def test_rejects_secret_or_session_material_anywhere() -> None:
    payload = deepcopy(evidence())
    payload["cycles"][0]["browser_session_token"] = "must-not-be-written"
    resign(payload["cycles"][0])

    with pytest.raises(QualificationFailure, match="secret-bearing field"):
        qualify(payload, expected_sha=SHA)


def test_rejects_tampered_cycle_digest() -> None:
    payload = evidence()
    payload["cycles"][5]["reviewer_actor_id"] = "tampered-reviewer"

    with pytest.raises(QualificationFailure, match="digest does not match"):
        qualify(payload, expected_sha=SHA)


def test_independent_review_is_a_separate_final_seal() -> None:
    payload = evidence()
    payload["independent_review"]["reviewer_id"] = payload["cycles"][0][
        "reviewer_actor_id"
    ]

    with pytest.raises(QualificationFailure, match="participated in a payroll cycle"):
        qualify(payload, expected_sha=SHA)


def test_rejects_old_self_digested_accounting_summary() -> None:
    payload = evidence()
    summary = {
        "source": "payroll_subledger_to_gl_control",
        "payroll_gross": "1500.00",
        "payroll_net": "1200.00",
        "total_debits": "1700.00",
        "total_credits": "1700.00",
    }
    summary["evidence_digest"] = digest(summary)
    payload["cycles"][0]["reconciliation"]["accounting_source_receipt"] = summary
    resign(payload["cycles"][0])

    with pytest.raises(QualificationFailure, match="not authoritative"):
        qualify(payload, expected_sha=SHA)


def test_rejects_cross_cycle_accounting_receipt_reuse() -> None:
    payload = evidence()
    payload["cycles"][1]["reconciliation"]["accounting_source_receipt"] = deepcopy(
        payload["cycles"][0]["reconciliation"]["accounting_source_receipt"]
    )
    resign(payload["cycles"][1])

    with pytest.raises(QualificationFailure, match="identity conflicts"):
        qualify(payload, expected_sha=SHA)


def test_rejects_contradictory_authenticated_browser_tenant() -> None:
    payload = evidence()
    browser = payload["cycles"][0]["controls"]["authenticated_browser"]
    browser["evidence"]["company_id"] = identity("wrong-company")
    browser["evidence_digest"] = digest(browser["evidence"])
    resign(payload["cycles"][0])

    with pytest.raises(QualificationFailure, match="tenant evidence"):
        qualify(payload, expected_sha=SHA)


def test_independent_reviewer_cannot_be_accounting_actor() -> None:
    payload = evidence()
    payload["independent_review"]["reviewer_id"] = payload["cycles"][0][
        "reconciliation"
    ]["accounting_source_receipt"]["actors"]["poster"]

    with pytest.raises(QualificationFailure, match="participated in a payroll cycle"):
        qualify(payload, expected_sha=SHA)
