#!/usr/bin/env python3
"""Qualify native Accounting with disposable, synthetic, authenticated evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4


class AcceptanceFailure(RuntimeError):
    pass


HEX_SHA256 = re.compile(r"[0-9a-f]{64}")
FULL_GIT_SHA = re.compile(r"[0-9a-f]{40}")


class RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        raise AcceptanceFailure("acceptance endpoint attempted a redirect")


HTTP = urllib.request.build_opener(RejectRedirects())


def protected_json(path: Path) -> dict[str, object]:
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise AcceptanceFailure("acceptance input custody is unsafe")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise AcceptanceFailure("acceptance input must be an object")
    return value


def require_isolated_target(base_url: str, credentials: dict[str, object]) -> None:
    target = urllib.parse.urlparse(base_url)
    if target.scheme not in {"http", "https"} or target.hostname not in {
        "127.0.0.1",
        "::1",
        "localhost",
    }:
        raise AcceptanceFailure("acceptance runtime must be loopback-isolated")
    if (
        credentials.get("environment") != "isolated_synthetic"
        or credentials.get("allow_financial_fixture_mutation") is not True
        or not isinstance(credentials.get("company_id"), str)
        or not isinstance(credentials.get("branch_id"), str)
        or FULL_GIT_SHA.fullmatch(str(credentials.get("expected_serving_sha", "")))
        is None
        or not isinstance(credentials.get("expected_runtime_environment"), str)
        or not str(credentials.get("expected_runtime_environment")).strip()
        or credentials.get("expected_runtime_environment")
        != str(credentials.get("expected_runtime_environment")).strip()
        or str(credentials.get("expected_runtime_environment")).lower() == "production"
    ):
        raise AcceptanceFailure("synthetic mutation authorization is incomplete")


def require_available_receipt(path: Path) -> None:
    if path.exists() or path.is_symlink():
        raise AcceptanceFailure("acceptance receipt already exists")


def write_protected_json(path: Path, value: dict[str, object]) -> None:
    require_available_receipt(path)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")


def call(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    company_id: str | None = None,
    branch_id: str | None = None,
    body: dict[str, object] | None = None,
    expected: set[int] = frozenset({200, 201}),
) -> tuple[int, object]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if company_id:
        headers["X-Company-ID"] = company_id
    if branch_id:
        headers["X-Branch-ID"] = branch_id
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/{path.lstrip('/')}",
        data=None if body is None else json.dumps(body).encode(),
        headers=headers,
        method=method,
    )
    try:
        with HTTP.open(request, timeout=20) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    except OSError as error:
        raise AcceptanceFailure(f"endpoint unavailable: {method} {path}") from error
    try:
        value = json.loads(raw or b"{}")
    except json.JSONDecodeError as error:
        raise AcceptanceFailure(f"non-JSON response: {method} {path}") from error
    if status not in expected:
        detail = value.get("detail") if isinstance(value, dict) else None
        safe_code = detail.get("code") if isinstance(detail, dict) else None
        recovery = detail.get("recovery") if isinstance(detail, dict) else None
        raise AcceptanceFailure(
            f"unexpected status {status}: {method} {path}; "
            f"code={safe_code}; recovery={recovery}"
        )
    return status, value


def login(base_url: str, email: str, password: str) -> str:
    _, value = call(
        base_url,
        "POST",
        "/api/v1/auth/login",
        body={
            "email": email,
            "password": password,
            "device_label": "accounting-acceptance",
        },
    )
    if not isinstance(value, dict) or not isinstance(value.get("access_token"), str):
        raise AcceptanceFailure("authentication did not return an access token")
    return value["access_token"]


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def object_call(*args: object, **kwargs: object) -> dict[str, object]:
    _, value = call(*args, **kwargs)  # type: ignore[arg-type]
    if not isinstance(value, dict):
        raise AcceptanceFailure("endpoint did not return an object")
    return value


def list_call(*args: object, **kwargs: object) -> list[dict[str, object]]:
    _, value = call(*args, **kwargs)  # type: ignore[arg-type]
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise AcceptanceFailure("endpoint did not return an object list")
    return value  # type: ignore[return-value]


def provision_actor(
    base_url: str,
    *,
    owner_token: str,
    company_id: str,
    branch_id: str,
    email: str,
    password: str,
    request_key: str,
) -> None:
    object_call(
        base_url,
        "POST",
        "/api/v1/workforce/administration/employee-onboarding",
        token=owner_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "request_key": request_key,
            "first_name": "Synthetic",
            "last_name": "Finance Reviewer",
            "email": email,
            "branch_id": branch_id,
            "access_profile": "ADMINISTRATOR",
            "temporary_password": password,
            "confirm_temporary_password": password,
            "require_password_change": False,
        },
    )


def assign_role_permission(
    base_url: str,
    *,
    token: str,
    company_id: str,
    branch_id: str,
    actor_email: str,
    permission_codes: tuple[str, ...],
    suffix: str,
) -> dict[str, object]:
    memberships = list_call(
        base_url,
        "GET",
        "/api/v1/company-admin/memberships",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
    )
    membership = next(
        (item for item in memberships if item.get("email") == actor_email), None
    )
    if membership is None:
        raise AcceptanceFailure("synthetic reviewer membership was not discoverable")
    role = object_call(
        base_url,
        "POST",
        "/api/v1/company-admin/roles",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "code": f"ACC_ACCEPT_{suffix}",
            "name": "Synthetic accounting acceptance",
            "description": "Disposable qualification authority",
        },
    )
    permissions = list_call(
        base_url,
        "GET",
        "/api/v1/company-admin/permissions",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
    )
    for code in permission_codes:
        permission = next(
            (item for item in permissions if item.get("code") == code), None
        )
        if permission is None:
            raise AcceptanceFailure(f"required permission is unavailable: {code}")
        object_call(
            base_url,
            "PUT",
            f"/api/v1/company-admin/roles/{role['id']}/permissions/{permission['id']}",
            token=token,
            company_id=company_id,
            branch_id=branch_id,
        )
    object_call(
        base_url,
        "PUT",
        f"/api/v1/company-admin/memberships/{membership['id']}/roles/{role['id']}",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
    )
    return membership


def report(
    base_url: str,
    token: str,
    company_id: str,
    branch_id: str,
    name: str,
    query: dict[str, str],
) -> dict[str, object]:
    return object_call(
        base_url,
        "GET",
        f"/api/v1/accounting/reports/{name}?{urllib.parse.urlencode(query)}",
        token=token,
        company_id=company_id,
        branch_id=branch_id,
    )


def decimal(value: object) -> Decimal:
    return Decimal(str(value))


def report_checksum(value: dict[str, object]) -> str:
    manifest = value.get("manifest")
    checksum = manifest.get("checksum") if isinstance(manifest, dict) else None
    if not isinstance(checksum, str) or HEX_SHA256.fullmatch(checksum) is None:
        raise AcceptanceFailure("financial report checksum is invalid")
    return checksum


def require_distinct_actors(
    prepared: dict[str, object], approved: dict[str, object]
) -> None:
    preparer_id = prepared.get("prepared_by_user_id")
    approver_id = approved.get("approved_by_user_id")
    if (
        not isinstance(preparer_id, str)
        or not preparer_id
        or not isinstance(approver_id, str)
        or not approver_id
        or preparer_id == approver_id
    ):
        raise AcceptanceFailure("journal preparation and approval are not distinct")


def require_report_scope(
    value: dict[str, object],
    *,
    company_id: str,
    branch_id: str,
    currency: str,
    report_name: str,
    reconciliation: str,
) -> None:
    scope = value.get("scope")
    manifest = value.get("manifest")
    quality = value.get("quality")
    for evidence in (scope, manifest):
        if (
            not isinstance(evidence, dict)
            or evidence.get("company_id") != company_id
            or evidence.get("branch_id") != branch_id
        ):
            raise AcceptanceFailure("financial report escaped the authorized scope")
    if (
        manifest.get("currency") != currency
        or manifest.get("report_name") != report_name
    ):
        raise AcceptanceFailure("financial report manifest is not authorized")
    if (
        not isinstance(quality, dict)
        or quality.get("completeness") != "complete"
        or quality.get("freshness") != "current"
        or quality.get("reconciliation") != reconciliation
        or quality.get("integrity") != "passed"
        or decimal(quality.get("variance")) != 0
    ):
        raise AcceptanceFailure("financial report quality is not acceptable")


def select_authorized_scope(
    companies: list[dict[str, object]], *, company_id: str, branch_id: str
) -> tuple[dict[str, object], dict[str, object]]:
    if len(companies) != 1 or companies[0].get("id") != company_id:
        raise AcceptanceFailure("acceptance owner is not isolated to one company")
    branches = companies[0].get("branches")
    if not isinstance(branches, list):
        raise AcceptanceFailure("acceptance company branches are unavailable")
    matching = [
        branch
        for branch in branches
        if isinstance(branch, dict) and branch.get("id") == branch_id
    ]
    if len(matching) != 1:
        raise AcceptanceFailure("authorized acceptance Branch is unavailable")
    return companies[0], matching[0]


def require_ledger_trace(
    rows: object,
    *,
    journal_id: object,
    account_id: object,
    branch_id: str,
    source_identity: str,
    source_digest: str,
    prepared_by_user_id: str,
    approved_by_user_id: str,
    amount: Decimal,
    source_system: str = "synthetic_acceptance",
    posting_side: str = "debit",
) -> None:
    if posting_side not in {"debit", "credit"}:
        raise AcceptanceFailure("fixture journal trace posting side is invalid")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise AcceptanceFailure("fixture General Ledger contains unexpected rows")
    row = rows[0]
    if (
        row.get("journal_id") != journal_id
        or row.get("account_id") != account_id
        or row.get("branch_id") != branch_id
        or row.get("source_system") != source_system
        or row.get("source_identity") != source_identity
        or row.get("source_digest") != source_digest
        or row.get("prepared_by_user_id") != prepared_by_user_id
        or row.get("approved_by_user_id") != approved_by_user_id
        or decimal(row.get("debit"))
        != (amount if posting_side == "debit" else Decimal(0))
        or decimal(row.get("credit"))
        != (amount if posting_side == "credit" else Decimal(0))
    ):
        raise AcceptanceFailure("fixture journal trace is contradictory")


def require_exact_inverse(
    original: dict[str, object], reversal: dict[str, object]
) -> None:
    original_lines = original.get("lines")
    reversal_lines = reversal.get("lines")
    if (
        original.get("status") != "posted"
        or reversal.get("status") != "posted"
        or reversal.get("reversal_of_id") != original.get("id")
        or not isinstance(original_lines, list)
        or not isinstance(reversal_lines, list)
        or len(original_lines) != len(reversal_lines)
        or any(not isinstance(line, dict) for line in original_lines)
        or any(not isinstance(line, dict) for line in reversal_lines)
        or any(
            original_line.get("ordinal") != reversal_line.get("ordinal")
            or original_line.get("account_id") != reversal_line.get("account_id")
            or original_line.get("branch_id") != reversal_line.get("branch_id")
            or decimal(original_line.get("debit"))
            != decimal(reversal_line.get("credit"))
            or decimal(original_line.get("credit"))
            != decimal(reversal_line.get("debit"))
            for original_line, reversal_line in zip(original_lines, reversal_lines)
        )
    ):
        raise AcceptanceFailure("financial correction reversal is not an exact inverse")


def post_source_fact(
    base_url: str,
    *,
    preparer_token: str,
    approver_token: str,
    company_id: str,
    branch_id: str,
    period_id: object,
    source_type: str,
    source_id: object,
    source_event_id: object,
) -> tuple[dict[str, object], dict[str, object]]:
    prepared = object_call(
        base_url,
        "POST",
        "/api/v1/accounting/source-postings/prepare",
        token=preparer_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "source_type": source_type,
            "source_id": source_id,
            "source_event_id": source_event_id,
            "period_id": period_id,
        },
    )
    approved = object_call(
        base_url,
        "POST",
        "/api/v1/accounting/source-postings/approve",
        token=approver_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "source_type": source_type,
            "source_id": source_id,
            "source_event_id": source_event_id,
            "journal_id": prepared["id"],
            "expected_version": prepared["version"],
            "reason": "Independent synthetic source posting review",
        },
    )
    require_distinct_actors(prepared, approved)
    posted = object_call(
        base_url,
        "POST",
        f"/api/v1/accounting/journals/{prepared['id']}/post",
        token=approver_token,
        company_id=company_id,
        branch_id=branch_id,
        body={"expected_version": approved["version"]},
    )
    receipt = object_call(
        base_url,
        "POST",
        "/api/v1/accounting/source-postings/finalize",
        token=approver_token,
        company_id=company_id,
        branch_id=branch_id,
        body={
            "source_type": source_type,
            "source_id": source_id,
            "source_event_id": source_event_id,
            "journal_id": posted["id"],
        },
    )
    if receipt.get("status") != "posted":
        raise AcceptanceFailure("source posting did not finalize")
    return posted, receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credential-file", required=True, type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    args = parser.parse_args()
    try:
        require_available_receipt(args.receipt)
        credentials = protected_json(args.credential_file)
        require_isolated_target(args.base_url, credentials)
        health = object_call(args.base_url, "GET", "/backend-health")
        if (
            health.get("status") != "healthy"
            or health.get("version") != credentials["expected_serving_sha"]
            or health.get("environment") != credentials["expected_runtime_environment"]
            or not isinstance(health.get("environment"), str)
            or not str(health.get("environment")).strip()
            or health.get("environment") != str(health.get("environment")).strip()
            or str(health.get("environment")).lower() == "production"
        ):
            raise AcceptanceFailure("runtime identity does not match authorization")
        owner_token = login(
            args.base_url, str(credentials["email"]), str(credentials["password"])
        )
        companies = list_call(
            args.base_url, "GET", "/api/v1/authorization/companies", token=owner_token
        )
        company_id = str(credentials["company_id"])
        branch_id = str(credentials["branch_id"])
        select_authorized_scope(companies, company_id=company_id, branch_id=branch_id)
        suffix = uuid4().hex[:10]
        reviewer_email = f"accounting-reviewer-{suffix}@example.test"
        reviewer_password = secrets.token_urlsafe(24)
        provision_actor(
            args.base_url,
            owner_token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            email=reviewer_email,
            password=reviewer_password,
            request_key=f"accounting-reviewer-{suffix}",
        )
        assign_role_permission(
            args.base_url,
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            actor_email=reviewer_email,
            permission_codes=(
                "COMPANY_ACCOUNTING_FINANCE_APPROVE",
                "COMPANY_ACCOUNTING_JOURNAL_POST",
                "COMPANY_ACCOUNTING_JOURNAL_REVERSE",
                "COMPANY_ACCOUNTS_PAYABLE_BILL_APPROVE",
                "COMPANY_ACCOUNTS_PAYABLE_DISBURSEMENT_RECORD",
                "COMPANY_PURCHASING_APPROVE",
            ),
            suffix=suffix,
        )
        reviewer_token = login(args.base_url, reviewer_email, reviewer_password)
        memberships = list_call(
            args.base_url,
            "GET",
            "/api/v1/company-admin/memberships",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        owner_membership = next(
            (
                item
                for item in memberships
                if item.get("email") == str(credentials["email"])
            ),
            None,
        )
        if owner_membership is None:
            raise AcceptanceFailure("acceptance owner membership was not discoverable")
        today = datetime.now(timezone.utc).date()
        chart = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/charts",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "name": "Synthetic qualification chart",
                "currency": "USD",
                "accounting_basis": "accrual",
                "source_checksum": digest(f"chart:{suffix}"),
                "effective_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        periods = list_call(
            args.base_url,
            "GET",
            "/api/v1/accounting/periods",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        period = next(
            (
                item
                for item in periods
                if item.get("start_date") == f"{today.year}-01-01"
                and item.get("end_date") == f"{today.year}-12-31"
            ),
            None,
        )
        if period is None:
            period = object_call(
                args.base_url,
                "POST",
                "/api/v1/accounting/periods",
                token=owner_token,
                company_id=company_id,
                branch_id=branch_id,
                body={
                    "name": f"Synthetic {today.year}",
                    "start_date": f"{today.year}-01-01",
                    "end_date": f"{today.year}-12-31",
                },
            )
        account_specs = (
            ("cash", f"10{suffix[:6]}", "Synthetic cash", "asset", "debit"),
            ("receivable", f"11{suffix[:6]}", "Synthetic receivable", "asset", "debit"),
            (
                "payable",
                f"20{suffix[:6]}",
                "Synthetic accounts payable",
                "liability",
                "credit",
            ),
            ("revenue", f"40{suffix[:6]}", "Synthetic revenue", "revenue", "credit"),
            (
                "expense",
                f"60{suffix[:6]}",
                "Synthetic supplies expense",
                "expense",
                "debit",
            ),
        )
        accounts: dict[str, dict[str, object]] = {}
        for key_name, code, name, classification, normal in account_specs:
            accounts[key_name] = object_call(
                args.base_url,
                "POST",
                "/api/v1/accounting/accounts",
                token=owner_token,
                company_id=company_id,
                branch_id=branch_id,
                body={
                    "chart_version_id": chart["id"],
                    "code": code,
                    "name": name,
                    "classification": classification,
                    "normal_balance": normal,
                    "effective_from": f"{today.year}-01-01",
                    "source_system": "synthetic_acceptance",
                    "source_company_id": company_id,
                    "source_account_id": f"{suffix}-{code}",
                    "source_code": code,
                    "source_type": "synthetic",
                    "source_subtype": None,
                    "source_checksum": digest(f"account:{suffix}:{code}"),
                },
            )
        object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/control-accounts",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "account_id": accounts["payable"]["id"],
                "control_role": "accounts_payable",
                "qualifier": "",
                "effective_from": f"{today.year}-01-01",
            },
        )
        object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/control-accounts",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "account_id": accounts["cash"]["id"],
                "control_role": "bank_cash",
                "qualifier": "",
                "effective_from": f"{today.year}-01-01",
            },
        )
        ap_mapping = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounts-payable/account-mappings",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "mapping_key": f"synthetic-supplies-{suffix}",
                "classification": "expense",
                "account_id": accounts["expense"]["id"],
                "effective_from": f"{today.year}-01-01",
                "policy_version": "synthetic-acceptance-v1",
            },
        )
        ap_posting_rule = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/source-posting-rules",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "rule_version": f"synthetic-ap-{suffix}",
                "source_type": "accounts_payable_bill",
                "event_type": "accounts_payable.bill_approved",
                "currency": "USD",
                "effective_start": f"{today.year}-01-01",
                "decision_evidence_digest": digest(f"ap-rule:{suffix}"),
                "legs": [
                    {
                        "component": f"ap_mapping:{ap_mapping['id']}",
                        "account_id": accounts["expense"]["id"],
                        "posting_side": "debit",
                        "description": "Approved synthetic AP expense",
                    },
                    {
                        "component": "accounts_payable_control",
                        "account_id": accounts["payable"]["id"],
                        "posting_side": "credit",
                        "description": "Approved synthetic AP control",
                    },
                ],
            },
        )
        object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/source-posting-rules/{ap_posting_rule['id']}/approve",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        ap_credit_rule = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/source-posting-rules",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "rule_version": f"synthetic-ap-credit-{suffix}",
                "source_type": "accounts_payable_credit_application",
                "event_type": "accounts_payable.vendor_credit_applied",
                "currency": "USD",
                "effective_start": f"{today.year}-01-01",
                "decision_evidence_digest": digest(f"ap-credit-rule:{suffix}"),
                "legs": [
                    {
                        "component": "accounts_payable_control",
                        "account_id": accounts["payable"]["id"],
                        "posting_side": "debit",
                        "description": "Applied AP credit control",
                    },
                    {
                        "component": f"ap_mapping:{ap_mapping['id']}",
                        "account_id": accounts["expense"]["id"],
                        "posting_side": "credit",
                        "description": "Applied AP expense credit",
                    },
                ],
            },
        )
        object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/source-posting-rules/{ap_credit_rule['id']}/approve",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        ap_disbursement_rule = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/source-posting-rules",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "rule_version": f"synthetic-ap-disbursement-{suffix}",
                "source_type": "accounts_payable_disbursement_application",
                "event_type": "accounts_payable.disbursement_applied",
                "currency": "USD",
                "effective_start": f"{today.year}-01-01",
                "decision_evidence_digest": digest(
                    f"ap-disbursement-rule:{suffix}"
                ),
                "legs": [
                    {
                        "component": "accounts_payable_control",
                        "account_id": accounts["payable"]["id"],
                        "posting_side": "debit",
                        "description": "Applied AP disbursement control",
                    },
                    {
                        "component": "bank_cash_control",
                        "account_id": accounts["cash"]["id"],
                        "posting_side": "credit",
                        "description": "Applied synthetic cash evidence",
                    },
                ],
            },
        )
        object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/source-posting-rules/{ap_disbursement_rule['id']}/approve",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        vendor = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounts-payable/vendors",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "code": f"SYN-{suffix.upper()}",
                "legal_name": f"Synthetic Supply {suffix}",
                "display_name": f"Synthetic Supply {suffix}",
                "provenance": "synthetic_acceptance",
                "default_terms": "Net 30",
            },
        )
        ap_source_identity = f"synthetic-bill-{suffix}"
        ap_bill_body = {
            "branch_id": branch_id,
            "vendor_id": vendor["id"],
            "vendor_document_number": f"SYN-{suffix}",
            "bill_date": today.isoformat(),
            "received_date": today.isoformat(),
            "due_date": today.isoformat(),
            "terms_snapshot": "Synthetic due on receipt",
            "currency": "USD",
            "source_system": "synthetic_acceptance",
            "source_identity": ap_source_identity,
            "source_digest": digest(ap_source_identity),
            "evidence_reference": f"synthetic://accounts-payable/{suffix}",
            "idempotency_key": ap_source_identity,
            "lines": [
                {
                    "description": "Synthetic qualification supplies",
                    "quantity": "1",
                    "unit": "each",
                    "net_amount": "87.40",
                    "tax_amount": "0",
                    "mapping_id": ap_mapping["id"],
                    "branch_id": branch_id,
                }
            ],
        }
        ap_bill = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounts-payable/bills",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=ap_bill_body,
        )
        ap_replay = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounts-payable/bills",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=ap_bill_body,
        )
        if ap_replay.get("id") != ap_bill.get("id"):
            raise AcceptanceFailure("exact AP replay created a duplicate bill")
        ap_contradiction = dict(ap_bill_body)
        ap_contradiction["source_digest"] = digest(
            f"contradiction:{ap_source_identity}"
        )
        call(
            args.base_url,
            "POST",
            "/api/v1/accounts-payable/bills",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=ap_contradiction,
            expected={409},
        )
        ap_submitted = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounts-payable/bills/{ap_bill['id']}/submit",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": ap_bill["version"]},
        )
        ap_approved = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounts-payable/bills/{ap_bill['id']}/approve",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": ap_submitted["version"]},
        )
        if not ap_approved.get("approval_event_id"):
            raise AcceptanceFailure("approved AP bill lacks source-event evidence")
        ap_report_queries = {"as_of": today.isoformat()}
        ap_income_query = {
            "start_date": f"{today.year}-01-01",
            "end_date": today.isoformat(),
        }
        ap_trial_before = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "trial-balance",
            ap_report_queries,
        )
        ap_balance_before = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "balance-sheet",
            ap_report_queries,
        )
        ap_income_before = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "income-statement",
            ap_income_query,
        )
        ap_journal = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/source-postings/prepare",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "source_type": "accounts_payable_bill",
                "source_id": ap_bill["id"],
                "source_event_id": ap_approved["approval_event_id"],
                "period_id": period["id"],
            },
        )
        ap_journal_approved = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/source-postings/approve",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "source_type": "accounts_payable_bill",
                "source_id": ap_bill["id"],
                "source_event_id": ap_approved["approval_event_id"],
                "journal_id": ap_journal["id"],
                "expected_version": ap_journal["version"],
                "reason": "Independent synthetic AP posting review",
            },
        )
        ap_journal_posted = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{ap_journal['id']}/post",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": ap_journal_approved["version"]},
        )
        ap_posting_receipt = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/source-postings/finalize",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "source_type": "accounts_payable_bill",
                "source_id": ap_bill["id"],
                "source_event_id": ap_approved["approval_event_id"],
                "journal_id": ap_journal_posted["id"],
            },
        )
        if ap_posting_receipt.get("status") != "posted":
            raise AcceptanceFailure("AP source posting did not finalize")
        ap_trial_after = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "trial-balance",
            ap_report_queries,
        )
        ap_balance_after = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "balance-sheet",
            ap_report_queries,
        )
        ap_income_after = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "income-statement",
            ap_income_query,
        )
        ap_ledger = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "general-ledger",
            {
                "start_date": f"{today.year}-01-01",
                "end_date": today.isoformat(),
                "account_id": str(accounts["expense"]["id"]),
            },
        )
        for financial_report, report_name, expected_reconciliation in (
            (ap_trial_before, "trial_balance", "reconciled"),
            (ap_balance_before, "balance_sheet", "reconciled"),
            (ap_income_before, "income_statement", "not_applicable"),
            (ap_trial_after, "trial_balance", "reconciled"),
            (ap_balance_after, "balance_sheet", "reconciled"),
            (ap_income_after, "income_statement", "not_applicable"),
            (ap_ledger, "general_ledger", "not_applicable"),
        ):
            require_report_scope(
                financial_report,
                company_id=company_id,
                branch_id=branch_id,
                currency="USD",
                report_name=report_name,
                reconciliation=expected_reconciliation,
            )
        ap_amount = Decimal("87.40")
        require_ledger_trace(
            ap_ledger.get("rows"),
            journal_id=ap_journal_posted.get("id"),
            account_id=accounts["expense"]["id"],
            branch_id=branch_id,
            source_identity=str(ap_journal_posted["source_identity"]),
            source_digest=str(ap_journal_posted["source_digest"]),
            prepared_by_user_id=str(ap_journal["prepared_by_user_id"]),
            approved_by_user_id=str(ap_journal_approved["approved_by_user_id"]),
            amount=ap_amount,
            source_system="acp_enterprise",
        )
        ap_variance = {
            "trial_balance": decimal(ap_trial_after["total_debits"])
            - decimal(ap_trial_after["total_credits"]),
            "trial_debit_delta": decimal(ap_trial_after["total_debits"])
            - decimal(ap_trial_before["total_debits"])
            - ap_amount,
            "trial_credit_delta": decimal(ap_trial_after["total_credits"])
            - decimal(ap_trial_before["total_credits"])
            - ap_amount,
            "asset_delta": decimal(ap_balance_after["total_assets"])
            - decimal(ap_balance_before["total_assets"]),
            "liability_equity_delta": decimal(
                ap_balance_after["liabilities_equity_and_current_earnings"]
            )
            - decimal(
                ap_balance_before["liabilities_equity_and_current_earnings"]
            ),
            "revenue_delta": decimal(ap_income_after["total_revenue"])
            - decimal(ap_income_before["total_revenue"]),
            "expense_delta": decimal(ap_income_after["total_expenses"])
            - decimal(ap_income_before["total_expenses"])
            - ap_amount,
            "net_income_delta": decimal(ap_income_after["net_income"])
            - decimal(ap_income_before["net_income"])
            + ap_amount,
            "general_ledger_debit": decimal(ap_ledger["total_debits"])
            - ap_amount,
            "general_ledger_credit": decimal(ap_ledger["total_credits"]),
            "general_ledger": decimal(ap_ledger["ending_balance"]) - ap_amount,
        }
        if any(value != 0 for value in ap_variance.values()):
            raise AcceptanceFailure("AP source-to-ledger recomputation found variance")
        ap_checksums = {
            "trial_balance": report_checksum(ap_trial_after),
            "balance_sheet": report_checksum(ap_balance_after),
            "income_statement": report_checksum(ap_income_after),
            "general_ledger": report_checksum(ap_ledger),
        }
        if len(set(ap_checksums.values())) != len(ap_checksums):
            raise AcceptanceFailure("AP report checksums are not independent")
        ap_readback = list_call(
            args.base_url,
            "GET",
            "/api/v1/accounts-payable/bills",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        ap_aging = list_call(
            args.base_url,
            "GET",
            f"/api/v1/accounts-payable/aging?as_of={today.isoformat()}",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        if not any(item.get("id") == ap_bill["id"] for item in ap_readback):
            raise AcceptanceFailure("approved AP bill was absent from readback")
        if not any(item.get("bill_id") == ap_bill["id"] for item in ap_aging):
            raise AcceptanceFailure("approved AP bill was absent from aging")
        credit_identity = f"synthetic-credit-{suffix}"
        vendor_credit = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounts-payable/credits",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "vendor_id": vendor["id"],
                "credit_number": f"SYN-CREDIT-{suffix.upper()}",
                "credit_date": today.isoformat(),
                "currency": "USD",
                "amount": "7.40",
                "reason": "Synthetic returned supplies",
                "mapping_id": ap_mapping["id"],
                "source_system": "synthetic_acceptance",
                "source_identity": credit_identity,
                "source_digest": digest(credit_identity),
            },
        )
        credit_application = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounts-payable/credits/{vendor_credit['id']}/applications",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "bill_id": ap_bill["id"],
                "amount": "7.40",
                "idempotency_key": f"synthetic-credit-application-{suffix}",
            },
        )
        if not credit_application.get("source_event_id"):
            raise AcceptanceFailure("AP credit application lacks source evidence")
        ap_credit_journal, ap_credit_receipt = post_source_fact(
            args.base_url,
            preparer_token=owner_token,
            approver_token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            period_id=period["id"],
            source_type="accounts_payable_credit_application",
            source_id=credit_application["id"],
            source_event_id=credit_application["source_event_id"],
        )
        disbursement_identity = f"synthetic-disbursement-{suffix}"
        disbursement_body = {
            "branch_id": branch_id,
            "vendor_id": vendor["id"],
            "approver_user_id": owner_membership["user_id"],
            "amount": "80.00",
            "currency": "USD",
            "effective_date": today.isoformat(),
            "method_category": "synthetic_check_evidence",
            "external_reference": f"SYNTHETIC-NONPAYMENT-{suffix}",
            "source_system": "synthetic_acceptance",
            "source_identity": disbursement_identity,
            "evidence_digest": digest(disbursement_identity),
        }
        disbursement = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounts-payable/disbursements",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body=disbursement_body,
        )
        disbursement_replay = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounts-payable/disbursements",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body=disbursement_body,
        )
        if disbursement_replay.get("id") != disbursement.get("id"):
            raise AcceptanceFailure(
                "AP disbursement evidence replay created a duplicate"
            )
        disbursement_application = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounts-payable/disbursements/{disbursement['id']}/applications",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "bill_id": ap_bill["id"],
                "amount": "80.00",
                "idempotency_key": f"synthetic-disbursement-application-{suffix}",
            },
        )
        if not disbursement_application.get("source_event_id"):
            raise AcceptanceFailure(
                "AP disbursement application lacks source evidence"
            )
        ap_disbursement_journal, ap_disbursement_receipt = post_source_fact(
            args.base_url,
            preparer_token=owner_token,
            approver_token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            period_id=period["id"],
            source_type="accounts_payable_disbursement_application",
            source_id=disbursement_application["id"],
            source_event_id=disbursement_application["source_event_id"],
        )
        ap_settlement_trial = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "trial-balance",
            ap_report_queries,
        )
        ap_settlement_balance = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "balance-sheet",
            ap_report_queries,
        )
        ap_settlement_income = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "income-statement",
            ap_income_query,
        )
        ap_payable_ledger = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "general-ledger",
            {
                "start_date": f"{today.year}-01-01",
                "end_date": today.isoformat(),
                "account_id": str(accounts["payable"]["id"]),
            },
        )
        ap_cash_ledger = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "general-ledger",
            {
                "start_date": f"{today.year}-01-01",
                "end_date": today.isoformat(),
                "account_id": str(accounts["cash"]["id"]),
            },
        )
        for financial_report, report_name, expected_reconciliation in (
            (ap_settlement_trial, "trial_balance", "reconciled"),
            (ap_settlement_balance, "balance_sheet", "reconciled"),
            (ap_settlement_income, "income_statement", "not_applicable"),
            (ap_payable_ledger, "general_ledger", "not_applicable"),
            (ap_cash_ledger, "general_ledger", "not_applicable"),
        ):
            require_report_scope(
                financial_report,
                company_id=company_id,
                branch_id=branch_id,
                currency="USD",
                report_name=report_name,
                reconciliation=expected_reconciliation,
            )
        payable_rows = ap_payable_ledger.get("rows")
        payable_rows = payable_rows if isinstance(payable_rows, list) else []
        require_ledger_trace(
            [
                row
                for row in payable_rows
                if isinstance(row, dict)
                and row.get("source_identity")
                == ap_credit_journal["source_identity"]
            ],
            journal_id=ap_credit_journal["id"],
            account_id=accounts["payable"]["id"],
            branch_id=branch_id,
            source_identity=str(ap_credit_journal["source_identity"]),
            source_digest=str(ap_credit_journal["source_digest"]),
            prepared_by_user_id=str(ap_credit_journal["prepared_by_user_id"]),
            approved_by_user_id=str(ap_credit_journal["approved_by_user_id"]),
            amount=Decimal("7.40"),
            source_system="acp_enterprise",
        )
        require_ledger_trace(
            [
                row
                for row in payable_rows
                if isinstance(row, dict)
                and row.get("source_identity")
                == ap_disbursement_journal["source_identity"]
            ],
            journal_id=ap_disbursement_journal["id"],
            account_id=accounts["payable"]["id"],
            branch_id=branch_id,
            source_identity=str(ap_disbursement_journal["source_identity"]),
            source_digest=str(ap_disbursement_journal["source_digest"]),
            prepared_by_user_id=str(
                ap_disbursement_journal["prepared_by_user_id"]
            ),
            approved_by_user_id=str(
                ap_disbursement_journal["approved_by_user_id"]
            ),
            amount=Decimal("80.00"),
            source_system="acp_enterprise",
        )
        require_ledger_trace(
            ap_cash_ledger.get("rows"),
            journal_id=ap_disbursement_journal["id"],
            account_id=accounts["cash"]["id"],
            branch_id=branch_id,
            source_identity=str(ap_disbursement_journal["source_identity"]),
            source_digest=str(ap_disbursement_journal["source_digest"]),
            prepared_by_user_id=str(
                ap_disbursement_journal["prepared_by_user_id"]
            ),
            approved_by_user_id=str(
                ap_disbursement_journal["approved_by_user_id"]
            ),
            amount=Decimal("80.00"),
            source_system="acp_enterprise",
            posting_side="credit",
        )
        settlement_amount = Decimal("87.40")
        settlement_variance = {
            "trial_balance": decimal(ap_settlement_trial["total_debits"])
            - decimal(ap_settlement_trial["total_credits"]),
            "trial_debit_delta": decimal(ap_settlement_trial["total_debits"])
            - decimal(ap_trial_after["total_debits"])
            - settlement_amount,
            "trial_credit_delta": decimal(ap_settlement_trial["total_credits"])
            - decimal(ap_trial_after["total_credits"])
            - settlement_amount,
            "asset_delta": decimal(ap_settlement_balance["total_assets"])
            - decimal(ap_balance_after["total_assets"])
            + Decimal("80.00"),
            "liability_equity_delta": decimal(
                ap_settlement_balance["liabilities_equity_and_current_earnings"]
            )
            - decimal(ap_balance_after["liabilities_equity_and_current_earnings"])
            + Decimal("80.00"),
            "revenue_delta": decimal(ap_settlement_income["total_revenue"])
            - decimal(ap_income_after["total_revenue"]),
            "expense_delta": decimal(ap_settlement_income["total_expenses"])
            - decimal(ap_income_after["total_expenses"])
            + Decimal("7.40"),
            "net_income_delta": decimal(ap_settlement_income["net_income"])
            - decimal(ap_income_after["net_income"])
            - Decimal("7.40"),
        }
        if any(value != 0 for value in settlement_variance.values()):
            raise AcceptanceFailure("AP settlement recomputation found variance")
        settlement_checksums = {
            "trial_balance": report_checksum(ap_settlement_trial),
            "balance_sheet": report_checksum(ap_settlement_balance),
            "income_statement": report_checksum(ap_settlement_income),
            "payable_general_ledger": report_checksum(ap_payable_ledger),
            "cash_general_ledger": report_checksum(ap_cash_ledger),
        }
        if len(set(settlement_checksums.values())) != len(settlement_checksums):
            raise AcceptanceFailure("AP settlement checksums are not independent")
        ap_final_readback = list_call(
            args.base_url,
            "GET",
            "/api/v1/accounts-payable/bills",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        ap_final = next(
            (item for item in ap_final_readback if item.get("id") == ap_bill["id"]),
            None,
        )
        if (
            ap_final is None
            or ap_final.get("status") != "paid"
            or decimal(ap_final["open_amount"]) != 0
        ):
            raise AcceptanceFailure(
                "AP credit and synthetic settlement did not close the bill"
            )
        inventory_item = object_call(
            args.base_url,
            "PUT",
            f"/api/v1/inventory/items/SYN-{suffix.upper()}",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "name": f"Synthetic valuation item {suffix}",
                "stocking_unit": "each",
                "allow_fractional": False,
            },
        )
        inventory_location = object_call(
            args.base_url,
            "POST",
            "/api/v1/inventory/locations",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "branch_id": branch_id,
                "code": f"SYN{suffix[:8].upper()}",
                "name": f"Synthetic valuation warehouse {suffix}",
                "location_type": "warehouse",
            },
        )
        purchasing_vendor = object_call(
            args.base_url,
            "POST",
            "/api/v1/purchasing/vendors",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "code": f"PV-{suffix.upper()}",
                "display_name": f"Synthetic Materials {suffix}",
                "legal_name": f"Synthetic Materials {suffix}",
                "provenance_reference": f"synthetic://purchasing/vendor/{suffix}",
                "idempotency_key": f"purchasing-vendor-{suffix}",
            },
        )
        purchase_order = object_call(
            args.base_url,
            "POST",
            "/api/v1/purchasing/purchase-orders",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "branch_id": branch_id,
                "vendor_id": purchasing_vendor["id"],
                "po_number": f"SYN-PO-{suffix.upper()}",
                "currency": "USD",
                "expected_date": today.isoformat(),
                "idempotency_key": f"purchase-order-{suffix}",
            },
        )
        purchase_order_line = object_call(
            args.base_url,
            "POST",
            f"/api/v1/purchasing/purchase-orders/{purchase_order['id']}/lines",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "expected_po_version": purchase_order["version"],
                "inventory_item_id": inventory_item["id"],
                "description": "Synthetic valuation receipt",
                "quantity": "4",
                "unit": "each",
                "unit_cost": "12.34",
                "expected_date": today.isoformat(),
                "idempotency_key": f"purchase-order-line-{suffix}",
            },
        )
        purchase_order = object_call(
            args.base_url,
            "GET",
            f"/api/v1/purchasing/purchase-orders/{purchase_order['id']}",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        purchase_order = object_call(
            args.base_url,
            "POST",
            f"/api/v1/purchasing/purchase-orders/{purchase_order['id']}/submit",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "expected_version": purchase_order["version"],
                "reason": "Synthetic valuation qualification",
                "idempotency_key": f"purchase-order-submit-{suffix}",
            },
        )
        purchase_order = object_call(
            args.base_url,
            "POST",
            f"/api/v1/purchasing/purchase-orders/{purchase_order['id']}/approve",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "expected_version": purchase_order["version"],
                "reason": "Independent synthetic approval",
                "idempotency_key": f"purchase-order-approve-{suffix}",
            },
        )
        purchase_order = object_call(
            args.base_url,
            "POST",
            f"/api/v1/purchasing/purchase-orders/{purchase_order['id']}/issue",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "expected_version": purchase_order["version"],
                "reason": "Synthetic receipt qualification",
                "idempotency_key": f"purchase-order-issue-{suffix}",
            },
        )
        receipt_body = {
            "expected_po_version": purchase_order["version"],
            "receiving_event_identity": f"synthetic-receipt-{suffix}",
            "received_at": datetime.now(timezone.utc).isoformat(),
            "effective_date": today.isoformat(),
            "source_reference": f"synthetic://purchasing/receipt/{suffix}",
            "receiving_location_id": inventory_location["id"],
            "idempotency_key": f"purchase-order-receipt-{suffix}",
            "lines": [
                {
                    "purchase_order_line_id": purchase_order_line["id"],
                    "accepted_quantity": "4",
                    "rejected_quantity": "0",
                }
            ],
        }
        purchase_receipt = object_call(
            args.base_url,
            "POST",
            f"/api/v1/purchasing/purchase-orders/{purchase_order['id']}/receipts",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=receipt_body,
        )
        receipt_replay = object_call(
            args.base_url,
            "POST",
            f"/api/v1/purchasing/purchase-orders/{purchase_order['id']}/receipts",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=receipt_body,
        )
        if receipt_replay.get("id") != purchase_receipt.get("id"):
            raise AcceptanceFailure("inventory receipt replay created a duplicate")
        purchasing_workspace = object_call(
            args.base_url,
            "GET",
            "/api/v1/purchasing",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        valuation_policy = next(
            (
                item
                for item in purchasing_workspace["policies"]
                if item.get("branch_id") == branch_id
                and item.get("policy_type") == "valuation"
            ),
            None,
        )
        if not (
            valuation_policy
            and valuation_policy.get("status") == "active"
            and valuation_policy.get("configuration") == {"method": "weighted_average"}
        ):
            policy_body: dict[str, object] = {
                "branch_id": branch_id,
                "policy_type": "valuation",
                "status": "active",
                "configuration": {"method": "weighted_average"},
                "readiness_reason": "Synthetic weighted-average valuation qualification",
                "idempotency_key": f"valuation-policy-{suffix}",
            }
            if valuation_policy:
                policy_body["expected_version"] = valuation_policy["version"]
            valuation_policy = object_call(
                args.base_url,
                "PUT",
                "/api/v1/purchasing/supply-chain-policies",
                token=owner_token,
                company_id=company_id,
                branch_id=branch_id,
                body=policy_body,
            )
        inventory_overview = object_call(
            args.base_url,
            "GET",
            f"/api/v1/inventory/overview?branch_id={branch_id}",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        cost_readiness = object_call(
            args.base_url,
            "GET",
            "/api/v1/inventory/cost-readiness",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        quantity = next(
            (
                item
                for item in inventory_overview["quantities"]
                if item.get("item_id") == inventory_item["id"]
                and item.get("location_id") == inventory_location["id"]
            ),
            None,
        )
        valuation = next(
            (
                item
                for item in cost_readiness["readiness"]
                if item.get("inventory_item_id") == inventory_item["id"]
            ),
            None,
        )
        if quantity is None or valuation is None:
            raise AcceptanceFailure(
                "inventory quantity or valuation readback is missing"
            )
        independently_valued = decimal(quantity["on_hand"]) * Decimal("12.34")
        if (
            decimal(quantity["on_hand"]) != Decimal(4)
            or decimal(valuation["inventory_value"]) != independently_valued
            or valuation.get("readiness_state") != "READY"
        ):
            raise AcceptanceFailure("inventory valuation did not tie independently")
        cycle_count = object_call(
            args.base_url,
            "POST",
            "/api/v1/inventory/cycle-counts",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "branch_id": branch_id,
                "location_id": inventory_location["id"],
                "name": f"Synthetic zero-variance count {suffix}",
                "idempotency_key": f"cycle-count-{suffix}",
            },
        )
        count_entry = object_call(
            args.base_url,
            "POST",
            f"/api/v1/inventory/cycle-counts/{cycle_count['id']}/entries",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "item_id": inventory_item["id"],
                "counted_quantity": "4",
                "counted_at": datetime.now(timezone.utc).isoformat(),
                "idempotency_key": f"cycle-count-entry-{suffix}",
            },
        )
        completed_count = object_call(
            args.base_url,
            "POST",
            f"/api/v1/inventory/cycle-counts/{cycle_count['id']}/complete",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": cycle_count["version"]},
        )
        if (
            decimal(count_entry["variance"]) != 0
            or completed_count.get("status") != "completed"
        ):
            raise AcceptanceFailure(
                "inventory physical count did not close at zero variance"
            )
        key = f"synthetic-sale-{suffix}"
        journal_body = {
            "period_id": period["id"],
            "journal_type": "manual",
            "effective_date": today.isoformat(),
            "currency": "USD",
            "description": "Synthetic accepted service",
            "source_system": "synthetic_acceptance",
            "source_type": "service_sale",
            "source_identity": key,
            "source_digest": digest(key),
            "posting_rule_version": "synthetic-acceptance-v1",
            "client_idempotency_key": key,
            "lines": [
                {
                    "account_id": accounts["receivable"]["id"],
                    "branch_id": branch_id,
                    "debit": "125.25",
                    "credit": "0",
                    "description": "Synthetic receivable",
                },
                {
                    "account_id": accounts["revenue"]["id"],
                    "branch_id": branch_id,
                    "debit": "0",
                    "credit": "125.25",
                    "description": "Synthetic revenue",
                },
            ],
        }
        journal = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/journals",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=journal_body,
        )
        replay = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/journals",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=journal_body,
        )
        if replay.get("id") != journal.get("id"):
            raise AcceptanceFailure("exact journal replay created a duplicate")
        contradictory = dict(journal_body)
        contradictory["description"] = "Contradictory replay"
        contradictory["source_digest"] = digest(f"contradiction:{key}")
        call(
            args.base_url,
            "POST",
            "/api/v1/accounting/journals",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=contradictory,
            expected={409},
        )
        income_query = {
            "start_date": f"{today.year}-01-01",
            "end_date": today.isoformat(),
        }
        queries = {"as_of": today.isoformat()}
        income_before = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "income-statement",
            income_query,
        )
        trial_before = report(
            args.base_url, owner_token, company_id, branch_id, "trial-balance", queries
        )
        balance_before = report(
            args.base_url, owner_token, company_id, branch_id, "balance-sheet", queries
        )
        prepared = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{journal['id']}/prepare",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": journal["version"]},
        )
        approved = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{journal['id']}/approve",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "expected_version": prepared["version"],
                "evidence_digest": digest(f"approval:{journal['id']}"),
                "reason": "Independent synthetic finance review",
            },
        )
        require_distinct_actors(prepared, approved)
        posted = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{journal['id']}/post",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": approved["version"]},
        )
        correction_key = f"synthetic-correction-{suffix}"
        correction = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/journals",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "period_id": period["id"],
                "journal_type": "corrective",
                "effective_date": today.isoformat(),
                "currency": "USD",
                "description": "Synthetic historical correction control",
                "source_system": "synthetic_acceptance",
                "source_type": "financial_correction",
                "source_identity": correction_key,
                "source_digest": digest(correction_key),
                "posting_rule_version": "synthetic-correction-v1",
                "client_idempotency_key": correction_key,
                "evidence_digest": digest(f"correction-control:{correction_key}"),
                "control_override_reason": "Synthetic correction qualification",
                "lines": [
                    {
                        "account_id": accounts["expense"]["id"],
                        "branch_id": branch_id,
                        "debit": "3.00",
                        "credit": "0",
                        "description": "Synthetic correction expense",
                    },
                    {
                        "account_id": accounts["payable"]["id"],
                        "branch_id": branch_id,
                        "debit": "0",
                        "credit": "3.00",
                        "description": "Synthetic correction payable",
                    },
                ],
            },
        )
        correction_prepared = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{correction['id']}/prepare",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": correction["version"]},
        )
        correction_approved = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{correction['id']}/approve",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "expected_version": correction_prepared["version"],
                "evidence_digest": digest(f"approval:{correction['id']}"),
                "reason": "Independent synthetic correction review",
            },
        )
        require_distinct_actors(correction_prepared, correction_approved)
        correction_posted = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{correction['id']}/post",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": correction_approved["version"]},
        )
        reversal_key = f"synthetic-reversal-{suffix}"
        reversal_body = {
            "effective_date": today.isoformat(),
            "period_id": period["id"],
            "client_idempotency_key": reversal_key,
            "source_digest": digest(reversal_key),
            "evidence_digest": digest(f"reversal-evidence:{correction_key}"),
            "reason": "Reverse synthetic historical correction",
        }
        reversal = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{correction['id']}/reversals",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body=reversal_body,
        )
        reversal_replay = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{correction['id']}/reversals",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body=reversal_body,
        )
        if reversal_replay.get("id") != reversal.get("id"):
            raise AcceptanceFailure("exact correction reversal created a duplicate")
        conflicting_reversal = dict(reversal_body)
        conflicting_reversal["evidence_digest"] = digest(
            f"contradictory-reversal:{correction_key}"
        )
        call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{correction['id']}/reversals",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body=conflicting_reversal,
            expected={409},
        )
        reversal_approved = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{reversal['id']}/approve",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "expected_version": reversal["version"],
                "evidence_digest": digest(f"approval:{reversal['id']}"),
                "reason": "Independent synthetic reversal review",
            },
        )
        require_distinct_actors(reversal, reversal_approved)
        reversal_posted = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{reversal['id']}/post",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": reversal_approved["version"]},
        )
        require_exact_inverse(correction_posted, reversal_posted)
        cash_key = f"synthetic-bank-cash-{suffix}"
        cash_journal = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/journals",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "period_id": period["id"],
                "journal_type": "corrective",
                "effective_date": today.isoformat(),
                "currency": "USD",
                "description": "Synthetic bank deposit",
                "source_system": "synthetic_acceptance",
                "source_type": "bank_deposit",
                "source_identity": cash_key,
                "source_digest": digest(cash_key),
                "posting_rule_version": "synthetic-acceptance-v1",
                "client_idempotency_key": cash_key,
                "evidence_digest": digest(f"bank-control:{cash_key}"),
                "control_override_reason": "Synthetic bank reconciliation qualification",
                "lines": [
                    {
                        "account_id": accounts["cash"]["id"],
                        "branch_id": branch_id,
                        "debit": "50.00",
                        "credit": "0",
                        "description": "Synthetic deposited cash",
                    },
                    {
                        "account_id": accounts["revenue"]["id"],
                        "branch_id": branch_id,
                        "debit": "0",
                        "credit": "50.00",
                        "description": "Synthetic deposited revenue",
                    },
                ],
            },
        )
        cash_prepared = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{cash_journal['id']}/prepare",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": cash_journal["version"]},
        )
        cash_approved = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{cash_journal['id']}/approve",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "expected_version": cash_prepared["version"],
                "evidence_digest": digest(f"approval:{cash_journal['id']}"),
                "reason": "Independent synthetic bank deposit review",
            },
        )
        require_distinct_actors(cash_prepared, cash_approved)
        object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{cash_journal['id']}/post",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": cash_approved["version"]},
        )
        bank_source = f"synthetic-bank-{suffix}"
        bank_account = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/banking/accounts",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                "ledger_account_id": accounts["cash"]["id"],
                "institution_name": "Synthetic Offline Bank",
                "account_name": f"Qualification checking {suffix}",
                "account_type": "checking",
                "masked_identity": f"x{suffix[-4:]}",
                "currency": "USD",
                "source_system": "synthetic_statement",
                "source_account_id": bank_source,
                "source_version": "1",
                "source_digest": digest(bank_source),
                "source_as_of": datetime.now(timezone.utc).isoformat(),
                "opening_balance": "0",
                "opening_balance_date": f"{today.year}-01-01",
                "opening_balance_provenance": {
                    "fixture": "synthetic_disposable",
                    "external_provider": False,
                },
            },
        )
        bank_transaction_identity = f"synthetic-deposit-{suffix}"
        bank_disbursement_identity = f"synthetic-disbursement-{suffix}"
        import_request = {
            "statement_identity": f"synthetic-statement-{suffix}",
            "period_start": today.isoformat(),
            "period_end": today.isoformat(),
            "opening_balance": "0",
            "ending_balance": "-30.00",
            "transactions": [
                {
                    "source_system": "synthetic_statement",
                    "external_transaction_id": bank_transaction_identity,
                    "source_version": "1",
                    "source_digest": digest(bank_transaction_identity),
                    "acquired_at": datetime.now(timezone.utc).isoformat(),
                    "source_as_of": datetime.now(timezone.utc).isoformat(),
                    "posted_date": today.isoformat(),
                    "effective_date": today.isoformat(),
                    "amount": "50.00",
                    "currency": "USD",
                    "direction": "inflow",
                    "kind": "deposit",
                    "description": "Synthetic offline statement deposit",
                    "state": "posted",
                },
                {
                    "source_system": "synthetic_statement",
                    "external_transaction_id": bank_disbursement_identity,
                    "source_version": "1",
                    "source_digest": digest(bank_disbursement_identity),
                    "acquired_at": datetime.now(timezone.utc).isoformat(),
                    "source_as_of": datetime.now(timezone.utc).isoformat(),
                    "posted_date": today.isoformat(),
                    "effective_date": today.isoformat(),
                    "amount": "80.00",
                    "currency": "USD",
                    "direction": "outflow",
                    "kind": "disbursement",
                    "description": "Synthetic offline statement disbursement",
                    "state": "posted",
                },
            ],
        }
        import_preview = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/banking/accounts/{bank_account['id']}/imports/preview",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=import_request,
        )
        import_confirm = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/banking/accounts/{bank_account['id']}/imports/confirm",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={**import_request, "preview_digest": import_preview["preview_digest"]},
        )
        if import_confirm.get("persisted_count") != 2:
            raise AcceptanceFailure("synthetic bank statement rows did not persist")
        replay_preview = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/banking/accounts/{bank_account['id']}/imports/preview",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=import_request,
        )
        replay_confirm = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/banking/accounts/{bank_account['id']}/imports/confirm",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={**import_request, "preview_digest": replay_preview["preview_digest"]},
        )
        if replay_confirm.get("replay_count") != 2:
            raise AcceptanceFailure("bank statement replay was not classified safely")
        bank_transactions = list_call(
            args.base_url,
            "GET",
            f"/api/v1/accounting/banking/accounts/{bank_account['id']}/transactions",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        bank_transaction = next(
            (
                item
                for item in bank_transactions
                if item.get("external_transaction_id") == bank_transaction_identity
            ),
            None,
        )
        bank_disbursement = next(
            (
                item
                for item in bank_transactions
                if item.get("external_transaction_id") == bank_disbursement_identity
            ),
            None,
        )
        if (
            bank_transaction is None
            or bank_disbursement is None
            or len(bank_transactions) != 2
        ):
            raise AcceptanceFailure("bank transaction readback was incomplete")
        reconciliation_request = {
            "statement_identity": import_request["statement_identity"],
            "period_start": today.isoformat(),
            "period_end": today.isoformat(),
            "ending_balance": "-30.00",
            "cleared_transaction_ids": [
                bank_transaction["id"],
                bank_disbursement["id"],
            ],
        }
        reconciliation_preview = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/banking/accounts/{bank_account['id']}/reconciliations/preview",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=reconciliation_request,
        )
        if decimal(reconciliation_preview["difference"]) != 0:
            raise AcceptanceFailure(
                "bank reconciliation preview has unexplained variance"
            )
        reconciliation = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/banking/accounts/{bank_account['id']}/reconciliations/prepare",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={
                **reconciliation_request,
                "book_balance": reconciliation_preview["book_balance"],
                "cleared_total": reconciliation_preview["cleared_total"],
                "outstanding_total": reconciliation_preview["outstanding_total"],
                "outstanding_items": [],
                "source_evidence": {
                    "source_digest": digest(str(import_request["statement_identity"])),
                    "currency": "USD",
                    "fixture": "synthetic_disposable",
                    "provider_mutation": False,
                },
            },
        )
        submitted_reconciliation = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/banking/accounts/{bank_account['id']}/reconciliations/{reconciliation['id']}/submit",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": reconciliation["version"]},
        )
        closed_reconciliation = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/banking/accounts/{bank_account['id']}/reconciliations/{reconciliation['id']}/close",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": submitted_reconciliation["version"]},
        )
        reconciliation_history = list_call(
            args.base_url,
            "GET",
            f"/api/v1/accounting/banking/accounts/{bank_account['id']}/reconciliations/history",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        if not any(
            item.get("id") == reconciliation["id"] and item.get("status") == "closed"
            for item in reconciliation_history
        ):
            raise AcceptanceFailure("closed reconciliation was absent from history")
        queries = {"as_of": today.isoformat()}
        trial = report(
            args.base_url, owner_token, company_id, branch_id, "trial-balance", queries
        )
        balance = report(
            args.base_url, owner_token, company_id, branch_id, "balance-sheet", queries
        )
        income = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "income-statement",
            income_query,
        )
        ledger = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "general-ledger",
            {
                "start_date": f"{today.year}-01-01",
                "end_date": today.isoformat(),
                "account_id": str(accounts["receivable"]["id"]),
            },
        )
        if ledger.get("account_id") != accounts["receivable"]["id"]:
            raise AcceptanceFailure("General Ledger account scope is contradictory")
        for financial_report, report_name, reconciliation in (
            (trial_before, "trial_balance", "reconciled"),
            (balance_before, "balance_sheet", "reconciled"),
            (income_before, "income_statement", "not_applicable"),
            (trial, "trial_balance", "reconciled"),
            (balance, "balance_sheet", "reconciled"),
            (income, "income_statement", "not_applicable"),
            (ledger, "general_ledger", "not_applicable"),
        ):
            require_report_scope(
                financial_report,
                company_id=company_id,
                branch_id=branch_id,
                currency="USD",
                report_name=report_name,
                reconciliation=reconciliation,
            )
        fixture_amount = Decimal("125.25")
        net_posted_amount = Decimal("175.25")
        trial_posted_amount = Decimal("181.25")
        require_ledger_trace(
            ledger.get("rows"),
            journal_id=posted.get("id"),
            account_id=accounts["receivable"]["id"],
            branch_id=branch_id,
            source_identity=key,
            source_digest=digest(key),
            prepared_by_user_id=str(prepared["prepared_by_user_id"]),
            approved_by_user_id=str(approved["approved_by_user_id"]),
            amount=fixture_amount,
        )
        variance = {
            "trial_balance": decimal(trial["total_debits"])
            - decimal(trial["total_credits"]),
            "trial_debit_delta": decimal(trial["total_debits"])
            - decimal(trial_before["total_debits"])
            - trial_posted_amount,
            "trial_credit_delta": decimal(trial["total_credits"])
            - decimal(trial_before["total_credits"])
            - trial_posted_amount,
            "balance_sheet": decimal(balance["total_assets"])
            - decimal(balance["liabilities_equity_and_current_earnings"]),
            "asset_delta": decimal(balance["total_assets"])
            - decimal(balance_before["total_assets"])
            - net_posted_amount,
            "liability_equity_delta": decimal(
                balance["liabilities_equity_and_current_earnings"]
            )
            - decimal(balance_before["liabilities_equity_and_current_earnings"])
            - net_posted_amount,
            "income": decimal(income["net_income"])
            - decimal(income_before["net_income"])
            - net_posted_amount,
            "revenue_delta": decimal(income["total_revenue"])
            - decimal(income_before["total_revenue"])
            - net_posted_amount,
            "general_ledger_debit": decimal(ledger["total_debits"]) - fixture_amount,
            "general_ledger_credit": decimal(ledger["total_credits"]),
            "general_ledger": decimal(ledger["ending_balance"]) - fixture_amount,
        }
        if any(value != 0 for value in variance.values()):
            raise AcceptanceFailure(
                "independent financial recomputation found variance"
            )
        checksums = {
            name: report_checksum(value)
            for name, value in (
                ("trial_balance", trial),
                ("balance_sheet", balance),
                ("income_statement", income),
                ("general_ledger", ledger),
            )
        }
        if len(set(checksums.values())) != len(checksums):
            raise AcceptanceFailure("financial report checksums are not independent")
        receipt = {
            "contract": "twelvehats.accounting-operational-acceptance/v1",
            "fixture": "SYNTHETIC_DISPOSABLE",
            "company_id": company_id,
            "branch_id": branch_id,
            "journal_id": posted["id"],
            "receivable_account_id": accounts["receivable"]["id"],
            "serving_sha": health["version"],
            "runtime_identity": {
                "status": health["status"],
                "version": health["version"],
                "environment": health["environment"],
            },
            "accounts_payable": {
                "bill_id": ap_bill["id"],
                "bill_number": ap_bill["bill_number"],
                "approval_status": ap_approved["status"],
                "final_status": ap_final["status"],
                "amount": ap_approved["total_amount"],
                "credit_id": vendor_credit["id"],
                "credit_application_id": credit_application["id"],
                "credit_posting_journal_id": ap_credit_journal["id"],
                "credit_posting_receipt_id": ap_credit_receipt["id"],
                "disbursement_id": disbursement["id"],
                "disbursement_application_id": disbursement_application["id"],
                "disbursement_posting_journal_id": ap_disbursement_journal["id"],
                "disbursement_posting_receipt_id": ap_disbursement_receipt["id"],
                "ending_open_amount": ap_final["open_amount"],
                "posting_journal_id": ap_journal_posted["id"],
                "posting_receipt_id": ap_posting_receipt["id"],
                "source_event_id": ap_approved["approval_event_id"],
                "source_to_ledger_tied": True,
                "zero_unexplained_variance": True,
                "variance": {
                    key: str(value) for key, value in ap_variance.items()
                },
                "statement_checksums": ap_checksums,
                "settlement_variance": {
                    key: str(value) for key, value in settlement_variance.items()
                },
                "settlement_statement_checksums": settlement_checksums,
                "exact_replay_single_authority": True,
                "contradictory_replay_rejected": True,
                "disbursement_replay_single_authority": True,
                "external_money_movement": 0,
            },
            "banking": {
                "bank_account_id": bank_account["id"],
                "account_name": bank_account["account_name"],
                "transaction_id": bank_transaction["id"],
                "reconciliation_id": closed_reconciliation["id"],
                "reconciliation_status": closed_reconciliation["status"],
                "difference": closed_reconciliation["difference"],
                "statement_replay_count": replay_confirm["replay_count"],
                "provider_mutations": 0,
                "money_movement": 0,
            },
            "inventory": {
                "item_id": inventory_item["id"],
                "item_name": inventory_item["name"],
                "location_id": inventory_location["id"],
                "purchase_order_id": purchase_order["id"],
                "receipt_id": purchase_receipt["id"],
                "receipt_replay_single_authority": True,
                "on_hand_quantity": quantity["on_hand"],
                "valuation_method": valuation["valuation_method"],
                "valuation_unit_cost": valuation["valuation_unit_cost"],
                "inventory_value": valuation["inventory_value"],
                "currency": valuation["valuation_currency"],
                "cycle_count_id": completed_count["id"],
                "cycle_count_variance": count_entry["variance"],
            },
            "financial_correction": {
                "original_journal_id": correction_posted["id"],
                "reversal_journal_id": reversal_posted["id"],
                "reversal_of_id": reversal_posted["reversal_of_id"],
                "amount": "3.00",
                "exact_inverse": True,
                "exact_replay_single_authority": True,
                "contradictory_evidence_rejected": True,
                "distinct_preparer_and_approver": True,
            },
            "distinct_preparer_and_approver": True,
            "exact_replay_single_authority": True,
            "contradictory_replay_rejected": True,
            "zero_unexplained_variance": True,
            "variance": {key: str(value) for key, value in variance.items()},
            "statement_checksums": checksums,
            "financial_reports": {
                "currency": "USD",
                "trial_balance": {
                    "total_debits": format(decimal(trial["total_debits"]), ".2f"),
                    "total_credits": format(decimal(trial["total_credits"]), ".2f"),
                },
                "balance_sheet": {
                    "total_assets": format(decimal(balance["total_assets"]), ".2f"),
                    "liabilities_equity_and_current_earnings": format(
                        decimal(balance["liabilities_equity_and_current_earnings"]),
                        ".2f",
                    ),
                },
                "income_statement": {
                    "total_revenue": format(decimal(income["total_revenue"]), ".2f"),
                    "total_expenses": format(decimal(income["total_expenses"]), ".2f"),
                    "net_income": format(decimal(income["net_income"]), ".2f"),
                },
                "general_ledger": {
                    "account_code": str(accounts["receivable"]["code"]),
                    "account_name": str(accounts["receivable"]["name"]),
                    "source_type": "service_sale",
                    "source_identity": key,
                    "fixture_debit": format(fixture_amount, ".2f"),
                    "fixture_credit": "0.00",
                    "total_debits": format(decimal(ledger["total_debits"]), ".2f"),
                    "total_credits": format(decimal(ledger["total_credits"]), ".2f"),
                    "ending_balance": format(decimal(ledger["ending_balance"]), ".2f"),
                },
            },
            "external_mutations": 0,
            "all_county_operational_acceptance": False,
        }
        write_protected_json(args.receipt, receipt)
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "receipt": args.receipt.name,
                    "zero_unexplained_variance": True,
                }
            )
        )
    except (
        AcceptanceFailure,
        ArithmeticError,
        KeyError,
        ValueError,
        json.JSONDecodeError,
    ) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
