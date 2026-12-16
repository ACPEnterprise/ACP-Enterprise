#!/usr/bin/env python3
"""Fail-closed multi-scenario Golden Workflow qualification harness.

The existing application-integration runner creates disposable API evidence.
The existing real-browser runner creates authenticated rendered UI evidence.
This harness composes them without allowing API setup to stand in for browser
acceptance.  It never accepts credentials as command-line values.
"""

from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import re
import signal
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evidence_secret_guard import scan_paths


MANIFEST_SCHEMA = "twelvehats.golden-workflow-scenarios/v1"
HARNESS_SCHEMA = "twelvehats.golden-workflow-qualification/v1"
BROWSER_SCHEMA = "twelvehats.om2b.real-browser-workflow.v1"
API_SCHEMA = "twelvehats.application-integration-acceptance/v1"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
PROFILES = {"default", "revenue_cycle", "qbo_historical", "payroll"}


class QualificationFailure(RuntimeError):
    """A missing or invalid qualification gate."""


@dataclass(frozen=True)
class Scenario:
    manifest_id: str
    materiality_id: str
    description: str
    browser_profile: str
    revenue_cycle: bool
    dimensions: dict[str, str]


@dataclass(frozen=True)
class Manifest:
    candidate_sha: str
    base_url: str
    scenarios: tuple[Scenario, ...]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: Path, *, require_private: bool = True) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise QualificationFailure(f"custody file is not a regular file: {path}")
    if require_private and path.stat().st_mode & 0o077:
        raise QualificationFailure(f"custody file is not mode-restricted: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise QualificationFailure(f"invalid custody JSON: {path}") from error
    if not isinstance(value, dict):
        raise QualificationFailure(f"custody JSON must be an object: {path}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _require_string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise QualificationFailure(f"manifest field {name} must be a non-empty string")
    return value


def load_manifest(path: Path) -> Manifest:
    payload = _read_json(path, require_private=False)
    if payload.get("schema") != MANIFEST_SCHEMA:
        raise QualificationFailure("unsupported Golden Workflow manifest schema")
    candidate_sha = _require_string(payload.get("candidate_sha"), "candidate_sha")
    if not SHA_RE.fullmatch(candidate_sha):
        raise QualificationFailure("candidate_sha must be a 40-character lowercase Git SHA")
    base_url = _require_string(payload.get("base_url"), "base_url")
    if not (base_url.startswith("http://") or base_url.startswith("https://")):
        raise QualificationFailure("base_url must use http or https")
    raw_scenarios = payload.get("scenarios")
    if not isinstance(raw_scenarios, list) or len(raw_scenarios) < 2:
        raise QualificationFailure("at least two materially distinct scenarios are required")

    scenarios: list[Scenario] = []
    ids: set[str] = set()
    materialities: set[str] = set()
    for raw in raw_scenarios:
        if not isinstance(raw, dict):
            raise QualificationFailure("each scenario must be an object")
        manifest_id = _require_string(raw.get("manifest_id"), "scenario.manifest_id")
        materiality_id = _require_string(raw.get("materiality_id"), "scenario.materiality_id")
        description = _require_string(raw.get("description"), "scenario.description")
        profile = _require_string(raw.get("browser_profile"), "scenario.browser_profile")
        if not ID_RE.fullmatch(manifest_id) or not ID_RE.fullmatch(materiality_id):
            raise QualificationFailure("scenario IDs must use lowercase durable identifiers")
        if manifest_id in ids:
            raise QualificationFailure(f"duplicate scenario manifest_id: {manifest_id}")
        if materiality_id in materialities:
            raise QualificationFailure(f"scenarios are not materially distinct: {materiality_id}")
        if profile not in PROFILES:
            raise QualificationFailure(f"unsupported browser_profile: {profile}")
        revenue_cycle = raw.get("revenue_cycle", profile == "revenue_cycle")
        if not isinstance(revenue_cycle, bool):
            raise QualificationFailure(f"scenario revenue_cycle must be boolean: {manifest_id}")
        if revenue_cycle != (profile == "revenue_cycle"):
            raise QualificationFailure(
                f"scenario profile and revenue_cycle flag disagree: {manifest_id}"
            )
        raw_dimensions = raw.get("dimensions", {})
        if not isinstance(raw_dimensions, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in raw_dimensions.items()
        ):
            raise QualificationFailure(f"scenario dimensions must be string key/value pairs: {manifest_id}")
        ids.add(manifest_id)
        materialities.add(materiality_id)
        scenarios.append(Scenario(manifest_id, materiality_id, description, profile, revenue_cycle, dict(raw_dimensions)))
    return Manifest(candidate_sha, base_url.rstrip("/"), tuple(scenarios))


def api_command(
    *, python_executable: str, repo_root: Path, manifest: Manifest, scenario: Scenario,
    credentials: Path, receipt: Path, golden_receipt: Path, technician_credentials: Path,
) -> list[str]:
    command = [
        python_executable,
        str(repo_root / "scripts/application-integration-acceptance.py"),
        "--base-url", manifest.base_url,
        "--credential-file", str(credentials),
        "--receipt", str(receipt),
        "--golden-workflow",
        "--accounting-source-posting",
        "--golden-receipt", str(golden_receipt),
        "--technician-credential-file", str(technician_credentials),
        # The rendered estimate must consume an approved, governed Price Book
        # snapshot. Customer, location, booking, dispatch, estimate approval,
        # and job execution remain rendered-browser mutations; this fixture is
        # only the disposable company catalog prerequisite.
        "--price-book-fixture",
    ]
    if scenario.revenue_cycle:
        command.append("--revenue-cycle")
    reusable_owner_token = os.environ.get("GOLDEN_OWNER_TOKEN_FILE")
    if reusable_owner_token:
        command.extend(["--smoke-token-file", reusable_owner_token])
    session_bundle = os.environ.get("GOLDEN_API_SESSION_BUNDLE_FILE")
    if session_bundle:
        command.extend(["--session-bundle-file", session_bundle])
    return command


def browser_command(
    *, node_executable: str, repo_root: Path, manifest: Manifest, credentials: Path,
    technician_credentials: Path, api_receipt: Path, browser_receipt: Path,
) -> list[str]:
    return [
        node_executable,
        str(repo_root / "frontend/tests/golden-workflow-browser.mjs"),
        manifest.base_url,
        str(credentials),
        str(technician_credentials),
        str(api_receipt),
        str(browser_receipt),
    ]


def prerequisite_api_command(
    *, python_executable: str, repo_root: Path, manifest: Manifest, credentials: Path,
    receipt: Path, technician_credentials: Path,
) -> list[str]:
    """Provision only disposable identities/eligibility for the rendered path.

    The rendered CSR/dispatch phase creates the credited customer, location,
    appointment, job and assignment. This prerequisite phase deliberately
    omits Golden, revenue-cycle and accounting flags so API setup cannot be
    mistaken for Golden Workflow evidence or perform financial work. It only
    prepares the disposable approved Price Book snapshot required to render
    the estimate form.
    """
    command = [
        python_executable,
        str(repo_root / "scripts/application-integration-acceptance.py"),
        "--base-url", manifest.base_url,
        "--credential-file", str(credentials),
        "--receipt", str(receipt),
        "--technician-credential-file", str(technician_credentials),
        "--price-book-fixture",
    ]
    reusable_owner_token = os.environ.get("GOLDEN_OWNER_TOKEN_FILE")
    if reusable_owner_token:
        command.extend(["--smoke-token-file", reusable_owner_token])
    session_bundle = os.environ.get("GOLDEN_API_SESSION_BUNDLE_FILE")
    if session_bundle:
        command.extend(["--session-bundle-file", session_bundle])
    return command


def composite_browser_command(
    *, node_executable: str, repo_root: Path, manifest: Manifest, credentials: Path,
    technician_credentials: Path, api_receipt: Path, output_directory: Path,
) -> list[str]:
    return [
        node_executable,
        str(repo_root / "frontend/tests/composite-golden-workflow-browser.mjs"),
        manifest.base_url,
        str(credentials),
        str(technician_credentials),
        str(api_receipt),
        str(output_directory),
    ]


def _validate_artifacts(receipt: dict[str, Any], browser_receipt: Path) -> None:
    # Golden browser receipts name the same immutable screenshot inventory
    # `screenshots`; older route receipts use `artifacts`.
    artifacts = receipt.get("artifacts") or receipt.get("screenshots")
    if not isinstance(artifacts, list) or not artifacts:
        raise QualificationFailure("browser receipt contains no rendered artifacts")
    artifact_dir = Path(f"{browser_receipt}.artifacts")
    if not artifact_dir.is_dir() or artifact_dir.is_symlink():
        raise QualificationFailure("browser artifact directory is unavailable")
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise QualificationFailure("browser artifact receipt is malformed")
        name = artifact.get("name")
        expected_hash = artifact.get("sha256")
        expected_bytes = artifact.get("bytes")
        if not isinstance(name, str) or not isinstance(expected_hash, str) or not isinstance(expected_bytes, int):
            raise QualificationFailure("browser artifact receipt lacks exact hash metadata")
        path = artifact_dir / f"{name}.png"
        if path.parent != artifact_dir or not path.is_file() or path.is_symlink():
            raise QualificationFailure(f"rendered artifact is missing: {name}")
        if path.stat().st_mode & 0o077:
            raise QualificationFailure(f"rendered artifact is not mode-restricted: {name}")
        if path.stat().st_size != expected_bytes or _sha256(path) != expected_hash:
            raise QualificationFailure(f"rendered artifact hash mismatch: {name}")


def validate_api_receipt(path: Path, expected_sha: str) -> dict[str, Any]:
    receipt = _read_json(path)
    # The established application runner calls this discriminator `contract`;
    # accept `schema` only for forward-compatible receipts from newer runners.
    if receipt.get("contract", receipt.get("schema")) != API_SCHEMA:
        raise QualificationFailure("application integration receipt has the wrong schema")
    if receipt.get("company_id") is None or receipt.get("job_id") is None:
        raise QualificationFailure("application integration receipt lacks required record identity")
    # This receipt is intentionally classified as API setup and never as UI evidence.
    return receipt


def validate_golden_receipt(
    path: Path,
    expected_sha: str,
    scenario: Scenario,
    *,
    require_accounting: bool = True,
) -> dict[str, Any]:
    receipt = _read_json(path)
    if receipt.get("contract") != "twelvehats.golden-workflow-001/v1":
        raise QualificationFailure("Golden API receipt has the wrong contract")
    if receipt.get("status") not in {"PASS", "GAP"}:
        raise QualificationFailure("Golden API receipt has no governed status")
    if receipt.get("scenario_id") != scenario.manifest_id:
        raise QualificationFailure("Golden API receipt scenario ID does not match the manifest")
    if receipt.get("synthetic_only") is not True:
        raise QualificationFailure("Golden API receipt is not synthetic-only")
    if require_accounting:
        accounting = receipt.get("accounting_source_posting")
        if not isinstance(accounting, dict) or accounting.get("status") != "PASS":
            raise QualificationFailure("Golden #002 accounting source-posting receipt is missing or not PASS")
        for field in ("invoice_receipt_id", "payment_receipt_id", "material_receipt_id"):
            if not isinstance(accounting.get(field), str) or not accounting[field]:
                raise QualificationFailure(f"Golden #002 accounting receipt lacks {field}")
        labor_receipt = accounting.get("labor_receipt_id")
        labor_disposition = accounting.get("labor_disposition")
        if (
            not isinstance(labor_receipt, str)
            and labor_disposition != "NOT_APPLICABLE_COMMISSION_ONLY"
        ):
            raise QualificationFailure("Golden #002 accounting receipt lacks labor disposition")
        if scenario.dimensions.get("compensation") in {"hourly_commission", "commission_only"}:
            if not isinstance(accounting.get("commission_receipt_id"), str) or not accounting["commission_receipt_id"]:
                raise QualificationFailure("Golden #002 commission scenario lacks commission receipt")
        if accounting.get("unexplained_variance") != "0.00":
            raise QualificationFailure("Golden #002 accounting receipt has unexplained variance")
    return receipt


def validate_browser_receipt(path: Path, expected_sha: str, scenario: Scenario) -> dict[str, Any]:
    receipt = _read_json(path)
    schema = receipt.get("schema")
    if schema not in {BROWSER_SCHEMA, "twelvehats.golden-workflow.browser.v1"}:
        raise QualificationFailure("browser receipt has the wrong schema")
    if receipt.get("authenticated") is not True:
        raise QualificationFailure("browser receipt is not authenticated")
    if receipt.get("all_county_operational_acceptance") is not False:
        raise QualificationFailure("synthetic browser receipt has an invalid acceptance marker")
    if receipt.get("serving_sha") != expected_sha:
        raise QualificationFailure("browser receipt serving SHA does not match the manifest")
    if receipt.get("scenario_id") != scenario.manifest_id:
        raise QualificationFailure("browser receipt scenario ID does not match the manifest")
    if schema == "twelvehats.golden-workflow.browser.v1":
        if receipt.get("synthetic_only") is not True:
            raise QualificationFailure("Golden browser receipt is not synthetic-only")
        if receipt.get("fixture") != "SYNTHETIC_GOLDEN_WORKFLOW":
            raise QualificationFailure("Golden browser fixture is not governed")
    elif receipt.get("phase") != "initial":
        raise QualificationFailure("browser receipt is not an initial rendered workflow receipt")
    results = receipt.get("results")
    if schema == "twelvehats.golden-workflow.browser.v1":
        if not isinstance(results, dict) or not results:
            raise QualificationFailure("Golden browser receipt contains no rendered results")
        if any(value != "PASS" for value in results.values()):
            raise QualificationFailure("one or more rendered Golden browser checks did not pass")
    else:
        if not isinstance(results, list) or not results:
            raise QualificationFailure("browser receipt contains no rendered route results")
        if any(not isinstance(result, dict) or result.get("status") != "PASS" for result in results):
            raise QualificationFailure("one or more rendered browser checks did not pass")
        expected_fixture = {
            "default": "SYNTHETIC_DISPOSABLE",
            "revenue_cycle": "SYNTHETIC_REVENUE_CYCLE_DISPOSABLE",
            "qbo_historical": "ISOLATED_QBO_HISTORICAL_CUSTODY",
            "payroll": "SYNTHETIC_DISPOSABLE_PAYROLL",
        }[scenario.browser_profile]
        if receipt.get("fixture") != expected_fixture:
            raise QualificationFailure("browser fixture does not match the scenario profile")
    _validate_artifacts(receipt, path)
    return receipt


def validate_composite_receipt(path: Path, expected_sha: str, scenario: Scenario) -> dict[str, Any]:
    receipt = _read_json(path)
    if receipt.get("schema") != "twelvehats.golden-workflow.composite-browser.v1":
        raise QualificationFailure("composite browser receipt has the wrong schema")
    if receipt.get("status") != "PASS" or receipt.get("gate_credit") is not False:
        raise QualificationFailure("composite browser receipt is not a no-credit PASS")
    if receipt.get("serving_sha") != expected_sha:
        raise QualificationFailure("composite browser receipt serving SHA does not match the manifest")
    if receipt.get("scenario_id") != scenario.manifest_id:
        raise QualificationFailure("composite browser receipt scenario ID does not match the manifest")
    if receipt.get("scenario_dimensions") != scenario.dimensions:
        raise QualificationFailure("composite browser receipt scenario dimensions do not match the manifest")
    if receipt.get("rendered_mutation_order") != [
        "customer_and_location",
        "booking_and_draft_job",
        "dispatch_assignment",
        "technician_job_flow",
        "invoice_and_payment",
    ]:
        raise QualificationFailure("composite browser receipt does not declare the complete rendered mutation order")
    csr = receipt.get("csr_dispatch")
    revenue = receipt.get("golden_technician_revenue")
    files = receipt.get("files")
    if not isinstance(csr, dict) or csr.get("status") != "PASS":
        raise QualificationFailure("composite receipt lacks a passing rendered CSR/dispatch phase")
    if not isinstance(revenue, dict) or revenue.get("status") != "PASS":
        raise QualificationFailure("composite receipt lacks a passing rendered technician/revenue phase")
    if not isinstance(files, dict):
        raise QualificationFailure("composite receipt lacks child receipt paths")
    state_path = path.parent / str(files.get("csr_state", ""))
    golden_path = path.parent / str(files.get("golden_browser_receipt", ""))
    state = _read_json(state_path)
    for field in ("customerId", "jobId", "appointmentNumber", "jobNumber", "customerName", "problem"):
        if not isinstance(state.get(field), str) or not state[field]:
            raise QualificationFailure(f"CSR state lacks {field}")
    if csr.get("state_sha256") != _sha256(state_path):
        raise QualificationFailure("composite CSR state digest does not match persisted state")
    golden = validate_browser_receipt(golden_path, expected_sha, scenario)
    if golden.get("scenario_ids", {}).get("job_id") != state["jobId"]:
        raise QualificationFailure("Golden browser receipt is not bound to the CSR-created job")
    if revenue.get("receipt_sha256") != _sha256(golden_path):
        raise QualificationFailure("composite Golden receipt digest does not match persisted receipt")
    return receipt


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(f"{json.dumps(payload, indent=2, sort_keys=True)}\n", encoding="utf-8")
    path.chmod(stat.S_IRUSR | stat.S_IWUSR)


def _run(command: list[str], *, env: dict[str, str], log_path: Path) -> int:
    # A browser/accounting child that stops producing evidence must not hold
    # unattended qualification forever.  The process group is owned by this
    # scenario, so bounded cleanup cannot affect unrelated sessions.
    timeout_seconds = 180
    with log_path.open("w", encoding="utf-8") as log:
        child = subprocess.Popen(
            command,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            child.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            log.write(f"qualification child timed out after {timeout_seconds}s; terminating owned process group\n")
            log.flush()
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
            return 124
    log_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    return child.returncode


def _log_tail(path: Path, limit: int = 24) -> str:
    if not path.is_file():
        return "<log unavailable>"
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return " | ".join(lines[-limit:])[-12000:]


def _resume_scenario_receipt(
    path: Path, *, candidate_sha: str, scenario: Scenario,
) -> dict[str, Any] | None:
    """Reuse only a complete, candidate-bound rendered PASS receipt.

    Resume is deliberately fail-closed. A partial directory, a different
    candidate, a changed source receipt, or a missing child artifact causes
    the scenario to execute again instead of receiving credit.
    """
    if not path.is_file():
        return None
    try:
        receipt = _read_json(path)
    except QualificationFailure:
        return None
    if (
        receipt.get("status") != "PASS"
        or receipt.get("candidate_sha") != candidate_sha
        or receipt.get("manifest_id") != scenario.manifest_id
        or receipt.get("materiality_id") != scenario.materiality_id
        or receipt.get("rendered_ui_verified") is not True
    ):
        return None
    for reference_field, digest_field in (
        ("application_api_receipt", "application_api_receipt_sha256"),
        ("rendered_browser_receipt", "rendered_browser_receipt_sha256"),
    ):
        reference = receipt.get(reference_field)
        digest = receipt.get(digest_field)
        if not isinstance(reference, str) or not isinstance(digest, str):
            return None
        referenced_path = Path(reference)
        if not referenced_path.is_file() or _sha256(referenced_path) != digest:
            return None
    return {
        key: value
        for key, value in receipt.items()
        if key not in {"schema", "receipt_type", "created_at", "candidate_sha"}
    }


def _scenario_environment(base: dict[str, str], scenario: Scenario) -> dict[str, str]:
    env = dict(base)
    env["GOLDEN_SCENARIO_ID"] = scenario.manifest_id
    env["GOLDEN_SCENARIO_MATERIALITY"] = scenario.materiality_id
    env["GOLDEN_SCENARIO_DIMENSIONS"] = json.dumps(scenario.dimensions, sort_keys=True)
    return env


def run_harness(
    *, manifest_path: Path, credentials: Path, output_dir: Path, repo_root: Path,
    python_executable: str = sys.executable, node_executable: str = "node",
    composite_customer_path: bool = False, resume: bool = False,
) -> int:
    manifest = load_manifest(manifest_path)
    _read_json(credentials)
    if credentials.is_symlink() or credentials.stat().st_mode & 0o077:
        raise QualificationFailure("credential custody must be a private regular file")
    output_dir.mkdir(parents=True, exist_ok=True)
    output_dir.chmod(0o700)
    runtime_custody_dir = Path(
        tempfile.mkdtemp(prefix="twelvehats-golden-custody-", dir=os.environ.get("TMPDIR", "/tmp"))
    )
    runtime_custody_dir.chmod(0o700)

    def cleanup_runtime_custody() -> None:
        shutil.rmtree(runtime_custody_dir, ignore_errors=True)

    atexit.register(cleanup_runtime_custody)
    scenario_results: list[dict[str, Any]] = []
    failure: str | None = None
    for scenario in manifest.scenarios:
        scenario_dir = output_dir / "scenarios" / scenario.manifest_id
        scenario_dir.mkdir(parents=True, exist_ok=True)
        scenario_dir.chmod(0o700)
        if resume:
            resumed = _resume_scenario_receipt(
                scenario_dir / "qualification-receipt.json",
                candidate_sha=manifest.candidate_sha,
                scenario=scenario,
            )
            if resumed is not None:
                scenario_results.append(resumed)
                continue
        api_receipt = scenario_dir / "application-api-receipt.json"
        golden_receipt = scenario_dir / "golden-api-receipt.json"
        scenario_custody_dir = runtime_custody_dir / scenario.manifest_id
        scenario_custody_dir.mkdir(parents=True, exist_ok=True)
        scenario_custody_dir.chmod(0o700)
        technician_credentials = scenario_custody_dir / "technician-credentials.json"
        browser_receipt = scenario_dir / "rendered-browser-receipt.json"
        technician_session_bundle = scenario_custody_dir / "technician-session-bundle.json"
        try:
            api_env = _scenario_environment(os.environ, scenario)
            # Leave governed material issuance for the rendered technician
            # workflow; the API phase must only create the reservation and
            # allocation that the UI is expected to issue.
            api_env["GOLDEN_BROWSER_ACCEPTANCE"] = "true"
            api_command_for_scenario = (
                prerequisite_api_command(
                    python_executable=python_executable, repo_root=repo_root,
                    manifest=manifest, credentials=credentials, receipt=api_receipt,
                    technician_credentials=technician_credentials,
                )
                if composite_customer_path
                else api_command(
                    python_executable=python_executable, repo_root=repo_root,
                    manifest=manifest, scenario=scenario, credentials=credentials,
                    receipt=api_receipt, golden_receipt=golden_receipt,
                    technician_credentials=technician_credentials,
                )
            )
            api_status = _run(
                api_command_for_scenario,
                env=api_env, log_path=scenario_dir / "application-api.log",
            )
            if api_status != 0:
                raise QualificationFailure(f"API setup failed with exit code {api_status}")
            api = validate_api_receipt(api_receipt, manifest.candidate_sha)
            if composite_customer_path:
                composite_dir = scenario_dir / "composite-browser"
                composite_dir.mkdir(parents=True, exist_ok=True)
                composite_dir.chmod(0o700)
                composite_receipt = composite_dir / "composite-browser-receipt.json"
                # The API setup creates a fresh disposable technician identity
                # on every non-resumed attempt.  A prior failed attempt may
                # have left a session bundle for a different technician; that
                # token must never be reused for the new fixture.  Resume only
                # reuses a fully validated PASS receipt, so this cleanup is
                # limited to the current scenario's owned custody file.
                technician_session_bundle.unlink(missing_ok=True)
                browser_env = {
                    **_scenario_environment(os.environ, scenario),
                    "OM2B_SERVING_SHA": manifest.candidate_sha,
                    "GOLDEN_BROWSER_ACCEPTANCE": "true",
                    "GOLDEN_TECHNICIAN_SESSION_BUNDLE_FILE": str(technician_session_bundle),
                }
                browser_status = _run(
                    composite_browser_command(
                        node_executable=node_executable, repo_root=repo_root,
                        manifest=manifest, credentials=credentials,
                        technician_credentials=technician_credentials,
                        api_receipt=api_receipt, output_directory=composite_dir,
                    ),
                    env=browser_env,
                    log_path=scenario_dir / "composite-browser.log",
                )
                if browser_status != 0:
                    raise QualificationFailure(
                        f"composite rendered browser workflow failed with exit code {browser_status}; "
                        f"log tail: {_log_tail(scenario_dir / 'composite-browser.log')}"
                    )
                composite = validate_composite_receipt(composite_receipt, manifest.candidate_sha, scenario)
                post_accounting = _run(
                    [
                        python_executable,
                        str(repo_root / "scripts/post-golden-browser-accounting.py"),
                        "--base-url", manifest.base_url,
                        "--credential-file", str(credentials),
                        "--receipt", str(api_receipt),
                        "--browser-receipt", str(composite_receipt),
                        "--composite-receipt",
                        "--golden-receipt", str(golden_receipt),
                    ],
                    env=browser_env,
                    log_path=scenario_dir / "post-browser-accounting.log",
                )
                if post_accounting != 0:
                    raise QualificationFailure(
                        f"post-browser accounting failed with exit code {post_accounting}; "
                        f"log tail: {_log_tail(scenario_dir / 'post-browser-accounting.log')}"
                    )
                golden = validate_golden_receipt(
                    golden_receipt, manifest.candidate_sha, scenario
                )
                result = {
                    "manifest_id": scenario.manifest_id,
                    "materiality_id": scenario.materiality_id,
                    "description": scenario.description,
                    "api_setup_only": False,
                    "rendered_ui_verified": True,
                    "csr_dispatch_rendered": True,
                    "application_api_receipt": str(api_receipt),
                    "application_api_receipt_sha256": _sha256(api_receipt),
                    "rendered_browser_receipt": str(composite_receipt),
                    "rendered_browser_receipt_sha256": _sha256(composite_receipt),
                    "rendered_mutation_order": composite["rendered_mutation_order"],
                    "golden_api_status": golden["status"],
                    "status": "PASS",
                }
                _write_json(scenario_dir / "qualification-receipt.json", {
                    "schema": HARNESS_SCHEMA,
                    "receipt_type": "scenario",
                    "created_at": _now(),
                    "candidate_sha": manifest.candidate_sha,
                    **result,
                })
                scenario_results.append(result)
                continue
            golden = validate_golden_receipt(
                golden_receipt, manifest.candidate_sha, scenario, require_accounting=False
            )
            env = _scenario_environment(os.environ, scenario)
            env["OM2B_SERVING_SHA"] = manifest.candidate_sha
            env["GOLDEN_TECHNICIAN_SESSION_BUNDLE_FILE"] = str(technician_session_bundle)
            for key in ("REVENUE_CYCLE_ACCEPTANCE", "QBO_HISTORICAL_ACCEPTANCE", "PAYROLL_ACCEPTANCE"):
                env.pop(key, None)
            if scenario.browser_profile == "revenue_cycle":
                env["REVENUE_CYCLE_ACCEPTANCE"] = "true"
            elif scenario.browser_profile == "qbo_historical":
                env["QBO_HISTORICAL_ACCEPTANCE"] = "true"
            elif scenario.browser_profile == "payroll":
                env["PAYROLL_ACCEPTANCE"] = "true"
            browser_status = _run(
                browser_command(
                    node_executable=node_executable, repo_root=repo_root,
                    manifest=manifest, credentials=credentials,
                    technician_credentials=technician_credentials,
                    api_receipt=api_receipt, browser_receipt=browser_receipt,
                ), env=env, log_path=scenario_dir / "rendered-browser.log",
            )
            if browser_status != 0:
                raise QualificationFailure(
                    f"rendered browser workflow failed with exit code {browser_status}; "
                    f"log tail: {_log_tail(scenario_dir / 'rendered-browser.log')}"
                )
            browser = validate_browser_receipt(browser_receipt, manifest.candidate_sha, scenario)
            post_accounting = _run(
                [
                    python_executable,
                    str(repo_root / "scripts/post-golden-browser-accounting.py"),
                    "--base-url", manifest.base_url,
                    "--credential-file", str(credentials),
                    "--receipt", str(api_receipt),
                    "--browser-receipt", str(browser_receipt),
                    "--golden-receipt", str(golden_receipt),
                ],
                env=env,
                log_path=scenario_dir / "post-browser-accounting.log",
            )
            if post_accounting != 0:
                raise QualificationFailure(
                    f"post-browser accounting failed with exit code {post_accounting}"
                )
            golden = validate_golden_receipt(golden_receipt, manifest.candidate_sha, scenario)
            result = {
                "manifest_id": scenario.manifest_id,
                "materiality_id": scenario.materiality_id,
                "description": scenario.description,
                "api_setup_only": True,
                "rendered_ui_verified": True,
                "application_api_receipt": str(api_receipt),
                "application_api_receipt_sha256": _sha256(api_receipt),
                "rendered_browser_receipt": str(browser_receipt),
                "rendered_browser_receipt_sha256": _sha256(browser_receipt),
                "rendered_route_count": len(browser["results"]),
                "api_company_id": api["company_id"],
                "golden_api_status": golden["status"],
                "status": "PASS",
            }
            _write_json(scenario_dir / "qualification-receipt.json", {
                "schema": HARNESS_SCHEMA,
                "receipt_type": "scenario",
                "created_at": _now(),
                "candidate_sha": manifest.candidate_sha,
                **result,
            })
            scenario_results.append(result)
        except QualificationFailure as error:
            failure = f"{scenario.manifest_id}: {error}"
            scenario_results.append({
                "manifest_id": scenario.manifest_id,
                "materiality_id": scenario.materiality_id,
                "api_setup_only": True,
                "rendered_ui_verified": False,
                "status": "FAIL",
                "failure": str(error),
            })
            break

    publication_findings = scan_paths((output_dir,), root=output_dir)
    if publication_findings:
        raise QualificationFailure(
            "publishable evidence contains runtime credential or session material: "
            + ", ".join(publication_findings[:8])
        )

    aggregate = {
        "schema": HARNESS_SCHEMA,
        "receipt_type": "aggregate",
        "created_at": _now(),
        "candidate_sha": manifest.candidate_sha,
        "manifest_sha256": _sha256(manifest_path),
        "rendered_ui_required": True,
        "api_only_setup_counts_as_ui": False,
        "status": "PASS" if failure is None and len(scenario_results) == len(manifest.scenarios) else "FAIL",
        "scenarios": scenario_results,
    }
    if failure is not None:
        aggregate["failure"] = failure
    _write_json(output_dir / "golden-workflow-qualification.json", aggregate)
    cleanup_runtime_custody()
    atexit.unregister(cleanup_runtime_custody)
    return 0 if aggregate["status"] == "PASS" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--credentials", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--python", dest="python_executable", default=sys.executable)
    parser.add_argument("--node", dest="node_executable", default="node")
    parser.add_argument(
        "--composite-customer-path",
        action="store_true",
        help="Run rendered CSR/customer/location/booking/dispatch before the existing technician/revenue browser flow",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Reuse only verified PASS scenario receipts from the same manifest and candidate",
    )
    args = parser.parse_args()
    try:
        return run_harness(
            manifest_path=args.manifest, credentials=args.credentials,
            output_dir=args.output_dir, repo_root=args.repo_root,
            python_executable=args.python_executable, node_executable=args.node_executable,
            composite_customer_path=args.composite_customer_path, resume=args.resume,
        )
    except QualificationFailure as error:
        print(f"golden workflow qualification failed closed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
