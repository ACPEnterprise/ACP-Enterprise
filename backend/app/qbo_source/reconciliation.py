"""Read-only accounting reconciliation primitives and QBO register projection."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from pathlib import Path
from typing import Any

from .errors import QboEvidenceProjectionError

_SHA256 = re.compile(r"^[a-f0-9]{64}$")
_PAYMENT_CLASSIFICATIONS = {
    "MATCHED",
    "AMBIGUOUS",
    "SOURCE_ONLY",
    "DUPLICATE",
    "REFUND_REVERSAL",
    "OTHER",
}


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
    try:
        cutoff_date = date.fromisoformat(source_cutoff[:10])
    except ValueError as error:
        raise QboEvidenceProjectionError(
            "reconciliation_register_cutoff_invalid"
        ) from error
    manifest_digest = actual_manifest
    return _project_register(
        value,
        register_root=path.parent,
        evidence_root=root,
        manifest_digest=manifest_digest,
        cutoff_date=cutoff_date,
    )


def _project_register(
    value: Mapping[str, Any],
    *,
    register_root: Path,
    evidence_root: Path,
    manifest_digest: str,
    cutoff_date: date,
) -> dict[str, object]:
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
    crosswalk = _load_payment_crosswalk(
        value=value,
        register_root=register_root,
        evidence_root=evidence_root,
        manifest_digest=manifest_digest,
        expected_unlinked=unlinked,
        cutoff_date=cutoff_date,
    )
    individual_state = str(
        value.get("individual_payment_evidence") or "NOT_ADMITTED"
    )
    if individual_state == "ADMITTED" and crosswalk is None:
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_missing"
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
        "individual_payment_evidence": individual_state,
        "payment_crosswalk": crosswalk,
        "mutation_authority": "none",
    }


def _load_payment_crosswalk(
    *,
    value: Mapping[str, Any],
    register_root: Path,
    evidence_root: Path,
    manifest_digest: str,
    expected_unlinked: object,
    cutoff_date: date,
) -> dict[str, object] | None:
    """Load an accountant-provided payment crosswalk without admitting identity.

    The register opts into this contract with ``individual_payment_evidence``
    set to ``ADMITTED`` and a ``payment_crosswalk`` object.  The file is bound
    to both the selected QBO manifest and its own custody digest.  Every record
    is deliberately projected as evidence only; classification never becomes a
    payment application or native Accounting decision.
    """

    declared_state = str(value.get("individual_payment_evidence") or "NOT_ADMITTED")
    metadata = value.get("payment_crosswalk")
    if metadata is None:
        return None
    if not isinstance(metadata, Mapping):
        raise QboEvidenceProjectionError("reconciliation_register_payment_crosswalk_invalid")
    filename = metadata.get("file")
    digest = metadata.get("sha256")
    if not isinstance(filename, str) or not filename or Path(filename).is_absolute():
        raise QboEvidenceProjectionError("reconciliation_register_payment_crosswalk_path_invalid")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise QboEvidenceProjectionError("reconciliation_register_payment_crosswalk_digest_invalid")
    crosswalk_path = (register_root / filename).resolve()
    try:
        crosswalk_path.relative_to(evidence_root.resolve())
    except ValueError as error:
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_path_invalid"
        ) from error
    try:
        raw = crosswalk_path.read_bytes()
    except OSError as error:
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_unreadable"
        ) from error
    if hashlib.sha256(raw).hexdigest() != digest:
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_digest_mismatch"
        )
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_unreadable"
        ) from error
    if not isinstance(document, Mapping):
        raise QboEvidenceProjectionError("reconciliation_register_payment_crosswalk_invalid")
    if document.get("source_manifest_sha256") != manifest_digest:
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_manifest_mismatch"
        )
    records = document.get("payments")
    if not isinstance(records, list):
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_records_invalid"
        )
    declared_count = metadata.get("record_count")
    if not isinstance(declared_count, int) or declared_count != len(records):
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_count_invalid"
        )
    if declared_state == "ADMITTED":
        if not isinstance(expected_unlinked, Mapping) or expected_unlinked.get("count") != len(records):
            raise QboEvidenceProjectionError(
                "reconciliation_register_payment_crosswalk_count_mismatch"
            )
    projected: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    total = Decimal("0")
    for record in records:
        projected_record = _project_payment_crosswalk_record(
            record, cutoff_date=cutoff_date
        )
        provider_id = str(projected_record["provider_payment_id"])
        if provider_id in seen_ids:
            raise QboEvidenceProjectionError(
                "reconciliation_register_payment_crosswalk_duplicate_payment"
            )
        seen_ids.add(provider_id)
        total += Decimal(str(projected_record["amount"]["amount"]))
        projected.append(projected_record)
    if declared_state == "ADMITTED" and isinstance(expected_unlinked, Mapping):
        declared_total = _amount_decimal(expected_unlinked.get("total"))
        if declared_total is None or total != declared_total:
            raise QboEvidenceProjectionError(
                "reconciliation_register_payment_crosswalk_total_mismatch"
            )
    classifications = {
        classification: sum(
            1 for record in projected if record["classification"] == classification
        )
        for classification in sorted(_PAYMENT_CLASSIFICATIONS)
    }
    return {
        "contract_version": str(
            document.get("contract_version") or "qbo-payment-crosswalk/v1"
        ),
        "source_manifest_sha256": manifest_digest,
        "crosswalk_sha256": digest,
        "record_count": len(projected),
        "total": {"amount": f"{total:.2f}", "currency": "USD", "state": "available"},
        "classification_counts": classifications,
        "records": projected,
        "state": "ADMITTED" if declared_state == "ADMITTED" else "PRESENT_NOT_ADMITTED",
    }


def _project_payment_crosswalk_record(
    record: object, *, cutoff_date: date
) -> dict[str, object]:
    if not isinstance(record, Mapping):
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_record_invalid"
        )
    provider_id = record.get("provider_payment_id")
    transaction_date = record.get("transaction_date")
    source_version = record.get("source_version")
    custody_digest = record.get("custody_digest")
    customer_reference = record.get("customer_reference")
    classification = str(record.get("classification") or "")
    if (
        not isinstance(provider_id, str)
        or not provider_id
        or not isinstance(transaction_date, str)
        or not transaction_date
        or not isinstance(source_version, str)
        or not source_version
        or not isinstance(custody_digest, str)
        or not _SHA256.fullmatch(custody_digest)
        or (customer_reference is not None and not isinstance(customer_reference, str))
        or classification not in _PAYMENT_CLASSIFICATIONS
    ):
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_record_invalid"
        )
    try:
        # ISO date or datetime; reject ambiguous operator-entered dates.
        transaction_day = datetime.fromisoformat(
            transaction_date.replace("Z", "+00:00")
        ).date()
    except ValueError as error:
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_date_invalid"
        ) from error
    if transaction_day > cutoff_date:
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_after_cutoff"
        )
    amount = record.get("amount")
    if not isinstance(amount, Mapping):
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_amount_invalid"
        )
    raw_amount = amount.get("amount")
    currency = amount.get("currency")
    try:
        decimal_amount = Decimal(str(raw_amount)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_amount_invalid"
        ) from error
    if not decimal_amount.is_finite() or decimal_amount < 0 or currency != "USD":
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_amount_invalid"
        )
    candidates = record.get("invoice_candidate_evidence", [])
    if not isinstance(candidates, list):
        raise QboEvidenceProjectionError(
            "reconciliation_register_payment_crosswalk_invoice_evidence_invalid"
        )
    projected_candidates: list[dict[str, str | None]] = []
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            raise QboEvidenceProjectionError(
                "reconciliation_register_payment_crosswalk_invoice_evidence_invalid"
            )
        invoice_id = candidate.get("provider_invoice_id")
        reason = candidate.get("reason")
        if not isinstance(invoice_id, str) or not invoice_id or not isinstance(reason, str) or not reason:
            raise QboEvidenceProjectionError(
                "reconciliation_register_payment_crosswalk_invoice_evidence_invalid"
            )
        projected_candidates.append({"provider_invoice_id": invoice_id, "reason": reason})
    return {
        "provider_payment_id": provider_id,
        "amount": {"amount": f"{decimal_amount:.2f}", "currency": "USD", "state": "available"},
        "transaction_date": transaction_date,
        "customer_reference": customer_reference,
        "invoice_candidate_evidence": projected_candidates,
        "source_version": source_version,
        "custody_digest": custody_digest,
        "classification": classification,
    }


def _amount_decimal(value: object) -> Decimal | None:
    if not isinstance(value, Mapping) or value.get("currency") != "USD":
        return None
    try:
        return Decimal(str(value.get("amount"))).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return None
