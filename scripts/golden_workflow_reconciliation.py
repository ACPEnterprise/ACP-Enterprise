"""Incremental transaction-to-accounting reconciliation for Golden Workflow #001.

This module validates receipts emitted by the authenticated operational workflow.
It never creates transactions, journal entries, operational IDs, or synthetic
accounting evidence.  A receipt is accepted only when it is bound to the exact
candidate and tenant, carries real workflow identities, traces every accounting
leg to an originating identity, and balances.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

SOURCE_CONTRACT = "twelvehats.golden-workflow-001/v1"
RECONCILIATION_CONTRACT = "twelvehats.golden-workflow-002-accounting-reconciliation/v2"
DAILY_RECEIPT_CONTRACT = "twelvehats.golden-workflow-002-daily-receipt/v1"
FIRST_SCENARIO_ID = "GW001-001"

OPERATIONAL_ID_FIELDS = (
    "customer_id",
    "job_id",
    "estimate_id",
    "invoice_id",
    "payment_id",
    "inventory_issue_id",
    "timekeeping_entry_id",
    "commission_id",
    "lia_report_id",
)
COMPONENTS = ("revenue", "ar_payment", "inventory_cogs", "labor", "commission")
SHA256 = re.compile(r"^[0-9a-f]{64}$")

try:
    import golden_workflow_accounting_qualification as _accounting_qualification
except ImportError as error:  # pragma: no cover - direct execution still fails closed
    raise RuntimeError("accounting posting receipt validator is unavailable") from error

AccountingQualificationFailure = _accounting_qualification.QualificationFailure
_validate_posting_receipts = _accounting_qualification._validate_posting_receipts


class ReconciliationFailure(ValueError):
    """Raised when an operational receipt cannot support reconciliation."""


def _required_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReconciliationFailure(f"{label} is missing")
    return value


def _money(value: Any, label: str) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ReconciliationFailure(f"{label} is not a decimal amount") from error
    if not amount.is_finite():
        raise ReconciliationFailure(f"{label} is not finite")
    return amount.quantize(Decimal("0.01"))


def _sha256(value: Any, label: str) -> str:
    digest = _required_string(value, label)
    if not SHA256.fullmatch(digest):
        raise ReconciliationFailure(f"{label} is not a SHA-256 digest")
    return digest


def _operational_ids(row: dict[str, Any]) -> dict[str, str]:
    operational = row.get("operational_ids")
    if not isinstance(operational, dict):
        raise ReconciliationFailure("operational_ids are missing")
    result: dict[str, str] = {}
    seen: set[str] = set()
    for field in OPERATIONAL_ID_FIELDS:
        value = _required_string(operational.get(field), f"operational_ids.{field}")
        if value in seen:
            raise ReconciliationFailure(f"duplicate operational identity: {value}")
        seen.add(value)
        result[field] = value
    return result


def _expected_amount(manifest: dict[str, Any], scenario_id: str, field: str) -> Decimal:
    scenarios = manifest.get("scenarios")
    if not isinstance(scenarios, list):
        raise ReconciliationFailure("scenario manifest is missing scenarios")
    for scenario in scenarios:
        if isinstance(scenario, dict) and scenario.get("scenario_id") == scenario_id:
            expected = scenario.get("expected")
            if isinstance(expected, dict) and field in expected:
                return _money(expected[field], f"manifest.{scenario_id}.{field}")
    raise ReconciliationFailure(f"scenario {scenario_id} is absent from the manifest")


def _component_amount(
    components: dict[str, Any], name: str, expected: Decimal | None = None
) -> tuple[Decimal, list[str]]:
    value = components.get(name)
    if not isinstance(value, dict):
        raise ReconciliationFailure(f"accounting.components.{name} is missing")
    amount = _money(value.get("amount"), f"accounting.components.{name}.amount")
    if amount < 0:
        raise ReconciliationFailure(f"accounting.components.{name}.amount is negative")
    if expected is not None and amount != expected:
        raise ReconciliationFailure(
            f"accounting.components.{name}.amount does not reconcile"
        )
    source_ids = value.get("source_ids")
    if not isinstance(source_ids, list):
        raise ReconciliationFailure(
            f"accounting.components.{name}.source_ids is missing"
        )
    if amount != Decimal("0.00") and not source_ids:
        raise ReconciliationFailure(
            f"accounting.components.{name}.source_ids is missing for a non-zero component"
        )
    ids = [
        _required_string(item, f"accounting.components.{name}.source_ids")
        for item in source_ids
    ]
    if len(set(ids)) != len(ids):
        raise ReconciliationFailure(
            f"accounting.components.{name}.source_ids contain duplicates"
        )
    return amount, ids


def _validate_journal(
    entries: Any,
    operational_ids: set[str],
    posting_receipts: dict[str, dict[str, Any]],
) -> tuple[Decimal, Decimal, list[str]]:
    if not isinstance(entries, list) or not entries:
        raise ReconciliationFailure("accounting.entries is missing")
    debit_total = Decimal("0.00")
    credit_total = Decimal("0.00")
    entry_ids: list[str] = []
    for index, raw in enumerate(entries):
        if not isinstance(raw, dict):
            raise ReconciliationFailure(f"accounting.entries[{index}] is not an object")
        entry_id = _required_string(
            raw.get("entry_id"), f"accounting.entries[{index}].entry_id"
        )
        source_id = _required_string(
            raw.get("source_id"), f"accounting.entries[{index}].source_id"
        )
        _required_string(
            raw.get("source_type"), f"accounting.entries[{index}].source_type"
        )
        if source_id not in operational_ids:
            raise ReconciliationFailure(
                f"accounting.entries[{index}] is not traced to an operational identity"
            )
        journal_id = _required_string(
            raw.get("journal_id"), f"accounting.entries[{index}].journal_id"
        )
        source_event_id = _required_string(
            raw.get("source_event_id"),
            f"accounting.entries[{index}].source_event_id",
        )
        posting = posting_receipts.get(journal_id)
        if posting is None or (
            posting.get("source_type") != raw.get("source_type")
            or posting.get("source_id") != source_id
            or posting.get("source_event_id") != source_event_id
        ):
            raise ReconciliationFailure(
                f"accounting.entries[{index}] is not bound to a posted source receipt"
            )
        debit = _money(raw.get("debit"), f"accounting.entries[{index}].debit")
        credit = _money(raw.get("credit"), f"accounting.entries[{index}].credit")
        if debit < 0 or credit < 0 or (debit and credit):
            raise ReconciliationFailure(f"accounting.entries[{index}] is not one-sided")
        if not debit and not credit:
            raise ReconciliationFailure(f"accounting.entries[{index}] is zero-valued")
        entry_ids.append(entry_id)
        debit_total += debit
        credit_total += credit
    if len(set(entry_ids)) != len(entry_ids):
        raise ReconciliationFailure("accounting.entries contain duplicate entry IDs")
    if {str(raw.get("journal_id")) for raw in entries} != set(posting_receipts):
        raise ReconciliationFailure(
            "accounting journal lines do not cover exactly the posted journal receipts"
        )
    return debit_total, credit_total, entry_ids


def reconcile_scenario(
    manifest: dict[str, Any], receipt: dict[str, Any], candidate_sha: str
) -> dict[str, Any]:
    """Validate one authenticated operational receipt and return a receipt summary."""

    if receipt.get("contract") != SOURCE_CONTRACT:
        raise ReconciliationFailure("receipt is not the Golden Workflow #001 contract")
    if receipt.get("application_candidate") != candidate_sha:
        raise ReconciliationFailure(
            "receipt is bound to a different application candidate"
        )
    if receipt.get("scenario_id") != FIRST_SCENARIO_ID:
        raise ReconciliationFailure(f"receipt must be for {FIRST_SCENARIO_ID}")
    if receipt.get("authenticated_rendered_ui") is not True:
        raise ReconciliationFailure("authenticated rendered-UI evidence is missing")
    company_id = _required_string(receipt.get("company_id"), "company_id")
    branch_id = _required_string(receipt.get("branch_id"), "branch_id")
    operational = _operational_ids(receipt)
    provenance = receipt.get("provenance")
    if not isinstance(provenance, dict):
        raise ReconciliationFailure("provenance is missing")
    source_digest = _sha256(
        provenance.get("source_receipt_sha256"), "source_receipt_sha256"
    )
    if (
        provenance.get("company_id") != company_id
        or provenance.get("branch_id") != branch_id
    ):
        raise ReconciliationFailure("provenance tenant binding does not match receipt")
    if provenance.get("captured_from") != "authenticated_rendered_ui":
        raise ReconciliationFailure(
            "receipt provenance is not authenticated rendered UI"
        )

    accounting = receipt.get("accounting")
    if not isinstance(accounting, dict) or accounting.get("status") != "PASS":
        raise ReconciliationFailure("accounting receipt is not PASS")
    components = accounting.get("components")
    if not isinstance(components, dict):
        raise ReconciliationFailure("accounting.components is missing")
    revenue, revenue_sources = _component_amount(
        components, "revenue", _expected_amount(manifest, FIRST_SCENARIO_ID, "revenue")
    )
    ar = components.get("ar_payment")
    if not isinstance(ar, dict):
        raise ReconciliationFailure("accounting.components.ar_payment is missing")
    invoiced = _money(
        ar.get("invoiced_amount"),
        "accounting.components.ar_payment.invoiced_amount",
    )
    paid = _money(ar.get("paid_amount"), "accounting.components.ar_payment.paid_amount")
    outstanding = _money(
        ar.get("outstanding_amount"),
        "accounting.components.ar_payment.outstanding_amount",
    )
    if (
        paid < 0
        or outstanding < 0
        or invoiced != revenue
        or paid + outstanding != invoiced
    ):
        raise ReconciliationFailure(
            "AR/payment component does not reconcile to revenue"
        )
    ar_sources = ar.get("source_ids")
    if not isinstance(ar_sources, list) or not ar_sources:
        raise ReconciliationFailure(
            "accounting.components.ar_payment.source_ids is missing"
        )
    ar_sources = [
        _required_string(item, "accounting.components.ar_payment.source_ids")
        for item in ar_sources
    ]
    inventory, inventory_sources = _component_amount(
        components,
        "inventory_cogs",
        _expected_amount(manifest, FIRST_SCENARIO_ID, "material_cost"),
    )
    labor, labor_sources = _component_amount(
        components,
        "labor",
        _expected_amount(manifest, FIRST_SCENARIO_ID, "direct_labor_cost"),
    )
    commission, commission_sources = _component_amount(
        components,
        "commission",
        _expected_amount(manifest, FIRST_SCENARIO_ID, "commission_obligation"),
    )
    expected_profit = _expected_amount(manifest, FIRST_SCENARIO_ID, "gross_profit")
    if revenue - inventory - labor - commission != expected_profit:
        raise ReconciliationFailure("profitability components do not reconcile")

    source_ids = set(operational.values())
    component_sources = set(
        revenue_sources
        + ar_sources
        + inventory_sources
        + labor_sources
        + commission_sources
    )
    if not component_sources.issubset(source_ids):
        raise ReconciliationFailure(
            "component source identity is not an operational ID"
        )
    try:
        posting_receipts, posting_source_ids = _validate_posting_receipts(
            accounting, source_ids, company_id, branch_id
        )
    except AccountingQualificationFailure as error:
        raise ReconciliationFailure(str(error)) from error
    if not component_sources.issubset(posting_source_ids):
        raise ReconciliationFailure(
            "accounting components lack source-linked posted receipts"
        )
    debit_total, credit_total, entry_ids = _validate_journal(
        accounting.get("entries"), source_ids, posting_receipts
    )
    balance = accounting.get("balance")
    if not isinstance(balance, dict):
        raise ReconciliationFailure("accounting.balance is missing")
    reported_debit = _money(
        balance.get("debit_total"), "accounting.balance.debit_total"
    )
    reported_credit = _money(
        balance.get("credit_total"), "accounting.balance.credit_total"
    )
    variance = _money(
        balance.get("unexplained_variance"),
        "accounting.balance.unexplained_variance",
    )
    if (
        (reported_debit, reported_credit) != (debit_total, credit_total)
        or debit_total != credit_total
        or variance
    ):
        raise ReconciliationFailure(
            "accounting balance is not zero-variance and balanced"
        )

    return {
        "contract": RECONCILIATION_CONTRACT,
        "application_candidate": candidate_sha,
        "scenario_id": FIRST_SCENARIO_ID,
        "company_id": company_id,
        "branch_id": branch_id,
        "operational_ids": operational,
        "source_receipt_sha256": source_digest,
        "component_totals": {
            "revenue": f"{revenue:.2f}",
            "ar_invoiced": f"{invoiced:.2f}",
            "ar_paid": f"{paid:.2f}",
            "ar_outstanding": f"{outstanding:.2f}",
            "inventory_cogs": f"{inventory:.2f}",
            "labor": f"{labor:.2f}",
            "commission": f"{commission:.2f}",
            "gross_profit": f"{expected_profit:.2f}",
        },
        "debit_total": f"{debit_total:.2f}",
        "credit_total": f"{credit_total:.2f}",
        "unexplained_variance": "0.00",
        "entry_ids": entry_ids,
        "status": "PASS",
    }


def build_daily_receipt(
    reconciliations: Iterable[dict[str, Any]],
    candidate_sha: str,
    company_id: str,
    branch_id: str,
    receipt_date: str,
) -> dict[str, Any]:
    """Aggregate already validated operational receipts without inventing rows."""

    rows = list(reconciliations)
    if not rows:
        raise ReconciliationFailure(
            "daily receipt requires at least one reconciled receipt"
        )
    _required_string(candidate_sha, "application_candidate")
    _required_string(company_id, "company_id")
    _required_string(branch_id, "branch_id")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", receipt_date):
        raise ReconciliationFailure("receipt_date must be YYYY-MM-DD")
    scenario_ids: set[str] = set()
    source_digests: set[str] = set()
    entry_ids: set[str] = set()
    total_names = (
        "revenue",
        "ar_invoiced",
        "ar_paid",
        "ar_outstanding",
        "inventory_cogs",
        "labor",
        "commission",
        "gross_profit",
    )
    totals = {name: Decimal("0.00") for name in total_names}
    debit = Decimal("0.00")
    credit = Decimal("0.00")
    for row in rows:
        if (
            row.get("contract") != RECONCILIATION_CONTRACT
            or row.get("status") != "PASS"
        ):
            raise ReconciliationFailure(
                "daily receipt contains an unvalidated reconciliation"
            )
        if (
            row.get("application_candidate") != candidate_sha
            or row.get("company_id") != company_id
            or row.get("branch_id") != branch_id
        ):
            raise ReconciliationFailure(
                "daily receipt contains a mismatched candidate or tenant"
            )
        scenario_id = _required_string(row.get("scenario_id"), "scenario_id")
        source_digest = _sha256(
            row.get("source_receipt_sha256"), "source_receipt_sha256"
        )
        if scenario_id in scenario_ids or source_digest in source_digests:
            raise ReconciliationFailure(
                "daily receipt contains duplicate source recognition"
            )
        scenario_ids.add(scenario_id)
        source_digests.add(source_digest)
        for entry_id in row.get("entry_ids", []):
            entry = _required_string(entry_id, "entry_id")
            if entry in entry_ids:
                raise ReconciliationFailure(
                    "daily receipt contains duplicate accounting entries"
                )
            entry_ids.add(entry)
        component_totals = row.get("component_totals")
        if not isinstance(component_totals, dict):
            raise ReconciliationFailure("reconciliation component totals are missing")
        for name in totals:
            totals[name] += _money(
                component_totals.get(name), f"component_totals.{name}"
            )
        debit += _money(row.get("debit_total"), "debit_total")
        credit += _money(row.get("credit_total"), "credit_total")
    if debit != credit:
        raise ReconciliationFailure("daily receipt is unbalanced")
    payload: dict[str, Any] = {
        "contract": DAILY_RECEIPT_CONTRACT,
        "application_candidate": candidate_sha,
        "company_id": company_id,
        "branch_id": branch_id,
        "receipt_date": receipt_date,
        "scenario_count": len(rows),
        "scenario_ids": sorted(scenario_ids),
        "source_receipt_sha256": sorted(source_digests),
        "component_totals": {name: f"{value:.2f}" for name, value in totals.items()},
        "debit_total": f"{debit:.2f}",
        "credit_total": f"{credit:.2f}",
        "unexplained_variance": "0.00",
        "duplicate_financial_recognition": 0,
        "status": "PASS",
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    payload["daily_receipt_sha256"] = hashlib.sha256(canonical).hexdigest()
    return payload


def _read_private_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise ReconciliationFailure(f"unsafe evidence custody: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ReconciliationFailure(f"invalid receipt JSON: {path}") from error
    if not isinstance(payload, dict):
        raise ReconciliationFailure("receipt must be a JSON object")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--operational-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--receipt-date", required=True)
    args = parser.parse_args()
    try:
        manifest = _read_private_json(args.manifest)
        receipt = _read_private_json(args.operational_receipt)
        result = reconcile_scenario(manifest, receipt, args.candidate)
        daily = build_daily_receipt(
            [result],
            args.candidate,
            result["company_id"],
            result["branch_id"],
            args.receipt_date,
        )
        args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(daily, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        args.output.chmod(0o600)
        print(json.dumps(daily, sort_keys=True))
        return 0
    except ReconciliationFailure as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
