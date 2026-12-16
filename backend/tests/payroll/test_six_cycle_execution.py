"""Light contract tests for the disposable native Payroll executor."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import httpx
import pytest
from app.payroll.six_cycle_execution import (
    APPROVER_REQUIRED,
    OPERATOR_REQUIRED,
    REVIEWER_REQUIRED,
    AccountingProbeResult,
    CapabilitySnapshot,
    ControlProbeResult,
    CyclePlan,
    EmployeeReconciliation,
    ExecutionFailure,
    HistoricalEmployeeReconciliation,
    HistoricalProbeResult,
    HttpxAuthenticatedPayrollClient,
    PayrollActors,
    execute_cycle,
    execute_six_cycles,
    execute_six_cycles_to_evidence,
    write_raw_evidence,
)
from app.payroll.six_cycle_qualification import QualificationFailure, qualify

SHA = "8b7791d9c5ff7237423b3c242d7982e25e2e3062"


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def uid(value: str) -> str:
    return str(uuid5(NAMESPACE_URL, value))


OPERATOR_ID = uid("actor-operator")
REVIEWER_ID = uid("actor-reviewer")
APPROVER_ID = uid("actor-approver")
BASES = ("hourly", "salaried", "commission", "mixed")


def reconciliation_row(cycle: int, basis: str) -> EmployeeReconciliation:
    earnings = {
        "hourly": ("400.00", "100.00", "0.00", "0.00", "0.00"),
        "salaried": ("0.00", "0.00", "500.00", "0.00", "0.00"),
        "commission": ("0.00", "0.00", "0.00", "500.00", "0.00"),
        "mixed": ("300.00", "0.00", "0.00", "200.00", "0.00"),
    }[basis]
    multiplier = cycle - 1
    return EmployeeReconciliation(
        employee_evidence_id=uid(f"employee-{basis}"),
        compensation_basis=basis,
        regular_pay=earnings[0],
        overtime_pay=earnings[1],
        salary_pay=earnings[2],
        commission_pay=earnings[3],
        other_earnings=earnings[4],
        gross="500.00",
        employee_withholding="50.00",
        employee_payroll_taxes="25.00",
        employee_deductions="25.00",
        employer_taxes="50.00",
        net="400.00",
        prior_ytd_gross=str(500 * multiplier),
        prior_ytd_net=str(400 * multiplier),
        prior_ytd_employee_taxes=str(75 * multiplier),
        prior_ytd_deductions=str(25 * multiplier),
        prior_ytd_employer_taxes=str(50 * multiplier),
        current_ytd_gross=str(500 * cycle),
        current_ytd_net=str(400 * cycle),
        current_ytd_employee_taxes=str(75 * cycle),
        current_ytd_deductions=str(25 * cycle),
        current_ytd_employer_taxes=str(50 * cycle),
        variance="0.00",
    )


class Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        self.value += timedelta(seconds=1)
        return self.value


class Client:
    def __init__(self, actor_id: str, state: dict[str, Any]) -> None:
        self.actor_id = actor_id
        self.state = state

    async def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
        query: Mapping[str, str] | None = None,
    ) -> tuple[int, object]:
        del query
        self.state["calls"].append((self.actor_id, method, path))
        if self.state.get("fail_path") == path:
            return 409, {"detail": "synthetic forced failure"}
        sequence = int(self.state["sequence"])
        run_id = uid(f"run-{sequence}")
        if path.endswith("/runs/assemble"):
            assert json_body is not None
            self.state[f"employees:{sequence}"] = list(json_body["employee_ids"])
            return 200, {
                "run_id": run_id,
                "lifecycle": "assembled",
                "run_digest": "a" * 64,
            }
        if path.endswith("/calculate"):
            count = self.state.setdefault(f"calculate:{sequence}", 0)
            self.state[f"calculate:{sequence}"] = count + 1
            return 200, {
                "run_id": run_id,
                "status": "calculated",
                "replayed": bool(count),
            }
        if path.endswith("/review/decision"):
            return 200, {
                "run_id": run_id,
                "decision": "accepted",
                "review_digest": "b" * 64,
            }
        if path.endswith("/review"):
            return 200, {
                "run_id": run_id,
                "decision": "pending",
                "review_digest": "c" * 64,
            }
        if path.endswith("/approve"):
            return 200, {
                "run_id": run_id,
                "decision": "approved",
                "review_digest": "d" * 64,
            }
        if path.endswith("/close"):
            count = self.state.setdefault(f"close:{sequence}", 0)
            self.state[f"close:{sequence}"] = count + 1
            return 200, {
                "run_id": run_id,
                "status": "closed_payroll_authority",
                "close_receipt": "e" * 64,
                "replayed": bool(count),
                "accounting_posted": False,
                "payment_execution": "not_performed",
                "tax_filing": "not_performed",
            }
        if path.endswith("/paper-checks") and method == "POST":
            assert json_body is not None
            return 200, {
                "check_id": f"check-{sequence}-{json_body['employee_id']}",
                "lifecycle": "issued",
                "replayed": False,
                "amount": self.state.get("paper_check_amount", "400.00"),
                "execution": "not_performed",
            }
        if path == "/api/v1/payroll/pay-statements":
            return 200, [
                {
                    "id": f"statement-{sequence}-{index}",
                    "employee_id": employee_id,
                    "pay_period_id": uid(f"period-{sequence}"),
                    "lifecycle": "issued",
                    "digest": digest(
                        {"sequence": sequence, "employee_id": employee_id}
                    ),
                }
                for index, employee_id in enumerate(
                    self.state[f"employees:{sequence}"], start=1
                )
            ]
        raise AssertionError(f"unexpected request {method} {path}")


class Probe:
    def __init__(self, overrides: dict[str, frozenset[str]] | None = None) -> None:
        self.capability_calls: list[str] = []
        self.overrides = overrides or {}

    async def capabilities(self, *, actor_id: str) -> CapabilitySnapshot:
        self.capability_calls.append(actor_id)
        permissions = self.overrides.get(
            actor_id,
            {
                OPERATOR_ID: OPERATOR_REQUIRED,
                REVIEWER_ID: REVIEWER_REQUIRED,
                APPROVER_ID: APPROVER_REQUIRED,
            }.get(actor_id, frozenset()),
        )
        return CapabilitySnapshot(actor_id, permissions)

    async def observe(
        self, control: str, *, run_id: str, cycle: int
    ) -> ControlProbeResult:
        denial = control in {"tenant_isolation", "permission_negative"}
        return ControlProbeResult(
            control=control,
            run_id=run_id,
            cycle=cycle,
            result="DENIED" if denial else "VERIFIED",
            evidence_digest=digest(
                {"control": control, "run_id": run_id, "cycle": cycle}
            ),
            serving_sha=SHA if control == "authenticated_browser" else None,
            status_code=403 if denial else None,
        )

    async def accounting(
        self, *, run_id: str, cycle: int, cutoff_at: datetime
    ) -> AccountingProbeResult:
        return AccountingProbeResult(
            run_id=run_id,
            cycle=cycle,
            employees=tuple(reconciliation_row(cycle, basis) for basis in BASES),
            company_gross="2000.00",
            company_net="1600.00",
            accounting_variance="0.00",
            cutoff_at=cutoff_at.isoformat(),
            source="native_payroll_accounting_control",
            total_debits="2200.00",
            total_credits="2200.00",
            source_evidence_digest=digest(
                {"run_id": run_id, "cycle": cycle, "cutoff_at": cutoff_at.isoformat()}
            ),
        )

    async def historical_reconciliation(
        self, *, run_id: str, cycle: int
    ) -> HistoricalProbeResult:
        return HistoricalProbeResult(
            run_id=run_id,
            cycle=cycle,
            source_baseline_digest=digest({"source": cycle}),
            native_register_digest=digest({"register": run_id}),
            source_record_count=4 * cycle,
            employees=tuple(
                HistoricalEmployeeReconciliation(
                    employee_evidence_id=uid(f"employee-{basis}"),
                    source_gross_ytd=str(500 * cycle),
                    native_gross_ytd=str(500 * cycle),
                    source_net_ytd=str(400 * cycle),
                    native_net_ytd=str(400 * cycle),
                    source_employee_taxes_ytd=str(75 * cycle),
                    native_employee_taxes_ytd=str(75 * cycle),
                    source_deductions_ytd=str(25 * cycle),
                    native_deductions_ytd=str(25 * cycle),
                    source_employer_taxes_ytd=str(50 * cycle),
                    native_employer_taxes_ytd=str(50 * cycle),
                )
                for basis in BASES
            ),
            aggregate_gross=str(2000 * cycle),
            aggregate_net=str(1600 * cycle),
            variance="0.00",
        )


def plan(sequence: int) -> CyclePlan:
    start = date(2026, 10, 5) + timedelta(days=(sequence - 1) * 7)
    return CyclePlan(
        sequence=sequence,
        pay_period_id=uid(f"period-{sequence}"),
        period_start=start,
        period_end=start + timedelta(days=6),
        pay_date=start + timedelta(days=9),
        employee_ids=tuple(uid(f"employee-{basis}") for basis in BASES),
    )


def actors(state: dict[str, Any]) -> PayrollActors:
    return PayrollActors(
        Client(OPERATOR_ID, state),
        Client(REVIEWER_ID, state),
        Client(APPROVER_ID, state),
    )


@pytest.mark.asyncio
async def test_executor_drives_real_role_separated_native_sequence_and_emits_compatible_raw_evidence() -> (
    None
):
    state: dict[str, Any] = {"sequence": 1, "calls": []}
    probe = Probe()
    result = await execute_cycle(
        candidate_sha=SHA,
        plan=plan(1),
        actors=actors(state),
        probe=probe,
        clock=Clock(),
    )

    assert result["run_id"] == uid("run-1")
    assert result["reviewer_actor_id"] == REVIEWER_ID
    assert result["approver_actor_id"] == APPROVER_ID
    assert probe.capability_calls == [OPERATOR_ID, REVIEWER_ID, APPROVER_ID]
    assert (
        result["stages"]["close"]["evidence"]["automatic_accounting_posting"]
        == "not_performed"
    )
    assert (
        result["stages"]["paper_check"]["evidence"]["money_movement"] == "not_performed"
    )
    assert [call[0] for call in state["calls"] if call[2].endswith("/review")] == [
        REVIEWER_ID
    ]
    assert [call[0] for call in state["calls"] if call[2].endswith("/approve")] == [
        APPROVER_ID
    ]


@pytest.mark.asyncio
async def test_six_cycle_output_can_only_be_sealed_after_separate_independent_review() -> (
    None
):
    state: dict[str, Any] = {"sequence": 1, "calls": []}
    role_clients = actors(state)
    cycles = []
    for sequence in range(1, 7):
        state["sequence"] = sequence
        cycles.append(
            await execute_cycle(
                candidate_sha=SHA,
                plan=plan(sequence),
                actors=role_clients,
                probe=Probe(),
                clock=Clock(),
            )
        )
    raw: dict[str, Any] = {
        "schema": "twelvehats.payroll-six-cycle-evidence/v1",
        "candidate_sha": SHA,
        "cycles": cycles,
    }
    with pytest.raises(QualificationFailure, match="independent review"):
        qualify(raw, expected_sha=SHA)

    observation = {
        "candidate_sha": SHA,
        "cycle_digests": [item["cycle_digest"] for item in cycles],
    }
    raw["independent_review"] = {
        "reviewer_id": "independent-reviewer",
        "status": "PASS",
        "observed_at": "2026-12-16T15:00:00+00:00",
        "evidence": observation,
        "evidence_digest": digest(observation),
    }
    assert qualify(raw, expected_sha=SHA)["status"] == "PASS"


@pytest.mark.asyncio
async def test_executor_fails_closed_on_native_error_and_actor_reuse() -> None:
    state: dict[str, Any] = {
        "sequence": 1,
        "calls": [],
        "fail_path": "/api/v1/payroll/operator/runs/assemble",
    }
    with pytest.raises(ExecutionFailure, match="native request failed"):
        await execute_cycle(
            candidate_sha=SHA, plan=plan(1), actors=actors(state), probe=Probe()
        )
    reused = Client(uid("same-actor"), {"sequence": 1, "calls": []})
    with pytest.raises(ExecutionFailure, match="must be distinct"):
        await execute_cycle(
            candidate_sha=SHA,
            plan=plan(1),
            actors=PayrollActors(reused, reused, reused),
            probe=Probe(),
        )


@pytest.mark.asyncio
async def test_executor_rejects_paper_check_amount_that_differs_from_net() -> None:
    state: dict[str, Any] = {
        "sequence": 1,
        "calls": [],
        "paper_check_amount": "399.99",
    }
    with pytest.raises(ExecutionFailure, match="paper-check amount does not tie"):
        await execute_cycle(
            candidate_sha=SHA,
            plan=plan(1),
            actors=actors(state),
            probe=Probe(),
            clock=Clock(),
        )

@pytest.mark.asyncio
async def test_six_cycle_wrapper_rejects_incomplete_plan_before_execution() -> None:
    state: dict[str, Any] = {"sequence": 1, "calls": []}
    with pytest.raises(ExecutionFailure, match="exactly six"):
        await execute_six_cycles(
            candidate_sha=SHA, plans=[plan(1)], actors=actors(state), probe=Probe()
        )
    assert state["calls"] == []


@pytest.mark.asyncio
async def test_campaign_evidence_seam_invalidates_stale_receipt_on_failure(
    tmp_path: Path,
) -> None:
    evidence_path = tmp_path / "raw.json"
    evidence_path.write_text("stale", encoding="utf-8")
    state: dict[str, Any] = {"sequence": 1, "calls": []}

    with pytest.raises(ExecutionFailure, match="exactly six"):
        await execute_six_cycles_to_evidence(
            candidate_sha=SHA,
            plans=[plan(1)],
            actors=actors(state),
            probe=Probe(),
            evidence_path=evidence_path,
        )

    assert not evidence_path.exists()
    assert state["calls"] == []


@pytest.mark.asyncio
async def test_httpx_adapter_uses_caller_owned_auth_without_exposing_it() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-disposable-auth"] == "in-memory-only"
        return httpx.Response(
            200, json={"run_id": "native-run", "status": "calculated"}
        )

    async with httpx.AsyncClient(
        base_url="http://qualification.invalid",
        headers={"x-disposable-auth": "in-memory-only"},
        transport=httpx.MockTransport(handler),
    ) as client:
        adapter = HttpxAuthenticatedPayrollClient(actor_id=OPERATOR_ID, client=client)
        status, body = await adapter.request("GET", "/native")

    assert status == 200
    assert body == {"run_id": "native-run", "status": "calculated"}
    assert "in-memory-only" not in json.dumps(body)


@pytest.mark.asyncio
async def test_capability_preflight_fails_before_native_mutation() -> None:
    state: dict[str, Any] = {"sequence": 1, "calls": []}
    missing = Probe({OPERATOR_ID: OPERATOR_REQUIRED - {"COMPANY_PAYROLL_RUN_ASSEMBLE"}})
    with pytest.raises(ExecutionFailure, match="lacks required"):
        await execute_cycle(
            candidate_sha=SHA, plan=plan(1), actors=actors(state), probe=missing
        )
    assert state["calls"] == []
    prohibited = Probe(
        {
            OPERATOR_ID: OPERATOR_REQUIRED
            | {"COMPANY_PAYROLL_PAYMENT_EXECUTION_AUTHORIZE"}
        }
    )
    with pytest.raises(ExecutionFailure, match="prohibited"):
        await execute_cycle(
            candidate_sha=SHA, plan=plan(1), actors=actors(state), probe=prohibited
        )
    assert state["calls"] == []


def test_authenticated_browser_probe_rejects_different_serving_sha() -> None:
    result = ControlProbeResult(
        control="authenticated_browser",
        run_id=uid("run"),
        cycle=1,
        result="VERIFIED",
        evidence_digest=digest({"control": "authenticated_browser"}),
        serving_sha="a" * 40,
    )

    with pytest.raises(ExecutionFailure, match="serving SHA conflicts"):
        result.projection(
            expected_control="authenticated_browser",
            expected_candidate_sha=SHA,
            run_id=uid("run"),
            cycle=1,
        )


def test_accounting_probe_rejects_component_and_ytd_variance() -> None:
    cutoff = datetime(2026, 12, 16, tzinfo=timezone.utc)
    valid = tuple(reconciliation_row(1, basis) for basis in BASES)
    bad_net = replace(valid[0], employee_withholding="49.99")
    result = AccountingProbeResult(
        run_id=uid("run-accounting-negative"),
        cycle=1,
        employees=(bad_net, *valid[1:]),
        company_gross="2000.00",
        company_net="1600.00",
        accounting_variance="0.00",
        cutoff_at=cutoff.isoformat(),
        source="native_payroll_accounting_control",
        total_debits="2200.00",
        total_credits="2200.00",
        source_evidence_digest=digest({"negative": "gross-to-net"}),
    )
    with pytest.raises(ExecutionFailure, match="gross-to-net does not tie"):
        result.projection(
            run_id=uid("run-accounting-negative"),
            cycle=1,
            expected_cutoff_at=cutoff,
        )

    bad_ytd = replace(valid[0], current_ytd_gross="499.99")
    with pytest.raises(ExecutionFailure, match="YTD movement does not tie"):
        bad_ytd.projection()


def raw_campaign() -> dict[str, Any]:
    return {
        "schema": "twelvehats.payroll-six-cycle-evidence/v1",
        "candidate_sha": SHA,
        "cycles": [{"sequence": value} for value in range(1, 7)],
    }


def test_raw_writer_is_private_atomic_and_rejects_secret_or_unknown_fields(
    tmp_path: Path,
) -> None:
    target = tmp_path / "raw.json"
    write_raw_evidence(target, raw_campaign())
    assert os.stat(target).st_mode & 0o777 == 0o600
    assert json.loads(target.read_text(encoding="utf-8")) == raw_campaign()

    unsafe = raw_campaign()
    unsafe["cycles"][0]["nested"] = {"refresh_token": "quarantined"}
    with pytest.raises(ExecutionFailure, match="secret-bearing"):
        write_raw_evidence(target, unsafe)
    assert not target.exists()

    unknown = raw_campaign()
    unknown["comment"] = "not allowlisted"
    with pytest.raises(ExecutionFailure, match="unsupported fields"):
        write_raw_evidence(target, unknown)
    assert not target.exists()


def test_raw_writer_replace_failure_leaves_no_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "raw.json"

    def fail_replace(source: object, destination: object) -> None:
        del source, destination
        raise OSError("forced raw replace failure")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(OSError, match="forced raw replace failure"):
        write_raw_evidence(target, raw_campaign())
    assert not target.exists()
    assert list(tmp_path.glob(".raw.json.*.tmp")) == []
