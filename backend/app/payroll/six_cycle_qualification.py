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
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from .six_cycle_accounting_evidence import SCHEMA as ACCOUNTING_EVIDENCE_SCHEMA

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


def _uuid(value: object, label: str) -> str:
    text = _nonempty(value, label)
    try:
        return str(UUID(text))
    except ValueError as error:
        raise QualificationFailure(f"{label} must be a UUID") from error


def _digest_value(value: object, label: str) -> str:
    text = _nonempty(value, label)
    if not DIGEST_RE.fullmatch(text):
        raise QualificationFailure(f"{label} must be a SHA-256 digest")
    return text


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


def _validate_accounting_receipt(
    receipt: object,
    *,
    index: int,
    candidate_sha: str,
    run_id: str,
    company_id: str,
    branch_id: str | None,
    pay_date: date,
    accounting_close_digest: str,
    company_gross: Decimal,
    company_net: Decimal,
    accounting_variance: Decimal,
) -> tuple[str, str, str]:
    value = _object(receipt, f"cycle {index} accounting source receipt")
    if value.get("schema") != ACCOUNTING_EVIDENCE_SCHEMA:
        raise QualificationFailure(
            f"cycle {index} accounting source receipt is not authoritative"
        )
    if value.get("source") != "native_accounting_posted_evidence":
        raise QualificationFailure(f"cycle {index} accounting source is invalid")
    if (
        value.get("candidate_sha") != candidate_sha
        or value.get("cycle_sequence") != index
        or value.get("stage") != "accounting_close"
        or value.get("payroll_run_id") != run_id
        or value.get("company_id") != company_id
        or value.get("branch_id") != branch_id
        or value.get("accounting_close_stage_evidence_digest")
        != accounting_close_digest
    ):
        raise QualificationFailure(
            f"cycle {index} accounting receipt identity conflicts"
        )
    digest = value.get("evidence_digest")
    unsigned = {key: child for key, child in value.items() if key != "evidence_digest"}
    if digest != _digest(unsigned):
        raise QualificationFailure(
            f"cycle {index} accounting source receipt digest is invalid"
        )
    _digest_value(value.get("payroll_run_digest"), "payroll run digest")
    source_gross = _decimal(value.get("payroll_gross"), "source payroll gross")
    source_net = _decimal(value.get("payroll_net"), "source payroll net")
    source_debits = _decimal(value.get("total_debits"), "source total debits")
    source_credits = _decimal(value.get("total_credits"), "source total credits")
    if min(source_gross, source_net, source_debits, source_credits) < 0:
        raise QualificationFailure(
            f"cycle {index} accounting receipt has negative totals"
        )
    if source_gross != company_gross or source_net != company_net:
        raise QualificationFailure(f"cycle {index} accounting source totals do not tie")
    if source_debits != source_credits or source_debits - source_credits != accounting_variance:
        raise QualificationFailure(
            f"cycle {index} accounting source receipt is unbalanced"
        )

    consumption = _object(value.get("consumption"), "accounting consumption")
    journal = _object(value.get("journal"), "accounting journal")
    approval = _object(value.get("approval"), "accounting approval")
    policy = _object(value.get("policy"), "accounting policy")
    if consumption.get("lifecycle") != "posted" or journal.get("status") != "posted":
        raise QualificationFailure(f"cycle {index} accounting evidence is not posted")
    if (
        consumption.get("journal_id") != journal.get("id")
        or consumption.get("journal_version") != journal.get("version")
    ):
        raise QualificationFailure(f"cycle {index} accounting journal linkage conflicts")
    if _date(journal.get("effective_date"), "journal effective date") != pay_date:
        raise QualificationFailure(
            f"cycle {index} accounting journal is not bound to pay date"
        )
    if _timestamp(consumption.get("posted_at"), "consumption posted_at") != _timestamp(
        journal.get("posted_at"), "journal posted_at"
    ):
        raise QualificationFailure(f"cycle {index} accounting posting time conflicts")
    for label, candidate in (
        ("consumption source", consumption.get("source_digest")),
        ("consumption fact", consumption.get("fact_digest")),
        ("journal source", journal.get("source_digest")),
        ("journal lines", journal.get("line_evidence_digest")),
        ("approval", approval.get("evidence_digest")),
        ("policy", policy.get("digest")),
        ("policy decision", policy.get("decision_evidence_digest")),
    ):
        _digest_value(candidate, f"{label} digest")
    if journal.get("source_digest") != consumption.get("fact_digest"):
        raise QualificationFailure(f"cycle {index} Accounting fact digest conflicts")
    if approval.get("evidence_digest") != consumption.get("source_digest"):
        raise QualificationFailure(f"cycle {index} Accounting approval digest conflicts")

    mappings = value.get("mappings")
    if not isinstance(mappings, list) or not mappings:
        raise QualificationFailure(f"cycle {index} has no Accounting mappings")
    mapping_ids: set[str] = set()
    mapping_components: set[str] = set()
    for mapping_index, mapping_value in enumerate(mappings):
        mapping = _object(mapping_value, f"accounting mapping {mapping_index}")
        mapping_id = _uuid(mapping.get("id"), "accounting mapping id")
        component = _nonempty(mapping.get("component"), "accounting component")
        if mapping_id in mapping_ids or component in mapping_components:
            raise QualificationFailure(f"cycle {index} has duplicate Accounting mappings")
        mapping_ids.add(mapping_id)
        mapping_components.add(component)
        if mapping.get("side") not in {"debit", "credit"}:
            raise QualificationFailure(f"cycle {index} Accounting mapping side is invalid")
        _uuid(mapping.get("account_id"), "accounting mapping account")
        _digest_value(mapping.get("digest"), "accounting mapping digest")
        _digest_value(
            mapping.get("approval_evidence_digest"),
            "accounting mapping approval digest",
        )

    actors = _object(value.get("actors"), "accounting actors")
    preparer = _uuid(actors.get("preparer"), "accounting preparer")
    approver = _uuid(actors.get("approver"), "accounting approver")
    poster = _uuid(actors.get("poster"), "accounting poster")
    if len({preparer, approver, poster}) != 3:
        raise QualificationFailure(
            f"cycle {index} Accounting actors are not distinct"
        )
    return preparer, approver, poster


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

    run_id = _uuid(value.get("run_id"), f"cycle {index} run_id")
    company_id = _uuid(value.get("company_id"), f"cycle {index} company_id")
    raw_branch_id = value.get("branch_id")
    branch_id = (
        _uuid(raw_branch_id, f"cycle {index} branch_id")
        if raw_branch_id is not None
        else None
    )
    reviewer_id = _nonempty(value.get("reviewer_actor_id"), f"cycle {index} reviewer")
    approver_id = _nonempty(value.get("approver_actor_id"), f"cycle {index} approver")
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
    for control in REQUIRED_CONTROLS:
        _require_pass(controls.get(control), f"cycle {index} control {control}")
    for control in ("tenant_isolation", "authenticated_browser"):
        observation = _object(
            _object(controls[control], f"cycle {index} control {control}").get(
                "evidence"
            ),
            f"cycle {index} control {control} evidence",
        )
        if (
            observation.get("candidate_sha") != candidate_sha
            or observation.get("run_id") != run_id
            or observation.get("company_id") != company_id
            or observation.get("branch_id") != branch_id
        ):
            raise QualificationFailure(
                f"cycle {index} {control} observation conflicts with tenant evidence"
            )

    reconciliation = _object(
        value.get("reconciliation"), f"cycle {index} reconciliation"
    )
    employees = reconciliation.get("employees")
    if not isinstance(employees, list) or not employees:
        raise QualificationFailure(f"cycle {index} has no employee reconciliation")
    employee_gross = Decimal(0)
    employee_net = Decimal(0)
    employee_ids: set[str] = set()
    for employee_index, employee in enumerate(employees):
        item = _object(employee, f"cycle {index} employee {employee_index}")
        employee_id = _nonempty(
            item.get("employee_evidence_id"), "employee_evidence_id"
        )
        if employee_id in employee_ids:
            raise QualificationFailure(f"cycle {index} has duplicate employee evidence")
        employee_ids.add(employee_id)
        gross = _decimal(item.get("gross"), "employee gross")
        net = _decimal(item.get("net"), "employee net")
        if gross < 0 or net < 0:
            raise QualificationFailure(f"cycle {index} has negative monetary totals")
        employee_gross += gross
        employee_net += net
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

    accounting_actors = _validate_accounting_receipt(
        reconciliation.get("accounting_source_receipt"),
        index=index,
        candidate_sha=candidate_sha,
        run_id=run_id,
        company_id=company_id,
        branch_id=branch_id,
        pay_date=pay_date,
        accounting_close_digest=_digest_value(
            _object(stages["accounting_close"], "accounting close stage").get(
                "evidence_digest"
            ),
            "accounting close stage digest",
        ),
        company_gross=company_gross,
        company_net=company_net,
        accounting_variance=accounting_variance,
    )

    cycle_digest = value.get("cycle_digest")
    unsigned = {key: child for key, child in value.items() if key != "cycle_digest"}
    if cycle_digest != _digest(unsigned):
        raise QualificationFailure(f"cycle {index} digest does not match evidence")
    return {
        "sequence": index,
        "run_id": run_id,
        "company_id": company_id,
        "branch_id": branch_id,
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "pay_date": pay_date.isoformat(),
        "cycle_digest": cycle_digest,
        "reviewer_actor_id": reviewer_id,
        "approver_actor_id": approver_id,
        "accounting_actor_ids": accounting_actors,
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

    final_review = _object(evidence.get("independent_review"), "independent review")
    reviewer_id = _nonempty(final_review.get("reviewer_id"), "independent reviewer_id")
    cycle_actor_ids = {
        item[key]
        for item in summaries
        for key in ("reviewer_actor_id", "approver_actor_id")
    }
    cycle_actor_ids.update(
        actor_id
        for item in summaries
        for actor_id in item["accounting_actor_ids"]
    )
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
    _require_pass(final_review, "independent review")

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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    payload = json.loads(args.evidence.read_text(encoding="utf-8"))
    receipt = qualify(payload, expected_sha=args.expected_sha)
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    os.chmod(args.receipt, 0o600)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
