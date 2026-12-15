"""Post Golden Workflow source facts after rendered technician actions.

The browser must issue job materials before accounting can derive a material
source fact. This helper consumes only the authenticated API and browser
receipts from the same disposable tenant; it never creates operational data.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys

_RUNNER_PATH = Path(__file__).with_name("application-integration-acceptance.py")
_RUNNER_SPEC = importlib.util.spec_from_file_location(
    "twelvehats_application_integration_acceptance", _RUNNER_PATH
)
if _RUNNER_SPEC is None or _RUNNER_SPEC.loader is None:
    raise RuntimeError(f"unable to load acceptance runner: {_RUNNER_PATH}")
_RUNNER = importlib.util.module_from_spec(_RUNNER_SPEC)
sys.modules[_RUNNER_SPEC.name] = _RUNNER
_RUNNER_SPEC.loader.exec_module(_RUNNER)

from twelvehats_application_integration_acceptance import (  # noqa: E402
    AcceptanceFailure,
    accounting_source_posting_flow,
    login,
    read_json,
    rotate_acceptance_session,
)


def write_json(path: Path, value: dict[str, object]) -> None:
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise AcceptanceFailure(f"unsafe receipt custody: {path}")
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    path.chmod(0o600)


def owner_access_token(base_url: str, credentials: dict[str, object]) -> str:
    """Use the campaign's protected session bundle when available.

    The API phase already authenticates the owner and rotates this bundle for
    each scenario. Re-authenticating once per post-browser step would consume
    the application's real login rate limit and make a long qualification
    campaign appear to be an application failure.
    """
    bundle_path_value = os.environ.get("GOLDEN_OWNER_SESSION_BUNDLE_FILE")
    if bundle_path_value:
        bundle_path = Path(bundle_path_value)
        if bundle_path.is_symlink() or not bundle_path.is_file() or bundle_path.stat().st_mode & 0o077:
            raise AcceptanceFailure("reusable owner session custody is unsafe")
        try:
            bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise AcceptanceFailure("reusable owner session custody is unavailable") from error
        if not isinstance(bundle, dict) or not isinstance(bundle.get("refresh_token"), str):
            raise AcceptanceFailure("reusable owner session custody is invalid")
        rotated = rotate_acceptance_session(base_url, bundle)
        bundle_path.write_text(json.dumps(rotated, sort_keys=True) + "\n", encoding="utf-8")
        bundle_path.chmod(0o600)
        return str(rotated["access_token"])
    owner = login(base_url, str(credentials["email"]), str(credentials["password"]))
    return str(owner["access_token"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credential-file", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--browser-receipt", type=Path, required=True)
    parser.add_argument("--golden-receipt", type=Path)
    args = parser.parse_args()

    api_receipt = read_json(args.receipt)
    browser_receipt = read_json(args.browser_receipt)
    golden = api_receipt.get("golden_workflow")
    browser_ids = browser_receipt.get("scenario_ids")
    if not isinstance(golden, dict) or not isinstance(browser_ids, dict):
        raise AcceptanceFailure("Golden API/browser receipts lack scenario identities")
    for field in ("company_id", "branch_id", "job_id", "employee_id"):
        if str(golden.get("scenario_ids", {}).get(field)) != str(browser_ids.get(field)):
            raise AcceptanceFailure(f"Golden API/browser identity mismatch: {field}")
    material_issue_id = browser_receipt.get("inventory_issue_id")
    if not isinstance(material_issue_id, str) or not material_issue_id:
        raise AcceptanceFailure("rendered browser receipt lacks material issue identity")
    checks = golden.get("checks")
    if not isinstance(checks, dict):
        raise AcceptanceFailure("Golden receipt lacks governed checks")
    commission_check = checks.get("commission_eligibility")
    commission_id = (
        commission_check.get("commission_id")
        if isinstance(commission_check, dict)
        else None
    )
    compensation_check = checks.get("hourly_compensation_eligibility")
    compensation_id = (
        compensation_check.get("authority_id")
        if isinstance(compensation_check, dict)
        else None
    )
    labor_check = checks.get("job_specific_timekeeping")
    commission_only = (
        isinstance(golden.get("scenario_dimensions"), dict)
        and golden["scenario_dimensions"].get("compensation") == "commission_only"
    )
    labor_interval_id = (
        labor_check.get("interval_id") if isinstance(labor_check, dict) else None
    ) or browser_receipt.get("job_labor_interval_id")
    labor_source_event_id = (
        labor_check.get("stop_event_id") if isinstance(labor_check, dict) else None
    ) or browser_receipt.get("job_labor_stop_event_id")
    if (
        not commission_only
        and (not isinstance(labor_interval_id, str) or not isinstance(labor_source_event_id, str))
    ):
        raise AcceptanceFailure(
            "Golden receipt lacks authoritative job labor interval and stop-event identities"
        )
    invoice_id = golden.get("invoice_id") or browser_receipt.get("invoice_id")
    payment_id = golden.get("payment_id") or browser_receipt.get("payment_id")
    if not isinstance(invoice_id, str) or not invoice_id:
        raise AcceptanceFailure("Golden rendered receipt lacks the created Invoice identity")
    if not isinstance(payment_id, str) or not payment_id:
        raise AcceptanceFailure("Golden rendered receipt lacks the recorded payment identity")
    credentials = read_json(args.credential_file)
    owner_token = owner_access_token(args.base_url, credentials)
    accounting = accounting_source_posting_flow(
        args.base_url,
        owner_token=owner_token,
        company_id=str(golden["scenario_ids"]["company_id"]),
        branch_id=str(golden["scenario_ids"]["branch_id"]),
        invoice_id=invoice_id,
        payment_id=payment_id,
        material_issue_id=material_issue_id,
        labor_interval_id=labor_interval_id,
        labor_source_event_id=labor_source_event_id,
        labor_not_applicable=commission_only,
        commission_id=str(commission_id) if commission_id else None,
        compensation_authority_id=str(compensation_id) if compensation_id else None,
        rule_prefix="golden",
    )
    golden["accounting_source_posting"] = accounting
    golden.pop("accounting_source_posting_pending", None)
    golden["status"] = "PASS" if accounting.get("status") == "PASS" else "GAP"
    api_receipt["golden_workflow"] = golden
    api_receipt["accounting_source_posting"] = accounting
    write_json(args.receipt, api_receipt)
    if args.golden_receipt is not None:
        write_json(args.golden_receipt, golden)
    print(json.dumps({
        "status": "PASS",
        "material_receipt_id": accounting.get("material_receipt_id"),
        "labor_receipt_id": accounting.get("labor_receipt_id"),
    }))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AcceptanceFailure as error:
        raise SystemExit(f"FAIL: {error}")
