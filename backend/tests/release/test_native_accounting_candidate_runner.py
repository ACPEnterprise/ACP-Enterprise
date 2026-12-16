import importlib.util
import json
import stat
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).parents[3] / "scripts" / "qualify-native-accounting-candidate.py"
)
SPEC = importlib.util.spec_from_file_location("native_accounting_candidate", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_database_target_must_be_disposable_local_postgresql() -> None:
    safe = MODULE.verify_database_url(
        "postgresql+asyncpg://app:secret@postgres:5432/accounting_acceptance"
    )
    assert safe == {
        "scheme": "postgresql",
        "host": "postgres",
        "database": "accounting_acceptance",
    }
    with pytest.raises(MODULE.QualificationFailure, match="disposable-local"):
        MODULE.verify_database_url(
            "postgresql+asyncpg://app:secret@protected.example:5432/accounting_acceptance"
        )
    with pytest.raises(MODULE.QualificationFailure, match="not disposable"):
        MODULE.verify_database_url(
            "postgresql+asyncpg://app:secret@localhost:5432/allcounty"
        )


def test_provider_flags_and_runtime_fail_closed() -> None:
    result = MODULE.verify_environment(
        {
            "ENVIRONMENT": "isolated-acceptance",
            "BANKING_PROVIDER_ENABLED": "false",
            "QBO_PRODUCTION_ENABLED": "0",
        }
    )
    assert result["runtime"] == "isolated-acceptance"
    assert not any(result["provider_flags"].values())
    with pytest.raises(MODULE.QualificationFailure, match="provider"):
        MODULE.verify_environment(
            {"ENVIRONMENT": "isolated-acceptance", "QBO_SANDBOX_ENABLED": "true"}
        )
    with pytest.raises(MODULE.QualificationFailure, match="isolated"):
        MODULE.verify_environment({"ENVIRONMENT": "production"})


def test_execution_authorization_is_exact_candidate_owner_only(tmp_path: Path) -> None:
    candidate = "a" * 40
    authority = tmp_path / "authority.json"
    authority.write_text(
        json.dumps(
            {
                "schema": MODULE.AUTHORIZATION_SCHEMA,
                "fixture": "SYNTHETIC_DISPOSABLE",
                "candidate_sha": candidate,
                "allow_execution": True,
                "allow_external_mutations": False,
            }
        ),
        encoding="utf-8",
    )
    authority.chmod(0o600)
    assert MODULE.read_authorization(authority, candidate)["candidate_sha"] == candidate
    authority.chmod(0o644)
    with pytest.raises(MODULE.QualificationFailure, match="owner-only"):
        MODULE.read_authorization(authority, candidate)


def test_receipt_is_digest_bound_exclusive_and_read_only(tmp_path: Path) -> None:
    path = tmp_path / "receipt.json"
    evidence = {"candidate_sha": "b" * 40, "status": "PASS", "external_mutations": 0}
    receipt = MODULE.write_private_immutable_receipt(path, evidence)
    assert receipt["receipt_digest"] == MODULE.canonical_digest(evidence)
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored == receipt
    with pytest.raises(MODULE.QualificationFailure, match="already exists"):
        MODULE.write_private_immutable_receipt(path, evidence)


def test_command_plan_binds_read_only_browser_and_targeted_suites(
    tmp_path: Path,
) -> None:
    plan = MODULE.command_plan(
        python="python3.12",
        node="node",
        base_url="http://127.0.0.1:18182",
        credentials=tmp_path / "credentials.json",
        application_receipt=tmp_path / "application.json",
        browser_output=tmp_path / "browser.json",
    )
    assert "tests/accounting" in plan[0]
    assert "tests/qbo_source" in plan[0]
    assert plan[1][1:3] == (
        "--test",
        "frontend/tests/real-browser-workflow-contract.test.mjs",
    )
    assert plan[2][-1] == "accounting"
