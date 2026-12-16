"""Fail-closed contract for the native Payroll six-cycle qualification.

This module seals evidence produced by the disposable API and rendered-browser
campaign.  It does not create employees, execute payments, post accounting, or
accept credentials.  A receipt is qualified only when all six consecutive
synthetic cycles bind to one exact serving SHA and satisfy every control gate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path
from typing import Any, Final
from uuid import UUID

SCHEMA: Final = "twelvehats.payroll-six-cycle-evidence/v1"
QUALIFIED_SCHEMA: Final = "twelvehats.payroll-six-cycle-qualification/v1"
SHA_RE: Final = re.compile(r"^[0-9a-f]{40}$")
DIGEST_RE: Final = re.compile(r"^[0-9a-f]{64}$")
REQUIRED_STAGES: Final = (
    "assemble",
    "calculate",
    "review",
    "approve",
    "close",
    "paper_check",
    "pay_statement",
    "accounting_close",
    "historical_reconciliation",
)
REQUIRED_CONTROLS: Final = (
    "idempotent_replay",
    "concurrency",
    "tenant_isolation",
    "permission_negative",
    "restart_persistence",
    "authenticated_browser",
)
SECRET_KEY_PARTS: Final = (
    "password",
    "secret",
    "token",
    "authorization",
    "cookie",
    "session",
    "credential",
)


class QualificationFailure(ValueError):
    """Evidence is incomplete, unsafe, or internally inconsistent."""


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _object(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise QualificationFailure(f"{label} must be an object")
    return value


def _nonempty(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise QualificationFailure(f"{label} must be a non-empty string")
    return value


def _identity(value: object, label: str) -> str:
    """Normalize UUID identities and bounded synthetic reviewer identifiers."""

    raw = _nonempty(value, label).strip()
    if not raw:
        raise QualificationFailure(f"{label} is missing")
    try:
        return str(UUID(raw))
    except ValueError:
        return raw.casefold()


def _decimal(value: object, label: str) -> Decimal:
    if not isinstance(value, str):
        raise QualificationFailure(f"{label} must be a decimal string")
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise QualificationFailure(f"{label} is not a decimal") from error
    if not parsed.is_finite():
        raise QualificationFailure(f"{label} must be finite")
    return parsed


def _date(value: object, label: str) -> date:
    try:
        return date.fromisoformat(_nonempty(value, label))
    except ValueError as error:
        raise QualificationFailure(f"{label} must be an ISO date") from error


def _timestamp(value: object, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(_nonempty(value, label).replace("Z", "+00:00"))
    except ValueError as error:
        raise QualificationFailure(f"{label} must be an ISO timestamp") from error
    if parsed.tzinfo is None:
        raise QualificationFailure(f"{label} must include a timezone")
    return parsed


def _reject_secrets(value: object, path: str = "evidence") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).lower().replace("-", "_")
            if any(part in normalized for part in SECRET_KEY_PARTS):
                raise QualificationFailure(
                    f"secret-bearing field is forbidden: {path}.{key}"
                )
            _reject_secrets(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_secrets(child, f"{path}[{index}]")


def _require_pass(value: object, label: str, *, ordinal: int | None = None) -> datetime:
    evidence = _object(value, label)
    if evidence.get("status") != "PASS":
        raise QualificationFailure(f"{label} did not PASS")
    if ordinal is not None and evidence.get("ordinal") != ordinal:
        raise QualificationFailure(f"{label} has an invalid lifecycle ordinal")
    observed_at = _timestamp(evidence.get("observed_at"), f"{label} observed_at")
    observation = _object(evidence.get("evidence"), f"{label} evidence")
    if not observation:
        raise QualificationFailure(f"{label} evidence cannot be empty")
    evidence_digest = evidence.get("evidence_digest")
    if evidence_digest != _digest(observation):
        raise QualificationFailure(
            f"{label} evidence digest does not match observation"
        )
    return observed_at


def _validate_control(
    value: object,
    *,
    control: str,
    run_id: str,
    cycle: int,
    candidate_sha: str,
) -> tuple[datetime, dict[str, Any]]:
    observed_at = _require_pass(value, f"cycle {cycle} control {control}")
    outer = _object(value, f"cycle {cycle} control {control}")
    observation = _object(
        outer.get("evidence"), f"cycle {cycle} control {control} evidence"
    )
    if (
        observation.get("control") != control
        or _identity(observation.get("run_id"), "control run identity") != run_id
        or observation.get("cycle") != cycle
    ):
        raise QualificationFailure(f"cycle {cycle} {control} identity does not tie")
    control_digest = observation.get("evidence_digest")
    if not isinstance(control_digest, str) or not DIGEST_RE.fullmatch(control_digest):
        raise QualificationFailure(f"cycle {cycle} {control} digest is invalid")
    denial = control in {"tenant_isolation", "permission_negative"}
    if denial:
        if (
            observation.get("result") != "DENIED"
            or observation.get("status_code") not in {403, 404}
            or observation.get("serving_sha") is not None
        ):
            raise QualificationFailure(f"cycle {cycle} {control} did not prove denial")
    elif (
        observation.get("result") != "VERIFIED"
        or observation.get("status_code") is not None
    ):
        raise QualificationFailure(f"cycle {cycle} {control} did not verify")
    details = _object(observation.get("details"), f"cycle {cycle} {control} details")
    if denial:
        if (
            _identity(details.get("run_id"), "denial run identity") != run_id
            or details.get("cycle") != cycle
            or details.get("status_code") != observation.get("status_code")
        ):
            raise QualificationFailure(
                f"cycle {cycle} {control} denial evidence does not tie"
            )
    elif control == "authenticated_browser":
        artifact_count = details.get("artifact_count")
        artifacts = details.get("artifacts")
        if (
            observation.get("serving_sha") != candidate_sha
            or details.get("authenticated") is not True
            or details.get("authenticated_api") is not True
            or details.get("rendered") is not True
            or _identity(details.get("run_id"), "browser run identity") != run_id
            or details.get("cycle") != cycle
            or details.get("serving_sha") != candidate_sha
            or details.get("rendered_path") != "/payroll"
            or not isinstance(details.get("company_id"), str)
            or not str(details.get("company_id")).strip()
            or not isinstance(artifact_count, int)
            or isinstance(artifact_count, bool)
            or artifact_count <= 0
            or not isinstance(artifacts, list)
            or len(artifacts) != artifact_count
        ):
            raise QualificationFailure(
                f"cycle {cycle} browser evidence is not exact and authenticated"
            )
        for field in ("artifact_digest",):
            item = details.get(field)
            if not isinstance(item, str) or not DIGEST_RE.fullmatch(item):
                raise QualificationFailure(
                    f"cycle {cycle} browser artifact evidence is invalid"
                )
        if details.get("artifact_digest") != _digest(artifacts):
            raise QualificationFailure(
                f"cycle {cycle} browser artifact manifest digest conflicts"
            )
        for artifact in artifacts:
            item = _object(artifact, f"cycle {cycle} browser artifact")
            name = item.get("name")
            size = item.get("bytes")
            artifact_digest = item.get("sha256")
            if (
                not isinstance(name, str)
                or re.fullmatch(r"[A-Za-z0-9._-]+", name) is None
                or not isinstance(size, int)
                or isinstance(size, bool)
                or size <= 0
                or not isinstance(artifact_digest, str)
                or not DIGEST_RE.fullmatch(artifact_digest)
            ):
                raise QualificationFailure(
                    f"cycle {cycle} browser artifact metadata is invalid"
                )
        for field in ("paper_checks_rendered", "pay_statements_rendered"):
            item = details.get(field)
            if not isinstance(item, int) or isinstance(item, bool) or item <= 0:
                raise QualificationFailure(
                    f"cycle {cycle} browser payment-document evidence is incomplete"
                )
    elif control == "restart_persistence":
        before = details.get("before_restart_digest")
        after = details.get("after_restart_digest")
        if (
            details.get("persisted") is not True
            or _identity(details.get("run_id"), "restart run identity") != run_id
            or details.get("cycle") != cycle
            or before != after
            or not isinstance(before, str)
            or not DIGEST_RE.fullmatch(before)
        ):
            raise QualificationFailure(
                f"cycle {cycle} restart persistence did not verify"
            )
    elif control in {"idempotent_replay", "concurrency"}:
        if (
            _identity(details.get("run_id"), "replay run identity") != run_id
            or details.get("cycle") != cycle
            or details.get("replay_states") != [False, True]
        ):
            raise QualificationFailure(
                f"cycle {cycle} replay/concurrency detail does not tie"
            )
        for field in ("run_digest", "idempotency_key_digest"):
            item = details.get(field)
            if not isinstance(item, str) or not DIGEST_RE.fullmatch(item):
                raise QualificationFailure(
                    f"cycle {cycle} replay/concurrency digest is invalid"
                )
    elif details:
        raise QualificationFailure(f"cycle {cycle} {control} has unsupported details")
    return observed_at, observation


def _validate_cycle(cycle: object, *, index: int, candidate_sha: str) -> dict[str, Any]:
    value = _object(cycle, f"cycles[{index - 1}]")
    if value.get("sequence") != index:
        raise QualificationFailure("cycles must be consecutive and ordered 1 through 6")
    if value.get("serving_sha") != candidate_sha:
        raise QualificationFailure(
            f"cycle {index} serving SHA does not match candidate"
        )
    if value.get("fixture") != "SYNTHETIC_DISPOSABLE_PAYROLL":
        raise QualificationFailure(
            f"cycle {index} is not explicitly synthetic/disposable"
        )

    run_id = _identity(value.get("run_id"), f"cycle {index} run_id")
    reviewer_id = _identity(value.get("reviewer_actor_id"), f"cycle {index} reviewer")
    approver_id = _identity(value.get("approver_actor_id"), f"cycle {index} approver")
    if reviewer_id == approver_id:
        raise QualificationFailure(
            f"cycle {index} reviewer and approver are not distinct"
        )

    period = _object(value.get("pay_period"), f"cycle {index} pay_period")
    period_start = _date(period.get("start"), f"cycle {index} period start")
    period_end = _date(period.get("end"), f"cycle {index} period end")
    pay_date = _date(period.get("pay_date"), f"cycle {index} pay date")
    if period_end < period_start or (period_end - period_start).days != 6:
        raise QualificationFailure(f"cycle {index} must bind a seven-day pay period")
    if pay_date <= period_end:
        raise QualificationFailure(f"cycle {index} pay date must follow its pay period")

    stages = _object(value.get("stages"), f"cycle {index} stages")
    stage_times = [
        _require_pass(
            stages.get(stage), f"cycle {index} stage {stage}", ordinal=ordinal
        )
        for ordinal, stage in enumerate(REQUIRED_STAGES, start=1)
    ]
    if stage_times != sorted(stage_times):
        raise QualificationFailure(
            f"cycle {index} lifecycle timestamps are out of order"
        )

    controls = _object(value.get("controls"), f"cycle {index} controls")
    control_results = {
        control: _validate_control(
            controls.get(control),
            control=control,
            run_id=run_id,
            cycle=index,
            candidate_sha=candidate_sha,
        )
        for control in REQUIRED_CONTROLS
    }
    control_times = [item[0] for item in control_results.values()]
    if (
        control_results["idempotent_replay"][1]["evidence_digest"]
        != control_results["concurrency"][1]["evidence_digest"]
    ):
        raise QualificationFailure(
            f"cycle {index} replay and concurrency evidence do not tie"
        )
    calculate_evidence = _object(
        _object(stages["calculate"], f"cycle {index} calculate stage").get("evidence"),
        f"cycle {index} calculate evidence",
    )
    for control in ("idempotent_replay", "concurrency"):
        detail = _object(
            control_results[control][1].get("details"),
            f"cycle {index} {control} details",
        )
        if (
            detail.get("run_digest") != calculate_evidence.get("run_digest")
            or detail.get("replay_states") != calculate_evidence.get("replay_states")
        ):
            raise QualificationFailure(
                f"cycle {index} replay/concurrency does not bind calculated run"
            )

    reconciliation = _object(
        value.get("reconciliation"), f"cycle {index} reconciliation"
    )
    employees = reconciliation.get("employees")
    if not isinstance(employees, list) or not employees:
        raise QualificationFailure(f"cycle {index} has no employee reconciliation")
    employee_gross = Decimal(0)
    employee_net = Decimal(0)
    employee_taxes = Decimal(0)
    employee_deductions = Decimal(0)
    employer_taxes = Decimal(0)
    employee_ids: set[str] = set()
    employee_net_by_id: dict[str, Decimal] = {}
    compensation_bases: set[str] = set()
    employee_ytd: dict[str, dict[str, str]] = {}
    for employee_index, employee in enumerate(employees):
        item = _object(employee, f"cycle {index} employee {employee_index}")
        employee_id = _identity(
            item.get("employee_evidence_id"), "employee_evidence_id"
        )
        if employee_id in employee_ids:
            raise QualificationFailure(f"cycle {index} has duplicate employee evidence")
        employee_ids.add(employee_id)
        compensation_basis = _nonempty(
            item.get("compensation_basis"), "employee compensation basis"
        )
        if compensation_basis not in {"hourly", "salaried", "commission", "mixed"}:
            raise QualificationFailure(
                f"cycle {index} has unsupported compensation basis"
            )
        compensation_bases.add(compensation_basis)
        earning_components = {
            field: _decimal(item.get(field), f"employee {field}")
            for field in (
                "regular_pay",
                "overtime_pay",
                "salary_pay",
                "commission_pay",
                "other_earnings",
            )
        }
        earnings = sum(earning_components.values(), Decimal(0))
        gross = _decimal(item.get("gross"), "employee gross")
        net = _decimal(item.get("net"), "employee net")
        withholding = _decimal(
            item.get("employee_withholding"), "employee withholding"
        )
        payroll_taxes = _decimal(
            item.get("employee_payroll_taxes"), "employee payroll taxes"
        )
        deductions = _decimal(item.get("employee_deductions"), "employee deductions")
        employer_tax = _decimal(item.get("employer_taxes"), "employer taxes")
        if gross < 0 or net < 0:
            raise QualificationFailure(f"cycle {index} has negative monetary totals")
        if min(withholding, payroll_taxes, deductions, employer_tax) < 0:
            raise QualificationFailure(f"cycle {index} has negative payroll components")
        if earnings != gross:
            raise QualificationFailure(f"cycle {index} earnings do not tie to gross")
        if compensation_basis == "hourly" and (
            earning_components["regular_pay"] <= 0
            or earning_components["overtime_pay"] <= 0
            or earning_components["salary_pay"] != 0
        ):
            raise QualificationFailure(
                f"cycle {index} hourly/overtime evidence is incomplete"
            )
        if compensation_basis == "salaried" and (
            earning_components["salary_pay"] <= 0
            or earning_components["regular_pay"] != 0
        ):
            raise QualificationFailure(f"cycle {index} salary evidence is incomplete")
        if compensation_basis == "commission" and (
            earning_components["commission_pay"] <= 0
            or earnings != earning_components["commission_pay"]
        ):
            raise QualificationFailure(
                f"cycle {index} commission evidence is incomplete"
            )
        if compensation_basis == "mixed" and sum(
            value > 0 for value in earning_components.values()
        ) < 2:
            raise QualificationFailure(
                f"cycle {index} mixed compensation evidence is incomplete"
            )
        if gross - withholding - payroll_taxes - deductions != net:
            raise QualificationFailure(f"cycle {index} gross-to-net does not tie")
        movements = {
            "gross": gross,
            "net": net,
            "employee_taxes": withholding + payroll_taxes,
            "deductions": deductions,
            "employer_taxes": employer_tax,
        }
        for field, movement in movements.items():
            prior = _decimal(item.get(f"prior_ytd_{field}"), f"prior YTD {field}")
            current = _decimal(
                item.get(f"current_ytd_{field}"), f"current YTD {field}"
            )
            if prior < 0 or current - prior != movement:
                raise QualificationFailure(
                    f"cycle {index} employee YTD movement does not tie"
                )
        employee_ytd[employee_id] = {
            **{
                f"prior_{field}": str(
                    _decimal(item.get(f"prior_ytd_{field}"), f"prior YTD {field}")
                )
                for field in movements
            },
            **{
                f"current_{field}": str(
                    _decimal(item.get(f"current_ytd_{field}"), f"current YTD {field}")
                )
                for field in movements
            },
        }
        employee_net_by_id[employee_id] = net
        employee_gross += gross
        employee_net += net
        employee_taxes += withholding + payroll_taxes
        employee_deductions += deductions
        employer_taxes += employer_tax
        if _decimal(item.get("variance"), "employee variance") != 0:
            raise QualificationFailure(f"cycle {index} has employee variance")

    company_gross = _decimal(reconciliation.get("company_gross"), "company gross")
    company_net = _decimal(reconciliation.get("company_net"), "company net")
    accounting_variance = _decimal(
        reconciliation.get("accounting_variance"), "accounting variance"
    )
    if company_gross < 0 or company_net < 0:
        raise QualificationFailure(f"cycle {index} has negative monetary totals")
    if employee_gross != company_gross or employee_net != company_net:
        raise QualificationFailure(f"cycle {index} employee/company totals do not tie")
    if accounting_variance != 0:
        raise QualificationFailure(f"cycle {index} has unexplained accounting variance")

    paper_check_stage = _object(
        stages["paper_check"], f"cycle {index} paper-check stage"
    )
    paper_check_evidence = _object(
        paper_check_stage.get("evidence"), f"cycle {index} paper-check evidence"
    )
    if paper_check_evidence.get("money_movement") != "not_performed":
        raise QualificationFailure(f"cycle {index} paper checks moved money")
    checks = paper_check_evidence.get("checks")
    if not isinstance(checks, list) or len(checks) != len(employee_net_by_id):
        raise QualificationFailure(f"cycle {index} paper-check population is incomplete")
    check_ids: set[str] = set()
    check_employee_ids: set[str] = set()
    for check_value in checks:
        check = _object(check_value, "paper-check evidence")
        check_id = _nonempty(check.get("check_id"), "paper-check identity")
        employee_id = _identity(
            check.get("employee_id"), "paper-check employee identity"
        )
        if check_id in check_ids or employee_id in check_employee_ids:
            raise QualificationFailure(f"cycle {index} has duplicate paper checks")
        if employee_id not in employee_net_by_id or _decimal(
            check.get("amount"), "paper-check amount"
        ) != employee_net_by_id[employee_id]:
            raise QualificationFailure(
                f"cycle {index} paper-check amount does not tie to employee net"
            )
        check_ids.add(check_id)
        check_employee_ids.add(employee_id)
    if check_employee_ids != set(employee_net_by_id):
        raise QualificationFailure(f"cycle {index} paper-check population is incomplete")

    statement_stage = _object(
        stages["pay_statement"], f"cycle {index} pay-statement stage"
    )
    statement_evidence = _object(
        statement_stage.get("evidence"), f"cycle {index} pay-statement evidence"
    )
    statements = statement_evidence.get("statements")
    if not isinstance(statements, list) or len(statements) != len(employee_net_by_id):
        raise QualificationFailure(f"cycle {index} pay-statement population is incomplete")
    statement_ids: set[str] = set()
    statement_employee_ids: set[str] = set()
    for statement_value in statements:
        statement = _object(statement_value, "pay-statement evidence")
        statement_id = _nonempty(statement.get("id"), "pay-statement identity")
        employee_id = _identity(
            statement.get("employee_id"), "pay-statement employee identity"
        )
        digest = _nonempty(statement.get("digest"), "pay-statement digest")
        if not DIGEST_RE.fullmatch(digest):
            raise QualificationFailure(f"cycle {index} pay-statement digest is invalid")
        if statement_id in statement_ids or employee_id in statement_employee_ids:
            raise QualificationFailure(f"cycle {index} has duplicate pay statements")
        statement_ids.add(statement_id)
        statement_employee_ids.add(employee_id)
    if statement_employee_ids != set(employee_net_by_id):
        raise QualificationFailure(f"cycle {index} pay-statement population is incomplete")
    browser_details = _object(
        control_results["authenticated_browser"][1].get("details"),
        f"cycle {index} browser details",
    )
    if (
        browser_details.get("paper_checks_rendered") != len(checks)
        or browser_details.get("pay_statements_rendered") != len(statements)
    ):
        raise QualificationFailure(
            f"cycle {index} browser payment-document population does not tie"
        )
    for field, expected in (
        ("employee_taxes", employee_taxes),
        ("employee_deductions", employee_deductions),
        ("employer_taxes", employer_taxes),
    ):
        if _decimal(reconciliation.get(field), f"company {field}") != expected:
            raise QualificationFailure(f"cycle {index} company {field} does not tie")

    historical_stage = _object(
        stages["historical_reconciliation"],
        f"cycle {index} historical reconciliation stage",
    )
    historical = _object(
        historical_stage.get("evidence"),
        f"cycle {index} historical reconciliation evidence",
    )
    historical_employees = historical.get("employees")
    if not isinstance(historical_employees, list) or len(historical_employees) != len(
        employee_ytd
    ):
        raise QualificationFailure(
            f"cycle {index} historical employee reconciliation is incomplete"
        )
    source_record_count = historical.get("source_record_count")
    if (
        not isinstance(source_record_count, int)
        or isinstance(source_record_count, bool)
        or source_record_count < len(historical_employees)
    ):
        raise QualificationFailure(
            f"cycle {index} historical source record count is incomplete"
        )
    for digest_field in ("source_baseline_digest", "native_register_digest"):
        digest_value = historical.get(digest_field)
        if not isinstance(digest_value, str) or not DIGEST_RE.fullmatch(digest_value):
            raise QualificationFailure(
                f"cycle {index} historical evidence digest is invalid"
            )
    historical_ids: set[str] = set()
    for historical_row in historical_employees:
        row = _object(historical_row, "historical employee reconciliation")
        employee_id = _identity(
            row.get("employee_evidence_id"), "historical employee evidence id"
        )
        if employee_id in historical_ids or employee_id not in employee_ytd:
            raise QualificationFailure(
                f"cycle {index} historical employee identity does not tie"
            )
        historical_ids.add(employee_id)
        for field in (
            "gross",
            "net",
            "employee_taxes",
            "deductions",
            "employer_taxes",
        ):
            source = _decimal(row.get(f"source_{field}_ytd"), f"source {field} YTD")
            native = _decimal(row.get(f"native_{field}_ytd"), f"native {field} YTD")
            expected = _decimal(
                employee_ytd[employee_id][f"current_{field}"],
                f"current {field} YTD",
            )
            if source != native or native != expected:
                raise QualificationFailure(
                    f"cycle {index} historical employee YTD does not tie"
                )
    if historical_ids != set(employee_ytd):
        raise QualificationFailure(
            f"cycle {index} historical employee population does not tie"
        )
    if _decimal(historical.get("variance"), "historical variance") != 0:
        raise QualificationFailure(
            f"cycle {index} historical reconciliation has variance"
        )

    source_receipt = _object(
        reconciliation.get("accounting_source_receipt"),
        f"cycle {index} accounting source receipt",
    )
    source_digest = source_receipt.get("evidence_digest")
    unsigned_source = {
        key: child for key, child in source_receipt.items() if key != "evidence_digest"
    }
    if source_digest != _digest(unsigned_source):
        raise QualificationFailure(
            f"cycle {index} accounting source receipt digest is invalid"
        )
    source_gross = _decimal(source_receipt.get("payroll_gross"), "source payroll gross")
    source_net = _decimal(source_receipt.get("payroll_net"), "source payroll net")
    source_employee_taxes = _decimal(
        source_receipt.get("employee_taxes"), "source employee taxes"
    )
    source_employee_deductions = _decimal(
        source_receipt.get("employee_deductions"), "source employee deductions"
    )
    source_employer_taxes = _decimal(
        source_receipt.get("employer_taxes"), "source employer taxes"
    )
    source_debits = _decimal(source_receipt.get("total_debits"), "source total debits")
    source_credits = _decimal(
        source_receipt.get("total_credits"), "source total credits"
    )
    if min(
        source_gross,
        source_net,
        source_employee_taxes,
        source_employee_deductions,
        source_employer_taxes,
        source_debits,
        source_credits,
    ) < 0:
        raise QualificationFailure(
            f"cycle {index} accounting receipt has negative totals"
        )
    if source_gross != company_gross or source_net != company_net:
        raise QualificationFailure(f"cycle {index} accounting source totals do not tie")
    if (
        source_employee_taxes != employee_taxes
        or source_employee_deductions != employee_deductions
        or source_employer_taxes != employer_taxes
    ):
        raise QualificationFailure(f"cycle {index} accounting component totals do not tie")
    if (
        source_debits != source_credits
        or source_debits != company_gross + employer_taxes
        or source_credits
        != company_net + employee_taxes + employee_deductions + employer_taxes
        or source_debits - source_credits != accounting_variance
    ):
        raise QualificationFailure(
            f"cycle {index} accounting source receipt is unbalanced"
        )

    cycle_digest = value.get("cycle_digest")
    unsigned = {key: child for key, child in value.items() if key != "cycle_digest"}
    if cycle_digest != _digest(unsigned):
        raise QualificationFailure(f"cycle {index} digest does not match evidence")
    return {
        "sequence": index,
        "run_id": run_id,
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "pay_date": pay_date.isoformat(),
        "cycle_digest": cycle_digest,
        "reviewer_actor_id": reviewer_id,
        "approver_actor_id": approver_id,
        "compensation_bases": sorted(compensation_bases),
        "employee_ytd": employee_ytd,
        "latest_observed_at": max((*stage_times, *control_times)).isoformat(),
    }


def qualify(payload: object, *, expected_sha: str) -> dict[str, Any]:
    """Validate and seal a secret-free exact-SHA six-cycle receipt."""
    if not SHA_RE.fullmatch(expected_sha):
        raise QualificationFailure(
            "expected SHA must be a lowercase 40-character Git SHA"
        )
    evidence = _object(payload, "evidence")
    _reject_secrets(evidence)
    if evidence.get("schema") != SCHEMA:
        raise QualificationFailure("unsupported evidence schema")
    if evidence.get("candidate_sha") != expected_sha:
        raise QualificationFailure(
            "candidate SHA does not match the expected serving SHA"
        )
    cycles = evidence.get("cycles")
    if not isinstance(cycles, list) or len(cycles) != 6:
        raise QualificationFailure("exactly six payroll cycles are required")

    summaries = [
        _validate_cycle(cycle, index=index, candidate_sha=expected_sha)
        for index, cycle in enumerate(cycles, start=1)
    ]
    run_ids = [item["run_id"] for item in summaries]
    if len(set(run_ids)) != 6:
        raise QualificationFailure("each cycle must bind a distinct payroll run")
    for previous, current in pairwise(summaries):
        previous_end = date.fromisoformat(previous["period_end"])
        previous_pay_date = date.fromisoformat(previous["pay_date"])
        current_start = date.fromisoformat(current["period_start"])
        current_pay_date = date.fromisoformat(current["pay_date"])
        if (current_start - previous_end).days != 1:
            raise QualificationFailure("pay periods must be contiguous")
        if (current_pay_date - previous_pay_date).days != 7:
            raise QualificationFailure("pay dates must be consecutive weekly dates")
        if set(previous["employee_ytd"]) != set(current["employee_ytd"]):
            raise QualificationFailure(
                "employee population must remain stable across six-cycle qualification"
            )
        for employee_id, prior_cycle in previous["employee_ytd"].items():
            current_cycle = current["employee_ytd"][employee_id]
            for field in (
                "gross",
                "net",
                "employee_taxes",
                "deductions",
                "employer_taxes",
            ):
                if prior_cycle[f"current_{field}"] != current_cycle[f"prior_{field}"]:
                    raise QualificationFailure(
                        "employee YTD continuity does not tie across cycles"
                    )
    observed_bases = {
        basis for item in summaries for basis in item["compensation_bases"]
    }
    required_bases = {"hourly", "salaried", "commission", "mixed"}
    if observed_bases != required_bases:
        raise QualificationFailure(
            "six-cycle evidence must cover hourly, salaried, commission, and mixed compensation"
        )

    final_review = _object(evidence.get("independent_review"), "independent review")
    reviewer_id = _identity(final_review.get("reviewer_id"), "independent reviewer_id")
    cycle_actor_ids = {
        item[key]
        for item in summaries
        for key in ("reviewer_actor_id", "approver_actor_id")
    }
    if reviewer_id in cycle_actor_ids:
        raise QualificationFailure(
            "independent reviewer participated in a payroll cycle"
        )
    review_observation = _object(
        final_review.get("evidence"), "independent review evidence"
    )
    if review_observation.get("candidate_sha") != expected_sha:
        raise QualificationFailure(
            "independent review is not bound to the candidate SHA"
        )
    if review_observation.get("cycle_digests") != [
        item["cycle_digest"] for item in summaries
    ]:
        raise QualificationFailure(
            "independent review is not bound to all cycle evidence"
        )
    review_time = _require_pass(final_review, "independent review")
    latest_cycle_observation = max(
        datetime.fromisoformat(item["latest_observed_at"]) for item in summaries
    )
    if review_time <= latest_cycle_observation:
        raise QualificationFailure(
            "independent review must occur after all cycle observations"
        )

    receipt: dict[str, Any] = {
        "schema": QUALIFIED_SCHEMA,
        "status": "PASS",
        "candidate_sha": expected_sha,
        "fixture": "SYNTHETIC_DISPOSABLE_PAYROLL",
        "cycle_count": 6,
        "cycles": summaries,
        "independent_review": {
            "reviewer_id": reviewer_id,
            "evidence_digest": final_review["evidence_digest"],
        },
        "protected_or_live_acceptance": False,
        "external_actions": {
            "payment_execution": "not_performed",
            "tax_filing": "not_performed",
            "automatic_accounting_posting": "not_performed",
        },
    }
    receipt["qualification_digest"] = _digest(receipt)
    return receipt


def attach_independent_review(
    payload: object,
    *,
    expected_sha: str,
    reviewer_id: str,
    observed_at: datetime,
) -> dict[str, Any]:
    """Attach one post-campaign independent review without altering cycle evidence."""
    if not SHA_RE.fullmatch(expected_sha):
        raise QualificationFailure(
            "expected SHA must be a lowercase 40-character Git SHA"
        )
    evidence = _object(payload, "evidence")
    _reject_secrets(evidence)
    if evidence.get("schema") != SCHEMA or evidence.get("candidate_sha") != expected_sha:
        raise QualificationFailure("review target does not match the campaign authority")
    if "independent_review" in evidence:
        raise QualificationFailure("independent review is already attached")
    cycles = evidence.get("cycles")
    if not isinstance(cycles, list) or len(cycles) != 6:
        raise QualificationFailure("exactly six payroll cycles are required")
    summaries = [
        _validate_cycle(cycle, index=index, candidate_sha=expected_sha)
        for index, cycle in enumerate(cycles, start=1)
    ]
    normalized_reviewer = _identity(reviewer_id, "independent reviewer_id")
    cycle_actor_ids = {
        item[key]
        for item in summaries
        for key in ("reviewer_actor_id", "approver_actor_id")
    }
    if normalized_reviewer in cycle_actor_ids:
        raise QualificationFailure(
            "independent reviewer participated in a payroll cycle"
        )
    if observed_at.tzinfo is None:
        raise QualificationFailure("independent review timestamp must include a timezone")
    latest_observation = max(
        datetime.fromisoformat(item["latest_observed_at"]) for item in summaries
    )
    normalized_time = observed_at.astimezone(latest_observation.tzinfo)
    if normalized_time <= latest_observation:
        raise QualificationFailure(
            "independent review must occur after all cycle observations"
        )
    review_evidence = {
        "candidate_sha": expected_sha,
        "cycle_digests": [item["cycle_digest"] for item in summaries],
    }
    review = {
        "status": "PASS",
        "observed_at": normalized_time.isoformat(),
        "reviewer_id": normalized_reviewer,
        "evidence": review_evidence,
        "evidence_digest": _digest(review_evidence),
    }
    reviewed = {**evidence, "independent_review": review}
    qualify(reviewed, expected_sha=expected_sha)
    return reviewed


def _atomic_private_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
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


def qualify_file(
    *, evidence_path: Path, expected_sha: str, receipt_path: Path
) -> dict[str, Any]:
    """Invalidate stale output, qualify evidence, and atomically publish a receipt."""
    receipt_path.unlink(missing_ok=True)
    payload = json.loads(evidence_path.read_text(encoding="utf-8"))
    receipt = qualify(payload, expected_sha=expected_sha)
    _atomic_private_write(receipt_path, (json.dumps(receipt, indent=2) + "\n").encode())
    return receipt


def review_and_qualify_file(
    *,
    evidence_path: Path,
    expected_sha: str,
    reviewer_id: str,
    reviewed_evidence_path: Path,
    receipt_path: Path,
    clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
) -> dict[str, Any]:
    """Atomically preserve reviewed evidence and its final qualification receipt."""
    reviewed_evidence_path.unlink(missing_ok=True)
    receipt_path.unlink(missing_ok=True)
    payload = json.loads(evidence_path.read_text(encoding="utf-8"))
    reviewed = attach_independent_review(
        payload,
        expected_sha=expected_sha,
        reviewer_id=reviewer_id,
        observed_at=clock(),
    )
    receipt = qualify(reviewed, expected_sha=expected_sha)
    _atomic_private_write(
        reviewed_evidence_path, (json.dumps(reviewed, indent=2) + "\n").encode()
    )
    _atomic_private_write(receipt_path, (json.dumps(receipt, indent=2) + "\n").encode())
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--independent-reviewer-id")
    parser.add_argument("--reviewed-evidence", type=Path)
    args = parser.parse_args()
    if bool(args.independent_reviewer_id) != bool(args.reviewed_evidence):
        parser.error(
            "--independent-reviewer-id and --reviewed-evidence must be supplied together"
        )
    if args.independent_reviewer_id:
        review_and_qualify_file(
            evidence_path=args.evidence,
            expected_sha=args.expected_sha,
            reviewer_id=args.independent_reviewer_id,
            reviewed_evidence_path=args.reviewed_evidence,
            receipt_path=args.receipt,
        )
    else:
        qualify_file(
            evidence_path=args.evidence,
            expected_sha=args.expected_sha,
            receipt_path=args.receipt,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
