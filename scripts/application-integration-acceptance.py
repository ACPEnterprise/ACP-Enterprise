#!/usr/bin/env python3
"""Exercise the assembled application through its real HTTP surface.

This gate is intentionally small and disposable.  It uses a credential file
created by the isolated acceptance harness and never accepts credentials on
the command line or prints them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from time import sleep
from uuid import uuid4


class AcceptanceFailure(RuntimeError):
    pass


ACCEPTANCE_REQUEST_TIMEOUT_SECONDS = 60


def read_json(path: Path) -> dict[str, object]:
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise AcceptanceFailure("acceptance credential or receipt custody is unsafe")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise AcceptanceFailure("acceptance input is unavailable or invalid") from error
    if not isinstance(value, dict):
        raise AcceptanceFailure("acceptance input must be an object")
    return value


def request(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    company_id: str | None = None,
    branch_id: str | None = None,
    idempotency_key: str | None = None,
    body: dict[str, object] | None = None,
    expected: set[int] | None = None,
) -> tuple[int, dict[str, object] | list[object]]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if company_id:
        headers["X-Company-ID"] = company_id
    if branch_id:
        headers["X-Branch-ID"] = branch_id
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    payload = None if body is None else json.dumps(body).encode("utf-8")
    request_obj = urllib.request.Request(
        f"{base_url.rstrip('/')}/{path.lstrip('/')}",
        data=payload,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(
            request_obj, timeout=ACCEPTANCE_REQUEST_TIMEOUT_SECONDS
        ) as response:
            status = response.status
            raw = response.read()
    except urllib.error.HTTPError as error:
        status = error.code
        raw = error.read()
    except (OSError, urllib.error.URLError) as error:
        raise AcceptanceFailure(
            f"assembled application endpoint is unavailable: {method} {path}"
        ) from error
    try:
        value = json.loads(raw or b"{}")
    except json.JSONDecodeError as error:
        raise AcceptanceFailure(
            f"endpoint returned non-JSON status {status}"
        ) from error
    if not isinstance(value, (dict, list)):
        raise AcceptanceFailure(
            f"endpoint returned an invalid JSON value status {status}"
        )
    if expected is not None and status not in expected:
        raise AcceptanceFailure(
            f"unexpected status {status} for {method} {path}: {value}"
        )
    return status, value


def digest(document: object) -> str:
    """Return a stable SHA-256 digest for sealed synthetic evidence."""
    return hashlib.sha256(
        json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def seed_payroll_browser_fixture(
    base_url: str,
    *,
    owner_token: str,
    company_id: str,
    branch_id: str,
    employee_id: str,
    period: dict[str, object],
    suffix: str,
) -> None:
    """Prepare ordinary approved Payroll inputs in the disposable tenant.

    This is qualification data only.  It uses the same authenticated setup
    APIs as an operator and never runs, pays, posts, files, or remits payroll.
    A second synthetic Company Administrator approves drafted authorities so
    the fixture exercises the governed approval boundary.
    """
    approver_email = f"payroll-approver-{suffix}@example.test"
    approver_password = secrets.token_urlsafe(24) + "Aa1!"
    _, approver = request(
        base_url,
        "POST",
        "/api/v1/workforce/administration/employee-onboarding",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "request_key": f"payroll-approver-{suffix}",
            "first_name": "Payroll",
            "last_name": "Approver",
            "email": approver_email,
            "phone": "7275550111",
            "branch_id": branch_id,
            "access_profile": "ADMINISTRATOR",
            "temporary_password": approver_password,
            "confirm_temporary_password": approver_password,
            "require_password_change": False,
        },
        expected={201},
    )
    if not isinstance(approver, dict) or not approver.get("employee_id"):
        raise AcceptanceFailure("Payroll browser fixture approver onboarding failed")
    approver_employee_id = str(approver["employee_id"])
    _, approver_detail = request(
        base_url,
        "GET",
        f"/api/v1/workforce/administration/employees/{approver_employee_id}",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(approver_detail, dict) or not isinstance(
        approver_detail.get("authorization_version"), int
    ):
        raise AcceptanceFailure("Payroll browser fixture approver permissions were unavailable")
    inherited = {
        str(item["code"])
        for item in approver_detail.get("permissions", [])
        if isinstance(item, dict) and item.get("authority") != "DENIED" and item.get("code")
    }
    inherited.update(
        {
            "COMPANY_PAYROLL_POLICY_MANAGE",
            "COMPANY_PAYROLL_POLICY_APPROVE",
            "COMPANY_PAYROLL_COMPENSATION_MANAGE",
            "COMPANY_PAYROLL_COMPENSATION_APPROVE",
            "COMPANY_PAYROLL_TAX_AUTHORITY_MANAGE",
            "COMPANY_PAYROLL_TAX_AUTHORITY_APPROVE",
            "COMPANY_PAYROLL_DEDUCTION_AUTHORITY_MANAGE",
            "COMPANY_PAYROLL_DEDUCTION_AUTHORITY_APPROVE",
            "COMPANY_TIMEKEEPING_APPROVE",
        }
    )
    request(
        base_url,
        "PUT",
        f"/api/v1/workforce/administration/employees/{approver_employee_id}/permissions",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "access_profile": "CUSTOM",
            "permission_codes": sorted(inherited),
            "expected_authorization_version": approver_detail["authorization_version"],
        },
        expected={200},
    )
    approver_login = login(base_url, approver_email, approver_password)
    approver_token = str(approver_login["access_token"])
    period_start = str(period["period_start"])

    policy_status, policy = request(
        base_url,
        "POST",
        "/api/v1/payroll/operator/policy/draft",
        token=approver_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "policy_version": 1,
            "effective_start": period_start,
            "pay_frequency": "weekly",
            # The disposable flow creates the period before this policy so
            # the period has already resolved its fallback schedule. Bind the
            # policy to that immutable period identity; production admission
            # must continue to reject real schedule mismatches.
            "schedule_definition_id": str(period["schedule_definition_id"]),
            "schedule_version": int(period["schedule_version"]),
            "regular_earning_categories": ["approved_hours_worked"],
            "overtime": {
                "weekly_threshold_minutes": 2400,
                "daily_threshold_minutes": None,
                "multiplier": "1.5",
                "double_time_threshold_minutes": None,
                "double_time_multiplier": None,
                "workweek_start_day": 5,
                "workweek_start_time": "00:00",
                "included_earning_categories": ["approved_hours_worked"],
                "excluded_earning_categories": ["pto", "vacation", "sick", "holiday", "other_leave"],
            },
            "break_treatment": "exclude_recorded_approved_unpaid_breaks",
            "leave_category_refs": [],
            "holiday_policy_ref": None,
            "pto_policy_ref": None,
            "salaried_time_requirement": "not_required",
            "minimum_increment_minutes": None,
            "rounding_rule": None,
            "pre_finalization_correction_treatment": "append_only_correction_reapproval_and_reseal",
            "post_finalization_adjustment_treatment": "append_only_retroactive_adjustment_required",
            "post_payment_adjustment_treatment": "append_only_post_payment_adjustment_required",
            "cutoff_rule": "all_time_submitted_and_manager_approved_before_calculation",
            "required_time_approvals": 1,
            "compensation_authority_required": True,
            "payroll_run_approval_mode": "single_authorized_user",
            "audit_reason": "Disposable rendered Payroll qualification fixture",
        },
        expected={200},
    )
    if policy_status != 200 or not isinstance(policy, dict) or not policy.get("id"):
        raise AcceptanceFailure("Payroll browser fixture policy draft failed")
    request(
        base_url,
        "POST",
        f"/api/v1/payroll/operator/policy/{policy['id']}/approve",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )

    _, compensation = request(
        base_url,
        "POST",
        f"/api/v1/payroll/setup/employees/{employee_id}/compensations",
        token=approver_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "effective_start": period_start,
            "compensation_type": "hourly",
            "hourly_rate": "25.00",
            "additional_earning_types": [],
            "audit_reason": "Disposable rendered Payroll qualification fixture",
        },
        expected={201},
    )
    if not isinstance(compensation, dict) or not compensation.get("id"):
        raise AcceptanceFailure("Payroll browser fixture compensation draft failed")
    request(
        base_url,
        "POST",
        f"/api/v1/payroll/setup/compensations/{compensation['id']}/approve",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )

    protected_w4 = {
        "filing_status": "single_or_married_filing_separately",
        "step_2_checked": False,
        "step_3_credits": "0",
        "step_4a_other_income": "0",
        "step_4b_deductions": "0",
        "step_4c_extra_withholding": "0",
        "social_security_wages_ytd": "0",
        "medicare_wages_ytd": "0",
    }
    authorities = (
        ("tax", "federal_income_tax"),
        ("tax", "social_security_employee"),
        ("tax", "medicare_employee"),
        ("employer_contribution", "social_security_employer"),
        ("employer_contribution", "medicare_employer"),
    )
    for domain, authority_key in authorities:
        _, authority = request(
            base_url,
            "POST",
            f"/api/v1/payroll/setup/employees/{employee_id}/inputs",
            token=approver_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "domain": domain,
                "authority_key": authority_key,
                "applicability": "required",
                "effective_start": period_start,
                "jurisdiction_reference": "US-FL",
                "calculation_basis": "federal_2026",
                "public_parameters": {},
                "protected_values": protected_w4,
                "audit_reason": "Disposable rendered Payroll qualification fixture",
            },
            expected={201},
        )
        if not isinstance(authority, dict) or not authority.get("id"):
            raise AcceptanceFailure(f"Payroll browser fixture authority draft failed: {authority_key}")
        request(
            base_url,
            "POST",
            f"/api/v1/payroll/setup/inputs/{authority['id']}/approve",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )

    start = date.fromisoformat(period_start)
    for offset in range(7):
        work_date = start + timedelta(days=offset)
        _, entry = request(
            base_url,
            "POST",
            "/api/v1/timekeeping/entries/manual",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            idempotency_key=f"payroll-browser-time-{suffix}-{work_date.isoformat()}",
            body={
                "employee_id": employee_id,
                "work_date": work_date.isoformat(),
                "timezone": "America/New_York",
                "approved_duration_minutes": 480,
                "reason": "Disposable rendered Payroll qualification fixture",
            },
            expected={200},
        )
        if not isinstance(entry, dict) or not entry.get("revision_id"):
            raise AcceptanceFailure("Payroll browser fixture time entry failed")
        revision_id = str(entry["revision_id"])
        _, submitted = request(
            base_url,
            "POST",
            f"/api/v1/timekeeping/entries/{revision_id}/submit",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
        if not isinstance(submitted, dict) or not submitted.get("revision_id"):
            raise AcceptanceFailure("Payroll browser fixture time submission failed")
        revision_id = str(submitted["revision_id"])
        request(
            base_url,
            "POST",
            f"/api/v1/timekeeping/entries/{revision_id}/approve",
            # The seeded technician is represented by the owner-created
            # employee record in this disposable tenant.  Approval must be
            # performed by the separate synthetic approver, matching the
            # production rule that an employee cannot approve their own time.
            token=approver_token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )

    # Keep the synthetic approver outside the payroll-eligible roster used by
    # the rendered workflow. The approval actor remains auditable, while
    # Select All represents only the seeded payroll employee with complete
    # hours and withholding evidence.
    request(
        base_url,
        "POST",
        f"/api/v1/workforce/administration/employees/{approver_employee_id}/deactivate",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "effective_date": date.today().isoformat(),
            "reason": "Disposable rendered Payroll qualification approver",
        },
        expected={200},
    )


def golden_workflow_flow(
    base_url: str,
    *,
    owner_token: str,
    technician_token: str,
    company_id: str,
    branch_id: str,
    customer_id: str,
    location_id: str,
    employee_id: str,
    appointment_id: str,
    job_id: str,
    source_snapshot_id: str | None = None,
) -> dict[str, object]:
    """Exercise the bounded synthetic Golden Workflow #001 contract."""

    def next_lifecycle_timestamp(record: dict[str, object]) -> str:
        """Keep synthetic lifecycle evidence monotonic with persisted state.

        The application intentionally rejects evidence that precedes the
        database's ``updated_at``.  Under a long campaign, database commit
        time can be a few milliseconds ahead of the client wall clock, so a
        plain ``datetime.now()`` can be rejected even though the transition
        is the next legitimate step.  Derive the next timestamp from the
        returned record without weakening the server-side validation.
        """
        candidate = datetime.now(timezone.utc) + timedelta(seconds=1)
        raw_updated_at = record.get("updated_at")
        if isinstance(raw_updated_at, str):
            try:
                persisted = datetime.fromisoformat(raw_updated_at.replace("Z", "+00:00"))
                if persisted.tzinfo is not None and persisted >= candidate:
                    candidate = persisted + timedelta(microseconds=1)
            except ValueError:
                pass
        return candidate.isoformat()

    scenario_id = os.environ.get("GOLDEN_SCENARIO_ID", "")
    dimensions = {}
    raw_dimensions = os.environ.get("GOLDEN_SCENARIO_DIMENSIONS")
    if raw_dimensions:
        try:
            parsed_dimensions = json.loads(raw_dimensions)
        except json.JSONDecodeError as error:
            raise AcceptanceFailure("Golden scenario dimensions are invalid JSON") from error
        if not isinstance(parsed_dimensions, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in parsed_dimensions.items()
        ):
            raise AcceptanceFailure("Golden scenario dimensions must be string key/value pairs")
        dimensions = parsed_dimensions
    suffix = uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    # Campaign scenarios must exercise the real capacity rules without
    # competing for the same disposable calendar slot.  Keep every slot in
    # the configured 30-day horizon and leave a full interval between jobs so
    # the campaign remains valid when run sequentially against one database.
    scenario_number = 1
    if scenario_id:
        try:
            scenario_number = max(1, int(scenario_id.rsplit("-", 1)[-1]))
        except ValueError as error:
            raise AcceptanceFailure("Golden scenario identifier is invalid") from error
    slot_index = (scenario_number - 1) % 8
    day_offset = 1 + (scenario_number - 1) // 8
    window_start = (now + timedelta(days=day_offset)).replace(
        hour=8 + (slot_index * 2), minute=0, second=0, microsecond=0
    )
    window_end = window_start + timedelta(minutes=60)
    checks: dict[str, object] = {}

    # Golden material lineage must originate in the same rendered estimate ->
    # approval -> Job path that the browser later exercises.  The disposable
    # runtime's revenue-cycle setup supplies a governed Price Book snapshot;
    # schedule the converted Job through the public composite operations route
    # instead of linking records directly in the database.
    if source_snapshot_id is None:
        raise AcceptanceFailure(
            "Golden workflow requires a governed estimate snapshot before material qualification"
        )
    estimate = request(
        base_url,
        "POST",
        "/api/v1/estimates",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "customer_id": customer_id,
            "service_location_id": location_id,
            "proposal_title": "Synthetic Golden Workflow approved estimate",
            "customer_message": "Synthetic technician workflow qualification only.",
            "terms": "Synthetic acceptance terms",
            "expires_at": (now + timedelta(days=14)).isoformat(),
            "lines": [{
                "snapshot_id": source_snapshot_id,
                "title": "Synthetic service with material",
                "description": "Governed material lineage for the rendered workflow.",
            }],
        },
        expected={201},
    )[1]
    estimate = request(
        base_url,
        "POST",
        f"/api/v1/estimates/{estimate['id']}/send",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "expected_version": int(estimate["version"]),
            # Use a fresh timestamp after the create response.  A fixed
            # now+1 value captured before network/database work can be older
            # than the persisted Estimate.updated_at on a slower disposable
            # runtime and would correctly be rejected as backwards evidence.
            "occurred_at": next_lifecycle_timestamp(estimate),
        },
        expected={200},
    )[1]
    estimate = request(
        base_url,
        "POST",
        f"/api/v1/estimates/{estimate['id']}/view",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "expected_version": int(estimate["version"]),
            "occurred_at": next_lifecycle_timestamp(estimate),
        },
        expected={200},
    )[1]
    estimate = request(
        base_url,
        "POST",
        f"/api/v1/estimates/{estimate['id']}/approve",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "expected_version": int(estimate["version"]),
            "customer_name": "Synthetic Golden Workflow Customer",
            "customer_email": "golden-customer@example.invalid",
            "customer_comment": "Synthetic approval only.",
            "evidence_reference": f"golden-estimate-{suffix}",
            "signature_method": "typed_name",
            "electronic_signature_consent": True,
            "occurred_at": next_lifecycle_timestamp(estimate),
        },
        expected={200},
    )[1]
    conversion = request(
        base_url,
        "POST",
        f"/api/v1/estimates/{estimate['id']}/convert-to-job",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "expected_version": int(estimate["version"]),
            "idempotency_key": f"golden-estimate-job-{suffix}",
            "job_type_code": dimensions.get("service_category", "golden_workflow_service"),
            "customer_reported_problem": (
                f"Synthetic {dimensions.get('service_category', 'service')} request requiring material."
            ),
        },
        expected={200, 201},
    )[1]
    converted_job_id = str(conversion["job_id"])
    # The setup flow already occupies the next technician window.  Schedule
    # the rendered Golden job in a later, non-overlapping window so dispatch
    # exercises the real conflict rules instead of creating an artificial
    # self-conflict between the two acceptance fixtures.
    next_slot_minutes = ((now.minute // 30) + 1) * 30
    scheduled_start = now.replace(minute=0, second=0, microsecond=0) + timedelta(
        minutes=next_slot_minutes
    )
    scheduled = request(
        base_url,
        "POST",
        f"/api/v1/operations/jobs/{converted_job_id}/schedule",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "request_id": str(uuid4()),
            "expected_job_version": 1,
            "branch_id": branch_id,
            "customer_id": customer_id,
            "service_location_id": location_id,
            "arrival_window_start_at": (
                scheduled_start + timedelta(hours=2)
            ).isoformat(),
            "arrival_window_end_at": (
                scheduled_start + timedelta(hours=3)
            ).isoformat(),
            "expected_duration_minutes": 60,
            "capacity_units": "1.00",
            "reserve_capacity": False,
        },
        expected={201},
    )[1]
    scheduled_job = scheduled["job"]
    scheduled_appointment = scheduled["appointment"]
    converted_job = request(
        base_url,
        "POST",
        f"/api/v1/jobs/{converted_job_id}/activate",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={"expected_version": int(scheduled_job["concurrency_version"])},
        expected={200},
    )[1]
    job_id = converted_job_id
    appointment_id = str(scheduled_appointment["id"])
    request(
        base_url,
        "PUT",
        f"/api/v1/workforce/administration/employees/{employee_id}/field-readiness",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "window_start_at": scheduled_start.isoformat(),
            "window_end_at": (
                scheduled_start + timedelta(hours=3)
            ).isoformat(),
            "reason": "Synthetic Golden Workflow rendered qualification window",
        },
        expected={200},
    )
    _, eligible = request(
        base_url,
        "GET",
        f"/api/v1/dispatch/appointments/{appointment_id}/eligible-technicians",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not any(
        isinstance(item, dict) and str(item.get("employee_id")) == employee_id
        for item in eligible
    ):
        raise AcceptanceFailure("Golden converted Job technician eligibility was unavailable")
    assignment_status, assignment = request(
        base_url,
        "GET",
        f"/api/v1/dispatch/appointments/{appointment_id}/assignment",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200, 404},
    )
    if assignment_status == 404:
        assignment = request(
            base_url,
            "POST",
            f"/api/v1/dispatch/appointments/{appointment_id}/assignment",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "employee_id": employee_id,
                "reason": "Synthetic Golden Workflow rendered qualification",
                "idempotency_key": f"golden-assignment-{suffix}",
                "override_reason_code": "dispatcher_override",
            },
            expected={200},
        )[1]
    if str(assignment.get("primary_employee_id")) != employee_id:
        raise AcceptanceFailure("Golden converted Job assignment did not preserve technician identity")

    # The field workflow requires technician arrival evidence before work may
    # start. Exercise the same two authenticated mobile actions as the
    # rendered technician UI instead of bypassing the execution guard.
    _, en_route_assignment = request(
        base_url,
        "POST",
        f"/api/v1/dispatch/appointments/{appointment_id}/assignment/arrival",
        token=technician_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "state": "en_route",
            "expected_version": int(assignment["version"]),
            "idempotency_key": f"golden-arrival-en-route-{suffix}",
        },
        expected={200},
    )
    _, arrived_assignment = request(
        base_url,
        "POST",
        f"/api/v1/dispatch/appointments/{appointment_id}/assignment/arrival",
        token=technician_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "state": "arrived",
            "expected_version": int(en_route_assignment["version"]),
            "idempotency_key": f"golden-arrival-arrived-{suffix}",
        },
        expected={200},
    )
    if arrived_assignment.get("arrival_state") != "arrived":
        raise AcceptanceFailure("Golden technician arrival evidence was not persisted")
    checks["technician_arrival_evidence"] = {
        "status": "PASS",
        "en_route_version": int(en_route_assignment["version"]),
        "arrived_version": int(arrived_assignment["version"]),
    }

    item_status, item = request(
        base_url,
        "PUT",
        # Keep the disposable inventory item deterministically bound to the
        # governed Price Book component declared by price_book_fixture_flow.
        # The material-readiness guard intentionally fails closed when these
        # source identities do not match.
        "/api/v1/inventory/items/GOLDEN-MATERIAL",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "name": "Synthetic Golden Workflow valve",
            "stocking_unit": "each",
            "allow_fractional": False,
        },
        expected={200, 409},
    )
    if item_status == 409:
        _, overview = request(
            base_url,
            "GET",
            f"/api/v1/inventory/overview?branch_id={branch_id}",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
        item = next(
            (
                candidate
                for candidate in overview.get("items", [])
                if isinstance(candidate, dict)
                and str(candidate.get("code", "")).upper() == "GOLDEN-MATERIAL"
            ),
            None,
        )
    if not isinstance(item, dict) or not item.get("id"):
        raise AcceptanceFailure("Golden inventory item was not available after refresh")
    _, location = request(
        base_url,
        "POST",
        "/api/v1/inventory/locations",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "code": f"GOLDEN-{suffix}",
            "name": "Synthetic Golden Workflow stockroom",
            "location_type": "warehouse",
        },
        expected={201},
    )
    item_id = str(item["id"])
    location_id = str(location["id"])
    material_quantity = {
        "on_hand": 2,
        "partial_stock": 1,
        "purchase_required": 3,
    }.get(dimensions.get("inventory"), 2)
    material_unit_cost = {
        "on_hand": "42.5000",       # 2 × 42.50 = 85.00
        "partial_stock": "145.0000",  # 1 × 145.00 = 145.00
        "purchase_required": "86.6667",  # 3 × 86.6667 → 260.00 at cents
    }.get(dimensions.get("inventory"), "42.5000")
    request(
        base_url,
        "POST",
        "/api/v1/inventory/adjustments",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "item_id": item_id,
            "location_id": location_id,
            "reason": "found",
            "quantity_delta": "10",
            "note": "Synthetic Golden Workflow opening quantity",
            "occurred_at": now.isoformat(),
            "idempotency_key": f"golden-adjustment-{suffix}",
            "unit_cost": material_unit_cost,
            "currency": "USD",
            "valuation_method": "specific_identification",
        },
        expected={201},
    )
    _, reservation = request(
        base_url,
        "POST",
        "/api/v1/inventory/reservations",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "item_id": item_id,
            "location_id": location_id,
            "quantity": str(material_quantity),
            "demand_type": "job",
            "demand_id": job_id,
            "idempotency_key": f"golden-reservation-{suffix}",
        },
        expected={201},
    )
    reservation_id = str(reservation["id"])
    _, allocation = request(
        base_url,
        "POST",
        f"/api/v1/inventory/reservations/{reservation_id}/allocations",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "quantity": str(material_quantity),
            "allow_partial": False,
            "expected_version": int(reservation["version"]),
            "idempotency_key": f"golden-allocation-{suffix}",
        },
        expected={201},
    )
    # Rendered browser qualification must perform the material issue through
    # the technician UI.  Leave the reservation allocated but unissued for
    # that phase; the API-only path retains its direct issue/readback check.
    browser_acceptance = os.environ.get("GOLDEN_BROWSER_ACCEPTANCE", "").lower() == "true"
    material_issue = None
    if not browser_acceptance:
        _, material_issue = request(
            base_url,
            "POST",
            f"/api/v1/inventory/reservations/{reservation_id}/issues",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "branch_id": branch_id,
                "allocation_id": allocation["id"],
                "item_id": item_id,
                "location_id": location_id,
                # Allocation evidence records the reservation version before
                # the allocation transition.  Material issue must use the
                # current post-allocation version, preserving optimistic
                # concurrency.
                "expected_reservation_version": int(allocation["reservation_version"]) + 1,
                "occurred_at": now.isoformat(),
                "idempotency_key": f"golden-material-issue-{suffix}",
            },
            expected={201},
        )
    _, overview = request(
        base_url,
        "GET",
        f"/api/v1/inventory/overview?branch_id={branch_id}",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    quantity = next(
        (
            row
            for row in overview.get("quantities", [])
            if row.get("item_id") == item_id and row.get("location_id") == location_id
        ),
        None,
    )
    if not isinstance(quantity, dict):
        raise AcceptanceFailure("Golden inventory quantity readback was unavailable")
    expected_on_hand = f"{10 - material_quantity}.000000" if not browser_acceptance else "10.000000"
    expected_reserved = "0.000000" if not browser_acceptance else f"{material_quantity}.000000"
    expected_available = expected_on_hand if not browser_acceptance else f"{10 - material_quantity}.000000"
    if (
        str(quantity.get("on_hand")) != expected_on_hand
        or str(quantity.get("reserved")) != expected_reserved
        or str(quantity.get("available")) != expected_available
    ):
        raise AcceptanceFailure(f"Golden inventory readback was incorrect: {quantity}")
    checks["material_reservation_issue_inventory_reduction"] = {
        "status": "PASS_READY_FOR_RENDERED_ISSUE" if browser_acceptance else "PASS",
        "item_id": item_id,
        "reservation_id": reservation_id,
        "allocation_id": str(allocation["id"]),
        "material_issue_id": str(material_issue["id"]) if material_issue else None,
        "on_hand": str(quantity["on_hand"]),
        "reserved": str(quantity["reserved"]),
        "available": str(quantity["available"]),
        "issued_quantity": str(material_quantity) if material_issue else "0",
    }

    if browser_acceptance:
        # The rendered browser owns clocking, completion, invoicing, and
        # payment.  Compensation authority is setup evidence, however, and
        # must exist before the browser creates the authoritative labor
        # interval that the post-browser accounting verifier consumes.
        compensation_type = (
            "salaried"
            if dimensions.get("compensation") == "salary_nonexempt"
            else "commission_only"
            if dimensions.get("compensation") == "commission_only"
            else "hourly"
        )
        compensation_body = {
            "effective_start": now.date().isoformat(),
            "compensation_type": compensation_type,
            "hourly_rate": "25.00" if compensation_type == "hourly" else None,
            "salary_amount": "52000.00" if compensation_type == "salaried" else None,
            "salary_frequency": "annual" if compensation_type == "salaried" else None,
            "recurring_components": (
                [{
                    "kind": "job_labor_hourly_equivalent",
                    "hourly_rate": "35.00",
                    "basis": "synthetic-golden-nonexempt-labor-authority-v1",
                    "evidence_digest": digest({
                        "scenario_id": suffix,
                        "employee_id": employee_id,
                        "salary_amount": "52000.00",
                        "hourly_rate": "35.00",
                        "basis": "synthetic-golden-nonexempt-labor-authority-v1",
                    }),
                }]
                if dimensions.get("compensation") == "salary_nonexempt"
                else []
            ),
            "additional_earning_types": (
                ["commission"]
                if dimensions.get("compensation") in {"hourly_commission", "commission_only"}
                else []
            ),
            "audit_reason": "Synthetic Golden Workflow compensation qualification",
        }
        _, compensation = request(
            base_url,
            "POST",
            f"/api/v1/payroll/setup/employees/{employee_id}/compensations",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=compensation_body,
            expected={201},
        )
        authority_id = str(compensation["id"])
        checks["hourly_compensation_eligibility"] = {
            "status": "PASS_WITH_APPROVAL_PENDING",
            "authority_id": authority_id,
            "lifecycle": "draft",
            "approval_required": "separate authorized approver",
        }
        if dimensions.get("compensation") not in {"hourly_commission", "commission_only"}:
            checks["commission_eligibility"] = {
                "status": "NOT_APPLICABLE",
                "authority_id": authority_id,
                "additional_earning_types": [],
            }
        # Leave the governed Job at the rendered browser handoff boundary:
        # activated, assigned, arrived, and backed by an allocated reservation.
        # The browser must perform clocking, field evidence, completion,
        # invoicing, and payment itself; completing this Job here would make
        # the rendered Start work control correctly disappear.
        return {
            "contract": "twelvehats.golden-workflow-001/v1",
            "status": "GAP",
            "synthetic_only": True,
            "job_id": job_id,
            "appointment_id": appointment_id,
            "invoice_id": None,
            "payment_id": None,
            "scenario_id": scenario_id or None,
            "scenario_dimensions": dimensions,
            "checks": checks,
        }

    start = request(
        base_url,
        "POST",
        "/api/v1/timekeeping/me/job-clock",
        token=technician_token,
        company_id=company_id,
        branch_id=branch_id,
        idempotency_key=f"golden-time-start-{suffix}",
        body={"action": "start", "job_id": job_id, "appointment_id": appointment_id},
        expected={200},
    )[1]
    # The persisted interval contract requires a positive whole-second duration;
    # keep this synthetic disposable path on the real HTTP surface without
    # introducing a test-only timestamp or backend override.
    sleep(1.1)
    stop = request(
        base_url,
        "POST",
        "/api/v1/timekeeping/me/job-clock",
        token=technician_token,
        company_id=company_id,
        branch_id=branch_id,
        idempotency_key=f"golden-time-stop-{suffix}",
        body={"action": "stop", "job_id": job_id, "appointment_id": appointment_id},
        expected={200},
    )[1]
    interval = stop.get("completed_interval")
    if not isinstance(interval, dict) or interval.get("job_id") != job_id:
        raise AcceptanceFailure("Golden job-specific timekeeping readback was unavailable")
    checks["job_specific_timekeeping"] = {
        "status": "PASS",
        "start_event_id": str(start["event_id"]),
        "stop_event_id": str(stop["event_id"]),
        "interval_id": str(interval["interval_id"]),
        "job_id": job_id,
    }

    # Complete the same governed Job before creating the source-backed invoice.
    # This keeps the Golden workflow on the normal customer-to-cash lifecycle;
    # no invoice or payment identifier is synthesized for reconciliation.
    _, current_job = request(
        base_url,
        "GET",
        f"/api/v1/jobs/{job_id}",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(current_job, dict):
        raise AcceptanceFailure("Golden Job readback before completion was unavailable")
    persisted_status = str(current_job.get("status", ""))
    if persisted_status == "ready":
        _, started_job = request(
            base_url,
            "POST",
            f"/api/v1/jobs/{job_id}/start",
            token=technician_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": int(current_job["concurrency_version"])},
            expected={200},
        )
    elif persisted_status == "in_progress":
        started_job = current_job
    elif persisted_status == "completed":
        started_job = current_job
    else:
        raise AcceptanceFailure(
            f"Golden Job cannot enter completion from persisted status {persisted_status!r}"
        )
    if str(started_job.get("status", "")) == "completed":
        completed_job = started_job
    else:
        _, field_state = request(
            base_url,
            "GET",
            f"/api/v1/technician/jobs/{job_id}",
            token=technician_token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
        if not isinstance(field_state, dict):
            raise AcceptanceFailure("Golden field state was unavailable before completion")
        _, noted_state = request(
            base_url,
            "POST",
            f"/api/v1/technician/jobs/{job_id}/notes",
            token=technician_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "note_type": "work_performed",
                "content": "Synthetic Golden Workflow work completed; material installed and tested.",
                "idempotency_key": f"golden-work-summary-{suffix}",
                "expected_job_version": int(field_state["job_version"]),
                "expected_assignment_version": int(field_state["assignment_version"]),
            },
            expected={200},
        )
        _, approved_state = request(
            base_url,
            "POST",
            f"/api/v1/technician/jobs/{job_id}/customer-approval",
            token=technician_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "disposition": "approved",
                "customer_name": "Synthetic Golden Workflow Customer",
                "reason": None,
                "idempotency_key": f"golden-customer-disposition-{suffix}",
                "expected_job_version": int(noted_state["job_version"]),
                "expected_assignment_version": int(noted_state["assignment_version"]),
            },
            expected={200},
        )
        if not approved_state.get("completion_ready"):
            raise AcceptanceFailure(
                "Golden field completion remained blocked after technician evidence"
            )
        _, completed_job = request(
            base_url,
            "POST",
            f"/api/v1/jobs/{job_id}/complete",
            token=technician_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": int(approved_state["job_version"])},
            expected={200},
        )
    if not isinstance(completed_job, dict) or completed_job.get("status") != "completed":
        raise AcceptanceFailure("Golden Job did not complete before invoicing")

    _, golden_invoice = request(
        base_url,
        "POST",
        "/api/v1/invoices",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "estimate_id": str(estimate["id"]),
            "job_id": job_id,
            "due_date": (now.date() + timedelta(days=30)).isoformat(),
            "terms": "Net 30 — synthetic Golden Workflow terms",
            "idempotency_key": f"golden-invoice-{suffix}",
        },
        expected={201},
    )
    _, golden_invoice = request(
        base_url,
        "POST",
        f"/api/v1/invoices/{golden_invoice['id']}/issue",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "expected_version": int(golden_invoice["version"]),
            "idempotency_key": f"golden-invoice-issue-{suffix}",
            "occurred_at": now.isoformat(),
        },
        expected={200},
    )
    if not isinstance(golden_invoice, dict) or golden_invoice.get("status") not in {
        "issued", "partially_paid", "paid"
    }:
        raise AcceptanceFailure("Golden Invoice did not issue with an authoritative status")
    _, golden_invoice = request(
        base_url,
        "GET",
        f"/api/v1/invoices/{golden_invoice['id']}",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    golden_total = Decimal(str(golden_invoice["total_amount"]))
    _, golden_payment = request(
        base_url,
        "POST",
        f"/api/v1/invoices/{golden_invoice['id']}/manual-payments",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "expected_version": int(golden_invoice["version"]),
            "idempotency_key": f"golden-payment-{suffix}",
            "occurred_at": now.isoformat(),
            "amount": str(golden_total),
            "payment_method": "cash",
            "reference": f"GOLDEN CASH {suffix[-6:]}",
        },
        expected={201},
    )
    payment_record = golden_payment.get("payment") if isinstance(golden_payment, dict) else None
    if not isinstance(payment_record, dict):
        payment_record = golden_payment
    if not isinstance(payment_record, dict) or not payment_record.get("id"):
        raise AcceptanceFailure("Golden payment receipt was not persisted")
    checks["source_backed_invoice_payment"] = {
        "status": "PASS",
        "invoice_id": str(golden_invoice["id"]),
        "payment_id": str(payment_record["id"]),
        "invoice_total": str(golden_total),
        "payment_amount": str(golden_total),
        "settlement_state": payment_record.get("settlement_state"),
        "accounting_state": payment_record.get("accounting_state"),
    }

    commission_authority = None
    commission_only = dimensions.get("compensation") == "commission_only"
    commission_enabled = dimensions.get("compensation") == "hourly_commission"
    if commission_enabled or commission_only:
        _, pay_periods = request(
            base_url,
            "GET",
            "/api/v1/timekeeping/pay-periods?limit=52",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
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
                base_url,
                "POST",
                "/api/v1/timekeeping/admin/pay-periods",
                token=owner_token,
                company_id=company_id,
                branch_id=branch_id,
                idempotency_key=f"golden-pay-period-{suffix}",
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
            Decimal(str(golden_invoice["subtotal_amount"])) * Decimal("0.08")
        ).quantize(Decimal("0.01"))
        commission_evidence_digest = digest(
            {
                "job_id": job_id,
                "invoice_id": str(golden_invoice["id"]),
                "employee_id": employee_id,
                "pay_period_id": str(period["id"]),
                "policy_version": "synthetic-golden-commission-v1",
                "amount": str(commission_amount),
            }
        )
        _, commission_authority = request(
            base_url,
            "POST",
            "/api/v1/payroll/commissions",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "job_id": job_id,
                "employee_id": employee_id,
                "pay_period_id": str(period["id"]),
                "amount": str(commission_amount),
                "currency": "USD",
                "policy_version": "synthetic-golden-commission-v1",
                "evidence_digest": commission_evidence_digest,
                "idempotency_key": f"golden-commission-{suffix}",
                "audit_reason": "Synthetic Golden Workflow commission evidence",
            },
            expected={201},
        )
        if not isinstance(commission_authority, dict) or not commission_authority.get("commission_id"):
            raise AcceptanceFailure("Golden commission authority was not persisted")
        commission_authority_id = str(commission_authority["commission_id"])
        checks["commission_eligibility"] = {
            "status": "PASS_WITH_APPROVAL_PENDING",
            "commission_id": commission_authority_id,
            "amount": str(commission_amount),
            "pay_period_id": str(period["id"]),
            "lifecycle": commission_authority["status"],
            "approval_required": "separate authorized approver",
        }

    compensation_type = (
        "salaried"
        if dimensions.get("compensation") == "salary_nonexempt"
        else "commission_only"
        if dimensions.get("compensation") == "commission_only"
        else "hourly"
    )
    compensation_body = {
        "effective_start": now.date().isoformat(),
        "compensation_type": compensation_type,
        "hourly_rate": "25.00" if compensation_type == "hourly" else None,
        "salary_amount": "52000.00" if compensation_type == "salaried" else None,
        "salary_frequency": "annual" if compensation_type == "salaried" else None,
        "recurring_components": (
            [{
                "kind": "job_labor_hourly_equivalent",
                "hourly_rate": "35.00",
                "basis": "synthetic-golden-nonexempt-labor-authority-v1",
                "evidence_digest": digest({
                    "scenario_id": suffix,
                    "employee_id": employee_id,
                    "salary_amount": "52000.00",
                    "hourly_rate": "35.00",
                    "basis": "synthetic-golden-nonexempt-labor-authority-v1",
                }),
            }]
            if dimensions.get("compensation") == "salary_nonexempt"
            else []
        ),
        "additional_earning_types": (
            ["commission"]
            if commission_enabled or dimensions.get("compensation") == "commission_only"
            else []
        ),
        "audit_reason": "Synthetic Golden Workflow compensation qualification",
    }
    _, compensation = request(
        base_url,
        "POST",
        f"/api/v1/payroll/setup/employees/{employee_id}/compensations",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body=compensation_body,
        expected={201},
    )
    authority_id = str(compensation["id"])
    _, setup = request(
        base_url,
        "GET",
        f"/api/v1/payroll/setup/employees/{employee_id}",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    compensation_rows = setup.get("compensations", [])
    draft = next(
        (
            row
            for row in compensation_rows
            if isinstance(row, dict) and str(row.get("id")) == authority_id
        ),
        None,
    )
    if not isinstance(draft, dict) or draft.get("lifecycle") != "draft":
        raise AcceptanceFailure(
            "Golden compensation draft readback did not preserve pending approval"
        )
    checks["hourly_compensation_eligibility"] = {
        "status": "PASS_WITH_APPROVAL_PENDING",
        "authority_id": authority_id,
        "lifecycle": draft["lifecycle"],
        "approval_required": "separate authorized approver",
    }
    if commission_enabled:
        if draft.get("additional_earning_types") != ["commission"]:
            raise AcceptanceFailure(
                "Golden commission compensation was not preserved in the authority draft"
            )
        checks["commission_eligibility"] = {
            "status": "PASS_WITH_APPROVAL_PENDING",
            "authority_id": authority_id,
            "commission_id": (
                str(commission_authority["commission_id"])
                if isinstance(commission_authority, dict)
                else None
            ),
            "additional_earning_types": draft["additional_earning_types"],
            "lifecycle": draft["lifecycle"],
            "approval_required": "separate authorized approver",
        }
    elif commission_only:
        checks["commission_eligibility"] = {
            "status": "PASS_WITH_APPROVAL_PENDING",
            "authority_id": authority_id,
            "commission_id": (
                str(commission_authority["commission_id"])
                if isinstance(commission_authority, dict)
                else None
            ),
            "additional_earning_types": draft.get("additional_earning_types", []),
            "lifecycle": draft["lifecycle"],
            "approval_required": "separate authorized approver",
        }
    else:
        checks["commission_eligibility"] = {
            "status": "NOT_APPLICABLE",
            "authority_id": authority_id,
            "additional_earning_types": [],
        }

    start_date = (now.date() - timedelta(days=1)).isoformat()
    end_date = now.date().isoformat()
    readbacks: dict[str, object] = {}

    def readback(name: str, path: str) -> None:
        status, value = request(
            base_url,
            "GET",
            path,
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200, 404, 409, 422, 500, 503},
        )
        readbacks[name] = {"status_code": status, "available": status == 200}
        if status != 200 and isinstance(value, dict):
            readbacks[name]["detail"] = value.get("detail", "unavailable")

    readback("trial_balance", f"/api/v1/accounting/reports/trial-balance?as_of={end_date}")
    readback("income_statement", f"/api/v1/accounting/reports/income-statement?start_date={start_date}&end_date={end_date}")
    readback("luminary_source_readiness", f"/api/v1/luminary/source-readiness?start={start_date}&end={end_date}")
    readback("luminary_owner_economics", f"/api/v1/luminary/owner-economics?start={start_date}&end={end_date}")
    readback("beacon_system_readiness", "/api/v1/beacon/system-readiness")
    readback("beacon_evaluation_readiness", "/api/v1/beacon/evaluation-readiness")
    readback("lia_readiness", "/api/v1/lia/readiness")
    readback("lia_briefing", "/api/v1/lia/briefing")
    checks["accounting_profitability_intelligence_readback"] = {
        "status": "PASS_WITH_AVAILABILITY_MATRIX",
        "readbacks": readbacks,
        "hardcoded_answers": False,
    }
    return {
        "contract": "twelvehats.golden-workflow-001/v1",
        "status": "GAP",
        "synthetic_only": True,
        "job_id": job_id,
        "appointment_id": appointment_id,
        "invoice_id": str(golden_invoice["id"]),
        "payment_id": str(payment_record["id"]),
        "scenario_id": scenario_id or None,
        "scenario_dimensions": dimensions,
        "checks": checks,
    }


def login(base_url: str, email: str, password: str) -> dict[str, object]:
    for attempt in range(2):
        status, result = request(
            base_url,
            "POST",
            "/api/v1/auth/login",
            body={
                "email": email,
                "password": password,
                "device_label": "isolated-acceptance",
            },
            expected={200, 429},
        )
        if status == 429:
            # Honor the application's five-minute login window in the
            # disposable qualification runtime. This is deliberately a wait,
            # not a rate-limit bypass or production configuration change.
            sleep(301)
            continue
        if not isinstance(result, dict) or not isinstance(result.get("access_token"), str):
            raise AcceptanceFailure("login response did not contain an access token")
        return result
    raise AcceptanceFailure("login remained rate limited after bounded retry")


def rotate_acceptance_session(base_url: str, token_bundle: dict[str, object]) -> dict[str, object]:
    refresh_token = token_bundle.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise AcceptanceFailure("acceptance session custody lacks a refresh token")
    _, result = request(
        base_url,
        "POST",
        "/api/v1/auth/refresh",
        body={"refresh_token": refresh_token},
        expected={200},
    )
    if not isinstance(result, dict) or not isinstance(result.get("access_token"), str):
        raise AcceptanceFailure("refresh response did not contain an access token")
    if not isinstance(result.get("refresh_token"), str):
        raise AcceptanceFailure("refresh response did not contain a rotated refresh token")
    return result


def tenant_headers(
    company: dict[str, object],
) -> tuple[str, str]:
    company_id = str(company["id"])
    branches = company.get("branches")
    if (
        not isinstance(branches, list)
        or not branches
        or not isinstance(branches[0], dict)
    ):
        raise AcceptanceFailure("authenticated company has no discoverable branch")
    branch_id = str(branches[0]["id"])
    return company_id, branch_id


def price_book_fixture_flow(
    base_url: str,
    *,
    token: str,
    company_id: str,
    branch_id: str,
) -> dict[str, object]:
    """Create only the governed Price Book snapshot required by rendered flows."""

    def mutate(method: str, path: str, body: dict[str, object]) -> dict[str, object]:
        _, result = request(
            base_url,
            method,
            path,
            token=token,
            company_id=company_id,
            branch_id=branch_id,
            body=body,
            expected={200, 201},
        )
        if not isinstance(result, dict):
            raise AcceptanceFailure(f"Price Book fixture endpoint returned no object: {path}")
        return result

    suffix = uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    category = mutate(
        "POST",
        "/api/v1/price-book/categories",
        {"code": f"GOLDEN{suffix}", "name": "Synthetic qualification services"},
    )
    tax = mutate(
        "POST",
        "/api/v1/price-book/tax-classifications",
        {
            "code": f"GOLDENTAX{suffix}",
            "name": "Synthetic qualification tax",
            "taxable": True,
        },
    )
    item = mutate(
        "POST",
        "/api/v1/price-book/service-items",
        {
            "branch_id": branch_id,
            "category_id": str(category["id"]),
            "code": f"GOLDENSERVICE{suffix}",
            "name": "Synthetic service qualification",
            "customer_description": "Disposable rendered workflow service.",
        },
    )
    version = mutate(
        "POST",
        f"/api/v1/price-book/service-items/{item['id']}/versions",
        {
            "branch_id": branch_id,
            "tax_classification_id": str(tax["id"]),
            "currency": "USD",
            "unit_price": "950.00",
            "effective_at": now.isoformat(),
            "components": [
                {
                    "component_type": "labor",
                    "code": "GOLDEN-LABOR",
                    "label": "Synthetic technician labor",
                    "quantity": "1.00",
                    "unit_cost": "300.00",
                },
                {
                    "component_type": "material",
                    "code": "GOLDEN-MATERIAL",
                    "label": "Synthetic service material",
                    "quantity": "1.00",
                    "unit_cost": "120.00",
                },
            ],
        },
    )
    mutate(
        "POST",
        f"/api/v1/price-book/versions/{version['id']}/activate",
        {"expected_version": int(version["version"]), "reason": "Disposable rendered qualification"},
    )
    snapshot = mutate(
        "POST",
        f"/api/v1/price-book/service-items/{item['id']}/snapshots",
        {
            "branch_id": branch_id,
            "quantity": "1.00",
            "currency": "USD",
            "effective_at": now.isoformat(),
            "idempotency_key": f"golden-price-book-snapshot-{suffix}",
            "historical": False,
        },
    )
    return {
        "category_id": str(category["id"]),
        "tax_classification_id": str(tax["id"]),
        "service_item_id": str(item["id"]),
        "version_id": str(version["id"]),
        "snapshot_id": str(snapshot["id"]),
    }


def inventory_fixture_flow(
    base_url: str,
    *,
    token: str,
    company_id: str,
    branch_id: str,
) -> dict[str, object]:
    """Seed synthetic stock for a rendered Golden material lineage.

    The browser path creates the customer, estimate, approval, and job.  It
    still needs an authoritative inventory item and stock location before the
    technician can see the normal material-issue control.  This fixture uses
    the public inventory mutations and the exact component code declared by
    ``price_book_fixture_flow``; it does not create a reservation or issue
    material on behalf of the browser.
    """
    suffix = uuid4().hex[:10]
    item_status, item = request(
        base_url,
        "PUT",
        "/api/v1/inventory/items/GOLDEN-MATERIAL",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "name": "Synthetic Golden Workflow material",
            "stocking_unit": "each",
            "allow_fractional": False,
        },
        expected={200, 409},
    )
    if item_status == 409:
        # A seeded Golden browser run may already have created this governed
        # item. Reuse that exact source identity rather than creating a
        # duplicate; the new stock location below remains isolated for the
        # rendered CSR/dispatch reservation path.
        _, overview = request(
            base_url,
            "GET",
            f"/api/v1/inventory/overview?branch_id={branch_id}",
            token=token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
        item = next(
            (
                candidate
                for candidate in overview.get("items", [])
                if isinstance(candidate, dict)
                and str(candidate.get("code", "")).upper() == "GOLDEN-MATERIAL"
            ),
            None,
        )
    if not isinstance(item, dict) or not item.get("id"):
        raise AcceptanceFailure("Golden inventory fixture item was not available")
    location_status, location = request(
        base_url,
        "POST",
        "/api/v1/inventory/locations",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "code": f"GOLDEN-{suffix}",
            "name": "Synthetic Golden Workflow stockroom",
            "location_type": "warehouse",
        },
        expected={201},
    )
    if location_status != 201 or not isinstance(location, dict) or not location.get("id"):
        raise AcceptanceFailure("Golden inventory fixture location was not created")
    adjustment_status, adjustment = request(
        base_url,
        "POST",
        "/api/v1/inventory/adjustments",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "item_id": str(item["id"]),
            "location_id": str(location["id"]),
            "reason": "found",
            "quantity_delta": "10",
            "note": "Synthetic Golden Workflow opening quantity",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "idempotency_key": f"golden-fixture-adjustment-{suffix}",
            "unit_cost": "120.0000",
            "currency": "USD",
            "valuation_method": "specific_identification",
        },
        expected={201},
    )
    if adjustment_status != 201 or not isinstance(adjustment, dict) or not adjustment.get("id"):
        raise AcceptanceFailure("Golden inventory fixture stock adjustment was not created")
    return {
        "item_id": str(item["id"]),
        "item_code": "GOLDEN-MATERIAL",
        "location_id": str(location["id"]),
        "adjustment_id": str(adjustment["id"]),
    }


def revenue_cycle_flow(
    base_url: str,
    *,
    token: str,
    company_id: str,
    branch_id: str,
    customer_id: str,
    location_id: str,
) -> dict[str, object]:
    """Exercise native Customer-to-cash authority with disposable evidence."""

    def mutate(
        method: str,
        path: str,
        body: dict[str, object],
        expected: set[int] | None = None,
    ) -> dict[str, object]:
        _, result = request(
            base_url,
            method,
            path,
            token=token,
            company_id=company_id,
            branch_id=branch_id,
            body=body,
            expected=expected or {200, 201},
        )
        if not isinstance(result, dict):
            raise AcceptanceFailure(
                f"revenue-cycle endpoint returned no object: {path}"
            )
        return result

    suffix = uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    effective_at = now - timedelta(minutes=5)
    category = mutate(
        "POST",
        "/api/v1/price-book/categories",
        {"code": f"ACC{suffix}", "name": "Acceptance services"},
    )
    tax = mutate(
        "POST",
        "/api/v1/price-book/tax-classifications",
        {
            "code": f"TAX{suffix}",
            "name": "Synthetic local service tax",
            "taxable": True,
        },
    )
    item = mutate(
        "POST",
        "/api/v1/price-book/service-items",
        {
            "branch_id": branch_id,
            "category_id": str(category["id"]),
            "code": f"SERVICE{suffix}",
            "name": "Synthetic leak diagnostic",
            "customer_description": "Disposable revenue-cycle acceptance service",
        },
    )
    version = mutate(
        "POST",
        f"/api/v1/price-book/service-items/{item['id']}/versions",
        {
            "branch_id": branch_id,
            "tax_classification_id": str(tax["id"]),
            "currency": "USD",
            "unit_price": "125.00",
            "effective_at": effective_at.isoformat(),
            "components": [
                {
                    "component_type": "labor",
                    "code": "LABOR",
                    "label": "Synthetic technician labor",
                    "quantity": "1.00",
                    "unit_cost": "40.00",
                },
                {
                    "component_type": "material",
                    "code": "MATERIAL",
                    "label": "Synthetic diagnostic material",
                    "quantity": "1.00",
                    "unit_cost": "10.00",
                },
            ],
        },
    )
    mutate(
        "POST",
        f"/api/v1/price-book/versions/{version['id']}/activate",
        {
            "expected_version": int(version["version"]),
            "reason": "Disposable acceptance activation",
        },
    )
    snapshot = mutate(
        "POST",
        f"/api/v1/price-book/service-items/{item['id']}/snapshots",
        {
            "branch_id": branch_id,
            "quantity": "2.00",
            "currency": "USD",
            "effective_at": now.isoformat(),
            "idempotency_key": f"acceptance-snapshot-{suffix}",
            "historical": False,
        },
    )
    mutate(
        "POST",
        "/api/v1/estimates/tax-policies",
        {
            "branch_id": branch_id,
            "tax_classification_id": str(tax["id"]),
            "currency": "USD",
            "rate_basis_points": 700,
            "version": 1,
            "effective_at": effective_at.isoformat(),
        },
    )
    proposal = {
        "branch_id": branch_id,
        "customer_id": customer_id,
        "service_location_id": location_id,
        "proposal_title": "Synthetic leak diagnostic options",
        "customer_message": "Disposable acceptance proposal; no communication sent.",
        "terms": "Synthetic residential terms",
        "expires_at": (now + timedelta(days=14)).isoformat(),
        "lines": [
            {
                "snapshot_id": str(snapshot["id"]),
                "title": "Synthetic leak diagnostic",
                "description": "Two units from the governed Price Book snapshot.",
            }
        ],
        "discount_type": "percentage",
        "discount_value": "10.00",
    }
    estimate = mutate("POST", "/api/v1/estimates", proposal)
    estimate = mutate(
        "POST",
        f"/api/v1/estimates/{estimate['id']}/revisions",
        {
            **proposal,
            "expected_version": int(estimate["version"]),
            "proposal_title": "Synthetic leak diagnostic — revised",
        },
    )

    lifecycle_at = now

    def next_lifecycle_at(record: dict[str, object]) -> str:
        nonlocal lifecycle_at
        candidate = max(
            lifecycle_at + timedelta(seconds=1),
            datetime.now(timezone.utc) + timedelta(seconds=1),
        )
        raw_updated_at = record.get("updated_at")
        if isinstance(raw_updated_at, str):
            try:
                persisted = datetime.fromisoformat(raw_updated_at.replace("Z", "+00:00"))
                if persisted.tzinfo is not None:
                    candidate = max(candidate, persisted + timedelta(microseconds=1))
            except ValueError:
                pass
        lifecycle_at = candidate
        return lifecycle_at.isoformat()

    def estimate_transition(
        action: str, record: dict[str, object]
    ) -> dict[str, object]:
        return mutate(
            "POST",
            f"/api/v1/estimates/{record['id']}/{action}",
            {
                "branch_id": branch_id,
                "expected_version": int(record["version"]),
                "occurred_at": next_lifecycle_at(record),
            },
        )

    estimate = estimate_transition("send", estimate)
    estimate = estimate_transition("view", estimate)
    estimate = mutate(
        "POST",
        f"/api/v1/estimates/{estimate['id']}/approve",
        {
            "branch_id": branch_id,
            "expected_version": int(estimate["version"]),
            "occurred_at": next_lifecycle_at(estimate),
            "customer_name": "Synthetic Acceptance Customer",
            "customer_email": "acceptance-customer@example.invalid",
            "customer_comment": "Synthetic approval only.",
            "evidence_reference": f"synthetic-acceptance-{suffix}",
            "signature_method": "typed_name",
            "electronic_signature_consent": True,
        },
    )
    customer_decision = estimate.get("customer_decision")
    if (
        not isinstance(customer_decision, dict)
        or customer_decision.get("signature_method") != "typed_name"
        or customer_decision.get("electronic_signature_consent") is not True
        or len(str(customer_decision.get("signature_digest", ""))) != 64
    ):
        raise AcceptanceFailure(
            "Estimate approval did not retain digest-bound signature evidence"
        )
    conversion = mutate(
        "POST",
        f"/api/v1/estimates/{estimate['id']}/convert-to-job",
        {
            "branch_id": branch_id,
            "expected_version": int(estimate["version"]),
            "idempotency_key": f"acceptance-estimate-job-{suffix}",
            "job_type_code": "revenue_cycle_acceptance",
            "customer_reported_problem": "Synthetic sold work",
        },
    )
    job = mutate(
        "POST",
        f"/api/v1/jobs/{conversion['job_id']}/activate",
        {"expected_version": 1},
    )
    job = mutate(
        "POST",
        f"/api/v1/jobs/{job['id']}/start",
        {"expected_version": int(job["concurrency_version"])},
    )
    job = mutate(
        "POST",
        f"/api/v1/jobs/{job['id']}/complete",
        {"expected_version": int(job["concurrency_version"])},
    )
    if job.get("status") != "completed":
        raise AcceptanceFailure("sold Job did not reach completed state")
    due_date = (now + timedelta(days=30)).date().isoformat()
    invoice = mutate(
        "POST",
        "/api/v1/invoices",
        {
            "branch_id": branch_id,
            "estimate_id": str(estimate["id"]),
            "job_id": str(job["id"]),
            "due_date": due_date,
            "terms": "Net 30 — synthetic residential terms",
            "idempotency_key": f"acceptance-invoice-{suffix}",
        },
    )
    invoice = mutate(
        "POST",
        f"/api/v1/invoices/{invoice['id']}/issue",
        {
            "branch_id": branch_id,
            "expected_version": int(invoice["version"]),
            "idempotency_key": f"acceptance-issue-{suffix}",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    # Invoice mutations are protected by optimistic concurrency.  A separate
    # authoritative projection may advance the invoice between issue and the
    # first payment (the long campaign exposed this after many scenarios).
    # Re-read through the authenticated application surface immediately before
    # recording payment evidence instead of carrying a potentially stale
    # response version into the next mutation.
    _, refreshed_invoice = request(
        base_url,
        "GET",
        f"/api/v1/invoices/{invoice['id']}",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(refreshed_invoice, dict):
        raise AcceptanceFailure("issued Invoice refresh returned no object")
    invoice = refreshed_invoice
    total = Decimal(str(invoice["total_amount"]))
    first_amount = Decimal("40.00")
    first_payment = mutate(
        "POST",
        f"/api/v1/invoices/{invoice['id']}/manual-payments",
        {
            "branch_id": branch_id,
            "expected_version": int(invoice["version"]),
            "idempotency_key": f"acceptance-cash-{suffix}",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "amount": str(first_amount),
            "payment_method": "cash",
            "reference": f"CASH DRAWER {suffix[-4:]}",
        },
    )
    invoice = first_payment["invoice"]
    if not isinstance(invoice, dict) or invoice.get("status") != "partially_paid":
        raise AcceptanceFailure("partial cash evidence did not preserve Invoice state")
    _, refreshed_invoice = request(
        base_url,
        "GET",
        f"/api/v1/invoices/{invoice['id']}",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(refreshed_invoice, dict):
        raise AcceptanceFailure("partially paid Invoice refresh returned no object")
    invoice = refreshed_invoice
    second_payment = mutate(
        "POST",
        f"/api/v1/invoices/{invoice['id']}/manual-payments",
        {
            "branch_id": branch_id,
            "expected_version": int(invoice["version"]),
            "idempotency_key": f"acceptance-check-{suffix}",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "amount": str(total - first_amount),
            "payment_method": "check",
            "reference": f"CHECK {suffix[-4:]}",
        },
    )
    invoice = second_payment["invoice"]
    if (
        not isinstance(invoice, dict)
        or invoice.get("status") != "paid"
        or Decimal(str(invoice.get("open_amount"))) != 0
    ):
        raise AcceptanceFailure("multiple payments did not close the Invoice exactly")
    _, payment_history = request(
        base_url,
        "GET",
        f"/api/v1/invoices/{invoice['id']}/manual-payments",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(payment_history, list) or len(payment_history) != 2:
        raise AcceptanceFailure("manual payment history did not preserve two receipts")
    if any(
        not isinstance(payment, dict)
        or payment.get("settlement_state") != "not_asserted"
        or payment.get("accounting_state") != "not_posted"
        for payment in payment_history
    ):
        raise AcceptanceFailure(
            "manual payment evidence overstated settlement or posting"
        )
    receipt_id = str(payment_history[-1]["id"])
    _, receipt_document = request(
        base_url,
        "GET",
        f"/api/v1/invoices/{invoice['id']}/manual-payments/{receipt_id}/customer-receipt",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if (
        not isinstance(receipt_document, dict)
        or receipt_document.get("document_type") != "payment_receipt"
        or len(str(receipt_document.get("document_digest", ""))) != 64
        or receipt_document.get("settlement_state") != "not_asserted"
        or receipt_document.get("accounting_state") != "not_posted"
    ):
        raise AcceptanceFailure("Customer payment receipt overstated financial state")

    direct_common: dict[str, object] = {
        "branch_id": branch_id,
        "customer_id": customer_id,
        "service_location_id": location_id,
        "payment_terms_code": "net_30",
        "currency": "USD",
        "due_date": due_date,
        "terms": "Synthetic Net 30 qualification terms; not an All County policy.",
        "discount_type": "fixed",
        "discount_value": "5.00",
        "lines": [
            {
                "line_type": "service",
                "pricing_method": "flat_rate",
                "title": "Synthetic flat-rate additional work",
                "description": "Qualification-only customer-facing service.",
                "quantity": "1.00",
                "unit_price": "100.00",
                "taxable": True,
                "tax_classification_id": str(tax["id"]),
            },
            {
                "line_type": "material",
                "pricing_method": "custom",
                "title": "Synthetic custom material",
                "description": "Qualification-only material quantity.",
                "quantity": "2.00",
                "unit_price": "25.00",
                "taxable": False,
            },
        ],
    }

    def direct_invoice(
        *,
        workflow_type: str,
        billing_type: str,
        sequence: int | None,
        parent_invoice_id: str | None = None,
    ) -> dict[str, object]:
        payload = {
            **direct_common,
            "workflow_type": workflow_type,
            "billing_type": billing_type,
            "contract_reference": f"SYNTHETIC-CONTRACT-{suffix}",
            "billing_sequence": sequence,
            "parent_invoice_id": parent_invoice_id,
            "idempotency_key": f"acceptance-direct-{billing_type}-{suffix}",
        }
        return mutate("POST", "/api/v1/invoices/direct", payload)

    deposit = direct_invoice(
        workflow_type="residential_service",
        billing_type="deposit",
        sequence=None,
    )
    progress = direct_invoice(
        workflow_type="commercial_service",
        billing_type="progress",
        sequence=1,
    )
    final = direct_invoice(
        workflow_type="new_construction",
        billing_type="final",
        sequence=2,
    )
    change_order = direct_invoice(
        workflow_type="commercial_service",
        billing_type="change_order",
        sequence=3,
        parent_invoice_id=str(progress["id"]),
    )
    if {
        deposit.get("billing_type"),
        progress.get("billing_type"),
        final.get("billing_type"),
        change_order.get("billing_type"),
    } != {"deposit", "progress", "final", "change_order"}:
        raise AcceptanceFailure("Direct staged billing authority was incomplete")

    for path in (
        f"/api/v1/invoices/{change_order['id']}/customer-document",
        f"/api/v1/invoices/{change_order['id']}/posting-preview",
    ):
        _, artifact = request(
            base_url,
            "GET",
            path,
            token=token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
        if not isinstance(artifact, dict):
            raise AcceptanceFailure(f"Revenue artifact was unavailable: {path}")
        if (
            path.endswith("customer-document")
            and len(str(artifact.get("document_digest", ""))) != 64
        ):
            raise AcceptanceFailure("Customer Invoice document was not digest-bound")
        if path.endswith("posting-preview") and (
            artifact.get("preview_only") is not True
            or artifact.get("balanced") is not True
            or artifact.get("debit_total") != artifact.get("credit_total")
        ):
            raise AcceptanceFailure("Accounting posting preview was not balanced")

    deposit = mutate(
        "POST",
        f"/api/v1/invoices/{deposit['id']}/issue",
        {
            "branch_id": branch_id,
            "expected_version": int(deposit["version"]),
            "idempotency_key": f"acceptance-deposit-issue-{suffix}",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    credited_deposit = mutate(
        "POST",
        f"/api/v1/invoices/{deposit['id']}/credits",
        {
            "branch_id": branch_id,
            "expected_version": int(deposit["version"]),
            "idempotency_key": f"acceptance-deposit-credit-{suffix}",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "amount": str(deposit["open_amount"]),
            "reason_code": "synthetic_qualification_credit",
        },
    )
    if (
        credited_deposit.get("status") != "paid"
        or Decimal(str(credited_deposit.get("open_amount"))) != 0
    ):
        raise AcceptanceFailure("Authorized credit did not close the synthetic deposit")
    _, balance = request(
        base_url,
        "GET",
        f"/api/v1/invoices/customers/{customer_id}/balance?as_of={now.date().isoformat()}",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(balance, dict) or Decimal(str(balance.get("open_balance"))) != 0:
        raise AcceptanceFailure("Customer receivable balance did not reconcile to zero")
    cross_tenant_status, _ = request(
        base_url,
        "GET",
        f"/api/v1/invoices/{invoice['id']}",
        token=token,
        company_id=str(uuid4()),
        branch_id=branch_id,
        expected={401, 403},
    )
    if cross_tenant_status not in {401, 403}:
        raise AcceptanceFailure("cross-tenant Invoice access was not denied")
    current_revision = estimate.get("current_revision")
    if (
        not isinstance(current_revision, dict)
        or int(current_revision.get("revision_number", 0)) != 2
    ):
        raise AcceptanceFailure(
            "Estimate revision history did not preserve its successor"
        )
    if Decimal(str(current_revision.get("total_amount"))) != total:
        raise AcceptanceFailure("Estimate and Invoice totals did not reconcile")
    return {
        "price_book_item_id": item["id"],
        "snapshot_id": snapshot["id"],
        "estimate_id": estimate["id"],
        "estimate_number": estimate["estimate_number"],
        "estimate_revision": 2,
        "job_id": job["id"],
        "invoice_id": invoice["id"],
        "invoice_number": invoice["invoice_number"],
        "total": str(total),
        "open_balance": "0.00",
        "payment_count": 2,
        "payment_methods": ["cash", "check"],
        "payment_receipt_id": receipt_id,
        "signature_digest": customer_decision["signature_digest"],
        "direct_invoice_id": change_order["id"],
        "direct_invoice_number": change_order["invoice_number"],
        "staged_billing_types": ["deposit", "progress", "final", "change_order"],
        "settlement_state": "not_asserted",
        "accounting_state": "not_posted",
    }


def accounting_source_posting_flow(
    base_url: str,
    *,
    owner_token: str,
    company_id: str,
    branch_id: str,
    invoice_id: str,
    payment_id: str,
    material_issue_id: str | None = None,
    labor_interval_id: str | None = None,
    labor_source_event_id: str | None = None,
    labor_employee_id: str | None = None,
    labor_not_applicable: bool = False,
    commission_id: str | None = None,
    compensation_authority_id: str | None = None,
    compensation_mode: str | None = None,
    rule_prefix: str = "acceptance",
) -> dict[str, object]:
    """Post the real revenue-cycle source facts through governed HTTP seams.

    This deliberately provisions disposable, least-privilege actors in the
    synthetic acceptance company.  It never uses the owner as multiple
    accounting actors and never writes directly to the database.
    """

    def digest(document: object) -> str:
        return hashlib.sha256(
            json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    _, roles = request(
        base_url,
        "GET",
        "/api/v1/company-admin/roles",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(roles, list):
        raise AcceptanceFailure("accounting acceptance role catalog was unavailable")
    baseline_role = next(
        (item for item in roles if isinstance(item, dict) and item.get("code") == "COMPANY_USER"),
        None,
    )
    if not isinstance(baseline_role, dict):
        raise AcceptanceFailure("accounting acceptance baseline role was unavailable")

    _, permissions = request(
        base_url,
        "GET",
        "/api/v1/company-admin/permissions",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(permissions, list):
        raise AcceptanceFailure("accounting acceptance permission catalog was unavailable")
    permission_by_code = {
        str(item["code"]): item
        for item in permissions
        if isinstance(item, dict) and item.get("code")
    }

    actor_specs = (
        ("preparer", ("COMPANY_ACCOUNTING_JOURNAL_PREPARE",)),
        (
            "approver",
            (
                "COMPANY_ACCOUNTING_FINANCE_APPROVE",
                "COMPANY_PAYROLL_COMPENSATION_APPROVE",
            ),
        ),
        ("poster", ("COMPANY_ACCOUNTING_JOURNAL_POST",)),
    )
    actor_tokens: dict[str, str] = {}
    for label, permission_codes in actor_specs:
        permission_ids = []
        for permission_code in permission_codes:
            permission = permission_by_code.get(permission_code)
            if not isinstance(permission, dict):
                raise AcceptanceFailure(f"accounting permission is unavailable: {permission_code}")
            permission_ids.append(str(permission["id"]))
        suffix = uuid4().hex[:12]
        email = f"acceptance-accounting-{label}-{suffix}@example.invalid"
        password = secrets.token_urlsafe(28) + "Aa1!"
        request(
            base_url,
            "POST",
            "/api/v1/identity-onboarding",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "request_key": f"acceptance-accounting-{label}-{suffix}",
                "branch_id": branch_id,
                "first_name": "Acceptance",
                "last_name": f"Accounting {label.title()}",
                "display_name": f"Acceptance Accounting {label.title()}",
                "employee_type": "employee",
                "employee_number_prefix": "EMP-",
                "employee_number_width": 4,
                "role_ids": [str(baseline_role["id"])],
                "additional_permission_ids": permission_ids,
                "login_email": email,
                "admin_password": password,
                "require_password_change": False,
            },
            expected={201},
        )
        actor_tokens[label] = str(login(base_url, email, password)["access_token"])

    if commission_id is not None:
        request(
            base_url,
            "POST",
            f"/api/v1/payroll/commissions/{commission_id}/approve",
            token=actor_tokens["approver"],
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
    if compensation_authority_id is None and not labor_not_applicable:
        # The composite rendered workflow deliberately leaves payroll setup
        # outside the customer/job path.  Labor accounting still requires an
        # approved, effective compensation authority; create that bounded
        # synthetic setup fact here, without creating or mutating any
        # operational customer, job, invoice, payment, or timekeeping record.
        if not isinstance(labor_employee_id, str) or not labor_employee_id:
            raise AcceptanceFailure(
                "job labor accounting requires the rendered employee identity"
            )
        _, setup = request(
            base_url,
            "GET",
            f"/api/v1/payroll/setup/employees/{labor_employee_id}",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
        compensation_rows = setup.get("compensations", []) if isinstance(setup, dict) else []
        desired_type = "salaried" if compensation_mode == "salary_nonexempt" else "hourly"
        existing = next(
            (
                row
                for row in compensation_rows
                if isinstance(row, dict)
                and row.get("lifecycle") == "approved"
                and row.get("compensation_type") == desired_type
            ),
            None,
        ) if isinstance(compensation_rows, list) else None
        if isinstance(existing, dict) and existing.get("id"):
            compensation_authority_id = str(existing["id"])
        else:
            effective_start = date.today().isoformat()
            body = {
                "effective_start": effective_start,
                "compensation_type": desired_type,
                "hourly_rate": "25.00" if desired_type == "hourly" else None,
                "salary_amount": "52000.00" if desired_type == "salaried" else None,
                "salary_frequency": "annual" if desired_type == "salaried" else None,
                "recurring_components": (
                    [{
                        "kind": "job_labor_hourly_equivalent",
                        "hourly_rate": "35.00",
                        "basis": "synthetic-golden-nonexempt-labor-authority-v1",
                        "evidence_digest": digest({
                            "company_id": company_id,
                            "employee_id": labor_employee_id,
                            "compensation_mode": compensation_mode,
                            "basis": "synthetic-golden-nonexempt-labor-authority-v1",
                        }),
                    }]
                    if desired_type == "salaried" else []
                ),
                "audit_reason": "Synthetic Golden Workflow rendered labor authority",
            }
            _, compensation = request(
                base_url,
                "POST",
                f"/api/v1/payroll/setup/employees/{labor_employee_id}/compensations",
                token=owner_token,
                company_id=company_id,
                branch_id=branch_id,
                body=body,
                expected={201},
            )
            if not isinstance(compensation, dict) or not compensation.get("id"):
                raise AcceptanceFailure(
                    "rendered labor compensation authority was not persisted"
                )
            compensation_authority_id = str(compensation["id"])
    if compensation_authority_id is not None:
        request(
            base_url,
            "POST",
            f"/api/v1/payroll/setup/compensations/{compensation_authority_id}/approve",
            token=actor_tokens["approver"],
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )

    _, accounts = request(
        base_url,
        "GET",
        "/api/v1/accounting/accounts",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(accounts, list):
        raise AcceptanceFailure("accounting chart account readback was invalid")

    def choose_exact_account(name: str, *terms: str) -> dict[str, object] | None:
        # Prefer the harness-owned canonical account name before the legacy
        # fuzzy matching below.  A qualification database can contain several
        # valid labor/revenue accounts; choosing by a broad substring can make
        # the same source rule resolve to a different account on the next
        # scenario.  That is an accounting-integrity failure, not a reason to
        # weaken rule verification.
        exact_name = name.lower()
        for item in accounts:
            if (
                isinstance(item, dict)
                and item.get("status") == "active"
                and str(item.get("name", "")).lower() == exact_name
            ):
                return item
        lowered = tuple(term.lower() for term in terms)
        for item in accounts:
            if not isinstance(item, dict) or item.get("status") != "active":
                continue
            text = f"{item.get('code', '')} {item.get('name', '')}".lower()
            if any(term in text for term in lowered):
                return item
        return None

    chart_id = str(accounts[0]["chart_version_id"]) if accounts else None
    if chart_id is None:
        _, chart = request(
            base_url,
            "POST",
            "/api/v1/accounting/charts",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "name": "Synthetic Acceptance Accrual Chart",
                "currency": "USD",
                "accounting_basis": "accrual",
                "source_checksum": digest({"company_id": company_id, "kind": "chart"}),
                "effective_at": datetime.now(timezone.utc).isoformat(),
            },
            expected={201},
        )
        chart_id = str(chart["id"])

    account_specs = (
        ("ar", ("accounts receivable", "receivable", "1100"), "Accounts Receivable", "asset", "debit"),
        ("revenue", ("sales revenue", "service revenue", "revenue", "4000"), "Acceptance Service Revenue", "revenue", "credit"),
        ("clearing", ("payment clearing", "undeposited", "clearing", "1000"), "Acceptance Payment Clearing", "asset", "debit"),
        ("tax", ("sales tax", "tax payable", "2100"), "Acceptance Sales Tax Payable", "liability", "credit"),
        ("inventory", ("inventory asset", "inventory", "stock"), "Acceptance Inventory Asset", "asset", "debit"),
        ("cogs", ("cost of goods", "cogs", "material cost"), "Acceptance Cost of Goods Sold", "expense", "debit"),
        ("commission_expense", ("commission expense", "commissions expense", "commission cost"), "Acceptance Commission Expense", "expense", "debit"),
        ("payroll_liability", ("payroll liability", "payroll liabilities"), "Acceptance Payroll Commission Liability", "liability", "credit"),
        ("labor_expense", ("direct labor expense", "labor expense", "wages expense"), "Acceptance Direct Labor Expense", "expense", "debit"),
    )
    selected_accounts: dict[str, dict[str, object]] = {}
    for key, terms, name, classification, normal_balance in account_specs:
        selected = choose_exact_account(name, *terms)
        if selected is None:
            code = f"QA-{key.upper()}-{uuid4().hex[:8].upper()}"
            _, selected = request(
                base_url,
                "POST",
                "/api/v1/accounting/accounts",
                token=owner_token,
                company_id=company_id,
                branch_id=branch_id,
                body={
                    "chart_version_id": chart_id,
                    "code": code,
                    "name": name,
                    "classification": classification,
                    "normal_balance": normal_balance,
                    "effective_from": date.today().isoformat(),
                    "source_system": "acceptance",
                    "source_company_id": company_id,
                    # A disposable qualification run may reuse a database whose
                    # synthetic source identities were restored from an earlier
                    # attempt.  Scope the harness identity to this account's
                    # generated code so a retry cannot collide with a prior
                    # synthetic source identity.  Production/provider source
                    # identities remain deterministic and are not changed here.
                    "source_account_id": f"acceptance-{key}-{code}",
                    "source_code": code,
                    "source_type": "synthetic_acceptance",
                    "source_checksum": digest({"company_id": company_id, "key": key}),
                },
                expected={201},
            )
        if not isinstance(selected, dict):
            raise AcceptanceFailure(f"accounting account selection failed: {key}")
        selected_accounts[key] = selected

    _, invoice = request(
        base_url,
        "GET",
        f"/api/v1/invoices/{invoice_id}",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(invoice, dict):
        raise AcceptanceFailure("issued invoice source evidence was unavailable")
    issued_date = date.fromisoformat(str(invoice["issue_date"]))
    # The event reader is paginated and ordered newest-first.  A rendered
    # browser phase can add enough audit/business events to move the original
    # clock event beyond the first page, so search the bounded tenant event
    # stream instead of assuming the first 200 rows are complete evidence.
    events: list[object] = []
    for offset in range(0, 2001, 200):
        _, page = request(
            base_url,
            "GET",
            f"/api/v1/events?limit=200&offset={offset}",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
        if not isinstance(page, list):
            raise AcceptanceFailure("business event source evidence was unavailable")
        events.extend(page)
        if len(page) < 200:
            break
    invoice_event = next(
        (
            event for event in events
            if isinstance(event, dict)
            and event.get("event_type") == "invoice.issued"
            and str(event.get("entity_id")) == invoice_id
        ),
        None,
    )
    payment_event = next(
        (
            event for event in events
            if isinstance(event, dict)
            and event.get("event_type") == "invoice.manual_payment_recorded"
            and isinstance(event.get("payload"), dict)
            and str(event["payload"].get("manual_payment_receipt_id")) == payment_id
        ),
        None,
    )
    commission_event = None
    if commission_id is not None:
        commission_event = next(
            (
                event
                for event in events
                if isinstance(event, dict)
                and event.get("event_type") == "payroll.commission_earning_approved"
                and str(event.get("entity_id")) == commission_id
            ),
            None,
        )
    if not isinstance(invoice_event, dict) or not isinstance(payment_event, dict):
        raise AcceptanceFailure("source event evidence was not bound to invoice and payment")
    if commission_id is not None and not isinstance(commission_event, dict):
        raise AcceptanceFailure("commission approval source event was not persisted")

    _, periods = request(
        base_url,
        "GET",
        "/api/v1/accounting/periods",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    period = next(
        (
            item for item in periods
            if isinstance(item, dict)
            and str(item.get("start_date")) <= issued_date.isoformat() <= str(item.get("end_date"))
        ),
        None,
    )
    if period is None:
        _, period = request(
            base_url,
            "POST",
            "/api/v1/accounting/periods",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "name": f"Acceptance {issued_date.isoformat()}",
                "start_date": (issued_date - timedelta(days=1)).isoformat(),
                "end_date": (issued_date + timedelta(days=1)).isoformat(),
            },
            expected={201},
        )
    if not isinstance(period, dict):
        raise AcceptanceFailure("accounting period evidence was unavailable")

    invoice_total = str(invoice["total_amount"])
    invoice_net = str(Decimal(str(invoice["subtotal_amount"])) - Decimal(str(invoice["discount_amount"])))
    invoice_tax = Decimal(str(invoice["tax_amount"]))
    invoice_legs = [
        {"component": "accounts_receivable_control", "account_id": str(selected_accounts["ar"]["id"]), "posting_side": "debit", "description": "Acceptance invoice receivable"},
        {"component": "sales_revenue", "account_id": str(selected_accounts["revenue"]["id"]), "posting_side": "credit", "description": "Acceptance service revenue"},
    ]
    if invoice_tax > 0:
        invoice_legs.append(
            {
                "component": "sales_tax_payable",
                "account_id": str(selected_accounts["tax"]["id"]),
                "posting_side": "credit",
                "description": "Acceptance sales tax liability",
            }
        )

    # This local helper is synchronous by design; all HTTP calls above are
    # synchronous, so keep the flow explicit rather than hiding network work.
    _, existing_rules = request(
        base_url,
        "GET",
        "/api/v1/accounting/source-posting-rules",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )

    def ensure_rule(
        *,
        source_type: str,
        event_type: str,
        legs: list[dict[str, object]],
    ) -> dict[str, object]:
        if isinstance(existing_rules, list):
            for candidate in existing_rules:
                if (
                    isinstance(candidate, dict)
                    and candidate.get("source_type") == source_type
                    and candidate.get("event_type") == event_type
                    and candidate.get("currency") == "USD"
                    and candidate.get("lifecycle") == "approved"
                ):
                    candidate_legs = candidate.get("legs")
                    expected_legs = {
                        (
                            str(leg["component"]),
                            str(leg["account_id"]),
                            str(leg["posting_side"]),
                        )
                        for leg in legs
                    }
                    actual_legs = {
                        (
                            str(leg.get("component")),
                            str(leg.get("account_id")),
                            str(leg.get("posting_side")),
                        )
                        for leg in candidate_legs
                    } if isinstance(candidate_legs, list) else set()
                    if actual_legs != expected_legs:
                        raise AcceptanceFailure(
                            f"approved {source_type} source rule conflicts with "
                            "the authoritative acceptance mapping"
                        )
                    return candidate
        _, rule = request(
            base_url,
            "POST",
            "/api/v1/accounting/source-posting-rules",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "rule_version": f"{rule_prefix}-{source_type.replace('_', '-')}-v1",
                "source_type": source_type,
                "event_type": event_type,
                "currency": "USD",
                "effective_start": issued_date.isoformat(),
                "decision_evidence_digest": digest(
                    {"source_type": source_type, "legs": legs}
                ),
                "legs": legs,
            },
            expected={201},
        )
        request(
            base_url,
            "POST",
            f"/api/v1/accounting/source-posting-rules/{rule['id']}/approve",
            token=actor_tokens["approver"],
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
        return rule

    invoice_rule = ensure_rule(
        source_type="invoice",
        event_type="invoice.issued",
        legs=invoice_legs,
    )
    payment_legs = [
        {"component": "payment_clearing", "account_id": str(selected_accounts["clearing"]["id"]), "posting_side": "debit", "description": "Acceptance payment clearing"},
        {"component": "accounts_receivable_control", "account_id": str(selected_accounts["ar"]["id"]), "posting_side": "credit", "description": "Acceptance receivable reduction"},
    ]
    payment_rule = ensure_rule(
        source_type="invoice_manual_payment",
        event_type="invoice.manual_payment_recorded",
        legs=payment_legs,
    )

    def post_source(source_type: str, source_id: str, source_event_id: str) -> dict[str, object]:
        try:
            _, journal = request(
                base_url,
                "POST",
                "/api/v1/accounting/source-postings/prepare",
                token=actor_tokens["preparer"],
                company_id=company_id,
                branch_id=branch_id,
                body={
                    "source_type": source_type,
                    "source_id": source_id,
                    "source_event_id": source_event_id,
                    "period_id": str(period["id"]),
                },
                expected={200},
            )
        except AcceptanceFailure as error:
            raise AcceptanceFailure(
                f"source posting prepare failed for {source_type}: {error}"
            ) from error
        _, journal = request(
            base_url,
            "POST",
            "/api/v1/accounting/source-postings/approve",
            token=actor_tokens["approver"],
            company_id=company_id,
            branch_id=branch_id,
            body={
                "source_type": source_type,
                "source_id": source_id,
                "source_event_id": source_event_id,
                "journal_id": str(journal["id"]),
                "expected_version": int(journal["version"]),
                "reason": "Independent synthetic acceptance accounting approval",
            },
            expected={200},
        )
        _, journal = request(
            base_url,
            "POST",
            f"/api/v1/accounting/journals/{journal['id']}/post",
            token=actor_tokens["poster"],
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": int(journal["version"])},
            expected={200},
        )
        _, receipt = request(
            base_url,
            "POST",
            "/api/v1/accounting/source-postings/finalize",
            token=actor_tokens["poster"],
            company_id=company_id,
            branch_id=branch_id,
            body={
                "source_type": source_type,
                "source_id": source_id,
                "source_event_id": source_event_id,
                "journal_id": str(journal["id"]),
            },
            expected={201},
        )
        return {"journal": journal, "receipt": receipt}

    invoice_posting = post_source(
        "invoice", invoice_id, str(invoice_event["id"])
    )
    payment_posting = post_source(
        "invoice_manual_payment", payment_id, str(payment_event["id"])
    )
    material_posting = None
    if material_issue_id is not None:
        material_event = next(
            (
                event
                for event in events
                if isinstance(event, dict)
                and event.get("event_type") == "inventory.material_issued"
                and str(event.get("entity_id")) == material_issue_id
            ),
            None,
        )
        if not isinstance(material_event, dict):
            raise AcceptanceFailure(
                "material issue source event was not bound to the Golden workflow"
            )
        material_legs = [
            {
                "component": "inventory_cogs",
                "account_id": str(selected_accounts["cogs"]["id"]),
                "posting_side": "debit",
                "description": "Acceptance material cost of goods sold",
            },
            {
                "component": "inventory_asset",
                "account_id": str(selected_accounts["inventory"]["id"]),
                "posting_side": "credit",
                "description": "Acceptance inventory asset reduction",
            },
        ]
        ensure_rule(
            source_type="inventory_material_issue",
            event_type="inventory.material_issued",
            legs=material_legs,
        )
        material_posting = post_source(
            "inventory_material_issue",
            material_issue_id,
            str(material_event["id"]),
        )
    labor_posting = None
    labor_disposition = None
    labor_event = None
    if labor_not_applicable:
        labor_disposition = "NOT_APPLICABLE_COMMISSION_ONLY"
    elif labor_interval_id is not None or labor_source_event_id is not None:
        if not labor_interval_id or not labor_source_event_id:
            raise AcceptanceFailure(
                "job labor source evidence must include both interval and stop-event identities"
            )
        labor_event = next(
            (
                event
                for event in events
                if isinstance(event, dict)
                and event.get("event_type") == "timekeeping.job_work_clock_recorded"
                and str(event.get("entity_id")) == labor_source_event_id
            ),
            None,
        )
        if not isinstance(labor_event, dict):
            raise AcceptanceFailure(
                "job labor source event was not bound to the Golden workflow"
            )
        labor_legs = [
            {
                "component": "direct_labor_expense",
                "account_id": str(selected_accounts["labor_expense"]["id"]),
                "posting_side": "debit",
                "description": "Acceptance direct job labor expense",
            },
            {
                "component": "payroll_liability",
                "account_id": str(selected_accounts["payroll_liability"]["id"]),
                "posting_side": "credit",
                "description": "Acceptance direct job labor payroll liability",
            },
        ]
        ensure_rule(
            source_type="timekeeping_job_labor",
            event_type="timekeeping.job_work_clock_recorded",
            legs=labor_legs,
        )
        labor_posting = post_source(
            "timekeeping_job_labor",
            labor_interval_id,
            str(labor_event["id"]),
        )
    commission_posting = None
    if commission_id is not None:
        commission_payload = commission_event.get("payload") if isinstance(commission_event, dict) else None
        if not isinstance(commission_payload, dict):
            raise AcceptanceFailure("commission approval event payload was unavailable")
        commission_legs = [
            {
                "component": "commission",
                "account_id": str(selected_accounts["commission_expense"]["id"]),
                "posting_side": "debit",
                "description": "Acceptance commission expense",
            },
            {
                "component": "payroll_liability",
                "account_id": str(selected_accounts["payroll_liability"]["id"]),
                "posting_side": "credit",
                "description": "Acceptance commission payroll liability",
            },
        ]
        ensure_rule(
            source_type="payroll_commission_earning_authority",
            event_type="payroll.commission_earning_approved",
            legs=commission_legs,
        )
        commission_posting = post_source(
            "payroll_commission_earning_authority",
            commission_id,
            str(commission_event["id"]),
        )
    if invoice_posting["journal"]["total_debits"] != invoice_posting["journal"]["total_credits"]:
        raise AcceptanceFailure("invoice source journal was not balanced")
    if payment_posting["journal"]["total_debits"] != payment_posting["journal"]["total_credits"]:
        raise AcceptanceFailure("payment source journal was not balanced")
    if material_posting is not None and material_posting["journal"]["total_debits"] != material_posting["journal"]["total_credits"]:
        raise AcceptanceFailure("material source journal was not balanced")
    if labor_posting is not None and labor_posting["journal"]["total_debits"] != labor_posting["journal"]["total_credits"]:
        raise AcceptanceFailure("job labor source journal was not balanced")
    if commission_posting is not None and commission_posting["journal"]["total_debits"] != commission_posting["journal"]["total_credits"]:
        raise AcceptanceFailure("commission source journal was not balanced")
    return {
        "contract": "twelvehats.golden-workflow-002-source-posting/v1",
        "status": "PASS",
        "invoice_id": invoice_id,
        "invoice_event_id": str(invoice_event["id"]),
        "payment_id": payment_id,
        "payment_event_id": str(payment_event["id"]),
        "period_id": str(period["id"]),
        "invoice_total": invoice_total,
        "invoice_net_revenue": invoice_net,
        "invoice_tax": str(invoice_tax),
        "invoice_journal_id": str(invoice_posting["journal"]["id"]),
        "payment_journal_id": str(payment_posting["journal"]["id"]),
        "invoice_receipt_id": str(invoice_posting["receipt"]["id"]),
        "payment_receipt_id": str(payment_posting["receipt"]["id"]),
        "material_receipt_id": (
            str(material_posting["receipt"]["id"])
            if material_posting is not None
            else None
        ),
        "labor_interval_id": labor_interval_id,
        "labor_source_event_id": labor_source_event_id,
        "labor_business_event_id": (
            str(labor_event["id"])
            if isinstance(labor_event, dict)
            else None
        ),
        "labor_receipt_id": (
            str(labor_posting["receipt"]["id"])
            if labor_posting is not None
            else None
        ),
        "labor_disposition": labor_disposition,
        "commission_id": commission_id,
        "commission_event_id": str(commission_event["id"]) if isinstance(commission_event, dict) else None,
        "commission_receipt_id": (
            str(commission_posting["receipt"]["id"])
            if commission_posting is not None
            else None
        ),
        "unexplained_variance": "0.00",
        "distinct_actor_roles": [item[0] for item in actor_specs],
    }


def initial_flow(
    base_url: str,
    credentials: dict[str, object],
    receipt_path: Path,
    smoke_token_path: Path | None,
    session_bundle_path: Path | None,
    revenue_cycle: bool = False,
    price_book_fixture: bool = False,
    accounting_source_posting: bool = False,
    golden_workflow: bool = False,
    inventory_fixture: bool = False,
    golden_receipt_path: Path | None = None,
    technician_credential_path: Path | None = None,
    require_golden_pass: bool = False,
) -> None:
    defer_golden_accounting = (
        accounting_source_posting
        and golden_workflow
        and os.environ.get("GOLDEN_BROWSER_ACCEPTANCE", "").lower() == "true"
    )
    email = str(credentials["email"])
    password = str(credentials["password"])
    reuse_owner_token = (
        os.environ.get("GOLDEN_REUSE_OWNER_TOKEN") == "true"
        and session_bundle_path is not None
        and session_bundle_path.is_file()
    )
    if reuse_owner_token:
        if session_bundle_path.is_symlink() or session_bundle_path.stat().st_mode & 0o077:
            raise AcceptanceFailure("reusable acceptance token custody is unsafe")
        try:
            token_bundle = json.loads(session_bundle_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise AcceptanceFailure("reusable acceptance token custody is invalid") from error
        if not isinstance(token_bundle, dict):
            raise AcceptanceFailure("reusable acceptance token custody is not an object")
        token_bundle = rotate_acceptance_session(base_url, token_bundle)
        owner_token = str(token_bundle["access_token"])
    else:
        token_bundle = login(base_url, email, password)
        owner_token = str(token_bundle["access_token"])
    if smoke_token_path is not None:
        smoke_token_path.write_text(owner_token + "\n", encoding="utf-8")
        smoke_token_path.chmod(0o600)
    if session_bundle_path is not None:
        session_bundle_path.write_text(
            json.dumps(token_bundle, sort_keys=True) + "\n", encoding="utf-8"
        )
        session_bundle_path.chmod(0o600)
    _, companies = request(
        base_url,
        "GET",
        "/api/v1/authorization/companies",
        token=owner_token,
        expected={200},
    )
    accessible = (
        companies
        if isinstance(companies, list)
        else companies.get("companies", companies)
    )
    if not isinstance(accessible, list) or len(accessible) != 1:
        raise AcceptanceFailure("owner company discovery was not identity-bound")
    company = accessible[0]
    if not isinstance(company, dict):
        raise AcceptanceFailure("company discovery returned an invalid company")
    company_id, branch_id = tenant_headers(company)

    # This route is deliberately checked without headers: it must fail with a
    # contract validation response rather than silently defaulting to a tenant.
    status, _ = request(
        base_url,
        "GET",
        "/api/v1/customers",
        token=owner_token,
        expected={422},
    )
    if status != 422:
        raise AcceptanceFailure(
            "tenant headers were not required by the customer route"
        )

    scenario_id = os.environ.get("GOLDEN_SCENARIO_ID", "")
    scenario_dimensions = {}
    raw_dimensions = os.environ.get("GOLDEN_SCENARIO_DIMENSIONS")
    if raw_dimensions:
        try:
            parsed_dimensions = json.loads(raw_dimensions)
        except json.JSONDecodeError as error:
            raise AcceptanceFailure("Golden scenario dimensions are invalid JSON") from error
        if not isinstance(parsed_dimensions, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in parsed_dimensions.items()
        ):
            raise AcceptanceFailure("Golden scenario dimensions must be string key/value pairs")
        scenario_dimensions = parsed_dimensions
    suffix = uuid4().hex[:10]
    scenario_label = f" {scenario_id}" if scenario_id else ""
    customer_type = scenario_dimensions.get("customer_type", "residential")
    # Keep the qualification manifest's human-readable dimension stable while
    # translating its historical label to the application's canonical enum at
    # the request boundary.
    customer_type = {
        "property_manager": "property_management",
        "builder": "commercial",
    }.get(customer_type, customer_type)
    customer_status, customer = request(
        base_url,
        "POST",
        "/api/v1/customers",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "customer_type": customer_type,
            "display_name": f"Integration Acceptance{scenario_label} {suffix}",
            "preferred_contact_method": "phone",
            "status": "active",
        },
        expected={201},
    )
    if customer_status != 201 or not customer.get("id"):
        raise AcceptanceFailure(
            "customer creation did not return an authoritative identity"
        )
    customer_id = str(customer["id"])

    # Exercise the same real resource after an authorized request. A random
    # company identifier must be denied by identity-bound authorization; a
    # nonexistent route is never evidence of tenant isolation.
    cross_tenant_status, _ = request(
        base_url,
        "GET",
        f"/api/v1/customers/{customer_id}",
        token=owner_token,
        company_id=str(uuid4()),
        branch_id=branch_id,
        expected={401, 403},
    )
    if cross_tenant_status not in {401, 403}:
        raise AcceptanceFailure("cross-tenant customer access was not denied")
    location_status, location = request(
        base_url,
        "POST",
        f"/api/v1/customers/{customer_id}/locations",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "nickname": "Acceptance Home",
            "address": "100 Integration Way",
            "city": "Clearwater",
            "state": "FL",
            "postal_code": "33755",
            "country": "US",
            "is_primary": True,
        },
        expected={201},
    )
    if location_status != 201 or not location.get("id"):
        raise AcceptanceFailure("service location creation failed")
    location_id = str(location["id"])

    # Workforce eligibility deliberately excludes known synthetic fixtures
    # (notably .invalid users). Use a disposable non-routable test domain that
    # still exercises the normal technician identity path.
    tech_email = f"acceptance-tech-{suffix}@example.test"
    tech_password = secrets.token_urlsafe(24)
    _, technician = request(
        base_url,
        "POST",
        "/api/v1/workforce/administration/employee-onboarding",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "request_key": f"acceptance-tech-{suffix}",
            "first_name": "Integration",
            "last_name": f"Technician {suffix}",
            "email": tech_email,
            "phone": "7275550100",
            "branch_id": branch_id,
            "access_profile": "FIELD_TECHNICIAN",
            "temporary_password": tech_password,
            "confirm_temporary_password": tech_password,
            "require_password_change": False,
        },
        expected={201},
    )
    employee_id = str(technician["employee_id"])
    now = datetime.now(timezone.utc)
    if os.environ.get("PAYROLL_BROWSER_ACCEPTANCE", "").lower() == "true":
        _, available_pay_periods = request(
            base_url,
            "GET",
            "/api/v1/timekeeping/pay-periods?limit=52",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
        current_period = next(
            (
                item
                for item in available_pay_periods
                if isinstance(item, dict)
                and str(item.get("period_start", "")) <= now.date().isoformat()
                <= str(item.get("period_end", ""))
            ),
            None,
        ) if isinstance(available_pay_periods, list) else None
        if current_period is None:
            _, current_period = request(
                base_url,
                "POST",
                "/api/v1/timekeeping/admin/pay-periods",
                token=owner_token,
                company_id=company_id,
                branch_id=branch_id,
                idempotency_key=f"payroll-browser-pay-period-{suffix}",
                body={
                    "pay_frequency": "weekly",
                    "period_start": (now.date() - timedelta(days=6)).isoformat(),
                    "period_end": now.date().isoformat(),
                    "processing_date": (now.date() + timedelta(days=1)).isoformat(),
                    "payday": (now.date() + timedelta(days=7)).isoformat(),
                },
                expected={201},
            )
        if not isinstance(current_period, dict) or not current_period.get("id"):
            raise AcceptanceFailure("Payroll browser fixture could not establish a pay period")
        seed_payroll_browser_fixture(
            base_url,
            owner_token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            employee_id=employee_id,
            period=current_period,
            suffix=suffix,
        )
    scenario_number = 1
    if scenario_id:
        try:
            scenario_number = max(1, int(scenario_id.rsplit("-", 1)[-1]))
        except ValueError as error:
            raise AcceptanceFailure("Golden scenario identifier is invalid") from error
    slot_index = (scenario_number - 1) % 8
    day_offset = 1 + (scenario_number - 1) // 8
    window_start = (now + timedelta(days=day_offset)).replace(
        hour=8 + (slot_index * 2), minute=0, second=0, microsecond=0
    )
    window_end = window_start + timedelta(minutes=60)
    request(
        base_url,
        "PUT",
        f"/api/v1/workforce/administration/employees/{employee_id}/field-readiness",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "branch_id": branch_id,
            "window_start_at": window_start.isoformat(),
            "window_end_at": window_end.isoformat(),
            "reason": "Isolated application integration acceptance",
        },
        expected={200},
    )
    policy_status, policy = request(
        base_url,
        "GET",
        f"/api/v1/scheduling/branches/{branch_id}/policy",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200, 404},
    )
    policy_ready = (
        isinstance(policy, dict) and policy.get("readiness") == "SCHEDULING_READY"
    )
    if policy_status == 404 or not policy_ready:
        policy_body = {
            "timezone": "America/New_York",
            "active": True,
            "booking_horizon_days": 30,
            "minimum_notice_minutes": 0,
            "slot_interval_minutes": 30,
            # The disposable fixture represents a branch with ample parallel
            # capacity. This avoids coupling a multi-scenario qualification
            # run to any bootstrap fixture reservation while capacity
            # enforcement remains active and observable.
            "default_capacity_units": "100.00",
            "weekly_intervals": [
                {
                    "day_of_week": day,
                    "start_minute": 0,
                    "end_minute": 1440,
                    "capacity_units": "100.00",
                }
                for day in range(7)
            ],
            "reason": "Isolated application integration acceptance",
        }
        if isinstance(policy, dict) and policy.get("version") is not None:
            policy_body["expected_version"] = int(policy["version"])
        request(
            base_url,
            "PUT",
            f"/api/v1/scheduling/branches/{branch_id}/policy",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=policy_body,
            expected={200},
        )
    try:
        _, appointment = request(
            base_url,
            "POST",
            "/api/v1/scheduling/appointments",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "idempotency_key": str(uuid4()),
                "branch_id": branch_id,
                "customer_id": customer_id,
                "service_location_id": location_id,
                "arrival_window_start_at": window_start.isoformat(),
                "arrival_window_end_at": window_end.isoformat(),
                "expected_duration_minutes": 60,
                "capacity_units": "1.00",
            },
            expected={201},
        )
    except AcceptanceFailure as error:
        raise AcceptanceFailure(
            f"scenario {scenario_id or 'single'} initial scheduling slot "
            f"{window_start.isoformat()}–{window_end.isoformat()} failed: {error}"
        ) from error
    appointment_id = str(appointment["id"])
    _, job = request(
        base_url,
        "POST",
        "/api/v1/jobs/from-appointment",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "appointment_id": appointment_id,
            "job_type_code": scenario_dimensions.get("service_category", "integration_acceptance"),
            "priority": "normal",
            "customer_reported_problem": (
                f"Synthetic {scenario_dimensions.get('service_category', 'acceptance')} fixture"
            ),
        },
        expected={201},
    )
    job_id = str(job["id"])
    _, eligible = request(
        base_url,
        "GET",
        f"/api/v1/dispatch/appointments/{appointment_id}/eligible-technicians",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(eligible, list):
        raise AcceptanceFailure("technician eligibility returned an invalid response")
    eligible_technician = next(
        (
            item
            for item in eligible
            if isinstance(item, dict) and str(item.get("employee_id")) == employee_id
        ),
        None,
    )
    if not isinstance(eligible_technician, dict):
        raise AcceptanceFailure(f"synthetic technician was not eligible: {eligible}")
    _, assignment = request(
        base_url,
        "POST",
        f"/api/v1/dispatch/appointments/{appointment_id}/assignment",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "employee_id": employee_id,
            "reason": "Isolated application integration acceptance",
            "idempotency_key": f"acceptance-assignment-{suffix}",
        },
        expected={200},
    )
    if str(assignment.get("primary_employee_id")) != employee_id:
        raise AcceptanceFailure(
            "Dispatch assignment did not preserve technician identity"
        )

    technician_login = login(base_url, tech_email, tech_password)
    tech_token = str(technician_login["access_token"])
    if technician_credential_path is not None:
        technician_credential_path.write_text(
            json.dumps({"email": tech_email, "password": tech_password}) + "\n",
            encoding="utf-8",
        )
        technician_credential_path.chmod(0o600)
    _, day = request(
        base_url,
        "GET",
        "/api/v1/employee-operations/me/day",
        token=tech_token,
        company_id=company_id,
        branch_id=branch_id,
        expected={200},
    )
    if not isinstance(day, dict):
        raise AcceptanceFailure("technician My Day returned an invalid response")

    revenue = None
    price_book = None
    inventory = None
    accounting = None
    if price_book_fixture:
        price_book = price_book_fixture_flow(
            base_url,
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        if inventory_fixture or os.environ.get("GOLDEN_BROWSER_ACCEPTANCE", "").lower() == "true":
            inventory = inventory_fixture_flow(
                base_url,
                token=owner_token,
                company_id=company_id,
                branch_id=branch_id,
            )
    if revenue_cycle:
        revenue = revenue_cycle_flow(
            base_url,
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            customer_id=customer_id,
            location_id=location_id,
        )
        if accounting_source_posting and not golden_workflow:
            accounting = accounting_source_posting_flow(
                base_url,
                owner_token=owner_token,
                company_id=company_id,
                branch_id=branch_id,
                invoice_id=str(revenue["invoice_id"]),
                payment_id=str(revenue["payment_receipt_id"]),
            )
    elif accounting_source_posting:
        raise AcceptanceFailure(
            "Accounting source-posting acceptance requires the revenue-cycle flow"
        )

    golden = None
    if golden_workflow:
        golden = golden_workflow_flow(
            base_url,
            owner_token=owner_token,
            technician_token=tech_token,
            company_id=company_id,
            branch_id=branch_id,
            customer_id=customer_id,
            location_id=location_id,
            employee_id=employee_id,
            appointment_id=appointment_id,
            job_id=job_id,
            source_snapshot_id=(
                # Golden material qualification must use the dedicated
                # Golden Price Book snapshot.  The revenue-cycle fixture is
                # intentionally a separate MATERIAL lineage and must not be
                # mixed with the GOLDEN-MATERIAL reservation contract.
                str(price_book["snapshot_id"])
                if isinstance(price_book, dict) and price_book.get("snapshot_id")
                else (
                    str(revenue["snapshot_id"])
                    if isinstance(revenue, dict) and revenue.get("snapshot_id")
                    else None
                )
            ),
        )
        golden["scenario_ids"] = {
            "company_id": company_id,
            "branch_id": branch_id,
            "customer_id": customer_id,
            "location_id": location_id,
            "job_id": golden.get("job_id", job_id),
            "appointment_id": golden.get("appointment_id", appointment_id),
            "employee_id": employee_id,
        }
        if accounting_source_posting and not defer_golden_accounting:
            material_check = golden.get("checks", {}).get(
                "material_reservation_issue_inventory_reduction", {}
            )
            golden["accounting_source_posting"] = accounting_source_posting_flow(
                base_url,
                owner_token=owner_token,
                company_id=company_id,
                branch_id=branch_id,
                invoice_id=str(golden["invoice_id"]),
                payment_id=str(golden["payment_id"]),
                material_issue_id=(
                    str(material_check["material_issue_id"])
                    if isinstance(material_check, dict)
                    and material_check.get("material_issue_id")
                    else None
                ),
                commission_id=(
                    str(golden["checks"]["commission_eligibility"]["commission_id"])
                    if isinstance(golden.get("checks"), dict)
                    and isinstance(golden["checks"].get("commission_eligibility"), dict)
                    and golden["checks"]["commission_eligibility"].get("commission_id")
                    else None
                ),
                compensation_authority_id=(
                    str(golden["checks"]["hourly_compensation_eligibility"]["authority_id"])
                    if isinstance(golden.get("checks"), dict)
                    and isinstance(golden["checks"].get("hourly_compensation_eligibility"), dict)
                    and golden["checks"]["hourly_compensation_eligibility"].get("authority_id")
                    else None
                ),
                rule_prefix="golden",
            )
            hourly_check = golden.get("checks", {}).get("hourly_compensation_eligibility")
            if isinstance(hourly_check, dict):
                hourly_check["status"] = "PASS"
                hourly_check["lifecycle"] = "approved"
            commission_check = golden.get("checks", {}).get("commission_eligibility")
            if isinstance(commission_check, dict) and commission_check.get("commission_id"):
                commission_check["status"] = "PASS"
                commission_check["lifecycle"] = "approved"
            if golden.get("checks", {}).get("commission_eligibility", {}).get("status") != "GAP":
                golden["status"] = "PASS"
        elif defer_golden_accounting:
            golden["accounting_source_posting_pending"] = True
        if revenue is not None:
            golden["revenue_cycle"] = revenue

    receipt = {
        "contract": "twelvehats.application-integration-acceptance/v1",
        "company_id": company_id,
        "branch_id": branch_id,
        "customer_id": customer_id,
        "location_id": location_id,
        "job_id": job_id,
        "appointment_id": appointment_id,
        "employee_id": employee_id,
        "technician_email": tech_email,
        "technician_display_name": f"Integration Technician {suffix}",
        "scenario_id": scenario_id or None,
        "scenario_dimensions": scenario_dimensions,
    }
    if revenue is not None:
        receipt["revenue_cycle"] = revenue
    if price_book is not None:
        receipt["price_book_fixture"] = price_book
    if inventory is not None:
        receipt["inventory_fixture"] = inventory
    if accounting is not None:
        receipt["accounting_source_posting"] = accounting
    if golden is not None:
        receipt["golden_workflow"] = golden
        if golden_receipt_path is not None:
            golden_receipt_path.write_text(
                json.dumps(golden, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            golden_receipt_path.chmod(0o600)
        if require_golden_pass and golden["status"] != "PASS":
            raise AcceptanceFailure(
                "Golden Workflow remains GAP; final qualification requires status PASS"
            )
    elif require_golden_pass:
        raise AcceptanceFailure(
            "--require-golden-pass requires a Golden Workflow execution and receipt"
        )
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    receipt_path.chmod(0o600)
    summary: dict[str, object] = {
        "status": "PASS",
        "phase": "initial",
        "receipt": receipt_path.name,
    }
    if golden is not None:
        summary["golden_workflow_status"] = golden["status"]
        summary["golden_workflow_receipt"] = (
            str(golden_receipt_path) if golden_receipt_path is not None else None
        )
        if golden["status"] == "GAP":
            summary["status"] = "PASS_WITH_DECLARED_GAPS"
    print(json.dumps(summary))


def readback(base_url: str, credentials: dict[str, object], receipt_path: Path) -> None:
    receipt = read_json(receipt_path)
    owner = login(base_url, str(credentials["email"]), str(credentials["password"]))
    token = str(owner["access_token"])
    company_id = str(receipt["company_id"])
    branch_id = str(receipt["branch_id"])
    for path in (
        f"/api/v1/customers/{receipt['customer_id']}",
        f"/api/v1/customers/{receipt['customer_id']}/locations",
        f"/api/v1/jobs/{receipt['job_id']}",
        f"/api/v1/scheduling/appointments/{receipt['appointment_id']}",
    ):
        request(
            base_url,
            "GET",
            path,
            token=token,
            company_id=company_id,
            branch_id=branch_id,
            expected={200},
        )
    revenue = receipt.get("revenue_cycle")
    if isinstance(revenue, dict):
        for path in (
            f"/api/v1/estimates/{revenue['estimate_id']}",
            f"/api/v1/jobs/{revenue['job_id']}",
            f"/api/v1/invoices/{revenue['invoice_id']}",
            f"/api/v1/invoices/{revenue['invoice_id']}/manual-payments",
            f"/api/v1/invoices/{revenue['direct_invoice_id']}",
            f"/api/v1/invoices/{revenue['direct_invoice_id']}/customer-document",
            f"/api/v1/invoices/{revenue['direct_invoice_id']}/posting-preview",
        ):
            request(
                base_url,
                "GET",
                path,
                token=token,
                company_id=company_id,
                branch_id=branch_id,
                expected={200},
            )
    print(json.dumps({"status": "PASS", "phase": "fresh-session-readback"}))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credential-file", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--smoke-token-file", type=Path)
    parser.add_argument("--session-bundle-file", type=Path)
    parser.add_argument("--readback", action="store_true")
    parser.add_argument("--revenue-cycle", action="store_true")
    parser.add_argument("--price-book-fixture", action="store_true")
    parser.add_argument("--accounting-source-posting", action="store_true")
    parser.add_argument("--golden-workflow", action="store_true")
    parser.add_argument(
        "--inventory-fixture",
        action="store_true",
        help="Seed only the disposable stock fixture required by a rendered workflow",
    )
    parser.add_argument("--golden-receipt", type=Path)
    parser.add_argument("--technician-credential-file", type=Path)
    parser.add_argument(
        "--require-golden-pass",
        action="store_true",
        help="Fail instead of returning setup success when Golden Workflow status is GAP",
    )
    args = parser.parse_args()
    try:
        credentials = read_json(args.credential_file)
        if args.readback:
            readback(args.base_url, credentials, args.receipt)
        else:
            initial_flow(
                args.base_url,
                credentials,
                args.receipt,
                args.smoke_token_file,
                args.session_bundle_file,
                args.revenue_cycle,
                args.price_book_fixture,
                args.accounting_source_posting,
                args.golden_workflow,
                args.inventory_fixture,
                args.golden_receipt,
                args.technician_credential_file,
                args.require_golden_pass,
            )
    except AcceptanceFailure as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
