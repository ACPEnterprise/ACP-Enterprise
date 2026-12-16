"""Independent Accounting API-to-browser evidence verification controls."""

from __future__ import annotations

import copy
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "verify-accounting-operational-acceptance.py"
SPEC = importlib.util.spec_from_file_location("accounting_evidence_verifier", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
VERIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFIER)

SHA = "a" * 40
DIGEST = "b" * 64


def evidence() -> tuple[dict[str, object], dict[str, object], dict[str, object], dict[str, object]]:
    api: dict[str, object] = {
        "contract": "twelvehats.accounting-operational-acceptance/v1",
        "candidate_sha": SHA,
        "fixture": "SYNTHETIC_DISPOSABLE",
        "zero_unexplained_variance": True,
        "external_mutations": 0,
        "all_county_operational_acceptance": False,
        "runtime_health": {"version": SHA, "environment": "preview", "database": "connected", "redis": "connected"},
        "variance": {name: "0.0000" for name in ("trial_balance", "balance_sheet", "income", "general_ledger")},
        "accounts_payable": {"external_money_movement": 0},
        "banking": {"provider_mutations": 0, "money_movement": 0, "difference": "0.00"},
        "inventory": {
            "cycle_count_variance": "0.000000",
            "accounting_preview_balanced": True,
            "accounting_preview_posted": False,
            "accounting_preview_debits": "49.36",
            "accounting_preview_credits": "49.36",
        },
        "correction": {
            "original_status": "posted",
            "reversal_of_id": "synthetic-reversal-source",
            "exact_replay_single_authority": True,
            "contradictory_replay_rejected": True,
        },
    }
    browser: dict[str, object] = {
        "schema": "twelvehats.om2b.real-browser-workflow.v1",
        "serving_sha": SHA,
        "fixture": "SYNTHETIC_DISPOSABLE_ACCOUNTING",
        "authenticated": True,
        "all_county_operational_acceptance": False,
        "accounting_api_receipt": {"candidate_sha": SHA, "sha256": DIGEST, "contract": api["contract"]},
        "results": [{"name": name, "status": "PASS"} for name in VERIFIER.REQUIRED_RENDERED_CHECKS],
    }
    revenue_api: dict[str, object] = {
        "contract": "twelvehats.application-integration-acceptance/v1",
        "candidate_sha": SHA,
        "external_mutations": 0,
        "all_county_operational_acceptance": False,
        "revenue_cycle": {
            "open_balance": "0.00",
            "payment_count": 2,
            "settlement_state": "not_asserted",
            "accounting_state": "not_posted",
            "signature_digest": "d" * 64,
        },
    }
    revenue_browser: dict[str, object] = {
        "schema": "twelvehats.om2b.real-browser-workflow.v1",
        "serving_sha": SHA,
        "fixture": "SYNTHETIC_REVENUE_CYCLE_DISPOSABLE",
        "authenticated": True,
        "all_county_operational_acceptance": False,
        "source_api_receipt": {"candidate_sha": SHA, "sha256": DIGEST, "contract": revenue_api["contract"]},
        "results": [{"name": name, "status": "PASS"} for name in VERIFIER.REQUIRED_REVENUE_CHECKS],
    }
    return api, browser, revenue_api, revenue_browser


def verify(
    api: dict[str, object],
    browser: dict[str, object],
    revenue_api: dict[str, object],
    revenue_browser: dict[str, object],
) -> dict[str, object]:
    return VERIFIER.verify(
        api,
        browser,
        api_digest=DIGEST,
        candidate_sha=SHA,
        revenue_api=revenue_api,
        revenue_browser=revenue_browser,
        revenue_api_digest=DIGEST,
    )


def test_verifies_exact_candidate_zero_variance_receipt_join() -> None:
    assert verify(*evidence())["status"] == "PASS"


@pytest.mark.parametrize("target", ("accounting", "revenue"))
def test_rejects_duplicate_required_result_even_when_one_passes(target: str) -> None:
    api, browser, revenue_api, revenue_browser = evidence()
    document = browser if target == "accounting" else revenue_browser
    results = document["results"]
    assert isinstance(results, list) and isinstance(results[0], dict)
    results.append({**results[0], "status": "FAIL"})
    with pytest.raises(VERIFIER.VerificationFailure, match="ambiguous"):
        verify(api, browser, revenue_api, revenue_browser)


@pytest.mark.parametrize("environment", (None, "production", "Production", " preview "))
def test_rejects_missing_or_noncanonical_runtime_environment(environment: str | None) -> None:
    api, browser, revenue_api, revenue_browser = evidence()
    runtime = api["runtime_health"]
    assert isinstance(runtime, dict)
    if environment is None:
        runtime.pop("environment")
    else:
        runtime["environment"] = environment
    with pytest.raises(VERIFIER.VerificationFailure, match="runtime identity"):
        verify(api, browser, revenue_api, revenue_browser)


@pytest.mark.parametrize("value", (None, 1, "0"))
def test_rejects_nonexplicit_or_nonzero_revenue_external_mutations(value: object) -> None:
    api, browser, revenue_api, revenue_browser = evidence()
    if value is None:
        revenue_api.pop("external_mutations")
    else:
        revenue_api["external_mutations"] = value
    with pytest.raises(VERIFIER.VerificationFailure, match="identity or safety"):
        verify(api, browser, revenue_api, revenue_browser)


def test_preserves_existing_financial_and_receipt_holds() -> None:
    api, browser, revenue_api, revenue_browser = evidence()
    mutations = (
        (api, "variance", "trial_balance", "0.01"),
        (browser, "accounting_api_receipt", "sha256", "c" * 64),
        (revenue_api, "revenue_cycle", "open_balance", "1.00"),
        (revenue_api, "revenue_cycle", "signature_digest", "bad"),
        (revenue_api, "revenue_cycle", "payment_count", 1),
    )
    for document, section, key, value in mutations:
        current_api, current_browser, current_revenue_api, current_revenue_browser = copy.deepcopy(
            (api, browser, revenue_api, revenue_browser)
        )
        selected = {
            id(api): current_api,
            id(browser): current_browser,
            id(revenue_api): current_revenue_api,
        }[id(document)]
        nested = selected[section]
        assert isinstance(nested, dict)
        nested[key] = value
        with pytest.raises(VERIFIER.VerificationFailure):
            verify(current_api, current_browser, current_revenue_api, current_revenue_browser)
