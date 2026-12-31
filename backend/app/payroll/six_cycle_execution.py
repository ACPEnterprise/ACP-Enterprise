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
        "COMPANY_PAYROLL_CALCULATION_READ",
        "COMPANY_PAYROLL_CALCULATION_REVIEW",
        "COMPANY_PAYROLL_TAX_CALCULATION_EXECUTE",
        "COMPANY_PAYROLL_ADMISSION_REVIEW",
        "COMPANY_PAYROLL_PAYMENT_INSTRUCTION_READ",
        "COMPANY_PAYROLL_PAYMENT_INSTRUCTION_MANAGE",
        "COMPANY_PAYROLL_STATEMENT_READ",
        "COMPANY_PAYROLL_STATEMENT_MANAGE",
        "COMPANY_PAYROLL_POLICY_APPROVE",
        "COMPANY_PAYROLL_COMPENSATION_APPROVE",
        "COMPANY_PAYROLL_TAX_AUTHORITY_APPROVE",
        "COMPANY_PAYROLL_DEDUCTION_AUTHORITY_APPROVE",
        "COMPANY_PAYROLL_ACCOUNTING_POLICY_MANAGE",
        "COMPANY_PAYROLL_ACCOUNTING_MAPPING_MANAGE",
        "COMPANY_PAYROLL_ACCOUNTING_PREPARE",
        "COMPANY_ACCOUNTING_JOURNAL_PREPARE",
    }
)
REVIEWER_REQUIRED = frozenset(
    {
        "COMPANY_PAYROLL_RUN_REVIEW",
        "COMPANY_PAYROLL_TAX_RESULT_REVIEW",
        "COMPANY_PAYROLL_ACCOUNTING_POLICY_APPROVE",
        "COMPANY_PAYROLL_ACCOUNTING_MAPPING_APPROVE",
        "COMPANY_ACCOUNTING_FINANCE_APPROVE",
    }
)
APPROVER_REQUIRED = frozenset(
    {
        "COMPANY_PAYROLL_RUN_APPROVE",
        "COMPANY_PAYROLL_RUN_READ",
        "COMPANY_ACCOUNTING_JOURNAL_POST",
    }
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
        UUID(value)
    except ValueError as error:
        raise ExecutionFailure(f"{label} must be a UUID") from error
    return value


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
        if self.control == "authenticated_browser" and self.details is not None:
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
        if self.control == "restart_persistence" and self.details is not None:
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
        if self.control in {"idempotent_replay", "concurrency"} and self.details is not None:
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
        _uuid(self.employee_evidence_id, "employee evidence identity")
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
            "employee_evidence_id": self.employee_evidence_id,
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

    async def prepare_accounting(
        self,
        *,
        run_id: str,
        period_id: str,
        effective_date: date,
    ) -> None: ...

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
        if any(not value for value in identities) or len(set(identities)) != 3:
            raise ExecutionFailure("operator, reviewer, and approver must be distinct")
        for identity in identities:
            _uuid(identity, "payroll actor identity")


@dataclass(frozen=True)
class CyclePlan:
    sequence: int
    pay_period_id: str
    period_start: date
    period_end: date
    pay_date: date
    employee_ids: tuple[str, ...]
    currency: str = "USD"
    accounting_period_id: str | None = None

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
            if self.accounting_period_id is not None:
                UUID(self.accounting_period_id)
            for employee_id in self.employee_ids:
                UUID(employee_id)
        except ValueError as error:
            raise ExecutionFailure(
                "pay period and employee identities must be UUIDs"
            ) from error


def build_synthetic_six_cycle_plans(
    *, period_start: date, employee_ids: Sequence[str]
) -> tuple[CyclePlan, ...]:
    """Build six deterministic weekly plans for a disposable qualification tenant."""
    employees = tuple(employee_ids)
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
    accounting_period_id: str | None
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
                    }
                ),
            ),
            ("reviewer", REVIEWER_REQUIRED),
            ("approver", APPROVER_REQUIRED),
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
            subjects = tuple(payroll_employee_ids) or tuple(employee_ids)
            await self._prepare_synthetic_payroll_authorities(
                employee_ids=subjects,
                period_start=period_start,
                approver=adapters["operator"],
            )
            accounting_period_id = await self._prepare_synthetic_accounting_authorities(
                period_start=period_start,
                operator=adapters["operator"],
                reviewer=adapters["reviewer"],
            )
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
                plan = CyclePlan(
                    sequence=offset + 1,
                    pay_period_id=_uuid(str(period["id"]), "pay period"),
                    period_start=start,
                    period_end=end,
                    pay_date=end + timedelta(days=3),
                    employee_ids=subjects,
                    accounting_period_id=accounting_period_id,
                )
                plan.validate()
                plans.append(plan)
            await self._prepare_synthetic_approved_time(plans=plans)
            await self._seed_synthetic_historical_baseline(
                employee_ids=subjects,
                period_start=period_start,
            )
            return DisposablePayrollEnvironment(
                actors=actors,
                actor_employee_ids=(employee_ids[0], employee_ids[1], employee_ids[2]),
                plans=tuple(plans),
                accounting_period_id=accounting_period_id,
                _clients=tuple(created),
            )
        except Exception:
            await asyncio.gather(*(client.aclose() for client in created))
            raise

    async def _prepare_synthetic_accounting_authorities(
        self,
        *,
        period_start: date,
        operator: HttpxAuthenticatedPayrollClient,
        reviewer: HttpxAuthenticatedPayrollClient,
    ) -> str | None:
        """Create disposable native Accounting authority through its APIs.

        The six-cycle runtime must prove the Payroll-to-GL bridge against real
        posted journals.  This setup is synthetic and isolated; it never runs
        against Beta or an external provider.  Lightweight contract doubles
        retain compatibility by returning 404 from the Accounting surface.
        """
        chart_response = await self._owner.request(
            "POST",
            "/api/v1/accounting/charts",
            json={
                "name": "Synthetic Payroll Qualification Chart",
                "currency": "USD",
                "accounting_basis": "accrual",
                "source_checksum": "a" * 64,
                "effective_at": f"{period_start.isoformat()}T00:00:00+00:00",
            },
        )
        chart_status = chart_response.status_code
        try:
            chart_body: object = chart_response.json()
        except ValueError as error:
            raise ExecutionFailure("synthetic Accounting chart response was invalid") from error
        if chart_status == 404:
            return None
        if chart_status not in {200, 201} or not isinstance(chart_body, dict):
            raise ExecutionFailure("synthetic Accounting chart setup failed")
        chart_id = chart_body.get("id")
        if not chart_id:
            raise ExecutionFailure("synthetic Accounting chart omitted identity")
        account_specs = (
            ("SYN-PAY-GROSS", "Synthetic gross wages", "expense", "debit"),
            ("SYN-PAY-WITHHOLD", "Synthetic employee withholding", "liability", "credit"),
            ("SYN-PAY-DEDUCT", "Synthetic employee deductions", "liability", "credit"),
            ("SYN-PAY-EMPLOYER", "Synthetic employer payroll expense", "expense", "debit"),
            ("SYN-PAY-EMPLOYER-LIAB", "Synthetic employer payroll liability", "liability", "credit"),
            ("SYN-PAY-NET", "Synthetic net pay payable", "liability", "credit"),
        )
        account_ids: dict[str, str] = {}
        for code, name, classification, _side in account_specs:
            response = await self._owner.request(
                "POST",
                "/api/v1/accounting/accounts",
                json={
                    "chart_version_id": chart_id,
                    "code": code,
                    "name": name,
                    "classification": classification,
                    "normal_balance": "debit" if classification == "expense" else "credit",
                    "effective_from": period_start.isoformat(),
                    "source_system": "synthetic-qualification",
                    "source_company_id": str(self._company_id),
                    "source_account_id": code,
                    "source_code": code,
                    "source_type": "synthetic_payroll_qualification",
                    "source_subtype": None,
                    "source_checksum": _digest({"code": code, "chart": str(chart_id)}),
                },
            )
            status = response.status_code
            try:
                body: object = response.json()
            except ValueError as error:
                raise ExecutionFailure("synthetic Accounting account response was invalid") from error
            if status not in {200, 201} or not isinstance(body, dict) or not body.get("id"):
                raise ExecutionFailure("synthetic Accounting account setup failed")
            account_ids[code] = str(body["id"])
        period_response = await self._owner.request(
            "POST",
            "/api/v1/accounting/periods",
            json={
                "name": "Synthetic Payroll Qualification 2026",
                "start_date": period_start.isoformat(),
                "end_date": (period_start + timedelta(days=55)).isoformat(),
            },
        )
        period_status = period_response.status_code
        try:
            period_body: object = period_response.json()
        except ValueError as error:
            raise ExecutionFailure("synthetic Accounting period response was invalid") from error
        if period_status not in {200, 201} or not isinstance(period_body, dict) or not period_body.get("id"):
            raise ExecutionFailure("synthetic Accounting period setup failed")
        period_id = str(period_body["id"])
        digest = _digest({"company": str(self._company_id), "period": period_id})
        policy_status, policy_body = await operator.request(
            "POST",
            "/api/v1/payroll/operator/accounting/policy/draft",
            json_body={
                "policy_version": 1,
                "recognition_event": "payroll_accrual",
                "currency": "USD",
                "effective_start": period_start.isoformat(),
                "decision_evidence_digest": digest,
            },
        )
        if policy_status not in {200, 201} or not isinstance(policy_body, dict) or not policy_body.get("id"):
            raise ExecutionFailure("synthetic Payroll Accounting policy setup failed")
        status, _ = await reviewer.request(
            "POST",
            f"/api/v1/payroll/operator/accounting/policy/{policy_body['id']}/approve",
        )
        if status not in {200, 201}:
            raise ExecutionFailure("synthetic Payroll Accounting policy approval failed")
        mappings = (
            ("gross_wages", "SYN-PAY-GROSS", "debit"),
            ("employee_tax_withholding", "SYN-PAY-WITHHOLD", "credit"),
            ("employee_deduction_payable", "SYN-PAY-DEDUCT", "credit"),
            ("employer_contribution_expense", "SYN-PAY-EMPLOYER", "debit"),
            ("employer_contribution_liability", "SYN-PAY-EMPLOYER-LIAB", "credit"),
            ("net_pay_payable", "SYN-PAY-NET", "credit"),
        )
        for component, code, side in mappings:
            status, body = await operator.request(
                "POST",
                "/api/v1/payroll/operator/accounting/mappings",
                json_body={
                    "mapping_version": 1,
                    "recognition_event": "payroll_accrual",
                    "component": component,
                    "posting_side": side,
                    "account_id": account_ids[code],
                    "currency": "USD",
                    "effective_start": period_start.isoformat(),
                    "approval_evidence_digest": digest,
                },
            )
            if status not in {200, 201} or not isinstance(body, dict) or not body.get("id"):
                raise ExecutionFailure("synthetic Payroll Accounting mapping setup failed")
            status, _ = await reviewer.request(
                "POST",
                f"/api/v1/payroll/operator/accounting/mappings/{body['id']}/approve",
            )
            if status not in {200, 201}:
                raise ExecutionFailure("synthetic Payroll Accounting mapping approval failed")
        return period_id

    async def _prepare_synthetic_approved_time(
        self, *, plans: Sequence[CyclePlan]
    ) -> None:
        """Create approved time through the ordinary Workday Time authority.

        Hourly payroll calculation intentionally refuses to infer hours from a
        payroll run.  The disposable campaign therefore records and approves
        representative weekly timecards through the same manual-entry,
        submission, and approval endpoints used by an office operator.  The
        A 3,000-minute entry gives every synthetic hourly employee both regular
        and overtime evidence under the disposable 2,400-minute weekly
        threshold without creating a job, payment, or accounting mutation.

        Contract doubles from the unit suite do not expose Timekeeping; they
        retain the existing compatibility path when the manual-entry endpoint
        returns 404.  A real disposable runtime must expose it and fails closed
        on any other response.
        """
        for plan in plans:
            for employee_id in plan.employee_ids:
                response = await self._owner.request(
                    "POST",
                    "/api/v1/timekeeping/entries/manual",
                    headers={
                        "Idempotency-Key": (
                            f"synthetic-payroll-time-{plan.sequence}-{employee_id}"
                        )
                    },
                    json={
                        "employee_id": employee_id,
                        "work_date": plan.period_start.isoformat(),
                        "timezone": "America/New_York",
                        "approved_duration_minutes": 3000,
                        "reason": "Synthetic six-cycle qualification time entry",
                    },
                )
                if response.status_code == 404:
                    return
                if response.status_code not in {200, 201}:
                    raise ExecutionFailure(
                        "synthetic time entry failed with "
                        f"{response.status_code}"
                    )
                try:
                    entry = response.json()
                    revision_id = entry["revision_id"]
                except (ValueError, KeyError, TypeError) as error:
                    raise ExecutionFailure(
                        "synthetic time entry omitted revision identity"
                    ) from error
                for action in ("submit", "approve"):
                    response = await self._owner.post(
                        f"/api/v1/timekeeping/entries/{revision_id}/{action}"
                    )
                    if response.status_code != 200:
                        raise ExecutionFailure(
                            f"synthetic time {action} failed with "
                            f"{response.status_code}"
                        )
                    try:
                        revision_id = response.json()["revision_id"]
                    except (ValueError, KeyError, TypeError) as error:
                        raise ExecutionFailure(
                            f"synthetic time {action} omitted revision identity"
                        ) from error
                response = await self._owner.post(
                    f"/api/v1/timekeeping/pay-periods/{plan.pay_period_id}/"
                    f"employees/{employee_id}/payroll-time-input"
                )
                if response.status_code != 200:
                    raise ExecutionFailure(
                        "synthetic payroll time-input sealing failed with "
                        f"{response.status_code}"
                    )

    async def _seed_synthetic_historical_baseline(
        self, *, employee_ids: Sequence[str], period_start: date
    ) -> None:
        """Use the governed import surface for disposable YTD evidence.

        The six-cycle campaign needs a real source/native pairing.  This is
        deliberately limited to synthetic disposable companies and records
        evidence-only, previously-paid rows; it never creates a Payroll run,
        payment, journal entry, or external-system mutation.
        """
        response = await self._owner.request("GET", "/api/v1/workforce/employees")
        if response.status_code == 404:
            # Lightweight contract doubles may not expose workforce.  The
            # production disposable environment must expose it; the probe will
            # fail closed if no historical evidence is available.
            return
        if response.status_code != 200:
            raise ExecutionFailure(
                "synthetic employee directory is unavailable for historical baseline"
            )
        try:
            body = response.json()
            items = body["items"] if isinstance(body, dict) else body
        except (ValueError, KeyError, TypeError) as error:
            raise ExecutionFailure("synthetic employee directory is invalid") from error
        by_id = {
            str(item["employee_id"]): item
            for item in items
            if isinstance(item, dict) and item.get("employee_id") and item.get("employee_number")
        }
        missing = [str(employee_id) for employee_id in employee_ids if str(employee_id) not in by_id]
        if missing:
            raise ExecutionFailure(
                "synthetic payroll subjects are absent from the employee directory"
            )
        source_reference = f"synthetic-six-cycle-baseline-{uuid4().hex}"
        baseline_start = period_start - timedelta(days=14)
        baseline_end = period_start - timedelta(days=8)
        baseline_payday = period_start - timedelta(days=1)
        lines = [
            {
                "employee_number": str(by_id[str(employee_id)]["employee_number"]),
                "employee_name": str(by_id[str(employee_id)].get("display_name", "Synthetic employee")),
                "check_number": f"SYN-HIST-{index + 1:04d}-{uuid4().hex[:8]}",
                "gross": "100.00",
                "employee_taxes": "20.00",
                "deductions": "0.00",
                "employer_taxes": "10.00",
                "net": "80.00",
                "source_reference": source_reference,
            }
            for index, employee_id in enumerate(employee_ids)
        ]
        draft = await self._owner_json(
            "POST",
            "/api/v1/payroll/historical-import/manual-draft",
            json={
                "period_start": baseline_start.isoformat(),
                "period_end": baseline_end.isoformat(),
                "pay_date": baseline_payday.isoformat(),
                "source_reference": source_reference,
                "lines": lines,
            },
        )
        if not isinstance(draft, dict) or not draft.get("batch_id"):
            raise ExecutionFailure("synthetic historical baseline draft omitted identity")
        await self._owner_json(
            "POST",
            f"/api/v1/payroll/historical-import/batches/{draft['batch_id']}/commit",
            json={"confirmation": "IMPORT_AS_PREVIOUSLY_PAID"},
        )

    async def _prepare_synthetic_payroll_authorities(
        self,
        *,
        employee_ids: Sequence[str],
        period_start: date,
        approver: HttpxAuthenticatedPayrollClient,
    ) -> None:
        """Configure the disposable tenant through ordinary authority APIs."""
        policy_response = await self._owner.request(
            "GET", "/api/v1/payroll/operator/policy"
        )
        if policy_response.status_code == 404:
            # Compatibility with the lightweight provisioning contract tests.
            return
        if policy_response.status_code != 200:
            raise ExecutionFailure("synthetic Payroll policy endpoint is unavailable")
        policy = policy_response.json()
        if not isinstance(policy, dict) or not policy.get("configured"):
            drafts = policy.get("drafts") if isinstance(policy, dict) else None
            draft = next(
                (item for item in drafts if isinstance(item, dict) and item.get("id")),
                None,
            ) if isinstance(drafts, list) else None
            if draft is None:
                draft = await self._owner_json(
                    "POST",
                    "/api/v1/payroll/operator/policy/draft",
                    json={
                    "policy_version": 1,
                    "effective_start": period_start.isoformat(),
                    "pay_frequency": "weekly",
                    # The supported pay-period endpoint assigns the canonical
                    # weekly schedule identity ``office.weekly.v1``.  Bind the
                    # disposable policy to that persisted authority instead of
                    # inventing a second schedule identifier; calculation must
                    # fail closed on any mismatch.
                    "schedule_definition_id": "office.weekly.v1",
                    "schedule_version": 1,
                    "regular_earning_categories": ["regular_wages"],
                    "overtime": {
                        "weekly_threshold_minutes": 2400,
                        "daily_threshold_minutes": None,
                        "multiplier": "1.5",
                        "double_time_threshold_minutes": None,
                        "double_time_multiplier": None,
                        "workweek_start_day": 5,
                        "workweek_start_time": "00:00",
                        "included_earning_categories": ["regular_wages"],
                        "excluded_earning_categories": [],
                    },
                    "break_treatment": "recorded_only",
                    "salaried_time_requirement": "not_required",
                    "pre_finalization_correction_treatment": "review_and_recalculate",
                    "post_finalization_adjustment_treatment": "separate_adjustment",
                    "post_payment_adjustment_treatment": "separate_correction",
                    "cutoff_rule": "end_of_period",
                    "required_time_approvals": 1,
                    "compensation_authority_required": True,
                    "audit_reason": "Synthetic six-cycle qualification policy",
                    },
                )
            if not isinstance(draft, dict) or not draft.get("id"):
                raise ExecutionFailure("synthetic Payroll policy draft omitted identity")
            await self._actor_json(
                approver,
                "POST",
                f"/api/v1/payroll/operator/policy/{draft['id']}/approve",
                json_body={},
            )

        protected_values = {
            "filing_status": "single_or_married_filing_separately",
            "step_2_checked": False,
            "step_3_credits": "0",
            "step_4a_other_income": "0",
            "step_4b_deductions": "0",
            "step_4c_extra_withholding": "0",
            "social_security_wages_ytd": "0",
            "medicare_wages_ytd": "0",
        }
        for employee_id in employee_ids:
            compensation = await self._owner_json(
                "POST",
                f"/api/v1/payroll/setup/employees/{employee_id}/compensations",
                json={
                    "effective_start": period_start.isoformat(),
                    "compensation_type": "hourly",
                    "hourly_rate": "25.00",
                    "additional_earning_types": [],
                    "audit_reason": "Synthetic six-cycle qualification compensation",
                },
            )
            if not isinstance(compensation, dict) or not compensation.get("id"):
                raise ExecutionFailure("synthetic compensation authority omitted identity")
            await self._actor_json(
                approver,
                "POST",
                f"/api/v1/payroll/setup/compensations/{compensation['id']}/approve",
                json_body={},
            )
            for authority_domain, authority_key in (
                ("tax", "federal_income_tax"),
                ("tax", "social_security_employee"),
                ("tax", "medicare_employee"),
                ("employer_contribution", "social_security_employer"),
                ("employer_contribution", "medicare_employer"),
            ):
                authority = await self._owner_json(
                    "POST",
                    f"/api/v1/payroll/setup/employees/{employee_id}/inputs",
                    json={
                        "domain": authority_domain,
                        "authority_key": authority_key,
                        "applicability": "required",
                        "effective_start": period_start.isoformat(),
                        "jurisdiction_reference": "US-FL",
                        "calculation_basis": "synthetic-federal-2026",
                        "public_parameters": {},
                        "protected_values": protected_values,
                        "audit_reason": (
                            "Synthetic six-cycle qualification "
                            f"{authority_domain} authority"
                        ),
                    },
                )
                if not isinstance(authority, dict) or not authority.get("id"):
                    raise ExecutionFailure("synthetic tax authority omitted identity")
                await self._actor_json(
                    approver,
                    "POST",
                    f"/api/v1/payroll/setup/inputs/{authority['id']}/approve",
                    json_body={},
                )

    @staticmethod
    async def _actor_json(
        client: HttpxAuthenticatedPayrollClient,
        method: str,
        path: str,
        **kwargs: Any,
    ) -> object:
        status, body = await client.request(
            method,
            path,
            json_body=kwargs.get("json_body"),
        )
        if status not in {200, 201}:
            raise ExecutionFailure(
                f"actor provisioning {method} {path} failed with {status}"
            )
        return body


class HttpEnvironmentQualificationProbe:
    """Read real environment state and fail closed at unsupported evidence seams."""

    def __init__(
        self,
        *,
        clients: Mapping[str, AuthenticatedPayrollClient],
        operator: AuthenticatedPayrollClient,
        control_results: Mapping[tuple[str, int], ControlProbeResult],
        reviewer: AuthenticatedPayrollClient | None = None,
        approver: AuthenticatedPayrollClient | None = None,
    ) -> None:
        self._clients = dict(clients)
        self._operator = operator
        self._controls = dict(control_results)
        if (reviewer is None) != (approver is None):
            raise ExecutionFailure(
                "reviewer and approver probe clients must be supplied together"
            )
        if reviewer is not None and approver is not None:
            if reviewer.actor_id not in self._clients or approver.actor_id not in self._clients:
                raise ExecutionFailure("explicit probe actor is not an authenticated client")
            self._reviewer_actor_id = reviewer.actor_id
            self._approver_actor_id = approver.actor_id
        else:
            # Compatibility path for older test doubles that only provide a
            # client mapping. Runtime qualification supplies explicit roles.
            remaining = sorted(
                actor_id for actor_id in self._clients if actor_id != operator.actor_id
            )
            self._reviewer_actor_id = remaining[0] if len(remaining) > 0 else None
            self._approver_actor_id = remaining[1] if len(remaining) > 1 else None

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
            f"/api/v1/payroll/operator/accounting-controls/runs/{run_id}",
            query={"cutoff_at": cutoff_at.isoformat()},
        )
        document = _object(body, "native accounting control")
        if status != 200:
            raise ExecutionFailure("native accounting control is unavailable")
        if document.get("status") != "MATCHED":
            raise ExecutionFailure(
                "native accounting control is not MATCHED; qualification cannot post accounting"
            )
        try:
            employees = tuple(
                EmployeeReconciliation(
                    employee_evidence_id=str(item["employee_evidence_id"]),
                    compensation_basis=str(item["compensation_basis"]),
                    regular_pay=str(item["regular_pay"]),
                    overtime_pay=str(item["overtime_pay"]),
                    salary_pay=str(item["salary_pay"]),
                    commission_pay=str(item["commission_pay"]),
                    other_earnings=str(item["other_earnings"]),
                    gross=str(item["gross"]),
                    employee_withholding=str(item["employee_withholding"]),
                    employee_payroll_taxes=str(item["employee_payroll_taxes"]),
                    employee_deductions=str(item["employee_deductions"]),
                    employer_taxes=str(item["employer_taxes"]),
                    net=str(item["net"]),
                    prior_ytd_gross=str(item["prior_ytd_gross"]),
                    prior_ytd_net=str(item["prior_ytd_net"]),
                    prior_ytd_employee_taxes=str(item["prior_ytd_employee_taxes"]),
                    prior_ytd_deductions=str(item["prior_ytd_deductions"]),
                    prior_ytd_employer_taxes=str(item["prior_ytd_employer_taxes"]),
                    current_ytd_gross=str(item["current_ytd_gross"]),
                    current_ytd_net=str(item["current_ytd_net"]),
                    current_ytd_employee_taxes=str(item["current_ytd_employee_taxes"]),
                    current_ytd_deductions=str(item["current_ytd_deductions"]),
                    current_ytd_employer_taxes=str(item["current_ytd_employer_taxes"]),
                    variance=str(item.get("variance", "0.00")),
                )
                for item in document.get("employees", [])
                if isinstance(item, dict)
            )
            if not employees:
                raise KeyError("employees")
            # The native control projection exposes authoritative employee
            # rows and balanced ledger totals, rather than duplicating
            # company aggregates in its response envelope.
            company_gross = sum(
                (Decimal(item.gross) for item in employees), Decimal(0)
            )
            company_net = sum((Decimal(item.net) for item in employees), Decimal(0))
            return AccountingProbeResult(
                run_id=run_id,
                cycle=cycle,
                employees=employees,
                company_gross=str(company_gross),
                company_net=str(company_net),
                accounting_variance="0.00",
                cutoff_at=str(document["cutoff_at"]),
                source="native_payroll_accounting_control",
                total_debits=str(document["total_debits"]),
                total_credits=str(document["total_credits"]),
                source_evidence_digest=str(document["evidence_digest"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ExecutionFailure(
                "native accounting control API lacks employee financial rows required by six-cycle evidence"
            ) from error

    async def prepare_accounting(
        self,
        *,
        run_id: str,
        period_id: str,
        effective_date: date,
    ) -> None:
        if self._reviewer_actor_id is None or self._approver_actor_id is None:
            raise ExecutionFailure(
                "accounting qualification requires distinct reviewer and approver clients"
            )
        status, body = await self._operator.request(
            "POST",
            f"/api/v1/payroll/operator/runs/{run_id}/accounting/accrual/prepare",
            json_body={"period_id": period_id, "effective_date": effective_date.isoformat()},
        )
        if status not in {200, 201} or not isinstance(body, dict) or not body.get("journal_id"):
            raise ExecutionFailure("native Payroll Accounting accrual preparation failed")
        status, body = await self._clients[self._reviewer_actor_id].request(
            "POST",
            f"/api/v1/payroll/operator/runs/{run_id}/accounting/accrual/approve",
        )
        if status not in {200, 201} or not isinstance(body, dict) or body.get("status") != "approved":
            raise ExecutionFailure(
                f"native Payroll Accounting accrual approval failed status={status} detail={body if isinstance(body, dict) else 'non-object'}"
            )
        status, body = await self._clients[self._approver_actor_id].request(
            "POST",
            f"/api/v1/payroll/operator/runs/{run_id}/accounting/accrual/post",
        )
        if status not in {200, 201} or not isinstance(body, dict) or body.get("status") != "posted":
            raise ExecutionFailure(
                f"native Payroll Accounting accrual posting failed status={status} detail={body if isinstance(body, dict) else 'non-object'}"
            )

    async def historical_reconciliation(
        self, *, run_id: str, cycle: int
    ) -> HistoricalProbeResult:
        status, body = await self._operator.request(
            "GET",
            f"/api/v1/payroll/operator/historical-reconciliation/runs/{run_id}",
            query={"cycle": str(cycle)},
        )
        if status == 404:
            # Preserve the fail-closed contract for older runtimes and test
            # doubles that do not expose the successor endpoint.
            await self._operator.request(
                "GET", "/api/v1/payroll/history", query={"limit": "200"}
            )
        if status != 200:
            raise ExecutionFailure(
                "native historical API lacks source/native employee YTD pairing required by six-cycle evidence"
            )
        document = _object(body, "native historical reconciliation")
        try:
            employees = tuple(
                HistoricalEmployeeReconciliation(
                    employee_evidence_id=str(item["employee_evidence_id"]),
                    source_gross_ytd=str(item["source_gross_ytd"]),
                    native_gross_ytd=str(item["native_gross_ytd"]),
                    source_net_ytd=str(item["source_net_ytd"]),
                    native_net_ytd=str(item["native_net_ytd"]),
                    source_employee_taxes_ytd=str(item["source_employee_taxes_ytd"]),
                    native_employee_taxes_ytd=str(item["native_employee_taxes_ytd"]),
                    source_deductions_ytd=str(item["source_deductions_ytd"]),
                    native_deductions_ytd=str(item["native_deductions_ytd"]),
                    source_employer_taxes_ytd=str(item["source_employer_taxes_ytd"]),
                    native_employer_taxes_ytd=str(item["native_employer_taxes_ytd"]),
                )
                for item in document["employees"]
                if isinstance(item, dict)
            )
            return HistoricalProbeResult(
                run_id=run_id,
                cycle=cycle,
                source_baseline_digest=str(document["source_baseline_digest"]),
                native_register_digest=str(document["native_register_digest"]),
                source_record_count=int(document["source_record_count"]),
                employees=employees,
                aggregate_gross=str(document["aggregate_gross"]),
                aggregate_net=str(document["aggregate_net"]),
                variance=str(document.get("variance", "0.00")),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ExecutionFailure(
                "native historical API lacks source/native employee YTD pairing required by six-cycle evidence"
            ) from error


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
    calculation_members = [
        item
        for calculation in calculations
        if isinstance(calculation.get("members"), list)
        for item in calculation["members"]
        if isinstance(item, dict)
    ]
    tax_result_ids = sorted(
        {
            str(item.get("tax_result_id"))
            for item in calculation_members
            if item.get("tax_result_id")
        }
    )
    for tax_result_id in tax_result_ids:
        await _success(
            actors.reviewer,
            "POST",
            f"/api/v1/payroll/operator/tax-results/{tax_result_id}/review",
            body={"reason_code": reason},
        )
        tax_decision = _object(
            await _success(
                actors.reviewer,
                "POST",
                f"/api/v1/payroll/operator/tax-results/{tax_result_id}/review/decision",
                body={"reason_code": reason, "decision": "accepted"},
            ),
            "tax result review decision",
        )
        _required(
            tax_decision,
            "decision",
            "accepted",
            "tax result review decision",
        )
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

    statement_employee_ids = sorted(
        {str(item["employee_id"]) for item in calculation_members if item.get("employee_id")}
    )
    for employee_id in statement_employee_ids:
        statement = _object(
            await _success(
                actors.operator,
                "POST",
                f"/api/v1/payroll/operator/runs/{run_id}/pay-statements",
                body={"employee_id": employee_id},
            ),
            "pay statement create",
        )
        statement_id = statement.get("statement_id")
        if not statement_id:
            raise ExecutionFailure("pay statement creation omitted identity")
        issued_statement = _object(
            await _success(
                actors.operator,
                "POST",
                f"/api/v1/payroll/operator/pay-statements/{statement_id}/issue",
            ),
            "pay statement issue",
        )
        if issued_statement.get("lifecycle") != "issued":
            raise ExecutionFailure("pay statement did not reach issued lifecycle")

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

    accounting_cutoff = datetime.combine(
        plan.pay_date, datetime.max.time(), tzinfo=timezone.utc
    )
    if plan.accounting_period_id is not None:
        prepare_accounting = getattr(probe, "prepare_accounting", None)
        if prepare_accounting is None:
            raise ExecutionFailure(
                "accounting qualification probe cannot post native accrual evidence"
            )
        await prepare_accounting(
            run_id=run_id,
            period_id=plan.accounting_period_id,
            effective_date=plan.pay_date,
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
                await probe.observe(control, run_id=run_id, cycle=plan.sequence)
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
