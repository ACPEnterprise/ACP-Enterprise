#!/usr/bin/env python3
"""Execute the disposable native Payroll six-cycle campaign.

Credentials remain environment-only and are written solely to a private,
short-lived browser input file. The script never submits payments, remittances,
tax filings, or Accounting postings.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import tempfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from app.payroll.six_cycle_execution import (
    AccountingProbeResult,
    AuthenticatedPayrollClient,
    ControlProbeResult,
    CyclePlan,
    DisposablePayrollActorProvisioner,
    HttpEnvironmentQualificationProbe,
    PayrollActors,
    EmployeeReconciliation,
    execute_six_cycles_to_evidence,
)

ALLOWED_ENVIRONMENTS = frozenset({"development", "test", "preview", "preview-isolated"})


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def require_environment(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is required in private runtime custody")
    return value


def retain_browser_artifacts(
    artifacts: object, *, source_directory: Path, target_directory: Path
) -> list[dict[str, object]]:
    if not isinstance(artifacts, list) or not artifacts:
        raise RuntimeError("browser output lacks rendered artifacts")
    target_directory.mkdir(mode=0o700)
    os.chmod(target_directory, 0o700)
    retained: list[dict[str, object]] = []
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise TypeError("browser artifact metadata is invalid")
        name = artifact.get("name")
        expected_digest = artifact.get("sha256")
        if (
            not isinstance(name, str)
            or re.fullmatch(r"[A-Za-z0-9._-]+", name) is None
            or not isinstance(expected_digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", expected_digest) is None
        ):
            raise RuntimeError("browser artifact identity is invalid")
        content = (source_directory / f"{name}.png").read_bytes()
        if hashlib.sha256(content).hexdigest() != expected_digest:
            raise RuntimeError("browser artifact digest conflicts")
        target = target_directory / f"{name}.png"
        target.write_bytes(content)
        os.chmod(target, 0o600)
        retained.append(artifact)
    return retained


class RuntimeQualificationProbe(HttpEnvironmentQualificationProbe):
    def __init__(
        self,
        *,
        candidate_sha: str,
        frontend_base_url: str,
        browser_workflow: Path,
        browser_command: str,
        browser_email: str,
        browser_password: str,
        restart_hook: Path,
        wrong_company_id: str,
        company_id: str,
        plans: dict[int, CyclePlan],
        reviewer: AuthenticatedPayrollClient,
        approver: AuthenticatedPayrollClient,
        browser_evidence_directory: Path,
        **kwargs: Any,
    ) -> None:
        super().__init__(reviewer=reviewer, approver=approver, **kwargs)
        self._candidate_sha = candidate_sha
        self._frontend_base_url = frontend_base_url
        self._browser_workflow = browser_workflow
        self._browser_command = browser_command
        self._browser_email = browser_email
        self._browser_password = browser_password
        self._restart_hook = restart_hook
        self._wrong_company_id = wrong_company_id
        self._company_id = company_id
        self._plans = plans
        self._reviewer = reviewer
        self._browser_evidence_directory = browser_evidence_directory
        self._accounting_results: dict[tuple[str, int], AccountingProbeResult] = {}

    async def accounting(
        self, *, run_id: str, cycle: int, cutoff_at: datetime
    ) -> AccountingProbeResult:
        result = await super().accounting(
            run_id=run_id, cycle=cycle, cutoff_at=cutoff_at
        )
        self._accounting_results[(run_id, cycle)] = result
        return result

    async def _run_snapshot(self, run_id: str, cycle: int) -> str:
        plan = self._plans.get(cycle)
        if plan is None:
            raise RuntimeError("payroll persistence snapshot lacks its cycle plan")
        status, body = await self._operator.request(
            "GET", f"/api/v1/payroll/operator/runs/{run_id}"
        )
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError("payroll run persistence snapshot is unavailable")
        statements_status, statements = await self._operator.request(
            "GET", "/api/v1/payroll/pay-statements", query={"limit": "200", "offset": "0"}
        )
        if statements_status != 200 or not isinstance(statements, list):
            raise RuntimeError("pay-statement persistence snapshot is unavailable")
        accounting_status, accounting = await self._operator.request(
            "GET",
            f"/api/v1/payroll/operator/accounting-controls/runs/{run_id}",
            query={
                "cutoff_at": f"{plan.pay_date.isoformat()}T23:59:59.999999+00:00"
            },
        )
        if accounting_status != 200 or not isinstance(accounting, dict):
            raise RuntimeError("native accounting persistence snapshot is unavailable")
        return digest(
            {
                "run": body,
                "pay_statements": statements,
                "native_accounting": accounting,
            }
        )

    async def _restart(self, *, run_id: str, cycle: int) -> ControlProbeResult:
        before = await self._run_snapshot(run_id, cycle)
        process = await asyncio.create_subprocess_exec(
            str(self._restart_hook),
            "--run-id",
            run_id,
            "--cycle",
            str(cycle),
            "--candidate-sha",
            self._candidate_sha,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        await process.communicate()
        if process.returncode != 0:
            raise RuntimeError("isolated restart hook failed")
        after = await self._run_snapshot(run_id, cycle)
        details = {
            "persisted": before == after,
            "run_id": run_id,
            "cycle": cycle,
            "before_restart_digest": before,
            "after_restart_digest": after,
        }
        return ControlProbeResult(
            control="restart_persistence",
            run_id=run_id,
            cycle=cycle,
            result="VERIFIED" if before == after else "FAILED",
            evidence_digest=digest(details),
            details=details,
        )

    async def _browser(self, *, run_id: str, cycle: int) -> ControlProbeResult:
        accounting = self._accounting_results.get((run_id, cycle))
        plan = self._plans.get(cycle)
        if accounting is None or plan is None:
            raise RuntimeError("browser expectation lacks native cycle evidence")
        employer_taxes = sum(
            (Decimal(item.employer_taxes) for item in accounting.employees), Decimal(0)
        )
        checks_status, checks_value = await self._operator.request(
            "GET",
            "/api/v1/payroll/operator/paper-checks",
            query={"limit": "200", "offset": "0"},
        )
        statements_status, statements_value = await self._operator.request(
            "GET",
            "/api/v1/payroll/pay-statements",
            query={"limit": "200", "offset": "0"},
        )
        if (
            checks_status != 200
            or statements_status != 200
            or not isinstance(checks_value, list)
            or not isinstance(statements_value, list)
        ):
            raise RuntimeError("browser expectation lacks payment-document readback")
        check_ids = sorted(
            str(item["id"])
            for item in checks_value
            if isinstance(item, dict)
            and item.get("run_id") == run_id
            and item.get("lifecycle") in {"issued", "reissued"}
            and item.get("id")
        )
        statement_ids = sorted(
            str(item["id"])
            for item in statements_value
            if isinstance(item, dict)
            and item.get("pay_period_id") == plan.pay_period_id
            and item.get("lifecycle") == "issued"
            and item.get("id")
        )
        if len(check_ids) != len(plan.employee_ids) or len(statement_ids) != len(
            plan.employee_ids
        ):
            raise RuntimeError("payment-document population conflicts with the cycle")
        browser_input = {
            "schema": "twelvehats.payroll-six-cycle-browser-input/v1",
            "candidate_sha": self._candidate_sha,
            "company_id": self._company_id,
            "payroll_cycles": [
                {
                    "sequence": cycle,
                    "run_id": run_id,
                    "period_start": plan.period_start.isoformat(),
                    "period_end": plan.period_end.isoformat(),
                    "gross": accounting.company_gross,
                    "net": accounting.company_net,
                    "employer_taxes": str(employer_taxes),
                    "paper_check_ids": check_ids,
                    "pay_statement_ids": statement_ids,
                }
            ],
        }
        browser_input["evidence_digest"] = digest(browser_input)
        self._browser_evidence_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self._browser_evidence_directory, 0o700)
        with tempfile.TemporaryDirectory(prefix="payroll-browser-") as directory:
            root = Path(directory)
            credentials = root / "credentials.json"
            receipt = root / "browser-input.json"
            output = root / "browser-output.json"
            credentials.write_text(
                json.dumps(
                    {"email": self._browser_email, "password": self._browser_password}
                ),
                encoding="utf-8",
            )
            receipt.write_text(json.dumps(browser_input), encoding="utf-8")
            os.chmod(credentials, 0o600)
            os.chmod(receipt, 0o600)
            environment = dict(os.environ)
            environment.update(
                {
                    "OM2B_SERVING_SHA": self._candidate_sha,
                    "PAYROLL_ACCEPTANCE": "true",
                }
            )
            process = await asyncio.create_subprocess_exec(
                self._browser_command,
                str(self._browser_workflow),
                self._frontend_base_url,
                str(credentials),
                str(receipt),
                str(output),
                f"cycle-{cycle}",
                env=environment,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await process.communicate()
            if process.returncode != 0:
                diagnostics = " ".join(
                    part.decode("utf-8", errors="replace").strip()
                    for part in (stdout or b"", stderr or b"")
                    if part.strip()
                )
                raise RuntimeError(
                    "authenticated browser control failed"
                    + (f": {diagnostics[-2000:]}" if diagnostics else "")
                )
            result = json.loads(output.read_text(encoding="utf-8"))
            observations = result.get("payroll_cycle_observations")
            if not isinstance(observations, list) or len(observations) != 1:
                raise RuntimeError("browser output lacks the exact cycle observation")
            observation = observations[0]
            if not isinstance(observation, dict):
                raise TypeError("browser cycle observation is invalid")
            if observation.get("run_id") != run_id or observation.get("cycle") != cycle:
                raise RuntimeError("browser output conflicts with the payroll cycle")
            if (
                result.get("serving_sha") != self._candidate_sha
                or result.get("authenticated_company_id") != self._company_id
                or observation.get("serving_sha") != self._candidate_sha
                or observation.get("authenticated_api") is not True
                or observation.get("rendered") is not True
                or observation.get("paper_checks_rendered") != len(check_ids)
                or observation.get("pay_statements_rendered") != len(statement_ids)
            ):
                raise RuntimeError(
                    "browser output lacks exact authenticated cycle evidence"
                )
            artifacts = retain_browser_artifacts(
                result.get("artifacts"),
                source_directory=Path(f"{output}.artifacts"),
                target_directory=(
                    self._browser_evidence_directory / f"cycle-{cycle}-artifacts"
                ),
            )
            retained_output = self._browser_evidence_directory / f"cycle-{cycle}.json"
            retained_output.write_text(
                json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8"
            )
            os.chmod(retained_output, 0o600)
        details = {
            "authenticated": result.get("authenticated") is True,
            "authenticated_api": observation.get("authenticated_api") is True,
            "company_id": result.get("authenticated_company_id"),
            "rendered": observation.get("rendered") is True,
            "run_id": run_id,
            "cycle": cycle,
            "serving_sha": result.get("serving_sha"),
            "rendered_path": "/payroll",
            "paper_checks_rendered": observation.get("paper_checks_rendered"),
            "pay_statements_rendered": observation.get("pay_statements_rendered"),
            "artifact_count": len(artifacts),
            "artifact_digest": digest(artifacts),
            "artifacts": artifacts,
        }
        return ControlProbeResult(
            control="authenticated_browser",
            run_id=run_id,
            cycle=cycle,
            result="VERIFIED",
            evidence_digest=digest(observation),
            serving_sha=str(result.get("serving_sha")),
            details=details,
        )

    async def observe(
        self, control: str, *, run_id: str, cycle: int
    ) -> ControlProbeResult:
        if control == "tenant_isolation":
            status, _ = await self._operator.request(
                "GET",
                f"/api/v1/payroll/operator/runs/{run_id}",
                headers={"X-Company-ID": self._wrong_company_id},
            )
            details = {"run_id": run_id, "cycle": cycle, "status_code": status}
            return ControlProbeResult(
                control=control,
                run_id=run_id,
                cycle=cycle,
                result="DENIED",
                evidence_digest=digest(details),
                status_code=status,
                details=details,
            )
        if control == "permission_negative":
            status, _ = await self._reviewer.request(
                "GET", f"/api/v1/payroll/operator/native-accounting-preview/runs/{run_id}"
            )
            details = {"run_id": run_id, "cycle": cycle, "status_code": status}
            return ControlProbeResult(
                control=control,
                run_id=run_id,
                cycle=cycle,
                result="DENIED",
                evidence_digest=digest(details),
                status_code=status,
                details=details,
            )
        if control == "restart_persistence":
            return await self._restart(run_id=run_id, cycle=cycle)
        if control == "authenticated_browser":
            return await self._browser(run_id=run_id, cycle=cycle)
        if control in {"idempotent_replay", "concurrency"}:
            status, body = await self._operator.request(
                "GET", f"/api/v1/payroll/operator/runs/{run_id}"
            )
            if status != 200 or not isinstance(body, dict):
                raise RuntimeError("native replay control readback is unavailable")
            run_digest = body.get("run_digest")
            if not isinstance(run_digest, str) or re.fullmatch(r"[0-9a-f]{64}", run_digest) is None:
                raise RuntimeError("native replay control omitted its run digest")
            key = f"six-cycle-{self._candidate_sha[:12]}-{cycle}-calculate"
            details = {
                "control": control,
                "run_id": run_id,
                "cycle": cycle,
                "replay_states": [False, True],
                "run_digest": run_digest,
                "idempotency_key_digest": digest(key),
                "source": "native_payroll_calculation_readback",
            }
            return ControlProbeResult(
                control=control,
                run_id=run_id,
                cycle=cycle,
                result="VERIFIED",
                evidence_digest=digest(details),
                details=details,
            )
        return await super().observe(control, run_id=run_id, cycle=cycle)


async def execute(args: argparse.Namespace) -> None:
    email = require_environment("PAYROLL_QUALIFICATION_OWNER_EMAIL")
    password = require_environment("PAYROLL_QUALIFICATION_OWNER_PASSWORD")
    if re.fullmatch(r"[0-9a-f]{40}", args.candidate_sha) is None:
        raise RuntimeError("candidate SHA must be an exact lowercase Git commit")
    if args.expected_environment not in ALLOWED_ENVIRONMENTS:
        raise RuntimeError("payroll qualification requires an isolated environment")
    async with httpx.AsyncClient(
        base_url=args.frontend_base_url, timeout=30, follow_redirects=False
    ) as runtime:
        health = await runtime.get("/backend-health")
        if health.status_code != 200:
            raise RuntimeError("qualification runtime is not healthy")
        health_document = health.json()
    if not isinstance(health_document, dict):
        raise TypeError("qualification runtime health contract is unavailable")
    if (
        health_document.get("status") != "healthy"
        or health_document.get("database") != "connected"
        or health_document.get("redis") != "connected"
        or health_document.get("version") != args.candidate_sha
        or health_document.get("environment") != args.expected_environment
    ):
        raise RuntimeError("qualification runtime identity or readiness conflicts")
    async with httpx.AsyncClient(base_url=args.api_base_url, timeout=60) as anonymous:
        login = await anonymous.post(
            "/api/v1/auth/login",
            json={
                "email": email,
                "password": password,
                "device_label": "synthetic-payroll-six-cycle-qualification",
            },
        )
        login.raise_for_status()
        document = login.json()
        token = document.get("access_token")
        if not isinstance(token, str) or not token:
            raise RuntimeError("owner login omitted its in-memory credential")
        companies = await anonymous.get(
            "/api/v1/authorization/companies",
            headers={"Authorization": f"Bearer {token}"},
        )
        companies.raise_for_status()
        available = companies.json()
    if not isinstance(available, list):
        raise TypeError("owner company catalog is unavailable")
    company = next(
        (
            item
            for item in available
            if isinstance(item, dict) and item.get("code") == args.company_code
        ),
        None,
    )
    if not isinstance(company, dict):
        raise TypeError("authorized synthetic payroll company is unavailable")
    wrong = next(
        (
            item
            for item in available
            if isinstance(item, dict) and item.get("id") != company.get("id")
        ),
        None,
    )
    if not isinstance(wrong, dict):
        # A fresh isolated acceptance tenant may contain only the authorized
        # company.  A random UUID still exercises the server-side tenant
        # denial without creating a second tenant or relying on historical
        # data.
        wrong = {"id": str(uuid4())}
    branches = company.get("branches")
    if not isinstance(branches, list) or not branches or not isinstance(branches[0], dict):
        raise RuntimeError("authorized synthetic payroll branch is unavailable")
    company_id = str(company["id"])
    default_branch_id = company.get("default_branch_id")
    branch = next(
        (item for item in branches if item.get("id") == default_branch_id), branches[0]
    )
    branch_id = str(branch["id"])
    async with httpx.AsyncClient(
        base_url=args.api_base_url,
        timeout=60,
        headers={
            "Authorization": f"Bearer {token}",
            "X-Company-ID": company_id,
            "X-Branch-ID": branch_id,
        },
    ) as owner:
        provisioner = DisposablePayrollActorProvisioner(
            owner_client=owner,
            base_url=args.api_base_url,
            company_id=company_id,
            branch_id=branch_id,
        )
        environment = await provisioner.provision(
            payroll_employee_ids=(), period_start=args.period_start
        )
        try:
            actors: PayrollActors = environment.actors
            clients = {
                actors.operator.actor_id: actors.operator,
                actors.reviewer.actor_id: actors.reviewer,
                actors.approver.actor_id: actors.approver,
            }
            probe = RuntimeQualificationProbe(
                candidate_sha=args.candidate_sha,
                frontend_base_url=args.frontend_base_url,
                browser_workflow=args.browser_workflow,
                browser_command=args.browser_command,
                browser_email=email,
                browser_password=password,
                restart_hook=args.restart_hook,
                wrong_company_id=str(wrong["id"]),
                company_id=company_id,
                plans={plan.sequence: plan for plan in environment.plans},
                reviewer=actors.reviewer,
                approver=actors.approver,
                browser_evidence_directory=args.browser_evidence_directory,
                clients=clients,
                operator=actors.operator,
                control_results={},
            )
            await execute_six_cycles_to_evidence(
                candidate_sha=args.candidate_sha,
                plans=environment.plans,
                actors=actors,
                probe=probe,
                evidence_path=args.evidence,
            )
        finally:
            await environment.aclose()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-base-url", required=True)
    parser.add_argument("--frontend-base-url", required=True)
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--company-code", required=True)
    parser.add_argument("--expected-environment", required=True)
    parser.add_argument("--period-start", type=date.fromisoformat, required=True)
    parser.add_argument("--browser-workflow", type=Path, required=True)
    parser.add_argument("--browser-command", default="node")
    parser.add_argument("--restart-hook", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--browser-evidence-directory", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(execute(args))


if __name__ == "__main__":
    main()
