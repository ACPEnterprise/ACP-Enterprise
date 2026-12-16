#!/usr/bin/env python3
"""Independently verify exact-candidate Accounting API and browser receipts."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path


class VerificationFailure(RuntimeError):
    pass


REQUIRED_RENDERED_CHECKS = frozenset(
    {
        "accounting-command-center",
        "account-scoped-general-ledger",
        "trial-balance",
        "balance-sheet",
        "profit-and-loss",
        "accounts-payable",
        "banking",
        "inventory",
    }
)
REQUIRED_REVENUE_CHECKS = frozenset(
    {"estimate-desktop", "invoice-tablet", "direct-invoice-desktop", "revenue-cycle-mobile"}
)


def _private_json(path: Path) -> tuple[dict[str, object], str]:
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise VerificationFailure(f"unsafe evidence custody: {path}")
    raw = path.read_bytes()
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise VerificationFailure(f"invalid JSON evidence: {path}") from error
    if not isinstance(value, dict):
        raise VerificationFailure(f"evidence must be an object: {path}")
    return value, hashlib.sha256(raw).hexdigest()


def _object(parent: dict[str, object], key: str) -> dict[str, object]:
    value = parent.get(key)
    if not isinstance(value, dict):
        raise VerificationFailure(f"missing evidence object: {key}")
    return value


def _zero(value: object, label: str) -> None:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise VerificationFailure(f"invalid financial value: {label}") from error
    if amount != 0:
        raise VerificationFailure(f"unexplained financial variance: {label}={amount}")


def _require_unique_passes(
    value: object, required: frozenset[str], *, label: str
) -> None:
    if not isinstance(value, list):
        raise VerificationFailure(f"{label} results are missing")
    by_name: dict[str, list[dict[str, object]]] = {}
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise VerificationFailure(f"{label} result is invalid")
        name = str(item["name"])
        if name in required:
            by_name.setdefault(name, []).append(item)
    missing = required - by_name.keys()
    if missing:
        raise VerificationFailure(f"{label} checks missing: {sorted(missing)}")
    ambiguous = sorted(name for name, rows in by_name.items() if len(rows) != 1)
    if ambiguous:
        raise VerificationFailure(f"{label} checks are ambiguous: {ambiguous}")
    failed = sorted(name for name, rows in by_name.items() if rows[0].get("status") != "PASS")
    if failed:
        raise VerificationFailure(f"{label} checks did not pass: {failed}")


def verify(
    api: dict[str, object],
    browser: dict[str, object],
    *,
    api_digest: str,
    candidate_sha: str,
    revenue_api: dict[str, object],
    revenue_browser: dict[str, object],
    revenue_api_digest: str,
) -> dict[str, object]:
    if re.fullmatch(r"[0-9a-f]{40}", candidate_sha) is None:
        raise VerificationFailure("candidate SHA must be exact lowercase Git SHA")
    if api.get("contract") != "twelvehats.accounting-operational-acceptance/v1":
        raise VerificationFailure("Accounting API receipt contract mismatch")
    if api.get("candidate_sha") != candidate_sha:
        raise VerificationFailure("Accounting API receipt candidate mismatch")
    if (
        api.get("fixture") != "SYNTHETIC_DISPOSABLE"
        or api.get("zero_unexplained_variance") is not True
        or api.get("external_mutations") != 0
        or api.get("all_county_operational_acceptance") is not False
    ):
        raise VerificationFailure("Accounting API safety contract failed")
    runtime = _object(api, "runtime_health")
    if (
        runtime.get("version") != candidate_sha
        or runtime.get("environment") != "preview"
        or runtime.get("database") != "connected"
        or runtime.get("redis") != "connected"
    ):
        raise VerificationFailure("Accounting API runtime identity failed")
    variance = _object(api, "variance")
    for name in ("trial_balance", "balance_sheet", "income", "general_ledger"):
        _zero(variance.get(name), name)
    payable = _object(api, "accounts_payable")
    banking = _object(api, "banking")
    inventory = _object(api, "inventory")
    correction = _object(api, "correction")
    if payable.get("external_money_movement") != 0:
        raise VerificationFailure("A/P receipt asserts external money movement")
    if banking.get("provider_mutations") != 0 or banking.get("money_movement") != 0:
        raise VerificationFailure("Banking receipt asserts external mutation")
    _zero(banking.get("difference"), "bank_reconciliation")
    _zero(inventory.get("cycle_count_variance"), "inventory_cycle_count")
    if (
        inventory.get("accounting_preview_balanced") is not True
        or inventory.get("accounting_preview_posted") is not False
        or inventory.get("accounting_preview_debits") != inventory.get("accounting_preview_credits")
    ):
        raise VerificationFailure("inventory accounting preview safety failed")
    if (
        correction.get("original_status") != "posted"
        or not correction.get("reversal_of_id")
        or correction.get("exact_replay_single_authority") is not True
        or correction.get("contradictory_replay_rejected") is not True
    ):
        raise VerificationFailure("correction lineage evidence failed")
    if browser.get("schema") != "twelvehats.om2b.real-browser-workflow.v1":
        raise VerificationFailure("rendered receipt contract mismatch")
    if (
        browser.get("serving_sha") != candidate_sha
        or browser.get("fixture") != "SYNTHETIC_DISPOSABLE_ACCOUNTING"
        or browser.get("authenticated") is not True
        or browser.get("all_county_operational_acceptance") is not False
    ):
        raise VerificationFailure("rendered receipt identity or safety failed")
    join = _object(browser, "accounting_api_receipt")
    if (
        join.get("candidate_sha") != candidate_sha
        or join.get("sha256") != api_digest
        or join.get("contract") != api.get("contract")
    ):
        raise VerificationFailure("API-to-rendered receipt join failed")
    _require_unique_passes(browser.get("results"), REQUIRED_RENDERED_CHECKS, label="rendered Accounting")
    if (
        revenue_api.get("contract") != "twelvehats.application-integration-acceptance/v1"
        or revenue_api.get("candidate_sha") != candidate_sha
        or revenue_api.get("external_mutations") != 0
        or revenue_api.get("all_county_operational_acceptance") is not False
    ):
        raise VerificationFailure("receivables API receipt identity or safety failed")
    revenue = _object(revenue_api, "revenue_cycle")
    _zero(revenue.get("open_balance"), "receivables_open_balance")
    if (
        revenue.get("payment_count") != 2
        or revenue.get("settlement_state") != "not_asserted"
        or revenue.get("accounting_state") != "not_posted"
        or re.fullmatch(r"[0-9a-f]{64}", str(revenue.get("signature_digest"))) is None
    ):
        raise VerificationFailure("receivables lifecycle or provenance failed")
    if (
        revenue_browser.get("schema") != "twelvehats.om2b.real-browser-workflow.v1"
        or revenue_browser.get("serving_sha") != candidate_sha
        or revenue_browser.get("fixture") != "SYNTHETIC_REVENUE_CYCLE_DISPOSABLE"
        or revenue_browser.get("authenticated") is not True
        or revenue_browser.get("all_county_operational_acceptance") is not False
    ):
        raise VerificationFailure("rendered receivables identity or safety failed")
    revenue_join = _object(revenue_browser, "source_api_receipt")
    if (
        revenue_join.get("candidate_sha") != candidate_sha
        or revenue_join.get("sha256") != revenue_api_digest
        or revenue_join.get("contract") != revenue_api.get("contract")
    ):
        raise VerificationFailure("receivables API-to-rendered receipt join failed")
    _require_unique_passes(
        revenue_browser.get("results"), REQUIRED_REVENUE_CHECKS, label="rendered receivables"
    )
    return {
        "contract": "twelvehats.accounting-operational-verification/v1",
        "status": "PASS",
        "candidate_sha": candidate_sha,
        "api_receipt_sha256": api_digest,
        "rendered_checks": sorted(REQUIRED_RENDERED_CHECKS),
        "rendered_receivables_checks": sorted(REQUIRED_REVENUE_CHECKS),
        "zero_unexplained_variance": True,
        "external_mutations": 0,
        "all_county_operational_acceptance": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--api-receipt", required=True, type=Path)
    parser.add_argument("--browser-receipt", required=True, type=Path)
    parser.add_argument("--revenue-api-receipt", required=True, type=Path)
    parser.add_argument("--revenue-browser-receipt", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.output.is_symlink() or (args.output.exists() and args.output.stat().st_mode & 0o077):
            raise VerificationFailure("unsafe verification output custody")
        api, api_digest = _private_json(args.api_receipt)
        browser, _ = _private_json(args.browser_receipt)
        revenue_api, revenue_api_digest = _private_json(args.revenue_api_receipt)
        revenue_browser, _ = _private_json(args.revenue_browser_receipt)
        result = verify(
            api,
            browser,
            api_digest=api_digest,
            candidate_sha=args.candidate_sha,
            revenue_api=revenue_api,
            revenue_browser=revenue_browser,
            revenue_api_digest=revenue_api_digest,
        )
        args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        args.output.chmod(0o600)
        print(json.dumps({"status": "PASS", "output": args.output.name}))
        return 0
    except (OSError, VerificationFailure) as error:
        print(f"FAIL: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
