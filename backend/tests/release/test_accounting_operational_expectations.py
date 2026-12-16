from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[3] / "scripts/accounting-operational-acceptance.py"
FIXTURE = (
    Path(__file__).parents[3]
    / "frontend/tests/fixtures/accounting-financial-report-expectations.v1.json"
)
SHA = "a" * 40


def load_script():
    spec = importlib.util.spec_from_file_location(
        "accounting_operational_acceptance", SCRIPT
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def manifest(name: str, suffix: str = "") -> dict[str, object]:
    return {
        "report_name": name,
        "checksum": ("b" * 63) + (suffix or "b"),
        "ledger_cutoff": "2026-12-16T12:00:00+00:00",
        "as_of_date": "2026-12-16",
        "start_date": (
            "2026-01-01" if name in {"income_statement", "general_ledger"} else None
        ),
        "currency": "USD",
        "accounting_basis": "accrual",
    }


def scope() -> dict[str, object]:
    return {
        "branch_id": None,
        "scope_label": "Company-wide",
        "includes_company_unassigned": True,
    }


def reports() -> dict[str, object]:
    account = {
        "account_id": "account-ar",
        "code": "1100",
        "name": "Receivable",
    }
    return {
        "trial_balance": {
            "manifest": manifest("trial_balance"),
            "scope": scope(),
            "rows": [
                {
                    **account,
                    "beginning_balance": "0.00",
                    "debits": "125.25",
                    "credits": "0.00",
                    "ending_balance": "125.25",
                }
            ],
            "total_beginning_balance": "0.00",
            "total_debits": "125.25",
            "total_credits": "125.25",
            "total_ending_balance": "0.00",
        },
        "balance_sheet": {
            "manifest": manifest("balance_sheet"),
            "scope": scope(),
            "assets": [{**account, "amount": "125.25"}],
            "liabilities": [],
            "equity": [],
            "current_earnings": "125.25",
            "total_assets": "125.25",
            "total_liabilities": "0.00",
            "total_equity": "0.00",
            "liabilities_equity_and_current_earnings": "125.25",
        },
        "income_statement": {
            "manifest": manifest("income_statement"),
            "scope": scope(),
            "revenue": [
                {
                    "account_id": "account-revenue",
                    "code": "4000",
                    "name": "Café Revenue",
                    "amount": "125.25",
                }
            ],
            "expenses": [],
            "total_revenue": "125.25",
            "total_expenses": "0.00",
            "net_income": "125.25",
        },
        "general_ledger": {
            "manifest": manifest("general_ledger"),
            "scope": scope(),
            "rows": [
                {
                    "line_id": "line-1",
                    "account_code": "1100",
                    "account_name": "Receivable",
                    "debit": "125.25",
                    "credit": "0.00",
                    "running_balance": "125.25",
                }
            ],
            "beginning_balance": "0.00",
            "total_debits": "125.25",
            "total_credits": "0.00",
            "ending_balance": "125.25",
        },
    }


def identity(module):
    return module.require_runtime_identity(
        {
            "application": "TwelveHats isolated acceptance",
            "environment": "preview",
            "status": "alive",
            "version": SHA,
        },
        SHA,
    )


def test_runtime_identity_is_exact_preview_candidate() -> None:
    module = load_script()
    assert identity(module)["serving_sha"] == SHA
    for update in (
        {"environment": "production"},
        {"environment": ["preview"]},
        {"status": "starting"},
        {"version": "b" * 40},
    ):
        value = {
            "application": "TwelveHats",
            "environment": "preview",
            "status": "alive",
            "version": SHA,
            **update,
        }
        with pytest.raises(module.AcceptanceFailure, match="runtime identity"):
            module.require_runtime_identity(value, SHA)


def test_canonical_digest_matches_javascript_utf8_json() -> None:
    module = load_script()
    assert module.canonical_digest({"name": "Café"}) == (
        "659906f125d844f7081786e4a1cba739414e49a9b9061d80ce09c691b5f56602"
    )


def test_expectations_are_labeled_and_sealed_to_runtime_scope() -> None:
    module = load_script()
    expectations, seal = module.seal_financial_report_expectations(
        candidate_sha=SHA,
        runtime_identity=identity(module),
        company_id="company-1",
        branch_id="branch-1",
        as_of="2026-12-16",
        start_date="2026-01-01",
        reports=reports(),
    )
    assert expectations["balance_sheet"]["rows"][0] == {
        "identity": "account-ar",
        "section": "assets",
        "account_code": "1100",
        "account_name": "Receivable",
        "fields": {"amount": "125.25"},
    }
    assert expectations["general_ledger"]["rows"][0]["identity"] == "line-1"
    assert expectations["general_ledger"]["currency"] == "USD"
    assert expectations["general_ledger"]["totals"] == {
        "ending_balance": "125.25",
        "total_credits": "0.00",
        "total_debits": "125.25",
    }
    assert seal["candidate_sha"] == seal["serving_sha"] == SHA
    assert seal["company_id"] == "company-1"
    assert seal["branch_id"] == "branch-1"
    assert len(seal["expectations_digest"]) == 64


def test_python_producer_matches_cross_language_consumer_fixture() -> None:
    module = load_script()
    expectations, _ = module.seal_financial_report_expectations(
        candidate_sha=SHA,
        runtime_identity=identity(module),
        company_id="company-1",
        branch_id="branch-1",
        as_of="2026-12-16",
        start_date="2026-01-01",
        reports=reports(),
    )
    consumer_shape = {
        name: {
            key: value for key, value in expectation.items() if key != "source_manifest"
        }
        for name, expectation in expectations.items()
    }
    assert consumer_shape == json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_seal_changes_for_value_scope_and_manifest_changes() -> None:
    module = load_script()

    def seal(values: dict[str, object], **scope: str) -> str:
        return module.seal_financial_report_expectations(
            candidate_sha=SHA,
            runtime_identity=identity(module),
            company_id=scope.get("company_id", "company-1"),
            branch_id=scope.get("branch_id", "branch-1"),
            as_of=scope.get("as_of", "2026-12-16"),
            start_date=scope.get("start_date", "2026-01-01"),
            reports=values,
        )[1]["expectations_digest"]

    source = reports()
    original = seal(source)
    changed_value = reports()
    changed_value["balance_sheet"]["assets"][0]["amount"] = "925.25"
    changed_manifest = reports()
    changed_manifest["trial_balance"]["manifest"] = manifest("trial_balance", "c")
    changed_scope = reports()
    changed_scope["trial_balance"]["scope"]["scope_label"] = "Branch 2"
    assert seal(changed_value) != original
    assert seal(changed_manifest) != original
    assert seal(changed_scope) != original
    assert seal(reports(), company_id="company-2") != original
    assert seal(reports(), branch_id="branch-2") != original
    changed_period = reports()
    for value in changed_period.values():
        value["manifest"]["as_of_date"] = "2026-12-17"
    assert seal(changed_period, as_of="2026-12-17") != original


def test_invalid_manifest_cutoff_and_period_fail_closed() -> None:
    module = load_script()
    invalid = reports()
    invalid["trial_balance"]["manifest"]["ledger_cutoff"] = "not-a-cutoff"
    with pytest.raises(module.AcceptanceFailure, match="ledger cutoff is invalid"):
        module.seal_financial_report_expectations(
            candidate_sha=SHA,
            runtime_identity=identity(module),
            company_id="company-1",
            branch_id="branch-1",
            as_of="2026-12-16",
            start_date="2026-01-01",
            reports=invalid,
        )
    with pytest.raises(module.AcceptanceFailure, match="period is inverted"):
        module.seal_financial_report_expectations(
            candidate_sha=SHA,
            runtime_identity=identity(module),
            company_id="company-1",
            branch_id="branch-1",
            as_of="2026-01-01",
            start_date="2026-12-16",
            reports=reports(),
        )


def test_duplicate_rows_and_incomplete_report_set_fail_closed() -> None:
    module = load_script()
    duplicate = reports()
    duplicate["trial_balance"]["rows"].append(
        dict(duplicate["trial_balance"]["rows"][0])
    )
    with pytest.raises(module.AcceptanceFailure, match="duplicate labeled rows"):
        module.seal_financial_report_expectations(
            candidate_sha=SHA,
            runtime_identity=identity(module),
            company_id="company-1",
            branch_id="branch-1",
            as_of="2026-12-16",
            start_date="2026-01-01",
            reports=duplicate,
        )
    incomplete = reports()
    incomplete.pop("general_ledger")
    with pytest.raises(module.AcceptanceFailure, match="report set is incomplete"):
        module.seal_financial_report_expectations(
            candidate_sha=SHA,
            runtime_identity=identity(module),
            company_id="company-1",
            branch_id="branch-1",
            as_of="2026-12-16",
            start_date="2026-01-01",
            reports=incomplete,
        )


def test_credentials_are_read_only_after_runtime_preflight() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert source.index(
        'object_call(args.base_url, "GET", "/health/live")'
    ) < source.index("credentials = protected_json(args.credential_file)")
