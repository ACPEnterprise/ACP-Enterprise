"""Qualify protected QBO evidence for read-only Intelligence admission.

This command is a fail-closed handoff gate for Master/Reviewer.  It validates
the existing QBO qualification, then requires the exact expected manifest and
exception-register digests and measured payment controls.  It never opens a
database, calls QuickBooks, writes the evidence root, or performs admission.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from .qualify_qbo_reconciliation_register import qualify as qualify_qbo

QUALIFICATION_CONTRACT = "intelligence-protected-runtime-admission/v1"


def _blocked(*, root: Path, reason: str, qbo: dict[str, object]) -> dict[str, object]:
    return {
        "contract": QUALIFICATION_CONTRACT,
        "state": "BLOCKED_EXPECTED_EVIDENCE_MISMATCH",
        "evidence_root": str(root),
        "reason": reason,
        "qbo_qualification": qbo,
        "mutation_authority": "none",
        "external_mutations": 0,
    }


def _register_path(root: Path, source_run_id: object) -> Path | None:
    candidates = [root / "reconciliation-register.json"]
    if isinstance(source_run_id, str) and source_run_id:
        candidates.append(root / "runs" / source_run_id / "reconciliation-register.json")
    return next((path for path in candidates if path.is_file()), None)


def qualify(
    evidence_root: Path,
    *,
    expected_source_manifest_sha256: str,
    expected_register_sha256: str,
    expected_cutoff: str = "2026-11-19",
    expected_unlinked_count: int = 77,
    expected_unlinked_total: str = "108114.91",
    expected_historical_unlinked_count: int = 73,
    expected_historical_unlinked_total: str = "85414.91",
) -> dict[str, object]:
    root = evidence_root.expanduser().resolve()
    qbo = qualify_qbo(root)
    if str(qbo.get("state")) not in {
        "PASS_REGISTER_AND_CROSSWALK_ADMITTED",
        "REGISTER_ADMITTED_CROSSWALK_PENDING",
    }:
        return _blocked(root=root, reason="QBO register qualification did not pass.", qbo=qbo)

    source_manifest = str(qbo.get("source_manifest_sha256") or "")
    register_path = _register_path(root, qbo.get("source_run_id"))
    if register_path is None:
        return _blocked(root=root, reason="Qualified register file could not be located.", qbo=qbo)
    register_digest = hashlib.sha256(register_path.read_bytes()).hexdigest()
    unlinked = qbo.get("unlinked_payments")
    historical = qbo.get("historical_unlinked_payments")
    unlinked = unlinked if isinstance(unlinked, dict) else {}
    historical = historical if isinstance(historical, dict) else {}
    unlinked_total = unlinked.get("total")
    historical_total = historical.get("total")
    unlinked_total = unlinked_total if isinstance(unlinked_total, dict) else {}
    historical_total = historical_total if isinstance(historical_total, dict) else {}
    checks = {
        "source_manifest_sha256": source_manifest == expected_source_manifest_sha256,
        "exception_register_sha256": register_digest == expected_register_sha256,
        "source_cutoff": qbo.get("source_cutoff") == expected_cutoff,
        "unlinked_payment_count": unlinked.get("count") == expected_unlinked_count,
        "unlinked_payment_total": unlinked_total.get("amount") == expected_unlinked_total,
        "historical_unlinked_payment_count": historical.get("count")
        == expected_historical_unlinked_count,
        "historical_unlinked_payment_total": historical_total.get("amount")
        == expected_historical_unlinked_total,
    }
    if not all(checks.values()):
        return _blocked(
            root=root,
            reason="One or more expected protected-evidence controls did not match.",
            qbo={**qbo, "checks": checks, "exception_register_sha256": register_digest},
        )
    return {
        "contract": QUALIFICATION_CONTRACT,
        "state": "PASS_PROTECTED_QBO_INTELLIGENCE_ADMISSION",
        "evidence_root": str(root),
        "source_run_id": qbo.get("source_run_id"),
        "source_manifest_sha256": source_manifest,
        "exception_register_sha256": register_digest,
        "source_cutoff": qbo.get("source_cutoff"),
        "unlinked_payments": qbo.get("unlinked_payments"),
        "historical_unlinked_payments": qbo.get("historical_unlinked_payments"),
        "checks": checks,
        "mutation_authority": "none",
        "external_mutations": 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--expected-source-manifest-sha256", required=True)
    parser.add_argument("--expected-register-sha256", required=True)
    parser.add_argument("--expected-cutoff", default="2026-11-19")
    parser.add_argument("--expected-unlinked-count", type=int, default=77)
    parser.add_argument("--expected-unlinked-total", default="108114.91")
    parser.add_argument("--expected-historical-unlinked-count", type=int, default=73)
    parser.add_argument("--expected-historical-unlinked-total", default="85414.91")
    args = parser.parse_args()
    receipt = qualify(
        args.evidence_root,
        expected_source_manifest_sha256=args.expected_source_manifest_sha256,
        expected_register_sha256=args.expected_register_sha256,
        expected_cutoff=args.expected_cutoff,
        expected_unlinked_count=args.expected_unlinked_count,
        expected_unlinked_total=args.expected_unlinked_total,
        expected_historical_unlinked_count=args.expected_historical_unlinked_count,
        expected_historical_unlinked_total=args.expected_historical_unlinked_total,
    )
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0 if receipt["state"] == "PASS_PROTECTED_QBO_INTELLIGENCE_ADMISSION" else 2


if __name__ == "__main__":
    raise SystemExit(main())
