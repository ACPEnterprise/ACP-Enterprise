#!/usr/bin/env python3
"""Project secret-free six-cycle evidence into rendered-browser expectations."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def project(payload: dict[str, Any], *, expected_sha: str) -> dict[str, Any]:
    if payload.get("schema") != "twelvehats.payroll-six-cycle-evidence/v1":
        raise ValueError("unsupported six-cycle evidence schema")
    if not SHA_RE.fullmatch(expected_sha) or payload.get("candidate_sha") != expected_sha:
        raise ValueError("six-cycle candidate SHA conflicts")
    cycles = payload.get("cycles")
    if not isinstance(cycles, list) or [item.get("sequence") for item in cycles] != list(range(1, 7)):
        raise ValueError("exactly six ordered cycles are required")
    result: list[dict[str, Any]] = []
    for cycle in cycles:
        period = cycle.get("pay_period")
        reconciliation = cycle.get("reconciliation")
        if not isinstance(period, dict) or not isinstance(reconciliation, dict):
            raise ValueError("cycle period or reconciliation is unavailable")
        row = {
            "sequence": cycle["sequence"],
            "run_id": cycle.get("run_id"),
            "period_start": period.get("start"),
            "period_end": period.get("end"),
            "gross": reconciliation.get("company_gross"),
            "net": reconciliation.get("company_net"),
            "employer_taxes": reconciliation.get("employer_taxes"),
        }
        if any(value is None or value == "" for value in row.values()):
            raise ValueError(f"cycle {cycle['sequence']} browser expectation is incomplete")
        result.append(row)
    projection = {
        "schema": "twelvehats.payroll-six-cycle-browser-input/v1",
        "candidate_sha": expected_sha,
        "payroll_cycles": result,
    }
    projection["evidence_digest"] = hashlib.sha256(
        json.dumps(projection, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return projection


def write_private(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.close(descriptor)
        except OSError:
            pass
        Path(temporary).unlink(missing_ok=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    payload = json.loads(args.evidence.read_text(encoding="utf-8"))
    write_private(args.output, project(payload, expected_sha=args.expected_sha))


if __name__ == "__main__":
    main()
