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
    }


def test_acceptance_target_requires_explicit_loopback_synthetic_authority() -> None:
    MODULE.require_isolated_target("http://127.0.0.1:18182", authorization())
    with pytest.raises(MODULE.AcceptanceFailure, match="loopback"):
        MODULE.require_isolated_target("https://beta.example.test", authorization())
    with pytest.raises(MODULE.AcceptanceFailure, match="authorization"):
        MODULE.require_isolated_target("http://localhost:18182", {})


def test_receipt_is_exclusive_and_private(tmp_path: Path) -> None:
    receipt = tmp_path / "receipt.json"
    MODULE.write_protected_json(receipt, {"fixture": "SYNTHETIC_DISPOSABLE"})
    assert receipt.stat().st_mode & 0o077 == 0
    with pytest.raises(MODULE.AcceptanceFailure, match="already exists"):
        MODULE.write_protected_json(receipt, {"fixture": "replacement"})
