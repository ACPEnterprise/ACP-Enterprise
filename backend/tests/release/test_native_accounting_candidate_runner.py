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
    commands = [["python", "-m", "pytest"]]
    evidence = {
        "candidate_sha": "b" * 40,
        "status": "READ_ONLY_QUALIFICATION_PASS",
        "external_mutations": 0,
        "qualification_manifest": {
            "commands": commands,
            "command_plan_digest": MODULE.canonical_digest(commands),
        },
    }
    receipt = MODULE.write_private_immutable_receipt(path, evidence)
    assert receipt["receipt_digest"] == MODULE.canonical_digest(evidence)
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored == receipt
    assert MODULE.verify_private_receipt(path) == receipt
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
    assert plan[1] == (
        "node",
        "frontend/node_modules/vitest/vitest.mjs",
        "run",
        "--root",
        "frontend",
        "--maxWorkers=1",
        "tests/real-browser-workflow-contract.test.mjs",
    )
    with pytest.raises(MODULE.QualificationFailure, match="browser contract"):
        MODULE.qualification_manifest(
            (plan[0], ("node", "--test", plan[1][-1]), plan[2])
        )
    assert plan[2][-1] == "accounting"
    manifest = MODULE.qualification_manifest(plan)
    assert not manifest["governed_mutation_workflow"]
    assert not manifest["restart_persistence"]
    assert manifest["command_plan_digest"] == MODULE.canonical_digest(
        manifest["commands"]
    )


@pytest.mark.parametrize(
    "unsafe_path",
    (
        "backend/app/shadow.py",
        "frontend/src/shadow.tsx",
        "frontend/tests/shadow.mjs",
    ),
)
def test_exact_candidate_rejects_untracked_or_ignored_source_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unsafe_path: str,
) -> None:
    candidate = "c" * 40

    def fake_run(repository: Path, argv: tuple[str, ...]) -> MODULE.CommandResult:
        del repository
        if argv[:2] == ("git", "rev-parse"):
            return MODULE.CommandResult(argv, 0, candidate + "\n", "")
        return MODULE.CommandResult(argv, 0, f"?? {unsafe_path}\n", "")

    monkeypatch.setattr(MODULE, "run", fake_run)
    with pytest.raises(MODULE.QualificationFailure, match="worktree files"):
        MODULE.verify_candidate(tmp_path, candidate)


def test_ignored_source_shadow_is_rejected_but_ignored_build_directory_is_safe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate = "d" * 40
    statuses = iter(
        (
            "!! frontend/src/ignored-shadow.ts\n",
            "!! frontend/node_modules/\n!! .venv/\n",
        )
    )

    def fake_run(repository: Path, argv: tuple[str, ...]) -> MODULE.CommandResult:
        del repository
        if argv[:2] == ("git", "rev-parse"):
            return MODULE.CommandResult(argv, 0, candidate + "\n", "")
        return MODULE.CommandResult(argv, 0, next(statuses), "")

    monkeypatch.setattr(MODULE, "run", fake_run)
    with pytest.raises(MODULE.QualificationFailure, match="ignored-shadow"):
        MODULE.verify_candidate(tmp_path, candidate)
    MODULE.verify_candidate(tmp_path, candidate)


def test_read_only_qualification_never_claims_operational_acceptance() -> None:
    projection = MODULE.acceptance_projection(commands_passed=True)
    assert projection["status"] == "READ_ONLY_QUALIFICATION_PASS"
    assert projection["technical_qualification"] == "PASS"
    assert projection["operational_acceptance"] == "NOT_DEMONSTRATED"
    assert projection["blocking_controls"] == [
        "governed_accounting_mutation_workflow",
        "runtime_restart_persistence",
    ]
    with pytest.raises(MODULE.QualificationFailure, match="incomplete"):
        MODULE.acceptance_projection(commands_passed=False)


def test_manifest_rejects_missing_mutation_adjacent_test_scope(tmp_path: Path) -> None:
    plan = list(
        MODULE.command_plan(
            python="python3.12",
            node="node",
            base_url="http://127.0.0.1:18182",
            credentials=tmp_path / "credentials.json",
            application_receipt=tmp_path / "application.json",
            browser_output=tmp_path / "browser.json",
        )
    )
    plan[0] = tuple(item for item in plan[0] if item != "tests/accounts_payable")
    with pytest.raises(MODULE.QualificationFailure, match="omits"):
        MODULE.qualification_manifest(plan)


def test_receipt_rejects_altered_test_list(tmp_path: Path) -> None:
    path = tmp_path / "receipt.json"
    commands = [["python", "-m", "pytest", "tests/accounting"]]
    evidence = {
        "qualification_manifest": {
            "commands": commands,
            "command_plan_digest": MODULE.canonical_digest(commands),
        }
    }
    receipt = MODULE.write_private_immutable_receipt(path, evidence)
    receipt["evidence"]["qualification_manifest"]["commands"].append(
        ["python", "unexpected.py"]
    )
    path.chmod(0o600)
    path.write_text(json.dumps(receipt), encoding="utf-8")
    path.chmod(0o400)
    with pytest.raises(MODULE.QualificationFailure, match="receipt digest conflicts"):
        MODULE.verify_private_receipt(path)
