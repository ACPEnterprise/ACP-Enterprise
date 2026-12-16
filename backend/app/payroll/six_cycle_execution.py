"""Disposable executor for six real native Payroll workflow cycles.

The executor composes authenticated role clients and external control probes.
It never logs or returns authentication material, and it cannot create final
independent-review evidence.  Every PASS observation is derived from a
validated native response or a probe that raises when its real check fails.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import pairwise
from typing import Any, Protocol
from uuid import UUID

import httpx

from app.payroll.six_cycle_qualification import REQUIRED_CONTROLS

SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class ExecutionFailure(RuntimeError):
    """The native workflow or a required probe failed closed."""


class AuthenticatedPayrollClient(Protocol):
    """An already-authenticated, role-specific client; credentials stay private."""

    actor_id: str

    async def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
        query: Mapping[str, str] | None = None,
    ) -> tuple[int, object]: ...


class QualificationProbe(Protocol):
    """A real external check such as browser, restart, or tenant denial."""

    async def observe(
        self, control: str, *, run_id: str, cycle: int
    ) -> Mapping[str, Any]: ...

    async def accounting(
        self, *, run_id: str, cycle: int, cutoff_at: datetime
    ) -> Mapping[str, Any]: ...

    async def historical_reconciliation(
        self, *, run_id: str, cycle: int
    ) -> Mapping[str, Any]: ...


class HttpxAuthenticatedPayrollClient:
    """Thin adapter over a caller-owned, pre-authenticated disposable client.

    The caller configures cookies or headers in memory.  This adapter never
    reads, serializes, or exposes them to qualification evidence.
    """

    def __init__(self, *, actor_id: str, client: httpx.AsyncClient) -> None:
        if not actor_id:
            raise ExecutionFailure("authenticated actor identity is required")
        self.actor_id = actor_id
        self._client = client

    async def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
        query: Mapping[str, str] | None = None,
    ) -> tuple[int, object]:
        response = await self._client.request(
            method,
            path,
            json=dict(json_body) if json_body is not None else None,
            params=query,
        )
        try:
            body: object = response.json()
        except ValueError:
            body = {"non_json_response": True}
        return response.status_code, body


@dataclass(frozen=True)
class PayrollActors:
    operator: AuthenticatedPayrollClient
    reviewer: AuthenticatedPayrollClient
    approver: AuthenticatedPayrollClient

    def validate(self) -> None:
        identities = (
            self.operator.actor_id,
            self.reviewer.actor_id,
            self.approver.actor_id,
        )
        if any(not value for value in identities) or len(set(identities)) != 3:
            raise ExecutionFailure("operator, reviewer, and approver must be distinct")


@dataclass(frozen=True)
class CyclePlan:
    sequence: int
    pay_period_id: str
    period_start: date
    period_end: date
    pay_date: date
    employee_ids: tuple[str, ...]
    currency: str = "USD"

    def validate(self) -> None:
        if self.period_end - self.period_start != timedelta(days=6):
            raise ExecutionFailure("cycle plan must cover one seven-day pay period")
        if self.pay_date <= self.period_end:
            raise ExecutionFailure("pay date must follow period end")
        if not self.employee_ids or len(set(self.employee_ids)) != len(
            self.employee_ids
        ):
            raise ExecutionFailure(
                "cycle employee identities must be nonempty and unique"
            )
        try:
            UUID(self.pay_period_id)
            for employee_id in self.employee_ids:
                UUID(employee_id)
        except ValueError as error:
            raise ExecutionFailure(
                "pay period and employee identities must be UUIDs"
            ) from error


Clock = Callable[[], datetime]


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _object(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ExecutionFailure(f"{label} did not return an object")
    return value


def _required(value: Mapping[str, Any], key: str, expected: object, label: str) -> None:
    if value.get(key) != expected:
        raise ExecutionFailure(f"{label} returned invalid {key}")


def _evidence(
    observation: Mapping[str, Any], *, clock: Clock, ordinal: int | None = None
) -> dict[str, Any]:
    safe = dict(observation)
    if not safe:
        raise ExecutionFailure("empty evidence observation")
    result: dict[str, Any] = {
        "status": "PASS",
        "observed_at": clock().astimezone(timezone.utc).isoformat(),
        "evidence": safe,
        "evidence_digest": _digest(safe),
    }
    if ordinal is not None:
        result["ordinal"] = ordinal
    return result


async def _success(
    client: AuthenticatedPayrollClient,
    method: str,
    path: str,
    *,
    body: Mapping[str, Any] | None = None,
    query: Mapping[str, str] | None = None,
) -> object:
    status, response = await client.request(method, path, json_body=body, query=query)
    if status < 200 or status >= 300:
        raise ExecutionFailure(
            f"native request failed: {method} {path} status={status}"
        )
    return response


def _money(value: object, label: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except Exception as error:  # Decimal normalizes provider JSON scalar types.
        raise ExecutionFailure(f"{label} is not monetary") from error
    if not result.is_finite() or result < 0:
        raise ExecutionFailure(f"{label} is invalid")
    return result


async def execute_cycle(
    *,
    candidate_sha: str,
    plan: CyclePlan,
    actors: PayrollActors,
    probe: QualificationProbe,
    clock: Clock = lambda: datetime.now(timezone.utc),
) -> dict[str, Any]:
    """Drive one real cycle and return unsigned, secret-free raw evidence."""
    actors.validate()
    plan.validate()
    if not SHA_RE.fullmatch(candidate_sha):
        raise ExecutionFailure("candidate SHA must be an exact lowercase Git SHA")
    reason = f"synthetic qualification cycle {plan.sequence}"
    assemble_body = {
        "pay_period_id": plan.pay_period_id,
        "employee_ids": list(plan.employee_ids),
        "members": [
            {"employee_id": employee_id, "disposition": "pending_calculation"}
            for employee_id in plan.employee_ids
        ],
        "currency": plan.currency,
    }
    assembled = _object(
        await _success(
            actors.operator,
            "POST",
            "/api/v1/payroll/operator/runs/assemble",
            body=assemble_body,
        ),
        "assemble",
    )
    _required(assembled, "lifecycle", "assembled", "assemble")
    run_id = str(assembled.get("run_id", ""))
    run_digest = str(assembled.get("run_digest", ""))
    try:
        UUID(run_id)
    except ValueError as error:
        raise ExecutionFailure("assemble lacks a valid run identity") from error
    if not re.fullmatch(r"[0-9a-f]{64}", run_digest):
        raise ExecutionFailure("assemble lacks run identity/digest")
    stages: dict[str, Any] = {
        "assemble": _evidence(
            {"run_id": run_id, "lifecycle": "assembled", "run_digest": run_digest},
            clock=clock,
            ordinal=1,
        )
    }

    calculation_key = f"six-cycle-{candidate_sha[:12]}-{plan.sequence}-calculate"
    calculation_path = f"/api/v1/payroll/operator/runs/{run_id}/calculate"
    first, second = await asyncio.gather(
        _success(
            actors.operator,
            "POST",
            calculation_path,
            body={
                "idempotency_key": calculation_key,
                "expected_run_digest": run_digest,
            },
        ),
        _success(
            actors.operator,
            "POST",
            calculation_path,
            body={
                "idempotency_key": calculation_key,
                "expected_run_digest": run_digest,
            },
        ),
    )
    calculations = [_object(first, "calculate"), _object(second, "calculate")]
    if {item.get("replayed") for item in calculations} != {False, True}:
        raise ExecutionFailure(
            "concurrent calculation did not produce one immutable replay"
        )
    if any(
        item.get("run_id") != run_id or item.get("status") != "calculated"
        for item in calculations
    ):
        raise ExecutionFailure("calculation response conflicts with assembled run")
    stages["calculate"] = _evidence(
        {"run_id": run_id, "run_digest": run_digest, "replay_states": [False, True]},
        clock=clock,
        ordinal=2,
    )

    review_path = f"/api/v1/payroll/operator/runs/{run_id}/review"
    review = _object(
        await _success(
            actors.reviewer, "POST", review_path, body={"reason_code": reason}
        ),
        "review",
    )
    accepted = _object(
        await _success(
            actors.reviewer,
            "POST",
            f"{review_path}/decision",
            body={"reason_code": reason, "decision": "accepted"},
        ),
        "review decision",
    )
    _required(accepted, "decision", "accepted", "review decision")
    stages["review"] = _evidence(
        {
            "run_id": run_id,
            "reviewer_actor_id": actors.reviewer.actor_id,
            "review_digest": accepted.get("review_digest"),
            "initiated_decision": review.get("decision"),
            "final_decision": "accepted",
        },
        clock=clock,
        ordinal=3,
    )

    approved = _object(
        await _success(
            actors.approver,
            "POST",
            f"/api/v1/payroll/operator/runs/{run_id}/approve",
            body={"reason_code": reason},
        ),
        "approve",
    )
    if approved.get("run_id") != run_id:
        raise ExecutionFailure("approval conflicts with assembled run")
    _required(approved, "decision", "approved", "approval")
    stages["approve"] = _evidence(
        {
            "run_id": run_id,
            "approver_actor_id": actors.approver.actor_id,
            "review_digest": approved.get("review_digest"),
        },
        clock=clock,
        ordinal=4,
    )

    close_key = f"six-cycle-{candidate_sha[:12]}-{plan.sequence}-close"
    close_path = f"/api/v1/payroll/operator/runs/{run_id}/close"
    close_body = {"reason_code": reason, "idempotency_key": close_key}
    closed, close_replay = await asyncio.gather(
        _success(actors.approver, "POST", close_path, body=close_body),
        _success(actors.approver, "POST", close_path, body=close_body),
    )
    closes = [_object(closed, "close"), _object(close_replay, "close")]
    if {item.get("replayed") for item in closes} != {False, True}:
        raise ExecutionFailure("concurrent close did not produce one immutable replay")
    if any(item.get("status") != "closed_payroll_authority" for item in closes):
        raise ExecutionFailure("payroll close did not reach terminal authority")
    for item in closes:
        _required(item, "accounting_posted", False, "close")
        _required(item, "payment_execution", "not_performed", "close")
        _required(item, "tax_filing", "not_performed", "close")
    stages["close"] = _evidence(
        {
            "run_id": run_id,
            "close_receipt": closes[0].get("close_receipt"),
            "replay_states": [False, True],
            "automatic_accounting_posting": "not_performed",
        },
        clock=clock,
        ordinal=5,
    )

    issued: list[dict[str, Any]] = []
    for position, employee_id in enumerate(plan.employee_ids, start=1):
        value = _object(
            await _success(
                actors.operator,
                "POST",
                f"/api/v1/payroll/operator/runs/{run_id}/paper-checks",
                body={
                    "employee_id": employee_id,
                    "check_number": f"QUAL-{plan.sequence:02d}-{position:03d}",
                    "issue_date": plan.pay_date.isoformat(),
                    "idempotency_key": f"six-cycle-{candidate_sha[:12]}-{plan.sequence}-check-{position}",
                },
            ),
            "paper check",
        )
        _required(value, "execution", "not_performed", "paper check")
        _required(value, "lifecycle", "issued", "paper check")
        if not value.get("check_id"):
            raise ExecutionFailure("paper-check evidence lacks identity")
        issued.append(
            {
                "employee_id": employee_id,
                "check_id": value.get("check_id"),
                "amount": str(_money(value.get("amount"), "paper-check amount")),
            }
        )
    stages["paper_check"] = _evidence(
        {"run_id": run_id, "checks": issued, "money_movement": "not_performed"},
        clock=clock,
        ordinal=6,
    )

    statements_value = await _success(
        actors.operator,
        "GET",
        "/api/v1/payroll/pay-statements",
        query={"limit": "200", "offset": "0"},
    )
    if not isinstance(statements_value, list):
        raise ExecutionFailure("pay-statement readback is not a list")
    statements = [
        {
            "id": item.get("id"),
            "employee_id": item.get("employee_id"),
            "digest": item.get("digest"),
        }
        for raw in statements_value
        if isinstance(raw, dict)
        for item in [raw]
        if str(item.get("pay_period_id")) == plan.pay_period_id
        and item.get("lifecycle") == "issued"
    ]
    if {str(item["employee_id"]) for item in statements} != set(plan.employee_ids):
        raise ExecutionFailure(
            "issued pay statements do not cover the cycle population"
        )
    if any(not item["id"] or len(str(item["digest"])) != 64 for item in statements):
        raise ExecutionFailure("issued pay-statement evidence is incomplete")
    stages["pay_statement"] = _evidence(
        {"run_id": run_id, "statements": statements}, clock=clock, ordinal=7
    )

    accounting = dict(
        await probe.accounting(
            run_id=run_id,
            cycle=plan.sequence,
            cutoff_at=datetime.combine(
                plan.pay_date, datetime.max.time(), tzinfo=timezone.utc
            ),
        )
    )
    stages["accounting_close"] = _evidence(accounting, clock=clock, ordinal=8)
    historical = dict(
        await probe.historical_reconciliation(run_id=run_id, cycle=plan.sequence)
    )
    stages["historical_reconciliation"] = _evidence(historical, clock=clock, ordinal=9)

    controls = {
        control: _evidence(
            dict(await probe.observe(control, run_id=run_id, cycle=plan.sequence)),
            clock=clock,
        )
        for control in REQUIRED_CONTROLS
    }
    employee_rows = accounting.get("employees")
    source_receipt = accounting.get("accounting_source_receipt")
    if not isinstance(employee_rows, list) or not isinstance(source_receipt, dict):
        raise ExecutionFailure("accounting probe lacks reconciliation/source receipt")
    reconciliation = {
        "employees": employee_rows,
        "company_gross": accounting.get("company_gross"),
        "company_net": accounting.get("company_net"),
        "accounting_variance": accounting.get("accounting_variance"),
        "accounting_source_receipt": source_receipt,
    }
    result: dict[str, Any] = {
        "sequence": plan.sequence,
        "serving_sha": candidate_sha,
        "fixture": "SYNTHETIC_DISPOSABLE_PAYROLL",
        "run_id": run_id,
        "reviewer_actor_id": actors.reviewer.actor_id,
        "approver_actor_id": actors.approver.actor_id,
        "pay_period": {
            "start": plan.period_start.isoformat(),
            "end": plan.period_end.isoformat(),
            "pay_date": plan.pay_date.isoformat(),
        },
        "stages": stages,
        "controls": controls,
        "reconciliation": reconciliation,
    }
    result["cycle_digest"] = _digest(result)
    return result


async def execute_six_cycles(
    *,
    candidate_sha: str,
    plans: Sequence[CyclePlan],
    actors: PayrollActors,
    probe: QualificationProbe,
    clock: Clock = lambda: datetime.now(timezone.utc),
) -> dict[str, Any]:
    """Execute exactly six cycles; output deliberately has no independent seal."""
    if not SHA_RE.fullmatch(candidate_sha):
        raise ExecutionFailure("candidate SHA must be an exact lowercase Git SHA")
    if len(plans) != 6 or [plan.sequence for plan in plans] != list(range(1, 7)):
        raise ExecutionFailure("exactly six ordered cycle plans are required")
    for previous, current in pairwise(plans):
        if current.period_start - previous.period_end != timedelta(days=1):
            raise ExecutionFailure("cycle plans must contain contiguous pay periods")
        if current.pay_date - previous.pay_date != timedelta(days=7):
            raise ExecutionFailure("cycle plans must contain weekly pay dates")
    cycles = []
    for plan in plans:
        cycles.append(
            await execute_cycle(
                candidate_sha=candidate_sha,
                plan=plan,
                actors=actors,
                probe=probe,
                clock=clock,
            )
        )
    return {
        "schema": "twelvehats.payroll-six-cycle-evidence/v1",
        "candidate_sha": candidate_sha,
        "cycles": cycles,
    }
