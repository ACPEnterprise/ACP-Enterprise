"""Read-only accounting reconciliation primitives and QBO register projection."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from .errors import QboEvidenceProjectionError


class ControlKind(str, Enum):
    TRIAL_BALANCE = "trial_balance"
    ACCOUNT_LIST = "account_list"
    AR_AGING_DETAIL = "ar_aging_detail"
    CUSTOMER_BALANCE_DETAIL = "customer_balance_detail"
    OPEN_INVOICES = "open_invoices"
    AP_AGING_DETAIL = "ap_aging_detail"
    VENDOR_BALANCE_DETAIL = "vendor_balance_detail"
    UNPAID_BILLS = "unpaid_bills"
    PROFIT_AND_LOSS = "profit_and_loss"
    BALANCE_SHEET = "balance_sheet"


class ReconciliationState(str, Enum):
    MATCHED = "matched"
    EXCEPTION = "exception"
    MISSING_SOURCE_EVIDENCE = "missing_source_evidence"
    MISSING_CONTROL_EVIDENCE = "missing_control_evidence"


@dataclass(frozen=True)
class ReconciliationResult:
    control_kind: ControlKind
    key: str
    source_amount: Decimal | None
    control_amount: Decimal | None
    variance: Decimal | None
    state: ReconciliationState
    source_evidence_ids: tuple[str, ...]
    control_evidence_sha256: str | None


def reconcile_amount(
    *,
    control_kind: ControlKind,
    key: str,
    source_amount: Decimal | None,
    control_amount: Decimal | None,
    source_evidence_ids: tuple[str, ...],
    control_evidence_sha256: str | None,
) -> ReconciliationResult:
    if source_amount is None:
        state = ReconciliationState.MISSING_SOURCE_EVIDENCE
        variance = None
    elif control_amount is None:
        state = ReconciliationState.MISSING_CONTROL_EVIDENCE
        variance = None
    else:
        variance = source_amount - control_amount
        state = (
            ReconciliationState.MATCHED
            if variance == Decimal(0)
            else ReconciliationState.EXCEPTION
        )
    return ReconciliationResult(
        control_kind=control_kind,
        key=key,
        source_amount=source_amount,
        control_amount=control_amount,
        variance=variance,
        state=state,
        source_evidence_ids=source_evidence_ids,
        control_evidence_sha256=control_evidence_sha256,
    )


def load_reconciliation_register(
    *, root: Path, manifest_path: Path, run_id: str | None
) -> dict[str, object] | None:
    """Load the optional current-population register with digest binding."""

    candidates = [root / "reconciliation-register.json"]
    if run_id:
        candidates.append(root / "runs" / run_id / "reconciliation-register.json")
    path = next((candidate for candidate in candidates if candidate.is_file()), None)
    if path is None:
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QboEvidenceProjectionError("reconciliation_register_unreadable") from error
    if not isinstance(value, Mapping):
        raise QboEvidenceProjectionError("reconciliation_register_invalid")
    actual_manifest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    if value.get("source_manifest_sha256") != actual_manifest:
        raise QboEvidenceProjectionError("reconciliation_register_manifest_mismatch")
    source_cutoff = value.get("source_cutoff")
    if not isinstance(source_cutoff, str) or not source_cutoff:
        raise QboEvidenceProjectionError("reconciliation_register_cutoff_missing")
    return _project_register(value)


def _project_register(value: Mapping[str, Any]) -> dict[str, object]:
    def integer(key: str) -> int:
        raw = value.get(key)
        if not isinstance(raw, int) or raw < 0:
            raise QboEvidenceProjectionError(f"reconciliation_register_{key}_invalid")
        return raw

    def amount(value_: object) -> dict[str, object]:
        if not isinstance(value_, Mapping):
            raise QboEvidenceProjectionError("reconciliation_register_amount_invalid")
        raw = value_.get("amount")
        currency = value_.get("currency")
        if not isinstance(raw, str) or not isinstance(currency, str) or not currency:
            raise QboEvidenceProjectionError("reconciliation_register_amount_invalid")
        return {"amount": raw, "currency": currency, "state": "available"}

    unlinked = value.get("unlinked_payments")
    historical = value.get("historical_unlinked_payments")
    if not isinstance(unlinked, Mapping) or not isinstance(historical, Mapping):
        raise QboEvidenceProjectionError("reconciliation_register_payment_controls_missing")
    population_delta = value.get("population_delta", {})
    if not isinstance(population_delta, Mapping):
        raise QboEvidenceProjectionError("reconciliation_register_population_delta_invalid")
    exceptions = value.get("exceptions", [])
    if not isinstance(exceptions, list):
        raise QboEvidenceProjectionError("reconciliation_register_exceptions_invalid")
    projected_exceptions: list[dict[str, object]] = []
    for item in exceptions:
        if not isinstance(item, Mapping) or not isinstance(item.get("id"), str):
            raise QboEvidenceProjectionError("reconciliation_register_exception_invalid")
        projected_exceptions.append(
            {
                "id": item["id"],
                "classification": str(item.get("classification") or "UNRESOLVED"),
                "state": str(item.get("state") or "REVIEW_REQUIRED"),
                "description": str(item.get("description") or "Source discrepancy requires review."),
                "recommended_resolution": str(item.get("recommended_resolution") or "Accountant review required."),
                "requires_human_judgment": bool(item.get("requires_human_judgment", True)),
                "evidence": [str(entry) for entry in item.get("evidence", []) if isinstance(entry, str)],
            }
        )
    return {
        "contract_version": str(value.get("contract_version") or "qbo-reconciliation-register/v1"),
        "state": str(value.get("state") or "UNRESOLVED_SOURCE_CROSSWALK"),
        "source_manifest_sha256": str(value["source_manifest_sha256"]),
        "source_cutoff": str(value["source_cutoff"]),
        "fresh_record_count": integer("fresh_record_count"),
        "historical_bounded_record_count": integer("historical_bounded_record_count"),
        "historical_archive_record_count": integer("historical_archive_record_count"),
        "population_delta": {str(key): int(number) for key, number in population_delta.items()},
        "unlinked_payments": {
            "count": int(unlinked.get("count") or 0),
            "total": amount(unlinked.get("total")),
        },
        "historical_unlinked_payments": {
            "count": int(historical.get("count") or 0),
            "total": amount(historical.get("total")),
        },
        "ar_bridge": dict(value.get("ar_bridge") or {}),
        "exceptions": projected_exceptions,
        "individual_payment_evidence": str(value.get("individual_payment_evidence") or "NOT_ADMITTED"),
        "mutation_authority": "none",
    }
