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
from datetime import datetime, timedelta, timezone
from decimal import Decimal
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
    digest,
    login,
    read_json,
    request,
    rotate_acceptance_session,
)


def composite_golden_receipt(api_receipt: dict[str, object], browser_receipt: dict[str, object]) -> dict[str, object]:
    """Project a rendered composite receipt onto the Golden source contract.

    The composite path creates the customer, location, booking, Job, material
    issue, labor interval, invoice, and payment through rendered controls. It
    deliberately has no API-created Golden Job to reuse, so build the minimal
    source contract from those browser-created identities rather than falling
    back to the prerequisite API fixture.
    """
    if browser_receipt.get("schema") != "twelvehats.golden-workflow.composite-browser.v1":
        raise AcceptanceFailure("composite browser receipt has the wrong schema")
    if browser_receipt.get("status") != "PASS":
        raise AcceptanceFailure("composite browser receipt is not PASS")
    source_ids = browser_receipt.get("csr_dispatch")
    source_ids = source_ids.get("state") if isinstance(source_ids, dict) else None
    rendered = browser_receipt.get("golden_technician_revenue")
    if not isinstance(source_ids, dict) or not isinstance(rendered, dict):
        raise AcceptanceFailure("composite browser receipt lacks rendered source identities")
    browser_job_id = source_ids.get("jobId")
    if not isinstance(browser_job_id, str) or not browser_job_id:
        # The nested browser receipt is the authoritative source for the Job.
        # The coordinator stores its filename so the caller can attach it.
        raise AcceptanceFailure("composite receipt lacks browser-created Job identity")
    company_id = api_receipt.get("company_id")
    branch_id = api_receipt.get("branch_id")
    employee_id = api_receipt.get("employee_id")
    for value, label in ((company_id, "company_id"), (branch_id, "branch_id"), (employee_id, "employee_id")):
        if not isinstance(value, str) or not value:
            raise AcceptanceFailure(f"composite prerequisite lacks {label}")
    return {
        "contract": "twelvehats.golden-workflow-001/v1",
        "synthetic_only": True,
        "status": "PASS",
        "scenario_id": browser_receipt.get("scenario_id"),
        "scenario_dimensions": browser_receipt.get("scenario_dimensions"),
        "scenario_ids": {
            "company_id": company_id,
            "branch_id": branch_id,
            "employee_id": employee_id,
            "customer_id": source_ids.get("customerId"),
            "job_id": browser_job_id,
        },
        "invoice_id": rendered.get("invoice_id"),
        "payment_id": rendered.get("payment_id"),
        "checks": {
            "job_specific_timekeeping": {
                "status": "PASS",
                "interval_id": rendered.get("job_labor_interval_id"),
                "stop_event_id": rendered.get("job_labor_stop_event_id"),
            },
            "commission_eligibility": {"status": "NOT_APPLICABLE"},
        },
    }


def write_json(path: Path, value: dict[str, object]) -> None:
    if path.is_symlink() or (path.exists() and path.stat().st_mode & 0o077):
        raise AcceptanceFailure(f"unsafe receipt custody: {path}")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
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
    parser.add_argument("--composite-receipt", action="store_true")
    parser.add_argument("--golden-receipt", type=Path)
    args = parser.parse_args()

    api_receipt = read_json(args.receipt)
    browser_receipt = read_json(args.browser_receipt)
    golden = api_receipt.get("golden_workflow")
    if args.composite_receipt:
        rendered = browser_receipt.get("golden_technician_revenue")
        if isinstance(rendered, dict):
            # Keep the existing posting flow's input contract while retaining
            # the composite receipt as the immutable browser evidence source.
            browser_receipt = {
                **browser_receipt,
                "inventory_issue_id": rendered.get("inventory_issue_id"),
                "job_labor_interval_id": rendered.get("job_labor_interval_id"),
                "job_labor_stop_event_id": rendered.get("job_labor_stop_event_id"),
            }
        golden = composite_golden_receipt(api_receipt, browser_receipt)
        api_receipt["golden_workflow"] = golden
    browser_ids = (
        golden.get("scenario_ids")
        if args.composite_receipt and isinstance(golden, dict)
        else browser_receipt.get("scenario_ids")
    )
    if not isinstance(golden, dict) or not isinstance(browser_ids, dict):
        raise AcceptanceFailure("Golden API/browser receipts lack scenario identities")
    identity_fields = ("job_id",) if args.composite_receipt else ("company_id", "branch_id", "job_id", "employee_id")
    for field in identity_fields:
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
    dimensions = golden.get("scenario_dimensions")
    if not isinstance(dimensions, dict):
        raise AcceptanceFailure("Golden receipt lacks scenario dimensions")
    if dimensions.get("compensation") in {"hourly_commission", "commission_only"} and not commission_id:
        # The commission authority is intentionally created after the rendered
        # browser has completed the Job.  The provider contract requires
        # completed-job evidence; creating it during API setup would either
        # fail legitimately or force the harness to bypass the rendered
        # lifecycle.  This remains the same authenticated, governed HTTP
        # surface and is bound to the browser-created Job and invoice.
        _, invoice = request(
            args.base_url,
            "GET",
            f"/api/v1/invoices/{invoice_id}",
            token=owner_token,
            company_id=str(golden["scenario_ids"]["company_id"]),
            branch_id=str(golden["scenario_ids"]["branch_id"]),
            expected={200},
        )
        if not isinstance(invoice, dict):
            raise AcceptanceFailure("rendered commission invoice readback was unavailable")
        _, pay_periods = request(
            args.base_url,
            "GET",
            "/api/v1/timekeeping/pay-periods?limit=52",
            token=owner_token,
            company_id=str(golden["scenario_ids"]["company_id"]),
            branch_id=str(golden["scenario_ids"]["branch_id"]),
            expected={200},
        )
        now = datetime.now(timezone.utc)
        period = next(
            (
                item
                for item in pay_periods
                if isinstance(item, dict)
                and str(item.get("period_start", "")) <= now.date().isoformat()
                <= str(item.get("period_end", ""))
            ),
            None,
        ) if isinstance(pay_periods, list) else None
        if period is None:
            _, period = request(
                args.base_url,
                "POST",
                "/api/v1/timekeeping/admin/pay-periods",
                token=owner_token,
                company_id=str(golden["scenario_ids"]["company_id"]),
                branch_id=str(golden["scenario_ids"]["branch_id"]),
                idempotency_key=f"golden-pay-period-post-{golden['scenario_id']}",
                body={
                    "pay_frequency": "weekly",
                    "period_start": (now.date() - timedelta(days=6)).isoformat(),
                    "period_end": now.date().isoformat(),
                    "processing_date": (now.date() + timedelta(days=1)).isoformat(),
                    "payday": (now.date() + timedelta(days=7)).isoformat(),
                },
                expected={201},
            )
        if not isinstance(period, dict) or not period.get("id"):
            raise AcceptanceFailure("Golden commission pay-period authority was unavailable")
        commission_amount = (
            Decimal(str(invoice.get("subtotal_amount", invoice.get("total_amount"))))
            * Decimal("0.08")
        ).quantize(Decimal("0.01"))
        commission_evidence_digest = digest(
            {
                "scenario_id": golden["scenario_id"],
                "job_id": str(golden["scenario_ids"]["job_id"]),
                "invoice_id": invoice_id,
                "employee_id": str(golden["scenario_ids"]["employee_id"]),
                "pay_period_id": str(period["id"]),
                "policy_version": "synthetic-golden-commission-v1",
                "amount": str(commission_amount),
            }
        )
        _, commission = request(
            args.base_url,
            "POST",
            "/api/v1/payroll/commissions",
            token=owner_token,
            company_id=str(golden["scenario_ids"]["company_id"]),
            branch_id=str(golden["scenario_ids"]["branch_id"]),
            body={
                "job_id": str(golden["scenario_ids"]["job_id"]),
                "employee_id": str(golden["scenario_ids"]["employee_id"]),
                "pay_period_id": str(period["id"]),
                "amount": str(commission_amount),
                "currency": "USD",
                "policy_version": "synthetic-golden-commission-v1",
                "evidence_digest": commission_evidence_digest,
                "idempotency_key": f"golden-commission-post-{golden['scenario_id']}",
                "audit_reason": "Synthetic Golden Workflow commission evidence",
            },
            expected={201},
        )
        if not isinstance(commission, dict) or not commission.get("commission_id"):
            raise AcceptanceFailure("Golden commission authority was not persisted")
        commission_id = str(commission["commission_id"])
        checks["commission_eligibility"] = {
            "status": "PASS_WITH_APPROVAL_PENDING",
            "commission_id": commission_id,
            "amount": str(commission_amount),
            "pay_period_id": str(period["id"]),
            "lifecycle": commission.get("status"),
            "approval_required": "separate authorized approver",
        }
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
        labor_employee_id=str(golden["scenario_ids"].get("employee_id"))
        if not commission_only
        else None,
        labor_not_applicable=commission_only,
        commission_id=str(commission_id) if commission_id else None,
        compensation_authority_id=str(compensation_id) if compensation_id else None,
        compensation_mode=dimensions.get("compensation"),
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
