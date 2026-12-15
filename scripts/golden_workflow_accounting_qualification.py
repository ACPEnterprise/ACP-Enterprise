"""Fail-closed accounting gate for Golden Workflow #001.

This gate does not create operational or accounting records.  Golden Workflow
#001 must first produce one authenticated, rendered-UI receipt per scenario.
The receipt is then checked here against a deterministic scenario manifest and
the originating transaction identities.  A synthetic ledger or a direct API
fixture cannot satisfy this contract.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

CONTRACT = "twelvehats.golden-workflow-002-accounting/v2"
SOURCE_CONTRACT = "twelvehats.golden-workflow-001/v1"
SCENARIO_COUNT = 100
POSTED_STATUS = "posted"

DIMENSIONS: dict[str, tuple[str, ...]] = {
    "service_category": (
        "drain_cleaning", "water_heater", "leak_detection", "sewer_repair",
        "fixture_install", "gas_line", "slab_leak", "repiping", "sump_pump", "backflow",
    ),
    "customer_type": ("residential", "commercial", "property_manager", "builder"),
    "technician": ("tech_a", "tech_b", "tech_c", "tech_d", "tech_e"),
    "compensation": ("hourly", "salary_nonexempt", "hourly_commission", "commission_only"),
    "schedule": ("same_day", "next_day", "after_hours", "multi_visit"),
    "pricing": ("flat_rate", "time_material", "good_better_best", "authorized_discount"),
    "inventory": ("on_hand", "partial_stock", "purchase_required"),
    "labor": ("short", "standard", "extended"),
    "customer_decision": ("approve_full", "approve_option", "approve_change_order"),
    "payment": ("cash", "check", "sandbox_card", "partial_then_cash", "refund"),
    "profitability": ("high_margin", "target_margin", "low_margin"),
    "device": ("desktop", "tablet", "iphone", "technician_android"),
    "lia_interaction": ("estimate_guidance", "inventory_warning", "margin_warning", "followup_guidance"),
}


class QualificationFailure(ValueError):
    """Raised when evidence cannot support a Golden Workflow PASS."""


def _decimal(value: Any, label: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as error:
        raise QualificationFailure(f"{label} is not a decimal") from error
    if not result.is_finite():
        raise QualificationFailure(f"{label} is not finite")
    return result.quantize(Decimal("0.01"))


def _read_object(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise QualificationFailure(f"unsafe evidence custody: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise QualificationFailure(f"invalid evidence JSON: {path}") from error
    if not isinstance(data, dict):
        raise QualificationFailure(f"evidence must be an object: {path}")
    return data


def _mixed_radix(index: int) -> dict[str, str]:
    """Build a 100-row covering array, not a radix prefix.

    A conventional mixed-radix prefix leaves later dimensions constant when
    the campaign is shorter than the full Cartesian product (the former
    campaign never exercised commission compensation).  Keep the first three
    dimensions as a unique tuple for every row, then cycle every remaining
    dimension so each permitted value is represented in the 100 scenarios.
    """
    if not 0 <= index < SCENARIO_COUNT:
        raise ValueError("Golden scenario index is outside the qualification campaign")
    values: dict[str, str] = {
        "service_category": DIMENSIONS["service_category"][index % 10],
        "customer_type": DIMENSIONS["customer_type"][(index // 10) % 4],
        "technician": DIMENSIONS["technician"][(index // 20) % 5],
    }
    for name, choices in DIMENSIONS.items():
        if name in values:
            continue
        values[name] = choices[index % len(choices)]
    return values


def _scenario(index: int) -> dict[str, Any]:
    dimensions = _mixed_radix(index)
    # These are the independently established expected inputs for comparison
    # with the rendered operational receipt, not transactions or ledger writes.
    labor_hours = {"short": Decimal("1.50"), "standard": Decimal("3.00"), "extended": Decimal("6.00")}[dimensions["labor"]]
    labor_rate = {"hourly": Decimal("32.00"), "salary_nonexempt": Decimal("35.00"), "hourly_commission": Decimal("30.00"), "commission_only": Decimal("0.00")}[dimensions["compensation"]]
    material_cost = {"on_hand": Decimal("85.00"), "partial_stock": Decimal("145.00"), "purchase_required": Decimal("260.00")}[dimensions["inventory"]]
    base_price = {"flat_rate": Decimal("950.00"), "time_material": Decimal("720.00"), "good_better_best": Decimal("1100.00"), "authorized_discount": Decimal("875.00")}[dimensions["pricing"]]
    commission = Decimal("0.00") if dimensions["compensation"] in {"hourly", "salary_nonexempt"} else (base_price * Decimal("0.08")).quantize(Decimal("0.01"))
    labor_cost = (labor_hours * labor_rate).quantize(Decimal("0.01"))
    expected_revenue = (base_price - (Decimal("35.00") if dimensions["customer_decision"] == "approve_change_order" else Decimal("0.00"))).quantize(Decimal("0.01"))
    expected_gross_profit = (expected_revenue - material_cost - labor_cost - commission).quantize(Decimal("0.01"))
    return {
        "scenario_id": f"GW001-{index + 1:03d}",
        "dimensions": dimensions,
        "expected": {
            "revenue": f"{expected_revenue:.2f}",
            "material_cost": f"{material_cost:.2f}",
            "direct_labor_cost": f"{labor_cost:.2f}",
            "commission_obligation": f"{commission:.2f}",
            "gross_profit": f"{expected_gross_profit:.2f}",
        },
    }


def build_manifest(candidate_sha: str) -> dict[str, Any]:
    scenarios = [_scenario(index) for index in range(SCENARIO_COUNT)]
    signatures = {json.dumps(row["dimensions"], sort_keys=True) for row in scenarios}
    if len(signatures) != SCENARIO_COUNT:
        raise QualificationFailure("scenario matrix contains materially identical scenarios")
    manifest = {
        "contract": "twelvehats.golden-workflow-001-scenario-manifest/v1",
        "application_candidate": candidate_sha,
        "scenario_count": SCENARIO_COUNT,
        "dimensions": {name: list(values) for name, values in DIMENSIONS.items()},
        "scenarios": scenarios,
    }
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    manifest["manifest_sha256"] = hashlib.sha256(canonical).hexdigest()
    return manifest


def _require_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise QualificationFailure(f"{label} is missing")
    return value


def _validate_posting_receipts(
    accounting: dict[str, Any],
    operational_ids: set[str],
    company_id: str,
    branch_id: str,
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """Validate actual source-domain PostingReceipt evidence.

    Journal lines without a posted source receipt are not sufficient evidence:
    they can be assembled independently of the operational transaction that
    supposedly caused them.  This validator consumes the receipt fields
    emitted by the governed posting service and never creates replacements.
    """

    raw_receipts = accounting.get("posting_receipts")
    if not isinstance(raw_receipts, list) or not raw_receipts:
        raise QualificationFailure(
            "accounting.posting_receipts must contain real source-linked receipts"
        )
    by_journal: dict[str, dict[str, Any]] = {}
    source_pairs: set[tuple[str, str]] = set()
    event_ids: set[str] = set()
    source_ids: set[str] = set()
    for index, raw in enumerate(raw_receipts):
        if not isinstance(raw, dict):
            raise QualificationFailure(f"posting_receipts[{index}] is not an object")
        prefix = f"posting_receipts[{index}]"
        receipt_company = _require_string(raw.get("company_id"), f"{prefix}.company_id")
        receipt_branch = _require_string(raw.get("branch_id"), f"{prefix}.branch_id")
        if receipt_company != company_id or receipt_branch != branch_id:
            raise QualificationFailure(f"{prefix} is bound to a different tenant or branch")
        if _require_string(raw.get("status"), f"{prefix}.status") != POSTED_STATUS:
            raise QualificationFailure(
                f"{prefix}.status must be {POSTED_STATUS!r}; pending or unresolved evidence cannot pass"
            )
        source_event_id = _require_string(
            raw.get("source_event_id"), f"{prefix}.source_event_id"
        )
        source_type = _require_string(raw.get("source_type"), f"{prefix}.source_type")
        source_id = _require_string(raw.get("source_id"), f"{prefix}.source_id")
        journal_id = _require_string(raw.get("journal_id"), f"{prefix}.journal_id")
        _require_string(raw.get("policy_version"), f"{prefix}.policy_version")
        journal_version = raw.get("journal_version")
        if not isinstance(journal_version, int) or journal_version < 1:
            raise QualificationFailure(f"{prefix}.journal_version must be a positive integer")
        _require_string(raw.get("effective_date"), f"{prefix}.effective_date")
        _require_string(raw.get("posted_at"), f"{prefix}.posted_at")
        if source_id not in operational_ids:
            raise QualificationFailure(f"{prefix}.source_id is not an operational identity")
        if source_event_id in event_ids:
            raise QualificationFailure(f"duplicate source event receipt: {source_event_id}")
        if journal_id in by_journal:
            raise QualificationFailure(f"duplicate posted journal receipt: {journal_id}")
        source_pair = (source_type, source_id)
        if source_pair in source_pairs:
            raise QualificationFailure(
                f"duplicate financial recognition receipt: {source_type}/{source_id}"
            )
        event_ids.add(source_event_id)
        source_pairs.add(source_pair)
        source_ids.add(source_id)
        by_journal[journal_id] = raw
    return by_journal, source_ids


def _validate_entries(
    simulation: dict[str, Any],
    expected: dict[str, str],
    operational_ids: set[str],
    company_id: str,
    branch_id: str,
) -> None:
    accounting = simulation.get("accounting")
    if not isinstance(accounting, dict):
        raise QualificationFailure(f"{simulation.get('simulation_id')}: accounting receipt missing")
    if accounting.get("status") != "PASS":
        raise QualificationFailure(f"{simulation.get('simulation_id')}: accounting status is not PASS")
    actual = accounting.get("actual")
    if not isinstance(actual, dict):
        raise QualificationFailure(f"{simulation.get('simulation_id')}: actual accounting facts missing")
    for field, expected_value in expected.items():
        if _decimal(actual.get(field), f"{simulation.get('simulation_id')}.{field}") != Decimal(expected_value):
            raise QualificationFailure(f"{simulation.get('simulation_id')}: {field} does not reconcile")
    if _decimal(accounting.get("unexplained_variance"), "unexplained_variance") != Decimal("0.00"):
        raise QualificationFailure(f"{simulation.get('simulation_id')}: unexplained variance is non-zero")
    component_sources: set[str] = set()
    components = accounting.get("components")
    if not isinstance(components, dict):
        raise QualificationFailure("accounting.components is missing")
    for name in ("revenue", "inventory_cogs", "labor", "commission"):
        component = components.get(name)
        if not isinstance(component, dict):
            raise QualificationFailure(f"accounting.components.{name} is missing")
        amount = _decimal(component.get("amount"), f"accounting.components.{name}.amount")
        source_ids = component.get("source_ids")
        if not isinstance(source_ids, list):
            raise QualificationFailure(f"accounting.components.{name}.source_ids is missing")
        if amount != Decimal("0.00") and not source_ids:
            raise QualificationFailure(
                f"accounting.components.{name}.source_ids is missing for a non-zero component"
            )
        component_sources.update(
            _require_string(value, f"accounting.components.{name}.source_ids")
            for value in source_ids
        )
    ar_payment = components.get("ar_payment")
    if not isinstance(ar_payment, dict):
        raise QualificationFailure("accounting.components.ar_payment is missing")
    ar_source_ids = ar_payment.get("source_ids")
    if not isinstance(ar_source_ids, list) or not ar_source_ids:
        raise QualificationFailure("accounting.components.ar_payment.source_ids is missing")
    component_sources.update(
        _require_string(value, "accounting.components.ar_payment.source_ids")
        for value in ar_source_ids
    )
    if not component_sources.issubset(operational_ids):
        raise QualificationFailure("accounting component source is not an operational identity")
    posting_receipts, posting_source_ids = _validate_posting_receipts(
        accounting, operational_ids, company_id, branch_id
    )
    if not component_sources.issubset(posting_source_ids):
        missing = sorted(component_sources - posting_source_ids)
        raise QualificationFailure(
            "accounting components lack source-linked posted receipts: "
            + ", ".join(missing)
        )
    entries = accounting.get("entries")
    if not isinstance(entries, list) or not entries:
        raise QualificationFailure(f"{simulation.get('simulation_id')}: journal entries missing")
    debits = Decimal("0.00")
    credits = Decimal("0.00")
    for entry in entries:
        if not isinstance(entry, dict):
            raise QualificationFailure("journal entry is not an object")
        _require_string(entry.get("entry_id"), "entry_id")
        source_type = _require_string(entry.get("source_type"), "source_type")
        source_id = _require_string(entry.get("source_id"), "source_id")
        if source_id not in operational_ids:
            raise QualificationFailure("journal entry is not traced to an operational identity")
        journal_id = _require_string(entry.get("journal_id"), "journal_id")
        source_event_id = _require_string(entry.get("source_event_id"), "source_event_id")
        posting = posting_receipts.get(journal_id)
        if posting is None:
            raise QualificationFailure("journal entry has no matching posted journal receipt")
        if (
            posting.get("source_type") != source_type
            or posting.get("source_id") != source_id
            or posting.get("source_event_id") != source_event_id
        ):
            raise QualificationFailure("journal entry is not bound to its posted source receipt")
        debit = _decimal(entry.get("debit"), "entry.debit")
        credit = _decimal(entry.get("credit"), "entry.credit")
        if debit < 0 or credit < 0 or (debit == 0 and credit == 0) or (debit > 0 and credit > 0):
            raise QualificationFailure(f"{simulation.get('simulation_id')}: invalid journal line")
        debits += debit
        credits += credit
    if debits != credits:
        raise QualificationFailure(f"{simulation.get('simulation_id')}: journal is unbalanced")
    if {str(entry.get("journal_id")) for entry in entries} != set(posting_receipts):
        raise QualificationFailure(
            "journal entries do not cover exactly the posted journal receipts"
        )


def validate_receipt(manifest: dict[str, Any], receipt: dict[str, Any], candidate_sha: str) -> dict[str, Any]:
    if receipt.get("contract") != SOURCE_CONTRACT:
        raise QualificationFailure("receipt is not the Golden Workflow #001 contract")
    if receipt.get("application_candidate") != candidate_sha:
        raise QualificationFailure("operational receipt is bound to a different application candidate")
    rows = receipt.get("simulations")
    if not isinstance(rows, list) or len(rows) != SCENARIO_COUNT:
        raise QualificationFailure("Golden Workflow #001 does not contain exactly 100 simulations")
    expected = {row["scenario_id"]: row for row in manifest["scenarios"]}
    seen_source_ids: set[str] = set()
    seen_entry_ids: set[str] = set()
    results: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise QualificationFailure("simulation receipt is not an object")
        scenario_id = _require_string(row.get("scenario_id"), "simulation_id")
        if scenario_id not in expected:
            raise QualificationFailure(f"unexpected simulation {scenario_id}")
        if row.get("authenticated_rendered_ui") is not True:
            raise QualificationFailure(f"{scenario_id}: rendered authenticated UI evidence missing")
        golden = row.get("golden_workflow")
        if not isinstance(golden, dict) or golden.get("status") != "PASS":
            raise QualificationFailure(
                f"{scenario_id}: Golden Workflow status is not PASS; GAP evidence cannot be promoted"
            )
        company_id = _require_string(row.get("company_id"), f"{scenario_id}.company_id")
        branch_id = _require_string(row.get("branch_id"), f"{scenario_id}.branch_id")
        operational = row.get("operational")
        if not isinstance(operational, dict):
            raise QualificationFailure(f"{scenario_id}: operational receipt missing")
        for key in ("customer_id", "job_id", "estimate_id", "invoice_id", "payment_id", "inventory_issue_id", "timekeeping_entry_id", "lia_report_id"):
            value = _require_string(operational.get(key), f"{scenario_id}.{key}")
            if value in seen_source_ids:
                raise QualificationFailure(f"duplicate originating transaction identity: {value}")
            seen_source_ids.add(value)
        _validate_entries(
            row,
            expected[scenario_id]["expected"],
            set(operational.values()),
            company_id,
            branch_id,
        )
        for entry in row["accounting"]["entries"]:
            entry_id = str(entry["entry_id"])
            if entry_id in seen_entry_ids:
                raise QualificationFailure(f"duplicate accounting entry: {entry_id}")
            seen_entry_ids.add(entry_id)
        results.append({"scenario_id": scenario_id, "status": "PASS"})
    if len({item["scenario_id"] for item in results}) != SCENARIO_COUNT:
        raise QualificationFailure("duplicate or missing scenario IDs")
    return {
        "contract": CONTRACT,
        "application_candidate": candidate_sha,
        "source_receipt_contract": SOURCE_CONTRACT,
        "scenario_count": SCENARIO_COUNT,
        "operational_passes": SCENARIO_COUNT,
        "accounting_passes": SCENARIO_COUNT,
        "unexplained_variance": "0.00",
        "unbalanced_entries": 0,
        "duplicate_financial_recognition": 0,
        "status": "PASS",
        "scenario_results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--operational-receipt", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest = build_manifest(args.candidate)
        args.manifest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        args.manifest.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        args.manifest.chmod(0o600)
        if args.operational_receipt is None:
            raise QualificationFailure("Golden Workflow #001 receipt is required; no accounting PASS is issued")
        source = _read_object(args.operational_receipt)
        result = validate_receipt(manifest, source, args.candidate)
        result["manifest_sha256"] = manifest["manifest_sha256"]
        result["source_receipt_sha256"] = hashlib.sha256(args.operational_receipt.read_bytes()).hexdigest()
        args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        args.output.chmod(0o600)
        print(json.dumps(result, sort_keys=True))
        return 0
    except QualificationFailure as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
