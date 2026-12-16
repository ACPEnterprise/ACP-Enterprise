"""Pure contract tests for the native Payroll six-cycle evidence seal."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from app.payroll.six_cycle_qualification import (
    QualificationFailure,
    attach_independent_review,
    qualify,
    qualify_file,
    review_and_qualify_file,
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


def control_pass(sequence: int, control: str) -> dict[str, Any]:
    run_id = f"synthetic-run-{sequence}"
    denial = control in {"tenant_isolation", "permission_negative"}
    replay_details = {
        "run_id": run_id,
        "cycle": sequence,
        "run_digest": digest({"run": run_id}),
        "idempotency_key_digest": digest({"key": run_id}),
        "replay_states": [False, True],
    }
    shared_digest = digest(replay_details)
    details: dict[str, Any] = {}
    if denial:
        details = {"run_id": run_id, "cycle": sequence, "status_code": 403}
    elif control == "restart_persistence":
        persisted = digest({"run_id": run_id, "persisted": True})
        details = {
            "persisted": True,
            "run_id": run_id,
            "cycle": sequence,
            "before_restart_digest": persisted,
            "after_restart_digest": persisted,
        }
    elif control == "authenticated_browser":
        artifacts = [
            {
                "name": f"cycle-{sequence}-payroll",
                "sha256": digest({"cycle": sequence, "artifact": True}),
                "bytes": 100,
            }
        ]
        details = {
            "authenticated": True,
            "authenticated_api": True,
            "rendered": True,
            "run_id": run_id,
            "cycle": sequence,
            "serving_sha": SHA,
            "rendered_path": "/payroll",
            "company_id": "synthetic-company",
            "paper_checks_rendered": 4,
            "pay_statements_rendered": 4,
            "artifact_count": 1,
            "artifact_digest": digest(artifacts),
            "artifacts": artifacts,
        }
    elif control in {"idempotent_replay", "concurrency"}:
        details = replay_details
    observation = {
        "control": control,
        "run_id": run_id,
        "cycle": sequence,
        "result": "DENIED" if denial else "VERIFIED",
        "evidence_digest": (
            shared_digest
            if control in {"idempotent_replay", "concurrency"}
            else digest({"cycle": sequence, "control": control})
        ),
        "serving_sha": SHA if control == "authenticated_browser" else None,
        "status_code": 403 if denial else None,
        "details": details,
    }
    return {
        "status": "PASS",
        "observed_at": datetime(
            2026, 12, 16, 12, 10, tzinfo=timezone.utc
        ).isoformat(),
        "evidence": observation,
        "evidence_digest": digest(observation),
    }


def cycle(sequence: int) -> dict[str, Any]:
    period_start = date(2026, 10, 5) + timedelta(days=(sequence - 1) * 7)
    period_end = period_start + timedelta(days=6)
    pay_date = period_end + timedelta(days=3)
    source_receipt: dict[str, Any] = {
        "source": "payroll_subledger_to_gl_control",
        "payroll_gross": "1500.00",
        "payroll_net": "1200.00",
        "employee_taxes": "225.00",
        "employee_deductions": "75.00",
        "employer_taxes": "150.00",
        "total_debits": "1650.00",
        "total_credits": "1650.00",
    }
    source_receipt["evidence_digest"] = digest(source_receipt)
    employees = [
        employee_row(sequence, "a", "hourly", "600.00", "480.00"),
        employee_row(sequence, "b", "salaried", "400.00", "320.00"),
        employee_row(sequence, "c", "commission", "300.00", "240.00"),
        employee_row(sequence, "d", "mixed", "200.00", "160.00"),
    ]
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
            control: control_pass(sequence, control)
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
            "employees": employees,
            "company_gross": "1500.00",
            "company_net": "1200.00",
            "employee_taxes": "225.00",
            "employee_deductions": "75.00",
            "employer_taxes": "150.00",
            "accounting_variance": "0.00",
            "accounting_source_receipt": source_receipt,
        },
    }
    calculate_observation = {
        "run_id": f"synthetic-run-{sequence}",
        "run_digest": digest({"run": f"synthetic-run-{sequence}"}),
        "replay_states": [False, True],
    }
    value["stages"]["calculate"] = {
        "status": "PASS",
        "observed_at": datetime(
            2026, 12, 16, 12, 2, tzinfo=timezone.utc
        ).isoformat(),
        "ordinal": 2,
        "evidence": calculate_observation,
        "evidence_digest": digest(calculate_observation),
    }
    historical_observation = {
        "source_baseline_digest": digest({"historical-source": sequence}),
        "native_register_digest": digest({"native-register": sequence}),
        "source_record_count": len(employees) * sequence,
        "employees": [
            {
                "employee_evidence_id": item["employee_evidence_id"],
                **{
                    f"{side}_{field}_ytd": item[f"current_ytd_{field}"]
                    for side in ("source", "native")
                    for field in (
                        "gross",
                        "net",
                        "employee_taxes",
                        "deductions",
                        "employer_taxes",
                    )
                },
                "variance": "0",
            }
            for item in employees
        ],
        "aggregate_gross": str(sum(Decimal(item["current_ytd_gross"]) for item in employees)),
        "aggregate_net": str(sum(Decimal(item["current_ytd_net"]) for item in employees)),
        "variance": "0",
    }
    value["stages"]["historical_reconciliation"] = {
        "status": "PASS",
        "observed_at": datetime(
            2026, 12, 16, 12, 9, tzinfo=timezone.utc
        ).isoformat(),
        "ordinal": 9,
        "evidence": historical_observation,
        "evidence_digest": digest(historical_observation),
    }
    paper_check_observation = {
        "run_id": f"synthetic-run-{sequence}",
        "checks": [
            {
                "employee_id": item["employee_evidence_id"],
                "check_id": f"check-{sequence}-{item['employee_evidence_id']}",
                "amount": item["net"],
            }
            for item in employees
        ],
        "money_movement": "not_performed",
    }
    value["stages"]["paper_check"] = {
        "status": "PASS",
        "observed_at": datetime(
            2026, 12, 16, 12, 6, tzinfo=timezone.utc
        ).isoformat(),
        "ordinal": 6,
        "evidence": paper_check_observation,
        "evidence_digest": digest(paper_check_observation),
    }
    statement_observation = {
        "run_id": f"synthetic-run-{sequence}",
        "statements": [
            {
                "id": f"statement-{sequence}-{item['employee_evidence_id']}",
                "employee_id": item["employee_evidence_id"],
                "digest": digest(
                    {"cycle": sequence, "employee": item["employee_evidence_id"]}
                ),
            }
            for item in employees
        ],
    }
    value["stages"]["pay_statement"] = {
        "status": "PASS",
        "observed_at": datetime(
            2026, 12, 16, 12, 7, tzinfo=timezone.utc
        ).isoformat(),
        "ordinal": 7,
        "evidence": statement_observation,
        "evidence_digest": digest(statement_observation),
    }
    value["cycle_digest"] = digest(value)
    return value


def employee_row(
    sequence: int, suffix: str, basis: str, gross: str, net: str
) -> dict[str, str]:
    gross_value = Decimal(gross)
    withholding = gross_value * Decimal("0.10")
    payroll_tax = gross_value * Decimal("0.05")
    deduction = gross_value * Decimal("0.05")
    employer_tax = gross_value * Decimal("0.10")
    earnings = {
        "regular_pay": (
            str(gross_value - Decimal("100.00"))
            if basis in {"hourly", "mixed"}
            else "0.00"
        ),
        "overtime_pay": "100.00" if basis == "hourly" else "0.00",
        "salary_pay": gross if basis == "salaried" else "0.00",
        "commission_pay": (
            gross
            if basis == "commission"
            else "100.00" if basis == "mixed" else "0.00"
        ),
        "other_earnings": "0.00",
    }
    return {
        "employee_evidence_id": f"employee-{suffix}",
        "compensation_basis": basis,
        **earnings,
        "gross": gross,
        "employee_withholding": str(withholding),
        "employee_payroll_taxes": str(payroll_tax),
        "employee_deductions": str(deduction),
        "employer_taxes": str(employer_tax),
        "net": net,
        "prior_ytd_gross": str(gross_value * (sequence - 1)),
        "prior_ytd_net": str(Decimal(net) * (sequence - 1)),
        "prior_ytd_employee_taxes": str(
            (withholding + payroll_tax) * (sequence - 1)
        ),
        "prior_ytd_deductions": str(deduction * (sequence - 1)),
        "prior_ytd_employer_taxes": str(employer_tax * (sequence - 1)),
        "current_ytd_gross": str(gross_value * sequence),
        "current_ytd_net": str(Decimal(net) * sequence),
        "current_ytd_employee_taxes": str((withholding + payroll_tax) * sequence),
        "current_ytd_deductions": str(deduction * sequence),
        "current_ytd_employer_taxes": str(employer_tax * sequence),
        "variance": "0.00",
    }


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


def resign_control(payload: dict[str, Any], control: str) -> None:
    item = payload["cycles"][0]
    receipt = item["controls"][control]
    receipt["evidence_digest"] = digest(receipt["evidence"])
    resign(item)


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


def test_independent_reviewer_can_attach_one_post_campaign_seal() -> None:
    payload = evidence()
    payload.pop("independent_review")

    reviewed = attach_independent_review(
        payload,
        expected_sha=SHA,
        reviewer_id="disposable-independent-reviewer",
        observed_at=datetime(2026, 12, 16, 13, tzinfo=timezone.utc),
    )

    assert qualify(reviewed, expected_sha=SHA)["status"] == "PASS"
    assert reviewed["cycles"] == payload["cycles"]


def test_independent_reviewer_cannot_overwrite_or_reuse_cycle_actor() -> None:
    with pytest.raises(QualificationFailure, match="already attached"):
        attach_independent_review(
            evidence(),
            expected_sha=SHA,
            reviewer_id="another-reviewer",
            observed_at=datetime(2026, 12, 16, 13, tzinfo=timezone.utc),
        )
    payload = evidence()
    payload.pop("independent_review")
    with pytest.raises(QualificationFailure, match="participated"):
        attach_independent_review(
            payload,
            expected_sha=SHA,
            reviewer_id=payload["cycles"][0]["reviewer_actor_id"],
            observed_at=datetime(2026, 12, 16, 13, tzinfo=timezone.utc),
        )


def test_review_file_writes_private_reviewed_evidence_and_receipt(
    tmp_path: Path,
) -> None:
    payload = evidence()
    payload.pop("independent_review")
    source = tmp_path / "raw.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    reviewed = tmp_path / "reviewed.json"
    receipt = tmp_path / "receipt.json"

    result = review_and_qualify_file(
        evidence_path=source,
        expected_sha=SHA,
        reviewer_id="disposable-independent-reviewer",
        reviewed_evidence_path=reviewed,
        receipt_path=receipt,
        clock=lambda: datetime(2026, 12, 16, 13, tzinfo=timezone.utc),
    )

    assert result["status"] == "PASS"
    assert os.stat(reviewed).st_mode & 0o777 == 0o600
    assert os.stat(receipt).st_mode & 0o777 == 0o600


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


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda value: value["cycles"][0]["reconciliation"]["employees"][0].update(
                regular_pay="600.00", overtime_pay="0.00"
            ),
            "hourly/overtime evidence is incomplete",
        ),
        (
            lambda value: value["cycles"][0]["reconciliation"]["employees"][1].update(
                employee_withholding="39.99"
            ),
            "gross-to-net does not tie",
        ),
        (
            lambda value: value["cycles"][1]["reconciliation"]["employees"][2].update(
                prior_ytd_gross="0.00", current_ytd_gross="300.00"
            ),
            "(historical employee YTD|YTD continuity) does not tie",
        ),
    ],
)
def test_rejects_unproven_compensation_tax_or_ytd_controls(
    mutate: Callable[[dict[str, Any]], None], message: str
) -> None:
    payload = evidence()
    mutate(payload)
    for item in payload["cycles"]:
        resign(item)

    with pytest.raises(QualificationFailure, match=message):
        qualify(payload, expected_sha=SHA)


def test_rejects_historical_employee_ytd_mismatch_even_when_resigned() -> None:
    payload = evidence()
    cycle_value = payload["cycles"][0]
    stage = cycle_value["stages"]["historical_reconciliation"]
    stage["evidence"]["employees"][0]["source_gross_ytd"] = "599.99"
    stage["evidence_digest"] = digest(stage["evidence"])
    resign(cycle_value)

    with pytest.raises(QualificationFailure, match="historical employee YTD does not tie"):
        qualify(payload, expected_sha=SHA)


def test_rejects_check_amount_or_statement_population_mismatch_when_resigned() -> None:
    payload = evidence()
    cycle_value = payload["cycles"][0]
    check_stage = cycle_value["stages"]["paper_check"]
    check_stage["evidence"]["checks"][0]["amount"] = "479.99"
    check_stage["evidence_digest"] = digest(check_stage["evidence"])
    resign(cycle_value)
    with pytest.raises(QualificationFailure, match="paper-check amount does not tie"):
        qualify(payload, expected_sha=SHA)

    payload = evidence()
    cycle_value = payload["cycles"][0]
    statement_stage = cycle_value["stages"]["pay_statement"]
    statement_stage["evidence"]["statements"].pop()
    statement_stage["evidence_digest"] = digest(statement_stage["evidence"])
    resign(cycle_value)
    with pytest.raises(QualificationFailure, match="pay-statement population"):
        qualify(payload, expected_sha=SHA)


def test_historical_record_count_may_exceed_identities_but_not_undercount() -> None:
    payload = evidence()
    assert qualify(payload, expected_sha=SHA)["status"] == "PASS"

    cycle_value = payload["cycles"][5]
    stage = cycle_value["stages"]["historical_reconciliation"]
    assert stage["evidence"]["source_record_count"] > len(
        stage["evidence"]["employees"]
    )
    stage["evidence"]["source_record_count"] = 3
    stage["evidence_digest"] = digest(stage["evidence"])
    resign(cycle_value)
    with pytest.raises(QualificationFailure, match="source record count is incomplete"):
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


def test_independent_review_rejects_equivalent_actor_uuid_spelling() -> None:
    payload = evidence()
    payload["independent_review"]["reviewer_id"] = payload["cycles"][0][
        "reviewer_actor_id"
    ].upper()
    payload["independent_review"]["evidence_digest"] = digest(
        payload["independent_review"]["evidence"]
    )

    with pytest.raises(QualificationFailure, match="participated in a payroll cycle"):
        qualify(payload, expected_sha=SHA)


def test_cycle_run_identity_rejects_equivalent_spelling() -> None:
    payload = evidence()
    payload["cycles"][1]["run_id"] = payload["cycles"][0]["run_id"].upper()
    resign(payload["cycles"][1])

    with pytest.raises(
        QualificationFailure, match="identity does not tie|distinct payroll run"
    ):
        qualify(payload, expected_sha=SHA)


@pytest.mark.parametrize(
    ("control", "mutate", "message"),
    [
        (
            "tenant_isolation",
            lambda item: item.update(status_code=200),
            "did not prove denial",
        ),
        (
            "authenticated_browser",
            lambda item: item["details"].update(authenticated_api=False),
            "not exact and authenticated",
        ),
        (
            "restart_persistence",
            lambda item: item["details"].update(persisted=False),
            "restart persistence did not verify",
        ),
        (
            "authenticated_browser",
            lambda item: item["details"].update(paper_checks_rendered=3),
            "population does not tie",
        ),
        (
            "authenticated_browser",
            lambda item: item["details"]["artifacts"][0].update(bytes=101),
            "artifact manifest digest conflicts",
        ),
        (
            "concurrency",
            lambda item: item.update(evidence_digest="f" * 64),
            "replay and concurrency evidence do not tie",
        ),
    ],
)
def test_independent_qualification_revalidates_control_semantics(
    control: str,
    mutate: Callable[[dict[str, Any]], None],
    message: str,
) -> None:
    payload = evidence()
    mutate(payload["cycles"][0]["controls"][control]["evidence"])
    resign_control(payload, control)

    with pytest.raises(QualificationFailure, match=message):
        qualify(payload, expected_sha=SHA)


def test_replay_controls_must_bind_the_calculated_run() -> None:
    payload = evidence()
    for control in ("idempotent_replay", "concurrency"):
        observation = payload["cycles"][0]["controls"][control]["evidence"]
        observation["details"]["run_digest"] = "e" * 64
        observation["evidence_digest"] = digest(observation["details"])
        receipt = payload["cycles"][0]["controls"][control]
        receipt["evidence_digest"] = digest(observation)
    resign(payload["cycles"][0])

    with pytest.raises(QualificationFailure, match="does not bind calculated run"):
        qualify(payload, expected_sha=SHA)


def test_employee_evidence_rejects_equivalent_identity_spelling() -> None:
    payload = evidence()
    employees = payload["cycles"][0]["reconciliation"]["employees"]
    employees[1]["employee_evidence_id"] = employees[0][
        "employee_evidence_id"
    ].upper()
    resign(payload["cycles"][0])

    with pytest.raises(QualificationFailure, match="duplicate employee evidence"):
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
