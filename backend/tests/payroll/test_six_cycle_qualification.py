"""Pure contract tests for the native Payroll six-cycle evidence seal."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from app.payroll.six_cycle_qualification import (
    QualificationFailure,
    qualify,
    qualify_file,
)

SHA = "8b7791d9c5ff7237423b3c242d7982e25e2e3062"


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def passed(
    label: str, *, ordinal: int | None = None, minute: int = 0
) -> dict[str, Any]:
    observation = {"observation": label}
    value: dict[str, Any] = {
        "status": "PASS",
        "observed_at": datetime(
            2026, 12, 16, 12, minute, tzinfo=timezone.utc
        ).isoformat(),
        "evidence": observation,
        "evidence_digest": digest(observation),
    }
    if ordinal is not None:
        value["ordinal"] = ordinal
    return value


def cycle(sequence: int) -> dict[str, Any]:
    period_start = date(2026, 10, 5) + timedelta(days=(sequence - 1) * 7)
    period_end = period_start + timedelta(days=6)
    pay_date = period_end + timedelta(days=3)
    source_receipt: dict[str, Any] = {
        "source": "payroll_subledger_to_gl_control",
        "payroll_gross": "1500.00",
        "payroll_net": "1200.00",
        "total_debits": "1700.00",
        "total_credits": "1700.00",
    }
    source_receipt["evidence_digest"] = digest(source_receipt)
    value: dict[str, Any] = {
        "sequence": sequence,
        "serving_sha": SHA,
        "fixture": "SYNTHETIC_DISPOSABLE_PAYROLL",
        "run_id": f"synthetic-run-{sequence}",
        "reviewer_actor_id": f"disposable-reviewer-{sequence}",
        "approver_actor_id": f"disposable-approver-{sequence}",
        "pay_period": {
            "start": period_start.isoformat(),
            "end": period_end.isoformat(),
            "pay_date": pay_date.isoformat(),
        },
        "stages": {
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
        },
        "controls": {
            control: passed(f"{sequence}:{control}")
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


def test_independent_review_must_follow_all_cycle_observations() -> None:
    payload = evidence()
    payload["cycles"][5]["controls"]["authenticated_browser"]["observed_at"] = (
        "2026-12-16T14:00:00+00:00"
    )
    resign(payload["cycles"][5])
    payload["independent_review"]["evidence"]["cycle_digests"] = [
        item["cycle_digest"] for item in payload["cycles"]
    ]
    payload["independent_review"]["evidence_digest"] = digest(
        payload["independent_review"]["evidence"]
    )

    with pytest.raises(QualificationFailure, match="must occur after"):
        qualify(payload, expected_sha=SHA)


def test_file_qualification_removes_stale_pass_on_failure(tmp_path: Path) -> None:
    source = tmp_path / "invalid.json"
    source.write_text("{}", encoding="utf-8")
    receipt = tmp_path / "receipt.json"
    receipt.write_text('{"status":"PASS"}\n', encoding="utf-8")

    with pytest.raises(QualificationFailure):
        qualify_file(evidence_path=source, expected_sha=SHA, receipt_path=receipt)

    assert not receipt.exists()


def test_file_qualification_atomically_writes_private_receipt(tmp_path: Path) -> None:
    source = tmp_path / "evidence.json"
    source.write_text(json.dumps(evidence()), encoding="utf-8")
    receipt = tmp_path / "receipt.json"

    result = qualify_file(evidence_path=source, expected_sha=SHA, receipt_path=receipt)

    assert json.loads(receipt.read_text(encoding="utf-8")) == result
    assert os.stat(receipt).st_mode & 0o777 == 0o600


def test_atomic_replace_failure_leaves_no_receipt_or_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "evidence.json"
    source.write_text(json.dumps(evidence()), encoding="utf-8")
    receipt = tmp_path / "receipt.json"

    def fail_replace(source_path: object, target_path: object) -> None:
        del source_path, target_path
        raise OSError("forced replacement failure")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(OSError, match="forced replacement failure"):
        qualify_file(evidence_path=source, expected_sha=SHA, receipt_path=receipt)

    assert not receipt.exists()
    assert list(tmp_path.glob(".receipt.json.*.tmp")) == []
