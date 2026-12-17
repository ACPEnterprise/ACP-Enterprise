#!/usr/bin/env python3
"""Fail-closed exact-candidate native Accounting qualification coordinator.

The default mode is a read-only preflight. Execution is limited to an explicitly
authorized disposable synthetic runtime and never enables provider connectivity.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlparse

SCHEMA = "twelvehats.native-accounting-exact-candidate-qualification/v1"
AUTHORIZATION_SCHEMA = "twelvehats.synthetic-accounting-qualification-authority/v1"
SHA40 = re.compile(r"[0-9a-f]{40}")
SAFE_ENVIRONMENTS = frozenset(
    {"test", "testing", "isolated", "isolated-acceptance", "preview-isolated"}
)
SAFE_DATABASE_HOSTS = frozenset(
    {"127.0.0.1", "localhost", "::1", "postgres", "database", "db"}
)
SAFE_DATABASE_MARKERS = ("acceptance", "synthetic", "test", "qualif")
PROVIDER_FLAGS = (
    "BANKING_PROVIDER_ENABLED",
    "QBO_SANDBOX_ENABLED",
    "QBO_PRODUCTION_ENABLED",
    "HCP_PRODUCTION_ENABLED",
    "HCP_WRITE_ENABLED",
)
SOURCE_BEARING_PREFIXES = (
    "backend/alembic/",
    "backend/app/",
    "backend/tests/",
    "frontend/src/",
    "frontend/tests/",
    "scripts/",
)
SOURCE_BEARING_SUFFIXES = (
    ".js",
    ".json",
    ".mjs",
    ".py",
    ".sql",
    ".ts",
    ".tsx",
)
REQUIRED_BACKEND_TARGETS = (
    "tests/accounting",
    "tests/accounts_payable",
    "tests/financial_reporting",
    "tests/qbo_source",
)
BROWSER_CONTRACT_ARGS = (
    "frontend/node_modules/vitest/vitest.mjs",
    "run",
    "--root",
    "frontend",
    "--maxWorkers=1",
    "tests/real-browser-workflow-contract.test.mjs",
)
REQUIRED_ACCEPTANCE_CONTROLS = (
    "authenticated_rendered_browser",
    "exact_candidate_runtime",
    "logout_login_persistence",
    "tenant_cache_isolation",
)


class QualificationFailure(RuntimeError):
    """Candidate qualification cannot proceed safely."""


class CommandResult(NamedTuple):
    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


def require(condition: bool, message: str) -> None:
    if not condition:
        raise QualificationFailure(message)


def canonical_digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def run(repository: Path, argv: Sequence[str]) -> CommandResult:
    completed = subprocess.run(
        tuple(argv), cwd=repository, text=True, capture_output=True, check=False
    )
    return CommandResult(
        argv=tuple(argv),
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )


def require_success(result: CommandResult, label: str) -> str:
    require(result.returncode == 0, f"{label} failed")
    return result.stdout.strip()


def verify_candidate(repository: Path, candidate_sha: str) -> None:
    require(SHA40.fullmatch(candidate_sha) is not None, "candidate SHA must be exact")
    resolved = require_success(
        run(
            repository, ("git", "rev-parse", "--verify", f"{candidate_sha}^{{commit}}")
        ),
        "candidate resolution",
    )
    require(resolved == candidate_sha, "candidate does not resolve exactly")
    head = require_success(
        run(repository, ("git", "rev-parse", "HEAD")), "HEAD resolution"
    )
    require(head == candidate_sha, "worktree HEAD does not match candidate")
    status = require_success(
        run(
            repository,
            (
                "git",
                "status",
                "--porcelain=v1",
                "--untracked-files=all",
                "--ignored=matching",
            ),
        ),
        "worktree inspection",
    )
    unsafe: list[str] = []
    for line in status.splitlines():
        if not line:
            continue
        state, path = line[:2], line[3:]
        if state != "!!":
            unsafe.append(path)
            continue
        if path.startswith(SOURCE_BEARING_PREFIXES) and path.endswith(
            SOURCE_BEARING_SUFFIXES
        ):
            unsafe.append(path)
    require(
        not unsafe,
        "worktree files prevent exact-candidate qualification: "
        + ", ".join(sorted(unsafe)[:10]),
    )


def verify_versions(repository: Path, python: str, node: str) -> dict[str, str]:
    python_version = require_success(
        run(repository, (python, "--version")), "Python version"
    )
    node_version = require_success(run(repository, (node, "--version")), "Node version")
    require(
        re.search(r"Python 3\.12(?:\.|$)", python_version) is not None,
        "Python 3.12 is required",
    )
    require(
        re.fullmatch(r"v24(?:\.\d+){2}", node_version) is not None,
        "Node 24 is required",
    )
    return {"python": python_version, "node": node_version}


def verify_database_url(database_url: str) -> dict[str, str]:
    parsed = urlparse(database_url.replace("postgresql+asyncpg://", "postgresql://", 1))
    database = parsed.path.lstrip("/")
    host = (parsed.hostname or "").lower()
    require(parsed.scheme == "postgresql", "PostgreSQL database URL is required")
    require(host in SAFE_DATABASE_HOSTS, "database host is not disposable-local")
    require(
        any(marker in database.lower() for marker in SAFE_DATABASE_MARKERS),
        "database name is not disposable",
    )
    require(bool(parsed.username), "database role is missing")
    return {"scheme": "postgresql", "host": host, "database": database}


def flag_is_false(value: str | None) -> bool:
    return value is None or value.strip().lower() in {"", "0", "false", "no", "off"}


def verify_environment(environment: Mapping[str, str]) -> dict[str, object]:
    runtime = environment.get("ENVIRONMENT", "").strip().lower()
    require(runtime in SAFE_ENVIRONMENTS, "runtime is not explicitly isolated")
    enabled = [
        name for name in PROVIDER_FLAGS if not flag_is_false(environment.get(name))
    ]
    require(not enabled, "external provider activation is forbidden")
    return {
        "runtime": runtime,
        "provider_flags": {name: False for name in PROVIDER_FLAGS},
    }


def verify_single_alembic_head(repository: Path, python: str) -> str:
    output = require_success(
        run(repository / "backend", (python, "-m", "alembic", "heads")),
        "Alembic head inspection",
    )
    heads = [line.split()[0] for line in output.splitlines() if "(head)" in line]
    require(len(heads) == 1, "migration graph must contain exactly one head")
    return heads[0]


def read_authorization(path: Path, candidate_sha: str) -> dict[str, object]:
    require(
        path.is_file() and not path.is_symlink(), "authorization file is unavailable"
    )
    require(path.stat().st_mode & 0o077 == 0, "authorization file must be owner-only")
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict), "authorization must be an object")
    require(
        value.get("schema") == AUTHORIZATION_SCHEMA, "authorization schema conflicts"
    )
    require(
        value.get("fixture") == "SYNTHETIC_DISPOSABLE",
        "protected or live fixtures are forbidden",
    )
    require(
        value.get("candidate_sha") == candidate_sha, "authorization candidate conflicts"
    )
    require(
        value.get("allow_execution") is True, "synthetic execution is not authorized"
    )
    require(
        value.get("allow_external_mutations") is False,
        "external mutation boundary is missing",
    )
    return value


def command_plan(
    *,
    python: str,
    node: str,
    base_url: str,
    credentials: Path,
    application_receipt: Path,
    browser_output: Path,
) -> tuple[tuple[str, ...], ...]:
    return (
        (
            python,
            "-m",
            "pytest",
            "-q",
            "tests/accounting",
            "tests/accounts_payable",
            "tests/financial_reporting",
            "tests/qbo_source",
        ),
        (node, *BROWSER_CONTRACT_ARGS),
        (
            node,
            "frontend/tests/real-browser-workflow.mjs",
            base_url,
            str(credentials),
            str(application_receipt),
            str(browser_output),
            "accounting",
        ),
    )


def qualification_manifest(
    plan: Sequence[Sequence[str]],
) -> dict[str, object]:
    require(len(plan) == 3, "qualification command set is incomplete")
    backend = tuple(plan[0])
    require(
        all(target in backend for target in REQUIRED_BACKEND_TARGETS),
        "qualification command set omits an Accounting suite",
    )
    require(
        tuple(plan[1][1:]) == BROWSER_CONTRACT_ARGS,
        "browser contract command conflicts",
    )
    require(
        tuple(plan[2][-1:]) == ("accounting",),
        "browser workflow scope conflicts",
    )
    commands = [list(item) for item in plan]
    return {
        "commands": commands,
        "command_plan_digest": canonical_digest(commands),
        "backend_targets": list(REQUIRED_BACKEND_TARGETS),
        "acceptance_controls": list(REQUIRED_ACCEPTANCE_CONTROLS),
        "governed_mutation_workflow": False,
        "restart_persistence": False,
    }


def acceptance_projection(*, commands_passed: bool) -> dict[str, object]:
    require(commands_passed, "qualification commands are incomplete")
    return {
        "status": "READ_ONLY_QUALIFICATION_PASS",
        "technical_qualification": "PASS",
        "operational_acceptance": "NOT_DEMONSTRATED",
        "governed_mutation_workflow": False,
        "restart_persistence": False,
        "blocking_controls": [
            "governed_accounting_mutation_workflow",
            "runtime_restart_persistence",
        ],
    }


def write_private_immutable_receipt(
    path: Path, evidence: dict[str, object]
) -> dict[str, object]:
    require(
        not path.exists() and not path.is_symlink(),
        "qualification receipt already exists",
    )
    wrapped = {
        "schema": SCHEMA,
        "evidence": evidence,
        "receipt_digest": canonical_digest(evidence),
    }
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(wrapped, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        path.chmod(stat.S_IRUSR)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return wrapped


def verify_private_receipt(path: Path) -> dict[str, object]:
    require(path.is_file() and not path.is_symlink(), "receipt is unavailable")
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict), "receipt is invalid")
    evidence = value.get("evidence")
    require(isinstance(evidence, dict), "receipt evidence is invalid")
    require(value.get("schema") == SCHEMA, "receipt schema conflicts")
    require(
        value.get("receipt_digest") == canonical_digest(evidence),
        "receipt digest conflicts",
    )
    manifest = evidence.get("qualification_manifest")
    require(isinstance(manifest, dict), "qualification manifest is missing")
    commands = manifest.get("commands")
    require(isinstance(commands, list), "qualification commands are missing")
    require(
        manifest.get("command_plan_digest") == canonical_digest(commands),
        "qualification command digest conflicts",
    )
    return value


def qualify(
    arguments: argparse.Namespace, environment: Mapping[str, str]
) -> dict[str, object]:
    repository = arguments.repository.resolve()
    verify_candidate(repository, arguments.candidate_sha)
    versions = verify_versions(repository, arguments.python, arguments.node)
    database = verify_database_url(environment.get("DATABASE_URL", ""))
    runtime = verify_environment(environment)
    migration_head = verify_single_alembic_head(repository, arguments.python)
    plan = command_plan(
        python=arguments.python,
        node=arguments.node,
        base_url=arguments.base_url,
        credentials=arguments.credentials,
        application_receipt=arguments.application_receipt,
        browser_output=arguments.browser_output,
    )
    manifest = qualification_manifest(plan)
    preflight: dict[str, object] = {
        "candidate_sha": arguments.candidate_sha,
        "database": database,
        "external_mutations": 0,
        "migration_head": migration_head,
        "mode": "execute" if arguments.execute else "preflight",
        "provider_activation": False,
        "runtime": runtime,
        "versions": versions,
        "qualification_manifest": manifest,
    }
    if not arguments.execute:
        preflight["status"] = "READ_ONLY_PREFLIGHT_PASS"
        preflight["operational_acceptance"] = "NOT_DEMONSTRATED"
        return preflight

    require(
        arguments.authorization_file is not None, "execution authorization is required"
    )
    authorization = read_authorization(
        arguments.authorization_file, arguments.candidate_sha
    )
    require(
        arguments.base_url.startswith(("http://127.0.0.1:", "http://localhost:")),
        "browser target must be loopback",
    )
    require(arguments.credentials.is_file(), "browser credentials are unavailable")
    require(
        arguments.application_receipt.is_file(), "application receipt is unavailable"
    )
    results: list[dict[str, object]] = []
    execution_environment = dict(environment)
    execution_environment["ACCOUNTING_ACCEPTANCE"] = "true"
    execution_environment["ACCOUNTING_GOVERNED_MUTATION_ACCEPTANCE"] = "false"
    execution_environment["OM2B_SERVING_SHA"] = arguments.candidate_sha
    for index, argv in enumerate(plan):
        cwd = repository / "backend" if index == 0 else repository
        completed = subprocess.run(
            argv,
            cwd=cwd,
            text=True,
            capture_output=True,
            check=False,
            env=execution_environment,
        )
        require(completed.returncode == 0, f"qualification command {index + 1} failed")
        results.append(
            {
                "ordinal": index + 1,
                "argv": list(argv),
                "argv_digest": canonical_digest(list(argv)),
                "returncode": completed.returncode,
                "status": "PASS",
            }
        )
    projection = acceptance_projection(commands_passed=len(results) == len(plan))
    evidence = {
        **preflight,
        "authorization_digest": canonical_digest(authorization),
        "commands": results,
        **projection,
    }
    return write_private_immutable_receipt(arguments.receipt, evidence)


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument("--repository", required=True, type=Path)
    value.add_argument("--candidate-sha", required=True)
    value.add_argument("--python", default=sys.executable)
    value.add_argument("--node", default="node")
    value.add_argument("--base-url", default="http://127.0.0.1:18182")
    value.add_argument("--credentials", type=Path, default=Path("credentials.json"))
    value.add_argument(
        "--application-receipt", type=Path, default=Path("application-receipt.json")
    )
    value.add_argument(
        "--browser-output", type=Path, default=Path("accounting-browser.json")
    )
    value.add_argument(
        "--receipt", type=Path, default=Path("accounting-candidate-receipt.json")
    )
    value.add_argument("--authorization-file", type=Path)
    value.add_argument("--execute", action="store_true")
    return value


def main() -> int:
    try:
        result = qualify(parser().parse_args(), os.environ)
    except (QualificationFailure, json.JSONDecodeError) as error:
        print(f"native Accounting qualification: FAIL: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
