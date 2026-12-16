from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import pytest

SCRIPT = Path(__file__).parents[3] / "scripts/accounting-operational-acceptance.py"
FIXTURE = (
    Path(__file__).parents[3]
    / "frontend/tests/fixtures/accounting-financial-report-expectations.v1.json"
)
CONSUMER = (
    Path(__file__).parents[3] / "frontend/tests/real-browser-workflow-contract.mjs"
)
SERVICE_TEST = (
    Path(__file__).parents[1]
    / "financial_reporting/test_financial_reporting_service.py"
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


def load_service_test():
    spec = importlib.util.spec_from_file_location(
        "financial_reporting_service_fixture", SERVICE_TEST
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
        "ledger_cutoff": "c" * 64,
        "company_id": "company-1",
        "branch_id": "branch-1",
        "as_of_date": "2026-12-16",
        "start_date": (
            "2026-01-01" if name in {"income_statement", "general_ledger"} else None
        ),
        "currency": "USD",
        "accounting_basis": "accrual",
    }


def scope() -> dict[str, object]:
    return {
        "company_id": "company-1",
        "branch_id": "branch-1",
        "scope_label": "Branch branch-1",
        "includes_company_unassigned": False,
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
            "account_id": "account-ar",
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
        receivable_account_id="account-ar",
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
        receivable_account_id="account-ar",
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


def assert_javascript_accepts(receipt: dict[str, object]) -> None:
    javascript = """
      import { pathToFileURL } from 'node:url';
      let raw = '';
      for await (const chunk of process.stdin) raw += chunk;
      const receipt = JSON.parse(raw);
      const consumer = await import(pathToFileURL(process.argv[1]).href);
      const runtime = {
        candidate_sha: receipt.candidate_sha,
        serving_sha: receipt.serving_sha,
        environment: receipt.environment,
        company_id: receipt.company_id,
        branch_id: receipt.branch_id,
      };
      const checks = consumer.accountingAcceptanceChecks(receipt, runtime);
      if (checks.filter((item) => item.financialExpectation).length !== 4) process.exit(2);
    """
    result = subprocess.run(
        ["node", "--input-type=module", "-e", javascript, str(CONSUMER)],
        input=json.dumps(receipt, ensure_ascii=False),
        capture_output=True,
        check=False,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr


def test_actual_generated_receipt_passes_javascript_accounting_checks() -> None:
    module = load_script()
    expectations, seal = module.seal_financial_report_expectations(
        candidate_sha=SHA,
        runtime_identity=identity(module),
        company_id="company-1",
        branch_id="branch-1",
        receivable_account_id="account-ar",
        as_of="2026-12-16",
        start_date="2026-01-01",
        reports=reports(),
    )
    receipt = {
        "candidate_sha": SHA,
        "serving_sha": SHA,
        "environment": "preview",
        "company_id": "company-1",
        "branch_id": "branch-1",
        "receivable_account_id": "account-ar",
        "statement_checksums": seal["manifest_checksums"],
        "financial_report_expectations": expectations,
        "financial_report_expectations_seal": seal,
    }
    assert_javascript_accepts(receipt)


@pytest.mark.asyncio
async def test_actual_service_serialization_passes_javascript_contract() -> None:
    module = load_script()
    service_test = load_service_test()
    service, repository, context, branch_id, accounts = service_test._runtime()
    cents = Decimal("0.01")
    repository.lines = tuple(
        replace(
            line,
            debit=line.debit.quantize(cents),
            credit=line.credit.quantize(cents),
            journal_total_debits=line.journal_total_debits.quantize(cents),
            journal_total_credits=line.journal_total_credits.quantize(cents),
        )
        for line in repository.lines
    )
    for code, classification, amount in (
        ("2000", "liability", Decimal("10.25")),
        ("3000", "equity", Decimal("5.25")),
    ):
        journal_id = uuid4()
        repository.lines += (
            service_test._line(
                company_id=context.company.id,
                branch_id=branch_id,
                journal_id=journal_id,
                ordinal=1,
                account_id=accounts["cash"],
                code="1000",
                classification="asset",
                normal_balance="debit",
                effective_date=date(2026, 2, 3),
                debit=amount,
                credit=Decimal("0.00"),
                journal_total=amount,
            ),
            service_test._line(
                company_id=context.company.id,
                branch_id=branch_id,
                journal_id=journal_id,
                ordinal=2,
                account_id=uuid4(),
                code=code,
                classification=classification,
                normal_balance="credit",
                effective_date=date(2026, 2, 3),
                debit=Decimal("0.00"),
                credit=amount,
                journal_total=amount,
            ),
        )
    session = cast(Any, object())
    as_of = date(2026, 12, 31)
    start = date(2026, 1, 1)
    values = {
        "trial_balance": await service.trial_balance(
            session, context=context, as_of=as_of, branch_id=branch_id
        ),
        "balance_sheet": await service.balance_sheet(
            session, context=context, as_of=as_of, branch_id=branch_id
        ),
        "income_statement": await service.income_statement(
            session,
            context=context,
            start_date=start,
            end_date=as_of,
            branch_id=branch_id,
        ),
        "general_ledger": await service.general_ledger(
            session,
            context=context,
            start_date=start,
            end_date=as_of,
            account_id=accounts["receivable"],
            branch_id=branch_id,
        ),
    }
    serialized = {
        name: json.loads(result.model_dump_json()) for name, result in values.items()
    }
    expectations, seal = module.seal_financial_report_expectations(
        candidate_sha=SHA,
        runtime_identity=identity(module),
        company_id=str(context.company.id),
        branch_id=str(branch_id),
        receivable_account_id=str(accounts["receivable"]),
        as_of=as_of.isoformat(),
        start_date=start.isoformat(),
        reports=serialized,
    )
    receipt = {
        "candidate_sha": SHA,
        "serving_sha": SHA,
        "environment": "preview",
        "company_id": str(context.company.id),
        "branch_id": str(branch_id),
        "receivable_account_id": str(accounts["receivable"]),
        "statement_checksums": seal["manifest_checksums"],
        "financial_report_expectations": expectations,
        "financial_report_expectations_seal": seal,
    }
    for expectation in expectations.values():
        for row in expectation["rows"]:
            assert all(
                module.MONEY.fullmatch(value) for value in row["fields"].values()
            )
        assert all(
            module.MONEY.fullmatch(value) for value in expectation["totals"].values()
        )
    assert_javascript_accepts(receipt)


def test_seal_changes_for_value_scope_and_manifest_changes() -> None:
    module = load_script()

    def seal(values: dict[str, object], **scope: str) -> str:
        return module.seal_financial_report_expectations(
            candidate_sha=SHA,
            runtime_identity=identity(module),
            company_id=scope.get("company_id", "company-1"),
            branch_id=scope.get("branch_id", "branch-1"),
            receivable_account_id=scope.get("receivable_account_id", "account-ar"),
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
    changed_company = reports()
    for value in changed_company.values():
        value["scope"]["company_id"] = "company-2"
        value["manifest"]["company_id"] = "company-2"
    assert seal(changed_company, company_id="company-2") != original
    changed_branch = reports()
    for value in changed_branch.values():
        value["scope"]["branch_id"] = "branch-2"
        value["manifest"]["branch_id"] = "branch-2"
    assert seal(changed_branch, branch_id="branch-2") != original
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
            receivable_account_id="account-ar",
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
            receivable_account_id="account-ar",
            as_of="2026-01-01",
            start_date="2026-12-16",
            reports=reports(),
        )


def test_company_wide_or_wrong_branch_reports_fail_closed() -> None:
    module = load_script()
    for branch_id, includes_unassigned in (
        (None, True),
        ("branch-2", False),
        ("branch-1", True),
    ):
        invalid = reports()
        invalid["trial_balance"]["scope"].update(
            {
                "branch_id": branch_id,
                "includes_company_unassigned": includes_unassigned,
            }
        )
        with pytest.raises(module.AcceptanceFailure, match="scope is not branch exact"):
            module.seal_financial_report_expectations(
                candidate_sha=SHA,
                runtime_identity=identity(module),
                company_id="company-1",
                branch_id="branch-1",
                receivable_account_id="account-ar",
                as_of="2026-12-16",
                start_date="2026-01-01",
                reports=invalid,
            )


def test_manifest_tenant_and_general_ledger_account_fail_closed() -> None:
    module = load_script()
    for field, value in (("company_id", "company-2"), ("branch_id", "branch-2")):
        invalid = reports()
        invalid["trial_balance"]["manifest"][field] = value
        with pytest.raises(
            module.AcceptanceFailure, match="manifest tenant scope is invalid"
        ):
            module.seal_financial_report_expectations(
                candidate_sha=SHA,
                runtime_identity=identity(module),
                company_id="company-1",
                branch_id="branch-1",
                receivable_account_id="account-ar",
                as_of="2026-12-16",
                start_date="2026-01-01",
                reports=invalid,
            )
    invalid_account = reports()
    invalid_account["general_ledger"]["account_id"] = "account-other"
    with pytest.raises(module.AcceptanceFailure, match="ledger account scope"):
        module.seal_financial_report_expectations(
            candidate_sha=SHA,
            runtime_identity=identity(module),
            company_id="company-1",
            branch_id="branch-1",
            receivable_account_id="account-ar",
            as_of="2026-12-16",
            start_date="2026-01-01",
            reports=invalid_account,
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
            receivable_account_id="account-ar",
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
            receivable_account_id="account-ar",
            as_of="2026-12-16",
            start_date="2026-01-01",
            reports=incomplete,
        )


def test_credentials_are_read_only_after_runtime_preflight() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert source.index(
        'object_call(args.base_url, "GET", "/health/live")'
    ) < source.index("credentials = protected_json(args.credential_file)")


def test_every_financial_report_query_is_branch_scoped() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert 'income_query = {\n            "start_date"' in source
    assert (
        '"end_date": today.isoformat(),\n            "branch_id": branch_id,' in source
    )
    assert 'queries = {"as_of": today.isoformat(), "branch_id": branch_id}' in source
    ledger = source.rsplit('"general-ledger",', 1)[1].split("},", 1)[0]
    assert '"branch_id": branch_id' in ledger
