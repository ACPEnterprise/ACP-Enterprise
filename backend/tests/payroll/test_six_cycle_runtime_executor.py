from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from app.payroll.six_cycle_execution import CyclePlan
from scripts.execute_six_cycle_payroll_qualification import (
    RuntimeQualificationProbe,
    retain_browser_artifacts,
)


class SnapshotClient:
    actor_id = str(uuid4())

    def __init__(self) -> None:
        self.accounting_gross = "100.00"

    async def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
        query: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> tuple[int, object]:
        del method, json_body, headers
        if path.endswith("/pay-statements"):
            return 200, [{"id": "statement-1", "digest": "a" * 64}]
        if "native-accounting-preview" in path:
            assert query and query["cutoff_at"].endswith("+00:00")
            return 200, {"status": "MATCHED", "gross": self.accounting_gross}
        return 200, {"id": "run-1", "lifecycle": "closed"}


def test_retains_digest_verified_private_browser_artifacts(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    content = b"synthetic-browser-image"
    (source / "cycle-1-payroll.png").write_bytes(content)
    target = tmp_path / "retained"
    artifacts = [
        {
            "name": "cycle-1-payroll",
            "sha256": hashlib.sha256(content).hexdigest(),
            "bytes": len(content),
        }
    ]

    assert retain_browser_artifacts(
        artifacts, source_directory=source, target_directory=target
    ) == artifacts
    assert (target / "cycle-1-payroll.png").read_bytes() == content
    assert os.stat(target).st_mode & 0o777 == 0o700
    assert os.stat(target / "cycle-1-payroll.png").st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "artifacts",
    [
        [],
        [{"name": "../escape", "sha256": "a" * 64}],
        [{"name": "cycle-1-payroll", "sha256": "a" * 64}],
    ],
)
def test_rejects_missing_unsafe_or_tampered_browser_artifacts(
    tmp_path: Path, artifacts: list[dict[str, object]]
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "cycle-1-payroll.png").write_bytes(b"different")

    with pytest.raises((RuntimeError, FileNotFoundError)):
        retain_browser_artifacts(
            artifacts,
            source_directory=source,
            target_directory=tmp_path / "retained",
        )


@pytest.mark.asyncio
async def test_restart_snapshot_binds_native_accounting_ytd_readback(
    tmp_path: Path,
) -> None:
    client = SnapshotClient()
    plan = CyclePlan(
        sequence=1,
        pay_period_id=str(uuid4()),
        period_start=date(2026, 10, 5),
        period_end=date(2026, 10, 11),
        pay_date=date(2026, 10, 14),
        employee_ids=(str(uuid4()),),
    )
    probe = RuntimeQualificationProbe(
        candidate_sha="a" * 40,
        frontend_base_url="http://127.0.0.1:1",
        browser_workflow=tmp_path / "browser.mjs",
        browser_command="node",
        browser_email="synthetic@example.invalid",
        browser_password="in-memory-only",
        restart_hook=tmp_path / "restart",
        wrong_company_id=str(uuid4()),
        company_id=str(uuid4()),
        plans={1: plan},
        reviewer=client,
        browser_evidence_directory=tmp_path / "evidence",
        clients={client.actor_id: client},
        operator=client,
        control_results={},
    )

    first = await probe._run_snapshot("run-1", 1)
    client.accounting_gross = "101.00"
    second = await probe._run_snapshot("run-1", 1)

    assert first != second
