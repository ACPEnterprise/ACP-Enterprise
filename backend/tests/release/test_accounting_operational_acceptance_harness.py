import importlib.util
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
        "manifest": {"company_id": "company-1", "branch_id": "branch-1"},
    }
    MODULE.require_report_scope(report, company_id="company-1", branch_id="branch-1")
    report["manifest"] = {"company_id": "company-2", "branch_id": "branch-1"}
    with pytest.raises(MODULE.AcceptanceFailure, match="authorized scope"):
        MODULE.require_report_scope(
            report, company_id="company-1", branch_id="branch-1"
        )
