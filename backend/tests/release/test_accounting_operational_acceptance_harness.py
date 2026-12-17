import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[3] / "scripts" / "accounting-operational-acceptance.py"
SPEC = importlib.util.spec_from_file_location("accounting_acceptance", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def authorization(company_id: str = "synthetic-company") -> dict[str, object]:
    return {
        "environment": "isolated_synthetic",
        "allow_financial_fixture_mutation": True,
        "company_id": company_id,
        "branch_id": "synthetic-branch",
        "expected_serving_sha": "a" * 40,
        "expected_runtime_environment": "isolated-acceptance",
    }


def test_acceptance_target_requires_explicit_loopback_synthetic_authority() -> None:
    MODULE.require_isolated_target("http://127.0.0.1:18182", authorization())
    with pytest.raises(MODULE.AcceptanceFailure, match="loopback"):
        MODULE.require_isolated_target("https://beta.example.test", authorization())
    with pytest.raises(MODULE.AcceptanceFailure, match="authorization"):
        MODULE.require_isolated_target("http://localhost:18182", {})
    production = authorization()
    production["expected_runtime_environment"] = "production"
    with pytest.raises(MODULE.AcceptanceFailure, match="authorization"):
        MODULE.require_isolated_target("http://localhost:18182", production)


def test_receipt_is_exclusive_and_private(tmp_path: Path) -> None:
    receipt = tmp_path / "receipt.json"
    MODULE.write_protected_json(receipt, {"fixture": "SYNTHETIC_DISPOSABLE"})
    assert receipt.stat().st_mode & 0o077 == 0
    with pytest.raises(MODULE.AcceptanceFailure, match="already exists"):
        MODULE.write_protected_json(receipt, {"fixture": "replacement"})


def test_acceptance_requires_distinct_nonempty_finance_actors() -> None:
    MODULE.require_distinct_actors(
        {"prepared_by_user_id": "preparer"}, {"approved_by_user_id": "reviewer"}
    )
    with pytest.raises(MODULE.AcceptanceFailure, match="not distinct"):
        MODULE.require_distinct_actors(
            {"prepared_by_user_id": "same"}, {"approved_by_user_id": "same"}
        )
    with pytest.raises(MODULE.AcceptanceFailure, match="not distinct"):
        MODULE.require_distinct_actors(
            {"prepared_by_user_id": ""}, {"approved_by_user_id": "reviewer"}
        )


def test_report_checksums_must_be_nonempty_sha256_values() -> None:
    assert MODULE.report_checksum({"manifest": {"checksum": "b" * 64}}) == "b" * 64
    with pytest.raises(MODULE.AcceptanceFailure, match="checksum"):
        MODULE.report_checksum({"manifest": {"checksum": ""}})


def test_report_scope_must_match_authenticated_company_and_branch() -> None:
    report = {
        "scope": {"company_id": "company-1", "branch_id": "branch-1"},
        "manifest": {
            "company_id": "company-1",
            "branch_id": "branch-1",
            "currency": "USD",
            "report_name": "trial_balance",
        },
        "quality": {
            "completeness": "complete",
            "freshness": "current",
            "reconciliation": "reconciled",
            "integrity": "passed",
            "variance": "0",
        },
    }
    MODULE.require_report_scope(
        report,
        company_id="company-1",
        branch_id="branch-1",
        currency="USD",
        report_name="trial_balance",
        reconciliation="reconciled",
    )
    report["manifest"] = {"company_id": "company-2", "branch_id": "branch-1"}
    with pytest.raises(MODULE.AcceptanceFailure, match="authorized scope"):
        MODULE.require_report_scope(
            report,
            company_id="company-1",
            branch_id="branch-1",
            currency="USD",
            report_name="trial_balance",
            reconciliation="reconciled",
        )
    report["manifest"] = {
        "company_id": "company-1",
        "branch_id": "branch-1",
        "currency": "EUR",
        "report_name": "trial_balance",
    }
    with pytest.raises(MODULE.AcceptanceFailure, match="manifest"):
        MODULE.require_report_scope(
            report,
            company_id="company-1",
            branch_id="branch-1",
            currency="USD",
            report_name="trial_balance",
            reconciliation="reconciled",
        )
    report["manifest"] = {
        "company_id": "company-1",
        "branch_id": "branch-1",
        "currency": "USD",
        "report_name": "trial_balance",
    }
    report["quality"] = {
        "completeness": "partial",
        "freshness": "current",
        "reconciliation": "unreconciled",
        "integrity": "failed",
        "variance": "25.00",
    }
    with pytest.raises(MODULE.AcceptanceFailure, match="quality"):
        MODULE.require_report_scope(
            report,
            company_id="company-1",
            branch_id="branch-1",
            currency="USD",
            report_name="trial_balance",
            reconciliation="reconciled",
        )


def test_report_quality_uses_the_typed_reconciliation_contract() -> None:
    report = {
        "scope": {"company_id": "company-1", "branch_id": "branch-1"},
        "manifest": {
            "company_id": "company-1",
            "branch_id": "branch-1",
            "currency": "USD",
            "report_name": "general_ledger",
        },
        "quality": {
            "completeness": "complete",
            "freshness": "current",
            "reconciliation": "not_applicable",
            "integrity": "passed",
            "variance": "0",
        },
    }
    MODULE.require_report_scope(
        report,
        company_id="company-1",
        branch_id="branch-1",
        currency="USD",
        report_name="general_ledger",
        reconciliation="not_applicable",
    )


def test_authorized_branch_is_selected_by_identity_not_list_order() -> None:
    company, branch = MODULE.select_authorized_scope(
        [
            {
                "id": "company-1",
                "branches": [{"id": "wrong"}, {"id": "branch-1"}],
            }
        ],
        company_id="company-1",
        branch_id="branch-1",
    )
    assert company["id"] == "company-1"
    assert branch["id"] == "branch-1"


def test_general_ledger_trace_rejects_duplicate_and_collapsed_actor_rows() -> None:
    row = {
        "journal_id": "journal-1",
        "account_id": "account-1",
        "branch_id": "branch-1",
        "source_system": "synthetic_acceptance",
        "source_identity": "fixture-1",
        "source_digest": "a" * 64,
        "prepared_by_user_id": "preparer",
        "approved_by_user_id": "reviewer",
        "debit": "125.25",
        "credit": "0",
    }
    arguments = {
        "journal_id": "journal-1",
        "account_id": "account-1",
        "branch_id": "branch-1",
        "source_identity": "fixture-1",
        "source_digest": "a" * 64,
        "prepared_by_user_id": "preparer",
        "approved_by_user_id": "reviewer",
        "amount": Decimal("125.25"),
    }
    MODULE.require_ledger_trace([row], **arguments)
    with pytest.raises(MODULE.AcceptanceFailure, match="unexpected rows"):
        MODULE.require_ledger_trace([row, {**row, "debit": "1.00"}], **arguments)
    with pytest.raises(MODULE.AcceptanceFailure, match="contradictory"):
        MODULE.require_ledger_trace(
            [{**row, "approved_by_user_id": "preparer"}], **arguments
        )


def test_financial_correction_requires_exact_posted_inverse() -> None:
    original = {
        "id": "journal-1",
        "status": "posted",
        "lines": [
            {
                "ordinal": 1,
                "account_id": "expense",
                "branch_id": "branch-1",
                "debit": "3.00",
                "credit": "0",
            },
            {
                "ordinal": 2,
                "account_id": "payable",
                "branch_id": "branch-1",
                "debit": "0",
                "credit": "3.00",
            },
        ],
    }
    reversal = {
        "id": "journal-2",
        "status": "posted",
        "reversal_of_id": "journal-1",
        "lines": [
            {
                "ordinal": 1,
                "account_id": "expense",
                "branch_id": "branch-1",
                "debit": "0",
                "credit": "3.00",
            },
            {
                "ordinal": 2,
                "account_id": "payable",
                "branch_id": "branch-1",
                "debit": "3.00",
                "credit": "0",
            },
        ],
    }
    MODULE.require_exact_inverse(original, reversal)
    with pytest.raises(MODULE.AcceptanceFailure, match="exact inverse"):
        MODULE.require_exact_inverse(
            original,
            {
                **reversal,
                "lines": [
                    {**reversal["lines"][0], "credit": "2.99"},
                    reversal["lines"][1],
                ],
            },
        )
    with pytest.raises(MODULE.AcceptanceFailure, match="exact inverse"):
        MODULE.require_exact_inverse(
            original, {**reversal, "reversal_of_id": "journal-other"}
        )


def test_acceptance_date_uses_the_authorized_company_before_fixture_creation() -> None:
    from datetime import date, datetime, timezone

    instant = datetime(2027, 1, 1, 3, tzinfo=timezone.utc)
    assert MODULE.accounting_day({"timezone": "America/New_York"}, instant) == date(
        2026, 12, 31
    )
    for invalid in ({}, {"timezone": "invalid"}):
        with pytest.raises(MODULE.AcceptanceFailure, match="timezone"):
            MODULE.accounting_day(invalid, instant)
