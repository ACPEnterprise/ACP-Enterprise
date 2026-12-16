#!/usr/bin/env python3
"""Qualify native Accounting with disposable, synthetic, authenticated evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4


class AcceptanceFailure(RuntimeError):
    pass


SHA40 = re.compile(r"^[0-9a-f]{40}$")
DIGEST64 = re.compile(r"^[0-9a-f]{64}$")
MONEY = re.compile(r"^-?(?:0|[1-9]\d{0,15})\.\d{2}$")


def canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()


def require_runtime_identity(value: object, candidate_sha: str) -> dict[str, str]:
    if not SHA40.fullmatch(candidate_sha):
        raise AcceptanceFailure("candidate SHA must be an exact lowercase Git SHA")
    if not isinstance(value, dict):
        raise AcceptanceFailure("runtime identity is unavailable")
    if (
        value.get("status") != "alive"
        or value.get("environment") != "preview"
        or value.get("version") != candidate_sha
    ):
        raise AcceptanceFailure("runtime identity does not match the preview candidate")
    application = value.get("application")
    if not isinstance(application, str) or not application:
        raise AcceptanceFailure("runtime identity lacks application authority")
    return {
        "application": application,
        "environment": "preview",
        "serving_sha": candidate_sha,
    }


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise AcceptanceFailure(f"financial report lacks {field}")
    return value


def _money(value: object, field: str) -> str:
    if not isinstance(value, str) or not MONEY.fullmatch(value) or value == "-0.00":
        raise AcceptanceFailure(f"financial report {field} is not canonical money")
    return value


def _rows(
    values: object,
    *,
    section: str,
    identity_field: str,
    field_names: tuple[str, ...],
) -> list[dict[str, object]]:
    if not isinstance(values, list):
        raise AcceptanceFailure("financial report rows are unavailable")
    result: list[dict[str, object]] = []
    seen: set[str] = set()
    for item in values:
        if not isinstance(item, dict):
            raise AcceptanceFailure("financial report row is invalid")
        identity = _text(item.get(identity_field), identity_field)
        row_key = f"{section}:{identity}"
        if row_key in seen:
            raise AcceptanceFailure("financial report contains duplicate labeled rows")
        seen.add(row_key)
        fields = {name: _money(item.get(name), name) for name in field_names}
        result.append(
            {
                "identity": identity,
                "section": section,
                "account_code": _text(
                    item.get("code") or item.get("account_code"), "account_code"
                ),
                "account_name": _text(
                    item.get("name") or item.get("account_name"), "account_name"
                ),
                "fields": fields,
            }
        )
    return result


def financial_report_expectation(
    report_name: str,
    value: object,
    *,
    as_of: str,
    start_date: str,
    company_id: str,
    branch_id: str,
    receivable_account_id: str,
) -> dict[str, object]:
    if not isinstance(value, dict) or not isinstance(value.get("manifest"), dict):
        raise AcceptanceFailure("financial report evidence is incomplete")
    manifest = value["manifest"]
    if manifest.get("report_name") != report_name:
        raise AcceptanceFailure("financial report identity conflicts with its endpoint")
    checksum = _text(manifest.get("checksum"), "manifest.checksum")
    if not DIGEST64.fullmatch(checksum):
        raise AcceptanceFailure("financial report manifest checksum is invalid")
    cutoff = _text(manifest.get("ledger_cutoff"), "manifest.ledger_cutoff")
    if not DIGEST64.fullmatch(cutoff):
        raise AcceptanceFailure("financial report ledger cutoff is invalid")
    if (
        manifest.get("company_id") != company_id
        or manifest.get("branch_id") != branch_id
    ):
        raise AcceptanceFailure("financial report manifest tenant scope is invalid")
    if manifest.get("as_of_date") != as_of:
        raise AcceptanceFailure(
            "financial report cutoff date conflicts with acceptance"
        )
    expected_start = (
        start_date if report_name in {"income_statement", "general_ledger"} else None
    )
    if manifest.get("start_date") != expected_start:
        raise AcceptanceFailure("financial report period conflicts with acceptance")
    scope = value.get("scope")
    if not isinstance(scope, dict):
        raise AcceptanceFailure("financial report scope is unavailable")
    if (
        scope.get("company_id") != company_id
        or scope.get("branch_id") != branch_id
        or scope.get("includes_company_unassigned") is not False
    ):
        raise AcceptanceFailure("financial report scope is not branch exact")
    if report_name == "trial_balance":
        rows = _rows(
            value.get("rows"),
            section="",
            identity_field="account_id",
            field_names=(
                "beginning_balance",
                "debits",
                "credits",
                "ending_balance",
            ),
        )
        total_names = (
            "total_beginning_balance",
            "total_debits",
            "total_credits",
            "total_ending_balance",
        )
    elif report_name == "balance_sheet":
        rows = []
        for section in ("assets", "liabilities", "equity"):
            rows.extend(
                _rows(
                    value.get(section),
                    section=section,
                    identity_field="account_id",
                    field_names=("amount",),
                )
            )
        total_names = (
            "current_earnings",
            "total_assets",
            "total_liabilities",
            "total_equity",
            "liabilities_equity_and_current_earnings",
        )
    elif report_name == "income_statement":
        rows = []
        for section in ("revenue", "expenses"):
            rows.extend(
                _rows(
                    value.get(section),
                    section=section,
                    identity_field="account_id",
                    field_names=("amount",),
                )
            )
        total_names = ("total_revenue", "total_expenses", "net_income")
    elif report_name == "general_ledger":
        if value.get("account_id") != receivable_account_id:
            raise AcceptanceFailure("general ledger account scope is invalid")
        rows = _rows(
            value.get("rows"),
            section="",
            identity_field="line_id",
            field_names=("debit", "credit", "running_balance"),
        )
        total_names = ("ending_balance", "total_credits", "total_debits")
    else:
        raise AcceptanceFailure("unsupported financial report identity")
    return {
        "report_name": report_name,
        "currency": _text(manifest.get("currency"), "manifest.currency"),
        "rows": rows,
        "totals": {name: _money(value.get(name), name) for name in total_names},
        "source_manifest": {
            "checksum": checksum,
            "ledger_cutoff": cutoff,
            "company_id": company_id,
            "branch_id": branch_id,
            "account_id": (
                receivable_account_id if report_name == "general_ledger" else None
            ),
            "as_of_date": as_of,
            "start_date": expected_start,
            "currency": _text(manifest.get("currency"), "manifest.currency"),
            "accounting_basis": _text(
                manifest.get("accounting_basis"), "manifest.accounting_basis"
            ),
            "scope": {
                "company_id": scope.get("company_id"),
                "branch_id": scope.get("branch_id"),
                "scope_label": _text(scope.get("scope_label"), "scope.scope_label"),
                "includes_company_unassigned": scope.get("includes_company_unassigned"),
            },
        },
    }


def seal_financial_report_expectations(
    *,
    candidate_sha: str,
    runtime_identity: dict[str, str],
    company_id: str,
    branch_id: str,
    receivable_account_id: str,
    as_of: str,
    start_date: str,
    reports: dict[str, object],
) -> tuple[dict[str, object], dict[str, object]]:
    if not company_id or not branch_id or not receivable_account_id:
        raise AcceptanceFailure("financial expectation tenant scope is incomplete")
    try:
        parsed_start = date.fromisoformat(start_date)
        parsed_end = date.fromisoformat(as_of)
    except ValueError as error:
        raise AcceptanceFailure("financial expectation period is invalid") from error
    if parsed_start > parsed_end:
        raise AcceptanceFailure("financial expectation period is inverted")
    expected_names = (
        "trial_balance",
        "balance_sheet",
        "income_statement",
        "general_ledger",
    )
    if tuple(sorted(reports)) != tuple(sorted(expected_names)):
        raise AcceptanceFailure("financial expectation report set is incomplete")
    expectations = {
        name: financial_report_expectation(
            name,
            reports[name],
            as_of=as_of,
            start_date=start_date,
            company_id=company_id,
            branch_id=branch_id,
            receivable_account_id=receivable_account_id,
        )
        for name in expected_names
    }
    scope = {
        "candidate_sha": candidate_sha,
        "serving_sha": runtime_identity["serving_sha"],
        "environment": runtime_identity["environment"],
        "company_id": company_id,
        "branch_id": branch_id,
        "receivable_account_id": receivable_account_id,
        "as_of": as_of,
        "start_date": start_date,
        "manifest_checksums": {
            name: expectations[name]["source_manifest"]["checksum"]  # type: ignore[index]
            for name in expected_names
        },
        "ledger_cutoffs": {
            name: expectations[name]["source_manifest"]["ledger_cutoff"]  # type: ignore[index]
            for name in expected_names
        },
    }
    seal = {
        "contract": "twelvehats.accounting-financial-expectations-seal/v1",
        "canonicalization": "json-sort-keys-compact-utf8-sha256",
        **scope,
        "expectations_digest": canonical_digest(
            {"scope": scope, "expectations": expectations}
        ),
    }
    return expectations, seal


def protected_json(path: Path) -> dict[str, object]:
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise AcceptanceFailure("acceptance input custody is unsafe")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise AcceptanceFailure("acceptance input must be an object")
    return value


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
        with urllib.request.urlopen(request, timeout=20) as response:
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
        safe_message = detail.get("message") if isinstance(detail, dict) else None
        recovery = detail.get("recovery") if isinstance(detail, dict) else None
        raise AcceptanceFailure(
            f"unexpected status {status}: {method} {path}; "
            f"code={safe_code}; message={safe_message}; recovery={recovery}"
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credential-file", required=True, type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--candidate-sha", required=True)
    args = parser.parse_args()
    try:
        runtime_identity = require_runtime_identity(
            object_call(args.base_url, "GET", "/health/live"), args.candidate_sha
        )
        credentials = protected_json(args.credential_file)
        owner_token = login(
            args.base_url, str(credentials["email"]), str(credentials["password"])
        )
        companies = list_call(
            args.base_url, "GET", "/api/v1/authorization/companies", token=owner_token
        )
        if len(companies) != 1 or not isinstance(companies[0].get("branches"), list):
            raise AcceptanceFailure("acceptance owner is not isolated to one company")
        company_id = str(companies[0]["id"])
        branch_id = str(companies[0]["branches"][0]["id"])  # type: ignore[index]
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
        assign_role_permission(
            args.base_url,
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            actor_email=str(credentials["email"]),
            permission_codes=("COMPANY_ACCOUNTING_JOURNAL_POST",),
            suffix=f"OWNER_{suffix}",
        )
        owner_token = login(
            args.base_url, str(credentials["email"]), str(credentials["password"])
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
            ("inventory", f"12{suffix[:6]}", "Synthetic inventory", "asset", "debit"),
            (
                "inventory_accrual",
                f"21{suffix[:6]}",
                "Synthetic inventory accrual",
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
                "qualifier": f"synthetic-{suffix}",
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
                "qualifier": f"synthetic-{suffix}",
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
                    "tax_amount": "0.00",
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
        valuation_amount = decimal(valuation["inventory_value"])
        valuation_reference = f"synthetic-inventory-valuation-{suffix}"
        valuation_operation_body = {
            "kind": "inventory_valuation",
            "reference": valuation_reference,
            "effective_date": today.isoformat(),
            "amount": str(valuation_amount),
            "currency": "USD",
            "payload": {
                "valuation_method": "weighted_average",
                "inventory_item_id": inventory_item["id"],
                "on_hand_quantity": quantity["on_hand"],
                "unit_cost": valuation["valuation_unit_cost"],
            },
            "provenance": {
                "source": "synthetic_purchase_receipt",
                "evidence_reference": purchase_receipt["id"],
                "receipt_replay_single_authority": True,
            },
            "journal": {
                "period_id": period["id"],
                "journal_type": "manual",
                "effective_date": today.isoformat(),
                "currency": "USD",
                "description": "Synthetic weighted-average inventory valuation preview",
                "source_system": "synthetic_acceptance",
                "source_type": "inventory_valuation",
                "source_identity": valuation_reference,
                "source_digest": digest(valuation_reference),
                "posting_rule_version": "synthetic-inventory-valuation-v1",
                "client_idempotency_key": valuation_reference,
                "lines": [
                    {
                        "account_id": accounts["inventory"]["id"],
                        "branch_id": branch_id,
                        "debit": str(valuation_amount),
                        "credit": "0.00",
                        "description": "Synthetic inventory asset preview",
                    },
                    {
                        "account_id": accounts["inventory_accrual"]["id"],
                        "branch_id": branch_id,
                        "debit": "0.00",
                        "credit": str(valuation_amount),
                        "description": "Synthetic inventory accrual preview",
                    },
                ],
            },
        }
        valuation_operation = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/operations",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=valuation_operation_body,
        )
        valuation_operation_replay = object_call(
            args.base_url,
            "POST",
            "/api/v1/accounting/operations",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=valuation_operation_body,
        )
        if valuation_operation_replay.get("id") != valuation_operation.get("id"):
            raise AcceptanceFailure(
                "inventory valuation accounting preview replay created a duplicate"
            )
        valuation_operation_contradiction = dict(valuation_operation_body)
        valuation_operation_contradiction["provenance"] = {
            **valuation_operation_body["provenance"],
            "evidence_reference": f"contradiction:{purchase_receipt['id']}",
        }
        call(
            args.base_url,
            "POST",
            "/api/v1/accounting/operations",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body=valuation_operation_contradiction,
            expected={409},
        )
        valuation_operations = list_call(
            args.base_url,
            "GET",
            "/api/v1/accounting/operations?kind=inventory_valuation",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        if not any(
            item.get("id") == valuation_operation["id"]
            and item.get("journal_status") == "draft"
            for item in valuation_operations
        ):
            raise AcceptanceFailure(
                "inventory valuation accounting preview was absent from readback"
            )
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
                    "credit": "0.00",
                    "description": "Synthetic receivable",
                },
                {
                    "account_id": accounts["revenue"]["id"],
                    "branch_id": branch_id,
                    "debit": "0.00",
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
            "branch_id": branch_id,
        }
        income_before = report(
            args.base_url,
            owner_token,
            company_id,
            branch_id,
            "income-statement",
            income_query,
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
        posted = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{journal['id']}/post",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": approved["version"]},
        )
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
                        "credit": "0.00",
                        "description": "Synthetic deposited cash",
                    },
                    {
                        "account_id": accounts["revenue"]["id"],
                        "branch_id": branch_id,
                        "debit": "0.00",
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
                "opening_balance": "0.00",
                "opening_balance_date": f"{today.year}-01-01",
                "opening_balance_provenance": {
                    "fixture": "synthetic_disposable",
                    "external_provider": False,
                    "currency": "USD",
                },
            },
        )
        bank_transaction_identity = f"synthetic-deposit-{suffix}"
        import_request = {
            "statement_identity": f"synthetic-statement-{suffix}",
            "period_start": today.isoformat(),
            "period_end": today.isoformat(),
            "opening_balance": "0.00",
            "ending_balance": "50.00",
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
                }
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
        if import_confirm.get("persisted_count") != 1:
            raise AcceptanceFailure("synthetic bank statement did not persist once")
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
        if replay_confirm.get("replay_count") != 1:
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
        if bank_transaction is None or len(bank_transactions) != 1:
            raise AcceptanceFailure("bank transaction readback was not singular")
        reconciliation_request = {
            "statement_identity": import_request["statement_identity"],
            "period_start": today.isoformat(),
            "period_end": today.isoformat(),
            "ending_balance": "50.00",
            "cleared_transaction_ids": [bank_transaction["id"]],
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
                # The API reports database-scale decimals (for example
                # ``50.0000``), while preparation deliberately rejects input
                # precision beyond cents. Submit the same values at the
                # operator-facing monetary precision instead of reflecting
                # storage scale back into the write contract.
                "book_balance": format(
                    decimal(reconciliation_preview["book_balance"]), ".2f"
                ),
                "cleared_total": format(
                    decimal(reconciliation_preview["cleared_total"]), ".2f"
                ),
                "outstanding_total": format(
                    decimal(reconciliation_preview["outstanding_total"]), ".2f"
                ),
                "outstanding_items": [],
                "source_evidence": {
                    "source_digest": digest(str(import_request["statement_identity"])),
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
        reversal_key = f"synthetic-sale-reversal-{suffix}"
        reversal_body = {
            "effective_date": today.isoformat(),
            "period_id": period["id"],
            "client_idempotency_key": reversal_key,
            "source_digest": digest(reversal_key),
            "evidence_digest": digest(f"evidence:{reversal_key}"),
            "reason": "Reverse synthetic accepted service for correction qualification",
        }
        reversal = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{posted['id']}/reversals",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body=reversal_body,
        )
        reversal_replay = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{posted['id']}/reversals",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body=reversal_body,
        )
        if reversal_replay.get("id") != reversal.get("id"):
            raise AcceptanceFailure("exact journal reversal replay created a duplicate")
        reversal_contradiction = dict(reversal_body)
        reversal_contradiction["source_digest"] = digest(
            f"contradiction:{reversal_key}"
        )
        call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{posted['id']}/reversals",
            token=reviewer_token,
            company_id=company_id,
            branch_id=branch_id,
            body=reversal_contradiction,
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
        reversal_posted = object_call(
            args.base_url,
            "POST",
            f"/api/v1/accounting/journals/{reversal['id']}/post",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
            body={"expected_version": reversal_approved["version"]},
        )
        original_after_reversal = object_call(
            args.base_url,
            "GET",
            f"/api/v1/accounting/journals/{posted['id']}",
            token=owner_token,
            company_id=company_id,
            branch_id=branch_id,
        )
        if (
            reversal_posted.get("status") != "posted"
            or reversal_posted.get("reversal_of_id") != posted["id"]
            or original_after_reversal.get("status") != "posted"
        ):
            raise AcceptanceFailure(
                "posted reversal did not retain immutable original lineage"
            )
        queries = {"as_of": today.isoformat(), "branch_id": branch_id}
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
                "branch_id": branch_id,
            },
        )
        variance = {
            "trial_balance": decimal(trial["total_debits"])
            - decimal(trial["total_credits"]),
            "balance_sheet": decimal(balance["total_assets"])
            - decimal(balance["liabilities_equity_and_current_earnings"]),
            "income": decimal(income["net_income"])
            - decimal(income_before["net_income"])
            - Decimal("50.00"),
            "general_ledger": decimal(ledger["ending_balance"]),
        }
        if any(value != 0 for value in variance.values()):
            raise AcceptanceFailure(
                "independent financial recomputation found variance"
            )
        financial_expectations, financial_expectations_seal = (
            seal_financial_report_expectations(
                candidate_sha=args.candidate_sha,
                runtime_identity=runtime_identity,
                company_id=company_id,
                branch_id=branch_id,
                receivable_account_id=str(accounts["receivable"]["id"]),
                as_of=today.isoformat(),
                start_date=f"{today.year}-01-01",
                reports={
                    "trial_balance": trial,
                    "balance_sheet": balance,
                    "income_statement": income,
                    "general_ledger": ledger,
                },
            )
        )
        receipt = {
            "contract": "twelvehats.accounting-operational-acceptance/v1",
            "fixture": "SYNTHETIC_DISPOSABLE",
            "candidate_sha": args.candidate_sha,
            "serving_sha": runtime_identity["serving_sha"],
            "environment": runtime_identity["environment"],
            "company_id": company_id,
            "branch_id": branch_id,
            "journal_id": posted["id"],
            "correction": {
                "reversal_journal_id": reversal_posted["id"],
                "reversal_of_id": reversal_posted["reversal_of_id"],
                "original_status": original_after_reversal["status"],
                "exact_replay_single_authority": True,
                "contradictory_replay_rejected": True,
            },
            "receivable_account_id": accounts["receivable"]["id"],
            "accounts_payable": {
                "bill_id": ap_bill["id"],
                "bill_number": ap_bill["bill_number"],
                "approval_status": ap_approved["status"],
                "final_status": ap_final["status"],
                "amount": ap_approved["total_amount"],
                "credit_id": vendor_credit["id"],
                "credit_application_id": credit_application["id"],
                "disbursement_id": disbursement["id"],
                "disbursement_application_id": disbursement_application["id"],
                "ending_open_amount": ap_final["open_amount"],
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
                "accounting_operation_id": valuation_operation["id"],
                "accounting_operation_reference": valuation_reference,
                "accounting_journal_id": valuation_operation["journal_id"],
                "accounting_preview_status": valuation_operation["journal_status"],
                "accounting_preview_debits": str(valuation_amount),
                "accounting_preview_credits": str(valuation_amount),
                "accounting_preview_balanced": True,
                "accounting_preview_posted": False,
                "accounting_preview_replay_single_authority": True,
                "accounting_preview_contradiction_rejected": True,
                "currency": valuation["valuation_currency"],
                "cycle_count_id": completed_count["id"],
                "cycle_count_variance": count_entry["variance"],
            },
            "distinct_preparer_and_approver": prepared["prepared_by_user_id"]
            != approved["approved_by_user_id"],
            "exact_replay_single_authority": True,
            "contradictory_replay_rejected": True,
            "zero_unexplained_variance": True,
            "variance": {key: str(value) for key, value in variance.items()},
            "statement_checksums": {
                name: value["manifest"]["checksum"]
                for name, value in (
                    ("trial_balance", trial),
                    ("balance_sheet", balance),
                    ("income_statement", income),
                    ("general_ledger", ledger),
                )
            },
            "financial_report_expectations": financial_expectations,
            "financial_report_expectations_seal": financial_expectations_seal,
            "external_mutations": 0,
            "all_county_operational_acceptance": False,
        }
        args.receipt.write_text(
            json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        args.receipt.chmod(0o600)
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "receipt": args.receipt.name,
                    "zero_unexplained_variance": True,
                }
            )
        )
    except (AcceptanceFailure, KeyError, ValueError, json.JSONDecodeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
