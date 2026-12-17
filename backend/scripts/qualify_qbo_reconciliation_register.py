"""Qualify the current QBO reconciliation register without external writes.

This command is intentionally narrower than native QBO admission.  It validates
the selected bounded production packet, projects the digest-bound reconciliation
register, and emits a secret-free receipt.  It never opens a database, calls
QuickBooks, creates Accounting facts, or applies payment decisions.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from app.qbo_source.bounded_evidence import (
    BoundedEvidenceError,
    latest_bounded_evidence,
)
from app.qbo_source.errors import QboEvidenceProjectionError
from app.qbo_source.reconciliation import load_reconciliation_register

QUALIFICATION_CONTRACT = "qbo-reconciliation-register-qualification/v1"


def _mapping(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _blocked(*, state: str, root: Path, reason: str, packet: object = None) -> dict[str, object]:
    result: dict[str, object] = {
        "contract": QUALIFICATION_CONTRACT,
        "state": state,
        "evidence_root": str(root),
        "reason": reason,
        "mutation_authority": "none",
        "external_mutations": 0,
    }
    if packet is not None:
        result["source_run_id"] = packet.manifest.get("run_id")
        result["source_manifest_sha256"] = packet.manifest_sha256
    return result


def qualify(evidence_root: Path) -> dict[str, object]:
    """Return a deterministic register qualification receipt."""

    root = evidence_root.expanduser().resolve()
    try:
        packet = latest_bounded_evidence(root)
    except (BoundedEvidenceError, OSError, ValueError) as error:
        return _blocked(
            state="BLOCKED_SOURCE_INVALID",
            root=root,
            reason=str(error),
        )
    if packet is None:
        return _blocked(
            state="BLOCKED_SOURCE_UNAVAILABLE",
            root=root,
            reason="No complete bounded production QBO packet is available.",
        )
    try:
        register = load_reconciliation_register(
            root=root,
            manifest_path=packet.manifest_path,
            run_id=str(packet.manifest.get("run_id") or ""),
        )
    except (OSError, QboEvidenceProjectionError) as error:
        return _blocked(
            state="BLOCKED_REGISTER_REJECTED_CLOSED",
            root=root,
            reason=str(error),
            packet=packet,
        )
    if register is None:
        return _blocked(
            state="BLOCKED_REGISTER_UNAVAILABLE",
            root=root,
            reason="The selected bounded packet has no reconciliation-register.json.",
            packet=packet,
        )

    unlinked = _mapping(register.get("unlinked_payments"))
    historical = _mapping(register.get("historical_unlinked_payments"))
    crosswalk = register.get("payment_crosswalk")
    crosswalk_summary = None
    if isinstance(crosswalk, dict):
        crosswalk_summary = {
            "state": crosswalk.get("state"),
            "record_count": crosswalk.get("record_count"),
            "total": crosswalk.get("total"),
            "crosswalk_sha256": crosswalk.get("crosswalk_sha256"),
        }
    return {
        "contract": QUALIFICATION_CONTRACT,
        "state": (
            "PASS_REGISTER_AND_CROSSWALK_ADMITTED"
            if register.get("individual_payment_evidence") == "ADMITTED"
            else "REGISTER_ADMITTED_CROSSWALK_PENDING"
        ),
        "source_run_id": packet.manifest.get("run_id"),
        "source_manifest_sha256": packet.manifest_sha256,
        "source_cutoff": register.get("source_cutoff"),
        "fresh_record_count": register.get("fresh_record_count"),
        "historical_bounded_record_count": register.get(
            "historical_bounded_record_count"
        ),
        "unlinked_payments": {
            "count": unlinked.get("count"),
            "total": unlinked.get("total"),
        },
        "historical_unlinked_payments": {
            "count": historical.get("count"),
            "total": historical.get("total"),
        },
        "individual_payment_evidence": register.get("individual_payment_evidence"),
        "payment_crosswalk": crosswalk_summary,
        "exception_count": len(register.get("exceptions", [])),
        "mutation_authority": "none",
        "external_mutations": 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-root", type=Path, required=True)
    args = parser.parse_args()
    receipt = qualify(args.evidence_root)
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0 if str(receipt["state"]).startswith("PASS_") else 2


if __name__ == "__main__":
    raise SystemExit(main())
