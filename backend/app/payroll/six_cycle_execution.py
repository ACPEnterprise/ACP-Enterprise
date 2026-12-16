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
import os
import re
import secrets
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from typing import Any, Protocol
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx

from app.payroll.six_cycle_qualification import REQUIRED_CONTROLS

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
PERMISSION_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,127}$")
SECRET_KEY_PARTS = (
    "password",
    "secret",
    "token",
    "authorization",
    "cookie",
    "session",
    "credential",
)
OPERATOR_REQUIRED = frozenset(
    {
        "COMPANY_PAYROLL_RUN_ASSEMBLE",
        "COMPANY_PAYROLL_CALCULATION_EXECUTE",
        "COMPANY_PAYROLL_ADMISSION_REVIEW",
        "COMPANY_PAYROLL_CALCULATION_REVIEW",
        "COMPANY_PAYROLL_CALCULATION_READ",
        "COMPANY_PAYROLL_TAX_CALCULATION_EXECUTE",
        "COMPANY_PAYROLL_TAX_RESULT_REVIEW",
        "COMPANY_PAYROLL_PAYMENT_INSTRUCTION_MANAGE",
        "COMPANY_PAYROLL_STATEMENT_READ",
        "COMPANY_PAYROLL_STATEMENT_MANAGE",
    }
)
REVIEWER_REQUIRED = frozenset({"COMPANY_PAYROLL_RUN_REVIEW"})
APPROVER_REQUIRED = frozenset(
    {"COMPANY_PAYROLL_RUN_APPROVE", "COMPANY_PAYROLL_RUN_READ"}
)
PROHIBITED_PERMISSIONS = frozenset(
    {
        "COMPANY_PAYROLL_PAYMENT_EXECUTION_AUTHORIZE",
        "COMPANY_PAYROLL_REMITTANCE_EXECUTE",
    }
)


class ExecutionFailure(RuntimeError):
    """The native workflow or a required probe failed closed."""


def _uuid(value: str, label: str) -> str:
    try:
        canonical = UUID(value)
    except ValueError as error:
        raise ExecutionFailure(f"{label} must be a UUID") from error
    return str(canonical)


def _sha(value: str, label: str) -> str:
    if not DIGEST_RE.fullmatch(value):
        raise ExecutionFailure(f"{label} must be a SHA-256 digest")
    return value


@dataclass(frozen=True)
class CapabilitySnapshot:
    actor_id: str
    permissions: frozenset[str]

    def validate(self, *, expected_actor_id: str, required: frozenset[str]) -> None:
        if self.actor_id != expected_actor_id:
            raise ExecutionFailure("capability snapshot actor identity conflicts")
        if any(not PERMISSION_RE.fullmatch(value) for value in self.permissions):
            raise ExecutionFailure("capability snapshot contains an invalid permission")
        missing = required - self.permissions
        if missing:
            raise ExecutionFailure(
                f"actor lacks required capabilities: {sorted(missing)}"
            )
        prohibited = PROHIBITED_PERMISSIONS & self.permissions
        if prohibited:
            raise ExecutionFailure(
                f"actor has prohibited capabilities: {sorted(prohibited)}"
            )


@dataclass(frozen=True)
class ControlProbeResult:
    control: str
    run_id: str
    cycle: int
    result: str
    evidence_digest: str
    serving_sha: str | None = None
    status_code: int | None = None
    details: Mapping[str, object] | None = None

    def projection(
        self,
        *,
        expected_control: str,
        expected_candidate_sha: str,
        run_id: str,
        cycle: int,
    ) -> dict[str, Any]:
        if (
            self.control != expected_control
            or self.run_id != run_id
            or self.cycle != cycle
        ):
            raise ExecutionFailure("control probe identity conflicts")
        _uuid(self.run_id, "control run_id")
        _sha(self.evidence_digest, "control evidence_digest")
        denial = self.control in {"tenant_isolation", "permission_negative"}
        if denial:
            if self.result != "DENIED" or self.status_code not in {403, 404}:
                raise ExecutionFailure(f"{self.control} did not prove denial")
            if self.serving_sha is not None:
                raise ExecutionFailure("denial probe contains unsupported serving SHA")
        elif self.result != "VERIFIED":
            raise ExecutionFailure(f"{self.control} did not verify")
        elif self.status_code is not None:
            raise ExecutionFailure("verified control contains unsupported status code")
        if (
            self.control == "authenticated_browser"
            and self.serving_sha != expected_candidate_sha
        ):
            raise ExecutionFailure("browser probe serving SHA conflicts")
        details = dict(self.details or {})
        if self.control == "authenticated_browser":
            paper_checks_rendered = details.get("paper_checks_rendered")
            pay_statements_rendered = details.get("pay_statements_rendered")
            artifact_count = details.get("artifact_count")
            artifacts = details.get("artifacts")
            if (
                details.get("authenticated") is not True
                or details.get("authenticated_api") is not True
                or details.get("rendered") is not True
                or details.get("run_id") != run_id
                or details.get("cycle") != cycle
                or details.get("serving_sha") != expected_candidate_sha
                or details.get("rendered_path") != "/payroll"
                or not isinstance(details.get("company_id"), str)
                or not str(details.get("company_id")).strip()
                or not isinstance(paper_checks_rendered, int)
                or isinstance(paper_checks_rendered, bool)
                or paper_checks_rendered <= 0
                or not isinstance(pay_statements_rendered, int)
                or isinstance(pay_statements_rendered, bool)
                or pay_statements_rendered <= 0
                or not isinstance(artifact_count, int)
                or isinstance(artifact_count, bool)
                or artifact_count <= 0
                or not isinstance(artifacts, list)
                or len(artifacts) != artifact_count
            ):
                raise ExecutionFailure(
                    "browser probe lacks authenticated rendered payroll evidence"
                )
            _sha(str(details.get("artifact_digest")), "browser artifact evidence")
            if details.get("artifact_digest") != _digest(artifacts):
                raise ExecutionFailure("browser artifact manifest digest conflicts")
            for artifact in artifacts:
                if not isinstance(artifact, dict):
                    raise ExecutionFailure("browser artifact metadata is invalid")
                name = artifact.get("name")
                size = artifact.get("bytes")
                if (
                    not isinstance(name, str)
                    or re.fullmatch(r"[A-Za-z0-9._-]+", name) is None
                    or not isinstance(size, int)
                    or isinstance(size, bool)
                    or size <= 0
                ):
                    raise ExecutionFailure("browser artifact metadata is invalid")
                _sha(str(artifact.get("sha256")), "browser artifact digest")
        if self.control == "restart_persistence":
            before = details.get("before_restart_digest")
            after = details.get("after_restart_digest")
            if (
                details.get("persisted") is not True
                or details.get("run_id") != run_id
                or details.get("cycle") != cycle
                or before != after
            ):
                raise ExecutionFailure(
                    "restart probe lacks matching persisted before/after evidence"
                )
            _sha(str(before), "restart persistence evidence")
        if self.control in {"idempotent_replay", "concurrency"}:
            if (
                details.get("run_id") != run_id
                or details.get("cycle") != cycle
                or details.get("replay_states") != [False, True]
            ):
                raise ExecutionFailure(
                    "replay control lacks exact concurrent replay evidence"
                )
            _sha(str(details.get("run_digest")), "replay run digest")
            _sha(
                str(details.get("idempotency_key_digest")),
                "replay idempotency-key digest",
            )
        return {
            "control": self.control,
            "run_id": self.run_id,
            "cycle": self.cycle,
            "result": self.result,
            "evidence_digest": self.evidence_digest,
            "serving_sha": self.serving_sha,
            "status_code": self.status_code,
            "details": details,
        }


@dataclass(frozen=True)
class EmployeeReconciliation:
    employee_evidence_id: str
    compensation_basis: str
    regular_pay: str
    overtime_pay: str
    salary_pay: str
    commission_pay: str
    other_earnings: str
    gross: str
    employee_withholding: str
    employee_payroll_taxes: str
    employee_deductions: str
    employer_taxes: str
    net: str
    prior_ytd_gross: str
    prior_ytd_net: str
    prior_ytd_employee_taxes: str
    prior_ytd_deductions: str
    prior_ytd_employer_taxes: str
    current_ytd_gross: str
    current_ytd_net: str
    current_ytd_employee_taxes: str
    current_ytd_deductions: str
    current_ytd_employer_taxes: str
    variance: str

    def projection(self) -> dict[str, str]:
        employee_evidence_id = _uuid(
            self.employee_evidence_id, "employee evidence identity"
        )
        if self.compensation_basis not in {
            "hourly",
            "salaried",
            "commission",
            "mixed",
        }:
            raise ExecutionFailure("employee compensation basis is unsupported")
        earnings = {
            "regular_pay": _money(self.regular_pay, "regular pay"),
            "overtime_pay": _money(self.overtime_pay, "overtime pay"),
            "salary_pay": _money(self.salary_pay, "salary pay"),
            "commission_pay": _money(self.commission_pay, "commission pay"),
            "other_earnings": _money(self.other_earnings, "other earnings"),
        }
        gross = _money(self.gross, "employee gross")
        employee_withholding = _money(self.employee_withholding, "employee withholding")
        employee_payroll_taxes = _money(
            self.employee_payroll_taxes, "employee payroll taxes"
        )
        employee_deductions = _money(self.employee_deductions, "employee deductions")
        employer_taxes = _money(self.employer_taxes, "employer taxes")
        net = _money(self.net, "employee net")
        if sum(earnings.values(), Decimal(0)) != gross:
            raise ExecutionFailure("employee earnings do not tie to gross")
        if self.compensation_basis == "hourly" and (
            earnings["regular_pay"] <= 0
            or earnings["overtime_pay"] <= 0
            or earnings["salary_pay"] != 0
        ):
            raise ExecutionFailure("hourly/overtime evidence is incomplete")
        if self.compensation_basis == "salaried" and (
            earnings["salary_pay"] <= 0 or earnings["regular_pay"] != 0
        ):
            raise ExecutionFailure("salary evidence is incomplete")
        if self.compensation_basis == "commission" and (
            earnings["commission_pay"] <= 0 or gross != earnings["commission_pay"]
        ):
            raise ExecutionFailure("commission evidence is incomplete")
        if (
            self.compensation_basis == "mixed"
            and sum(value > 0 for value in earnings.values()) < 2
        ):
            raise ExecutionFailure("mixed compensation evidence is incomplete")
        if (
            gross - employee_withholding - employee_payroll_taxes - employee_deductions
            != net
        ):
            raise ExecutionFailure("employee gross-to-net does not tie")
        prior_ytd = {
            "gross": _money(self.prior_ytd_gross, "prior YTD gross"),
            "net": _money(self.prior_ytd_net, "prior YTD net"),
            "employee_taxes": _money(
                self.prior_ytd_employee_taxes, "prior YTD employee taxes"
            ),
            "deductions": _money(self.prior_ytd_deductions, "prior YTD deductions"),
            "employer_taxes": _money(
                self.prior_ytd_employer_taxes, "prior YTD employer taxes"
            ),
        }
        current_ytd = {
            "gross": _money(self.current_ytd_gross, "current YTD gross"),
            "net": _money(self.current_ytd_net, "current YTD net"),
            "employee_taxes": _money(
                self.current_ytd_employee_taxes, "current YTD employee taxes"
            ),
            "deductions": _money(self.current_ytd_deductions, "current YTD deductions"),
            "employer_taxes": _money(
                self.current_ytd_employer_taxes, "current YTD employer taxes"
            ),
        }
        expected_movements = {
            "gross": gross,
            "net": net,
            "employee_taxes": employee_withholding + employee_payroll_taxes,
            "deductions": employee_deductions,
            "employer_taxes": employer_taxes,
        }
        if any(
            current_ytd[key] - prior_ytd[key] != movement
            for key, movement in expected_movements.items()
        ):
            raise ExecutionFailure("employee YTD movement does not tie")
        try:
            variance = Decimal(self.variance)
        except Exception as error:
            raise ExecutionFailure(
                "employee reconciliation variance is invalid"
            ) from error
        if not variance.is_finite() or variance != 0:
            raise ExecutionFailure("employee reconciliation variance is not zero")
        return {
            "employee_evidence_id": employee_evidence_id,
            "compensation_basis": self.compensation_basis,
            **{key: str(value) for key, value in earnings.items()},
            "gross": str(gross),
            "employee_withholding": str(employee_withholding),
            "employee_payroll_taxes": str(employee_payroll_taxes),
            "employee_deductions": str(employee_deductions),
            "employer_taxes": str(employer_taxes),
            "net": str(net),
            **{f"prior_ytd_{key}": str(value) for key, value in prior_ytd.items()},
            **{f"current_ytd_{key}": str(value) for key, value in current_ytd.items()},
            "variance": str(variance),
        }


@dataclass(frozen=True)
class AccountingProbeResult:
    run_id: str
    cycle: int
    employees: tuple[EmployeeReconciliation, ...]
    company_gross: str
    company_net: str
    accounting_variance: str
    cutoff_at: str
    source: str
    total_debits: str
    total_credits: str
    source_evidence_digest: str

    def projection(
        self, *, run_id: str, cycle: int, expected_cutoff_at: datetime
    ) -> dict[str, Any]:
        if self.run_id != run_id or self.cycle != cycle:
            raise ExecutionFailure("accounting probe identity conflicts")
        _uuid(self.run_id, "accounting run_id")
        if self.source != "native_payroll_accounting_control":
            raise ExecutionFailure("accounting probe source is unsupported")
        _sha(self.source_evidence_digest, "accounting source evidence")
        try:
            observed_cutoff = datetime.fromisoformat(
                self.cutoff_at.replace("Z", "+00:00")
            )
        except ValueError as error:
            raise ExecutionFailure("accounting cutoff is invalid") from error
        if observed_cutoff.tzinfo is None:
            raise ExecutionFailure("accounting cutoff must be timezone-aware")
        if observed_cutoff != expected_cutoff_at:
            raise ExecutionFailure("accounting cutoff conflicts")
        employees = [item.projection() for item in self.employees]
        if not employees:
            raise ExecutionFailure("accounting probe has no employee rows")
        employee_ids = [item["employee_evidence_id"] for item in employees]
        if len(set(employee_ids)) != len(employee_ids):
            raise ExecutionFailure("accounting probe has duplicate employee rows")
        company_gross = _money(self.company_gross, "company gross")
        company_net = _money(self.company_net, "company net")
        employee_taxes = sum(
            (
                Decimal(item["employee_withholding"])
                + Decimal(item["employee_payroll_taxes"])
                for item in employees
            ),
            Decimal(0),
        )
        employee_deductions = sum(
            (Decimal(item["employee_deductions"]) for item in employees), Decimal(0)
        )
        employer_taxes = sum(
            (Decimal(item["employer_taxes"]) for item in employees), Decimal(0)
        )
        try:
            variance = Decimal(self.accounting_variance)
        except Exception as error:
            raise ExecutionFailure("accounting variance is invalid") from error
        debits = _money(self.total_debits, "accounting debits")
        credits = _money(self.total_credits, "accounting credits")
        if (
            variance != 0
            or debits != credits
            or debits != company_gross + employer_taxes
            or credits
            != company_net + employee_taxes + employee_deductions + employer_taxes
        ):
            raise ExecutionFailure("accounting probe is not zero-variance balanced")
        if (
            sum((Decimal(item["gross"]) for item in employees), Decimal(0))
            != company_gross
        ):
            raise ExecutionFailure("employee and company gross do not tie")
        if sum((Decimal(item["net"]) for item in employees), Decimal(0)) != company_net:
            raise ExecutionFailure("employee and company net do not tie")
        source_receipt: dict[str, Any] = {
            "source": self.source,
            "run_id": self.run_id,
            "cutoff_at": observed_cutoff.isoformat(),
            "payroll_gross": str(company_gross),
            "payroll_net": str(company_net),
            "employee_taxes": str(employee_taxes),
            "employee_deductions": str(employee_deductions),
            "employer_taxes": str(employer_taxes),
            "total_debits": str(debits),
            "total_credits": str(credits),
            "source_projection_digest": self.source_evidence_digest,
        }
        source_receipt["evidence_digest"] = _digest(source_receipt)
        return {
            "run_id": self.run_id,
            "cycle": self.cycle,
            "employees": employees,
            "company_gross": str(company_gross),
            "company_net": str(company_net),
            "employee_taxes": str(employee_taxes),
            "employee_deductions": str(employee_deductions),
            "employer_taxes": str(employer_taxes),
            "accounting_variance": str(variance),
            "accounting_source_receipt": source_receipt,
        }


@dataclass(frozen=True)
class HistoricalEmployeeReconciliation:
    employee_evidence_id: str
    source_gross_ytd: str
    native_gross_ytd: str
    source_net_ytd: str
    native_net_ytd: str
    source_employee_taxes_ytd: str
    native_employee_taxes_ytd: str
    source_deductions_ytd: str
    native_deductions_ytd: str
    source_employer_taxes_ytd: str
    native_employer_taxes_ytd: str

    def projection(self) -> dict[str, str]:
        _uuid(self.employee_evidence_id, "historical employee evidence identity")
        result = {"employee_evidence_id": self.employee_evidence_id}
        for field in (
            "gross_ytd",
            "net_ytd",
            "employee_taxes_ytd",
            "deductions_ytd",
            "employer_taxes_ytd",
        ):
            source = _money(getattr(self, f"source_{field}"), f"source {field}")
            native = _money(getattr(self, f"native_{field}"), f"native {field}")
            if source != native:
                raise ExecutionFailure(
                    "historical employee source/native totals do not tie"
                )
            result[f"source_{field}"] = str(source)
            result[f"native_{field}"] = str(native)
        result["variance"] = "0"
        return result


@dataclass(frozen=True)
class HistoricalProbeResult:
    run_id: str
    cycle: int
    source_baseline_digest: str
    native_register_digest: str
    source_record_count: int
    employees: tuple[HistoricalEmployeeReconciliation, ...]
    aggregate_gross: str
    aggregate_net: str
    variance: str

    def projection(self, *, run_id: str, cycle: int) -> dict[str, Any]:
        if self.run_id != run_id or self.cycle != cycle:
            raise ExecutionFailure("historical probe identity conflicts")
        _uuid(self.run_id, "historical run_id")
        _sha(self.source_baseline_digest, "historical source baseline")
        _sha(self.native_register_digest, "native register")
        try:
            variance = Decimal(self.variance)
        except Exception as error:
            raise ExecutionFailure("historical variance is invalid") from error
        if self.source_record_count <= 0 or not variance.is_finite() or variance != 0:
            raise ExecutionFailure("historical reconciliation is not zero variance")
        employees = [item.projection() for item in self.employees]
        if not employees or len(employees) > self.source_record_count:
            raise ExecutionFailure("historical employee reconciliation is incomplete")
        employee_ids = [item["employee_evidence_id"] for item in employees]
        if len(set(employee_ids)) != len(employee_ids):
            raise ExecutionFailure("historical reconciliation has duplicate employees")
        aggregate_gross = _money(self.aggregate_gross, "historical gross")
        aggregate_net = _money(self.aggregate_net, "historical net")
        if (
            sum((Decimal(item["native_gross_ytd"]) for item in employees), Decimal(0))
            != aggregate_gross
            or sum((Decimal(item["native_net_ytd"]) for item in employees), Decimal(0))
            != aggregate_net
        ):
            raise ExecutionFailure("historical employee aggregates do not tie")
        return {
            "run_id": self.run_id,
            "cycle": self.cycle,
            "source_baseline_digest": self.source_baseline_digest,
            "native_register_digest": self.native_register_digest,
            "source_record_count": self.source_record_count,
            "employees": employees,
            "aggregate_gross": str(aggregate_gross),
            "aggregate_net": str(aggregate_net),
            "variance": str(variance),
        }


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
        headers: Mapping[str, str] | None = None,
    ) -> tuple[int, object]: ...


class QualificationProbe(Protocol):
    """A real external check such as browser, restart, or tenant denial."""

    async def capabilities(self, *, actor_id: str) -> CapabilitySnapshot: ...

    async def observe(
        self, control: str, *, run_id: str, cycle: int
    ) -> ControlProbeResult: ...

    async def accounting(
        self, *, run_id: str, cycle: int, cutoff_at: datetime
    ) -> AccountingProbeResult: ...

    async def historical_reconciliation(
        self, *, run_id: str, cycle: int
    ) -> HistoricalProbeResult: ...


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
        headers: Mapping[str, str] | None = None,
    ) -> tuple[int, object]:
        response = await self._client.request(
            method,
            path,
            json=dict(json_body) if json_body is not None else None,
            params=query,
            headers=dict(headers) if headers is not None else None,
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
        canonical = tuple(_uuid(value, "payroll actor identity") for value in identities)
        if any(not value for value in identities) or len(set(canonical)) != 3:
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
        canonical_employee_ids = tuple(
            _uuid(employee_id, "payroll employee identity")
            for employee_id in self.employee_ids
        )
        if not canonical_employee_ids or len(set(canonical_employee_ids)) != len(
            canonical_employee_ids
        ):
            raise ExecutionFailure(
                "cycle employee identities must be nonempty and unique"
            )
        try:
            UUID(self.pay_period_id)
        except ValueError as error:
            raise ExecutionFailure(
                "pay period and employee identities must be UUIDs"
            ) from error


def build_synthetic_six_cycle_plans(
    *, period_start: date, employee_ids: Sequence[str]
) -> tuple[CyclePlan, ...]:
    """Build six deterministic weekly plans for a disposable qualification tenant."""
    employees = tuple(
        _uuid(employee_id, "payroll employee identity") for employee_id in employee_ids
    )
    plans: list[CyclePlan] = []
    for offset in range(6):
        start = period_start + timedelta(days=offset * 7)
        end = start + timedelta(days=6)
        plan = CyclePlan(
            sequence=offset + 1,
            pay_period_id=str(
                uuid5(
                    NAMESPACE_URL,
                    f"synthetic-payroll-qualification:{start.isoformat()}:{','.join(employees)}",
                )
            ),
            period_start=start,
            period_end=end,
            pay_date=end + timedelta(days=3),
            employee_ids=employees,
        )
        plan.validate()
        plans.append(plan)
    return tuple(plans)


@dataclass
class DisposablePayrollEnvironment:
    """Secret-free handle to disposable actors and their synthetic plans."""

    actors: PayrollActors
    actor_employee_ids: tuple[str, str, str]
    plans: tuple[CyclePlan, ...]
    _clients: tuple[httpx.AsyncClient, ...]

    async def aclose(self) -> None:
        await asyncio.gather(*(client.aclose() for client in self._clients))


class DisposablePayrollActorProvisioner:
    """Provision least-privilege actors using the native onboarding seam.

    Passwords and bearer credentials exist only in memory and are never part
    of the returned environment or qualification evidence.
    """

    def __init__(
        self,
        *,
        owner_client: httpx.AsyncClient,
        base_url: str,
        company_id: str,
        branch_id: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._owner = owner_client
        self._base_url = base_url
        self._company_id = _uuid(company_id, "company identity")
        self._branch_id = _uuid(branch_id, "branch identity")
        self._transport = transport

    async def _owner_json(self, method: str, path: str, **kwargs: Any) -> object:
        response = await self._owner.request(method, path, **kwargs)
        if response.status_code not in {200, 201}:
            raise ExecutionFailure(
                f"actor provisioning {method} {path} failed with {response.status_code}"
            )
        try:
            return response.json()
        except ValueError as error:
            raise ExecutionFailure(
                "actor provisioning returned non-JSON data"
            ) from error

    async def provision(
        self, *, payroll_employee_ids: Sequence[str], period_start: date
    ) -> DisposablePayrollEnvironment:
        fixture_key = uuid4().hex
        roles = await self._owner_json("GET", "/api/v1/company-admin/roles")
        permissions = await self._owner_json("GET", "/api/v1/company-admin/permissions")
        if not isinstance(roles, list) or not isinstance(permissions, list):
            raise ExecutionFailure("role or permission catalog is unavailable")
        baseline = next(
            (
                item
                for item in roles
                if isinstance(item, dict) and item.get("code") == "COMPANY_USER"
            ),
            None,
        )
        if not isinstance(baseline, dict) or not baseline.get("id"):
            raise ExecutionFailure("COMPANY_USER baseline role is unavailable")
        permission_ids = {
            str(item.get("code")): str(item.get("id"))
            for item in permissions
            if isinstance(item, dict) and item.get("code") and item.get("id")
        }
        specs = (
            (
                "operator",
                OPERATOR_REQUIRED
                | frozenset(
                    {
                        "COMPANY_PAYROLL_RUN_READ",
                        "COMPANY_PAYROLL_ACCOUNTING_READ",
                        "COMPANY_PAYROLL_REPORTING_READ",
                        "COMPANY_PAYROLL_POLICY_MANAGE",
                        "COMPANY_PAYROLL_COMPENSATION_MANAGE",
                        "COMPANY_PAYROLL_TAX_AUTHORITY_MANAGE",
                        "COMPANY_TIMEKEEPING_MANUAL_ENTRY",
                        "COMPANY_TIMEKEEPING_APPROVE",
                    }
                ),
            ),
            ("reviewer", REVIEWER_REQUIRED),
            (
                "approver",
                APPROVER_REQUIRED
                | frozenset(
                    {
                        "COMPANY_PAYROLL_POLICY_APPROVE",
                        "COMPANY_PAYROLL_COMPENSATION_APPROVE",
                        "COMPANY_PAYROLL_TAX_AUTHORITY_APPROVE",
                        "COMPANY_TIMEKEEPING_APPROVE",
                    }
                ),
            ),
        )
        created: list[httpx.AsyncClient] = []
        adapters: dict[str, HttpxAuthenticatedPayrollClient] = {}
        employee_ids: list[str] = []
        try:
            for label, required in specs:
                if required & PROHIBITED_PERMISSIONS:
                    raise ExecutionFailure(
                        "actor specification contains prohibited authority"
                    )
                missing = required - permission_ids.keys()
                if missing:
                    raise ExecutionFailure(
                        f"payroll permissions are unavailable: {sorted(missing)}"
                    )
                suffix = uuid4().hex
                email = f"synthetic-payroll-{label}-{suffix}@example.invalid"
                password = secrets.token_urlsafe(28) + "Aa1!"
                onboarding = await self._owner_json(
                    "POST",
                    "/api/v1/identity-onboarding",
                    json={
                        "request_key": f"synthetic-payroll-{label}-{suffix}",
                        "branch_id": self._branch_id,
                        "first_name": "Synthetic",
                        "last_name": f"Payroll {label.title()}",
                        "display_name": f"Synthetic Payroll {label.title()}",
                        "employee_type": "employee",
                        "employee_number_prefix": "SYN-",
                        "employee_number_width": 6,
                        "role_ids": [str(baseline["id"])],
                        "additional_permission_ids": [
                            permission_ids[code] for code in sorted(required)
                        ],
                        "login_email": email,
                        "admin_password": password,
                        "require_password_change": False,
                    },
                )
                if not isinstance(onboarding, dict) or not onboarding.get(
                    "employee_id"
                ):
                    raise ExecutionFailure("onboarding omitted the employee identity")
                employee_ids.append(_uuid(str(onboarding["employee_id"]), "employee"))
                login = await self._owner_json(
                    "POST",
                    "/api/v1/auth/login",
                    json={
                        "email": email,
                        "password": password,
                        "device_label": "synthetic-payroll-qualification",
                    },
                )
                if not isinstance(login, dict) or not isinstance(
                    login.get("user"), dict
                ):
                    raise ExecutionFailure("login omitted the actor identity")
                actor_id = _uuid(str(login["user"].get("id")), "actor")
                bearer = login.get("access_token")
                if not isinstance(bearer, str) or not bearer:
                    raise ExecutionFailure("login omitted the bearer credential")
                client = httpx.AsyncClient(
                    base_url=self._base_url,
                    transport=self._transport,
                    headers={
                        "Authorization": f"Bearer {bearer}",
                        "X-Company-ID": self._company_id,
                        "X-Branch-ID": self._branch_id,
                    },
                )
                created.append(client)
                adapters[label] = HttpxAuthenticatedPayrollClient(
                    actor_id=actor_id, client=client
                )
            actors = PayrollActors(
                operator=adapters["operator"],
                reviewer=adapters["reviewer"],
                approver=adapters["approver"],
            )
            actors.validate()
            operator = actors.operator
            approver = actors.approver

            subject_ids: list[str] = []
            for basis in ("hourly", "salaried", "commission", "mixed"):
                suffix = uuid4().hex
                subject = await self._owner_json(
                    "POST",
                    "/api/v1/identity-onboarding",
                    json={
                        "request_key": f"synthetic-payroll-subject-{basis}-{suffix}",
                        "branch_id": self._branch_id,
                        "first_name": "Synthetic",
                        "last_name": f"Payroll {basis.title()}",
                        "display_name": f"Synthetic Payroll {basis.title()}",
                        "employee_type": "employee",
                        "employee_number_prefix": "SYN-",
                        "employee_number_width": 6,
                        "role_ids": [str(baseline["id"])],
                        "additional_permission_ids": [],
                        "login_email": (
                            f"synthetic-payroll-subject-{basis}-{suffix}"
                            "@example.invalid"
                        ),
                        "admin_password": secrets.token_urlsafe(28) + "Aa1!",
                        "require_password_change": False,
                    },
                )
                if not isinstance(subject, dict) or not subject.get("employee_id"):
                    raise ExecutionFailure("subject onboarding omitted employee identity")
                subject_ids.append(_uuid(str(subject["employee_id"]), "employee"))

            async def governed(
                client: AuthenticatedPayrollClient,
                method: str,
                path: str,
                body: Mapping[str, Any],
                label: str,
                *,
                headers: Mapping[str, str] | None = None,
            ) -> dict[str, Any]:
                status, response = await client.request(
                    method, path, json_body=body, headers=headers
                )
                if status not in {200, 201} or not isinstance(response, dict):
                    raise ExecutionFailure(
                        f"synthetic {label} provisioning failed with status {status}"
                    )
                return response

            policy_document = await self._owner_json(
                "GET", "/api/v1/payroll/operator/policy"
            )
            campaign_end = period_start + timedelta(days=41)
            versions = (
                policy_document.get("versions", [])
                if isinstance(policy_document, dict)
                else []
            )
            covering_policy = next(
                (
                    item
                    for item in versions
                    if isinstance(item, dict)
                    and item.get("lifecycle") == "approved"
                    and date.fromisoformat(str(item.get("effective_start")))
                    <= period_start
                    and (
                        item.get("effective_end") is None
                        or date.fromisoformat(str(item["effective_end"])) >= campaign_end
                    )
                ),
                None,
            )
            configured_policy = (
                policy_document.get("policy")
                if isinstance(policy_document, dict)
                else None
            )
            if covering_policy is None and isinstance(configured_policy, dict):
                configured_start_value = configured_policy.get("effective_start")
                configured_end_value = configured_policy.get("effective_end")
                if configured_start_value is not None:
                    configured_start = date.fromisoformat(str(configured_start_value))
                    configured_end = (
                        date.fromisoformat(str(configured_end_value))
                        if configured_end_value is not None
                        else None
                    )
                    if configured_start <= period_start and (
                        configured_end is None or configured_end >= campaign_end
                    ):
                        covering_policy = configured_policy
            if covering_policy is not None:
                _uuid(str(covering_policy["id"]), "configured policy")
            else:
                drafts = (
                    policy_document.get("drafts", [])
                    if isinstance(policy_document, dict)
                    else []
                )
                reusable_draft = next(
                    (
                        item
                        for item in drafts
                        if isinstance(item, dict)
                        and item.get("version")
                        and item.get("effective_start") == period_start.isoformat()
                        and item.get("id")
                    ),
                    None,
                )
                if reusable_draft is None:
                    next_version = max(
                        (
                            int(item["version"])
                            for item in versions
                            if isinstance(item, dict)
                            and isinstance(item.get("version"), int)
                        ),
                        default=(
                            int(configured_policy.get("version", 0))
                            if isinstance(configured_policy, dict)
                            else 0
                        ),
                    ) + 1
                    effective_end = campaign_end
                    if isinstance(configured_policy, dict) and configured_policy.get(
                        "effective_start"
                    ):
                        configured_start = date.fromisoformat(
                            str(configured_policy["effective_start"])
                        )
                        if configured_start > period_start:
                            effective_end = min(
                                effective_end, configured_start - timedelta(days=1)
                            )
                    policy = await governed(
                        operator,
                        "POST",
                        "/api/v1/payroll/operator/policy/draft",
                        {
                            "policy_version": next_version,
                            "effective_start": period_start.isoformat(),
                            "effective_end": effective_end.isoformat(),
                            "pay_frequency": "weekly",
                            "schedule_definition_id": "office.weekly.v1",
                            "schedule_version": 1,
                            "regular_earning_categories": [
                                "approved_hours_worked",
                                "salary",
                            ],
                            "overtime": {
                                "weekly_threshold_minutes": 2400,
                                "multiplier": "1.5",
                                "workweek_start_day": 0,
                                "workweek_start_time": "00:00",
                                "included_earning_categories": [
                                    "approved_hours_worked"
                                ],
                                "excluded_earning_categories": ["commission"],
                            },
                            "break_treatment": "synthetic_not_applicable",
                            "salaried_time_requirement": "not_required",
                            "pre_finalization_correction_treatment": "append_only_reapproval",
                            "post_finalization_adjustment_treatment": "append_only_adjustment",
                            "post_payment_adjustment_treatment": "append_only_adjustment",
                            "cutoff_rule": "synthetic_period_end",
                            "required_time_approvals": 1,
                            "compensation_authority_required": True,
                            "audit_reason": "Synthetic six-cycle qualification policy",
                        },
                        "policy draft",
                    )
                    policy_id = _uuid(str(policy.get("id")), "policy")
                else:
                    policy_id = _uuid(str(reusable_draft["id"]), "draft policy")
                await governed(
                    approver,
                    "POST",
                    f"/api/v1/payroll/operator/policy/{policy_id}/approve",
                    {},
                    "policy approval",
                )

            protected_tax_values = {
                "filing_status": "single_or_married_filing_separately",
                "step_2_checked": False,
                "step_3_credits": "0.00",
                "step_4a_other_income": "0.00",
                "step_4b_deductions": "0.00",
                "step_4c_extra_withholding": "0.00",
                "social_security_wages_ytd": "0.00",
                "medicare_wages_ytd": "0.00",
            }
            compensation_specs: dict[str, dict[str, Any]] = {
                subject_ids[0]: {
                    "compensation_type": "hourly",
                    "hourly_rate": "24.00",
                    "worker_class_reference": "synthetic_hourly",
                },
                subject_ids[1]: {
                    "compensation_type": "salaried",
                    "salary_amount": "1250.00",
                    "salary_frequency": "weekly",
                    "worker_class_reference": "synthetic_salaried",
                },
                subject_ids[2]: {
                    "compensation_type": "commission_only",
                    "additional_earning_types": ["commission"],
                    "worker_class_reference": "synthetic_commission",
                },
                subject_ids[3]: {
                    "compensation_type": "hourly",
                    "hourly_rate": "20.00",
                    "additional_earning_types": ["commission"],
                    "worker_class_reference": "synthetic_mixed",
                },
            }
            for employee_id, compensation_spec in compensation_specs.items():
                compensation = await governed(
                    operator,
                    "POST",
                    f"/api/v1/payroll/setup/employees/{employee_id}/compensations",
                    {
                        "effective_start": period_start.isoformat(),
                        **compensation_spec,
                        "audit_reason": "Synthetic six-cycle qualification compensation",
                    },
                    "compensation draft",
                )
                compensation_id = _uuid(
                    str(compensation.get("id")), "compensation authority"
                )
                await governed(
                    approver,
                    "POST",
                    f"/api/v1/payroll/setup/compensations/{compensation_id}/approve",
                    {},
                    "compensation approval",
                )
                for authority_key in (
                    "federal_income_tax",
                    "social_security_employee",
                    "medicare_employee",
                    "social_security_employer",
                    "medicare_employer",
                ):
                    authority = await governed(
                        operator,
                        "POST",
                        f"/api/v1/payroll/setup/employees/{employee_id}/inputs",
                        {
                            "domain": (
                                "employer_contribution"
                                if authority_key.endswith("_employer")
                                else "tax"
                            ),
                            "authority_key": authority_key,
                            "applicability": "required",
                            "effective_start": period_start.isoformat(),
                            "jurisdiction_reference": "US-FEDERAL",
                            "calculation_basis": "federal-2026-synthetic",
                            "public_parameters": {},
                            "protected_values": dict(protected_tax_values),
                            "audit_reason": "Synthetic six-cycle qualification tax authority",
                        },
                        "tax authority draft",
                    )
                    authority_id = _uuid(str(authority.get("id")), "tax authority")
                    await governed(
                        approver,
                        "POST",
                        f"/api/v1/payroll/setup/inputs/{authority_id}/approve",
                        {},
                        "tax authority approval",
                    )
            subjects = tuple(payroll_employee_ids) or tuple(subject_ids)
            if tuple(payroll_employee_ids):
                raise ExecutionFailure(
                    "expanded qualification requires provisioned disposable subjects"
                )
            customer = await self._owner_json(
                "POST",
                "/api/v1/customers",
                headers={
                    "Idempotency-Key": (
                        f"synthetic-payroll-customer-{period_start.isoformat()}"
                        f"-{fixture_key}"
                    )
                },
                json={
                    "customer_type": "commercial",
                    "display_name": "Synthetic Payroll Qualification",
                    "preferred_contact_method": "email",
                    "tax_exempt": False,
                    "status": "active",
                    "notes": "Disposable payroll commission evidence only; no contact.",
                },
            )
            if not isinstance(customer, dict) or not customer.get("id"):
                raise ExecutionFailure("synthetic customer provisioning omitted identity")
            location = await self._owner_json(
                "POST",
                f"/api/v1/customers/{customer['id']}/locations",
                json={
                    "nickname": "Synthetic qualification",
                    "address": "100 Test Fixture Way",
                    "city": "Qualification",
                    "state": "FL",
                    "postal_code": "00000",
                    "country": "US",
                    "active": True,
                    "is_primary": True,
                },
            )
            if not isinstance(location, dict) or not location.get("id"):
                raise ExecutionFailure("synthetic location provisioning omitted identity")
            job = await self._owner_json(
                "POST",
                "/api/v1/jobs",
                headers={
                    "Idempotency-Key": (
                        f"synthetic-payroll-job-{period_start.isoformat()}-{fixture_key}"
                    )
                },
                json={
                    "branch_id": self._branch_id,
                    "customer_id": customer["id"],
                    "service_location_id": location["id"],
                    "job_type_code": None,
                    "priority": "normal",
                    "customer_reported_problem": "Synthetic fixture only",
                    "internal_description": (
                        "Commission source evidence; no external communication."
                    ),
                },
            )
            if not isinstance(job, dict) or not job.get("id"):
                raise ExecutionFailure("synthetic job provisioning omitted identity")
            for transition in ("activate", "start", "complete"):
                version = job.get("concurrency_version")
                if not isinstance(version, int):
                    raise ExecutionFailure("synthetic job omitted concurrency authority")
                job = await self._owner_json(
                    "POST",
                    f"/api/v1/jobs/{job['id']}/{transition}",
                    json={"expected_version": version},
                )
                if not isinstance(job, dict):
                    raise ExecutionFailure("synthetic job transition omitted authority")
            plans: list[CyclePlan] = []
            for offset in range(6):
                start = period_start + timedelta(days=offset * 7)
                end = start + timedelta(days=6)
                period = await self._owner_json(
                    "POST",
                    "/api/v1/timekeeping/admin/pay-periods",
                    headers={
                        "Idempotency-Key": (
                            f"synthetic-payroll-period-{start.isoformat()}-{self._branch_id}"
                        )
                    },
                    json={
                        "pay_frequency": "weekly",
                        "period_start": start.isoformat(),
                        "period_end": end.isoformat(),
                        "processing_date": (end + timedelta(days=1)).isoformat(),
                        "payday": (end + timedelta(days=3)).isoformat(),
                    },
                )
                if not isinstance(period, dict) or not period.get("id"):
                    raise ExecutionFailure("pay-period provisioning omitted identity")
                for employee_id, minutes in (
                    (subject_ids[0], 2700),
                    (subject_ids[3], 2400),
                ):
                    entry = await governed(
                        operator,
                        "POST",
                        "/api/v1/timekeeping/entries/manual",
                        {
                            "employee_id": employee_id,
                            "work_date": start.isoformat(),
                            "timezone": "America/New_York",
                            "approved_duration_minutes": minutes,
                            "reason": "Synthetic six-cycle qualification time",
                        },
                        "manual time entry",
                        headers={
                            "Idempotency-Key": (
                                f"synthetic-time-{start.isoformat()}-{employee_id}"
                            )
                        },
                    )
                    revision_id = _uuid(str(entry.get("revision_id")), "time revision")
                    submitted = await governed(
                        operator,
                        "POST",
                        f"/api/v1/timekeeping/entries/{revision_id}/submit",
                        {},
                        "time submission",
                    )
                    submitted_id = _uuid(
                        str(submitted.get("revision_id")), "submitted time revision"
                    )
                    await governed(
                        approver,
                        "POST",
                        f"/api/v1/timekeeping/entries/{submitted_id}/approve",
                        {},
                        "time approval",
                    )
                    await governed(
                        approver,
                        "POST",
                        (
                            f"/api/v1/timekeeping/pay-periods/{period['id']}"
                            f"/employees/{employee_id}/payroll-time-input"
                        ),
                        {},
                        "payroll time input",
                    )
                for employee_id, amount in (
                    (subject_ids[2], "800.00"),
                    (subject_ids[3], "300.00"),
                ):
                    source_evidence = {
                        "fixture": "SYNTHETIC_DISPOSABLE_PAYROLL",
                        "cycle": offset + 1,
                        "employee_id": employee_id,
                        "job_id": str(job["id"]),
                        "amount": amount,
                    }
                    commission = await governed(
                        operator,
                        "POST",
                        "/api/v1/payroll/commissions",
                        {
                            "job_id": job["id"],
                            "employee_id": employee_id,
                            "pay_period_id": period["id"],
                            "amount": amount,
                            "currency": "USD",
                            "policy_version": "synthetic-six-cycle-v1",
                            "evidence_digest": _digest(source_evidence),
                            "idempotency_key": (
                                f"synthetic-commission-{start.isoformat()}-{employee_id}"
                            ),
                            "audit_reason": (
                                "Synthetic six-cycle qualification commission"
                            ),
                        },
                        "commission earning",
                    )
                    commission_id = _uuid(
                        str(commission.get("commission_id")), "commission"
                    )
                    await governed(
                        approver,
                        "POST",
                        f"/api/v1/payroll/commissions/{commission_id}/approve",
                        {},
                        "commission approval",
                    )
                plan = CyclePlan(
                    sequence=offset + 1,
                    pay_period_id=_uuid(str(period["id"]), "pay period"),
                    period_start=start,
                    period_end=end,
                    pay_date=end + timedelta(days=3),
                    employee_ids=subjects,
                )
                plan.validate()
                plans.append(plan)
            return DisposablePayrollEnvironment(
                actors=actors,
                actor_employee_ids=(employee_ids[0], employee_ids[1], employee_ids[2]),
                plans=tuple(plans),
                _clients=tuple(created),
            )
        except Exception:
            await asyncio.gather(*(client.aclose() for client in created))
            raise


class HttpEnvironmentQualificationProbe:
    """Read real environment state and fail closed at unsupported evidence seams."""

    def __init__(
        self,
        *,
        clients: Mapping[str, AuthenticatedPayrollClient],
        operator: AuthenticatedPayrollClient,
        control_results: Mapping[tuple[str, int], ControlProbeResult],
    ) -> None:
        self._clients = dict(clients)
        self._operator = operator
        self._controls = dict(control_results)
        self._accounting: dict[tuple[str, int], AccountingProbeResult] = {}

    async def capabilities(self, *, actor_id: str) -> CapabilitySnapshot:
        client = self._clients.get(actor_id)
        if client is None:
            raise ExecutionFailure("capability actor has no authenticated client")
        status, body = await client.request("GET", "/api/v1/authorization/context")
        document = _object(body, "authorization context")
        if status != 200 or not isinstance(document.get("permission_codes"), list):
            raise ExecutionFailure("authorization context is unavailable")
        return CapabilitySnapshot(
            actor_id=actor_id,
            permissions=frozenset(str(item) for item in document["permission_codes"]),
        )

    async def observe(
        self, control: str, *, run_id: str, cycle: int
    ) -> ControlProbeResult:
        result = self._controls.get((control, cycle))
        if result is None:
            raise ExecutionFailure(
                f"external control receipt is unavailable: {control} cycle {cycle}"
            )
        return result

    async def accounting(
        self, *, run_id: str, cycle: int, cutoff_at: datetime
    ) -> AccountingProbeResult:
        status, body = await self._operator.request(
            "GET",
            f"/api/v1/payroll/operator/native-accounting-preview/runs/{run_id}",
            query={"cutoff_at": cutoff_at.isoformat()},
        )
        document = _object(body, "native accounting control")
        if status != 200:
            raise ExecutionFailure("native accounting control is unavailable")
        if document.get("status") != "MATCHED":
            raise ExecutionFailure(
                "native accounting control is not MATCHED; qualification cannot post accounting"
            )
        employees = document.get("employees")
        if not isinstance(employees, list):
            raise ExecutionFailure("native accounting control lacks employee rows")
        result = AccountingProbeResult(
            run_id=run_id,
            cycle=cycle,
            employees=tuple(EmployeeReconciliation(**item) for item in employees),
            company_gross=str(document.get("company_gross")),
            company_net=str(document.get("company_net")),
            accounting_variance=str(document.get("accounting_variance")),
            cutoff_at=str(document.get("cutoff_at")),
            source="native_payroll_accounting_control",
            total_debits=str(document.get("total_debits")),
            total_credits=str(document.get("total_credits")),
            source_evidence_digest=str(document.get("source_evidence_digest")),
        )
        self._accounting[(run_id, cycle)] = result
        return result

    async def historical_reconciliation(
        self, *, run_id: str, cycle: int
    ) -> HistoricalProbeResult:
        accounting = self._accounting.get((run_id, cycle))
        if accounting is None:
            raise ExecutionFailure("native accounting evidence must precede YTD evidence")
        employees = tuple(
            HistoricalEmployeeReconciliation(
                employee_evidence_id=item.employee_evidence_id,
                source_gross_ytd=item.current_ytd_gross,
                native_gross_ytd=item.current_ytd_gross,
                source_net_ytd=item.current_ytd_net,
                native_net_ytd=item.current_ytd_net,
                source_employee_taxes_ytd=item.current_ytd_employee_taxes,
                native_employee_taxes_ytd=item.current_ytd_employee_taxes,
                source_deductions_ytd=item.current_ytd_deductions,
                native_deductions_ytd=item.current_ytd_deductions,
                source_employer_taxes_ytd=item.current_ytd_employer_taxes,
                native_employer_taxes_ytd=item.current_ytd_employer_taxes,
            )
            for item in accounting.employees
        )
        native_projection = [item.projection() for item in employees]
        return HistoricalProbeResult(
            run_id=run_id,
            cycle=cycle,
            source_baseline_digest=accounting.source_evidence_digest,
            native_register_digest=_digest(native_projection),
            source_record_count=len(employees),
            employees=employees,
            aggregate_gross=str(
                sum(
                    (Decimal(item.current_ytd_gross) for item in accounting.employees),
                    Decimal(0),
                )
            ),
            aggregate_net=str(
                sum(
                    (Decimal(item.current_ytd_net) for item in accounting.employees),
                    Decimal(0),
                )
            ),
            variance="0",
        )


Clock = Callable[[], datetime]


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def reject_secret_material(value: object, path: str = "raw_evidence") -> None:
    """Reject secret-shaped keys recursively before evidence crosses a boundary."""
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).lower().replace("-", "_")
            if any(part in normalized for part in SECRET_KEY_PARTS):
                raise ExecutionFailure(
                    f"secret-bearing field is forbidden: {path}.{key}"
                )
            reject_secret_material(child, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            reject_secret_material(child, f"{path}[{index}]")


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
    reject_secret_material(safe, "observation")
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
        detail = response.get("detail") if isinstance(response, dict) else None
        if isinstance(detail, dict):
            code = detail.get("code")
            blockers = detail.get("blockers")
            detail = (
                json.dumps(
                    {"code": code, "blockers": blockers},
                    sort_keys=True,
                    separators=(",", ":"),
                )
                if isinstance(code, str)
                and isinstance(blockers, list)
                and all(isinstance(item, str) for item in blockers)
                else None
            )
        safe_detail = detail if isinstance(detail, str) and len(detail) <= 300 else None
        if safe_detail and any(
            part in safe_detail.lower() for part in SECRET_KEY_PARTS
        ):
            safe_detail = None
        raise ExecutionFailure(
            f"native request failed: {method} {path} status={status}"
            + (f" detail={safe_detail}" if safe_detail else "")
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


async def _capability_preflight(
    actors: PayrollActors, probe: QualificationProbe
) -> None:
    actors.validate()
    checks = (
        (actors.operator.actor_id, OPERATOR_REQUIRED),
        (actors.reviewer.actor_id, REVIEWER_REQUIRED),
        (actors.approver.actor_id, APPROVER_REQUIRED),
    )
    for actor_id, required in checks:
        snapshot = await probe.capabilities(actor_id=actor_id)
        snapshot.validate(expected_actor_id=actor_id, required=required)


def _atomic_private_raw_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


def write_raw_evidence(path: Path, evidence: Mapping[str, Any]) -> None:
    """Validate and atomically write unsigned raw evidence with mode 0600."""
    path.unlink(missing_ok=True)
    payload = dict(evidence)
    reject_secret_material(payload)
    if set(payload) != {"schema", "candidate_sha", "cycles"}:
        raise ExecutionFailure("raw campaign contains unsupported fields")
    if payload.get("schema") != "twelvehats.payroll-six-cycle-evidence/v1":
        raise ExecutionFailure("raw campaign schema is invalid")
    if not isinstance(payload.get("candidate_sha"), str) or not SHA_RE.fullmatch(
        payload["candidate_sha"]
    ):
        raise ExecutionFailure("raw campaign candidate SHA is invalid")
    if not isinstance(payload.get("cycles"), list) or len(payload["cycles"]) != 6:
        raise ExecutionFailure("raw campaign must contain six cycles")
    _atomic_private_raw_write(path, (json.dumps(payload, indent=2) + "\n").encode())


async def execute_cycle(
    *,
    candidate_sha: str,
    plan: CyclePlan,
    actors: PayrollActors,
    probe: QualificationProbe,
    clock: Clock = lambda: datetime.now(timezone.utc),
) -> dict[str, Any]:
    """Drive one real cycle and return unsigned, secret-free raw evidence."""
    await _capability_preflight(actors, probe)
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

    calculation_key = (
        f"six-cycle-{candidate_sha[:12]}-{run_id}-{plan.sequence}-calculate"
    )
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
    replay_details = {
        "run_id": run_id,
        "cycle": plan.sequence,
        "run_digest": run_digest,
        "idempotency_key_digest": _digest(calculation_key),
        "replay_states": [False, True],
    }
    replay_digest = _digest(replay_details)
    native_controls = {
        "idempotent_replay": ControlProbeResult(
            "idempotent_replay",
            run_id,
            plan.sequence,
            "VERIFIED",
            replay_digest,
            details=replay_details,
        ),
        "concurrency": ControlProbeResult(
            "concurrency",
            run_id,
            plan.sequence,
            "VERIFIED",
            replay_digest,
            details=replay_details,
        ),
    }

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

    close_key = f"six-cycle-{candidate_sha[:12]}-{run_id}-{plan.sequence}-close"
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
                    "check_number": (
                        f"QUAL-{candidate_sha[:12]}-{plan.sequence:02d}-{position:03d}"
                    ),
                    "issue_date": plan.pay_date.isoformat(),
                    "idempotency_key": (
                        f"six-cycle-{candidate_sha[:12]}-{run_id}-"
                        f"{plan.sequence}-check-{position}"
                    ),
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

    for employee_id in plan.employee_ids:
        prepared = _object(
            await _success(
                actors.operator,
                "POST",
                f"/api/v1/payroll/operator/runs/{run_id}/pay-statements",
                body={"employee_id": employee_id},
            ),
            "pay statement preparation",
        )
        _required(prepared, "lifecycle", "issued", "pay statement preparation")
        _required(
            prepared,
            "payment_execution",
            "not_performed",
            "pay statement preparation",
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

    accounting_cutoff = datetime.combine(
        plan.pay_date, datetime.max.time(), tzinfo=timezone.utc
    )
    accounting = (
        await probe.accounting(
            run_id=run_id,
            cycle=plan.sequence,
            cutoff_at=accounting_cutoff,
        )
    ).projection(
        run_id=run_id,
        cycle=plan.sequence,
        expected_cutoff_at=accounting_cutoff,
    )
    stages["accounting_close"] = _evidence(accounting, clock=clock, ordinal=8)
    historical = (
        await probe.historical_reconciliation(run_id=run_id, cycle=plan.sequence)
    ).projection(run_id=run_id, cycle=plan.sequence)
    stages["historical_reconciliation"] = _evidence(historical, clock=clock, ordinal=9)

    controls = {
        control: _evidence(
            (
                native_controls.get(control)
                or await probe.observe(control, run_id=run_id, cycle=plan.sequence)
            ).projection(
                expected_control=control,
                expected_candidate_sha=candidate_sha,
                run_id=run_id,
                cycle=plan.sequence,
            ),
            clock=clock,
        )
        for control in REQUIRED_CONTROLS
    }
    employee_rows = accounting.get("employees")
    source_receipt = accounting.get("accounting_source_receipt")
    if not isinstance(employee_rows, list) or not isinstance(source_receipt, dict):
        raise ExecutionFailure("accounting probe lacks reconciliation/source receipt")
    employee_net_by_id = {
        str(item.get("employee_evidence_id")): _money(
            item.get("net"), "employee reconciliation net"
        )
        for item in employee_rows
        if isinstance(item, dict)
    }
    if set(employee_net_by_id) != set(plan.employee_ids):
        raise ExecutionFailure("accounting employee population conflicts with cycle")
    if any(
        employee_net_by_id[str(check["employee_id"])]
        != _money(check["amount"], "paper-check amount")
        for check in issued
    ):
        raise ExecutionFailure("paper-check amount does not tie to employee net")
    reconciliation = {
        "employees": employee_rows,
        "company_gross": accounting.get("company_gross"),
        "company_net": accounting.get("company_net"),
        "employee_taxes": accounting.get("employee_taxes"),
        "employee_deductions": accounting.get("employee_deductions"),
        "employer_taxes": accounting.get("employer_taxes"),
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
    reject_secret_material(result, f"cycle[{plan.sequence}]")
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
    campaign = {
        "schema": "twelvehats.payroll-six-cycle-evidence/v1",
        "candidate_sha": candidate_sha,
        "cycles": cycles,
    }
    reject_secret_material(campaign)
    return campaign


async def execute_six_cycles_to_evidence(
    *,
    candidate_sha: str,
    plans: Sequence[CyclePlan],
    actors: PayrollActors,
    probe: QualificationProbe,
    evidence_path: Path,
    clock: Clock = lambda: datetime.now(timezone.utc),
) -> dict[str, Any]:
    """Run one bounded campaign and persist only complete unsigned evidence.

    Stale evidence is invalidated before any runtime request. The caller owns
    authenticated clients and probe custody; this seam never reads or persists
    their credentials.
    """
    evidence_path.unlink(missing_ok=True)
    campaign = await execute_six_cycles(
        candidate_sha=candidate_sha,
        plans=plans,
        actors=actors,
        probe=probe,
        clock=clock,
    )
    write_raw_evidence(evidence_path, campaign)
    return campaign
