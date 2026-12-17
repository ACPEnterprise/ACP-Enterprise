"""Read-only HCP/QBO financial reconciliation evidence for All County."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from app.operational_migration.hcp_current_provider_qualification import (
    qualify_current_provider_package,
)

CONTRACT: Final = "all-county-hcp-qbo-financial-reconciliation/v1"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _money(cents: int) -> str:
    return str((Decimal(cents) / Decimal(100)).quantize(Decimal("0.01")))


def _invoice_rows(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted((root / "raw" / "invoices").glob("*.json")):
        value = json.loads(path.read_bytes())
        page = value.get("invoices") if isinstance(value, dict) else None
        if not isinstance(page, list) or any(not isinstance(row, dict) for row in page):
            raise ValueError("invalid_invoices_page")
        rows.extend(page)
    if not rows:
        raise ValueError("missing_invoices_evidence")
    return rows


def _register_discrepancy(
    discrepancies: list[dict[str, Any]], identifier: str
) -> dict[str, Any] | None:
    for item in discrepancies:
        if isinstance(item, dict) and item.get("id") == identifier:
            return item
    return None


def build_reconciliation(
    *,
    hcp_package_root: Path,
    qbo_register_path: Path,
    expected_company_id: str | None = None,
) -> dict[str, object]:
    """Build a digest-bound, non-mutating HCP/QBO reconciliation receipt."""

    hcp = qualify_current_provider_package(
        hcp_package_root, expected_company_id=expected_company_id
    )
    result: dict[str, object] = {
        "contract": CONTRACT,
        "state": "BLOCKED_HCP_SOURCE",
        "hcp_qualification": {
            "state": hcp.get("state"),
            "manifest_sha256": hcp.get("manifest_sha256"),
            "errors": hcp.get("errors", ()),
            "limitations": hcp.get("limitations", ()),
        },
        "mutation_authority": "none",
        "external_mutations": 0,
    }
    if not str(hcp.get("state", "")).startswith("PASS_"):
        return result

    try:
        register_bytes = qbo_register_path.expanduser().resolve().read_bytes()
        register = json.loads(register_bytes)
        if not isinstance(register, dict):
            raise ValueError("qbo_register_not_object")
        if register.get("schema_version") != "twelvehats-qbo-reconciliation-register/v1":
            raise ValueError("unsupported_qbo_reconciliation_register")
        current = register.get("current_acquisition")
        if not isinstance(current, dict):
            raise ValueError("qbo_current_acquisition_missing")
        payment = current.get("payment")
        invoice = current.get("invoice")
        counts = current.get("counts")
        if not all(isinstance(value, dict) for value in (payment, invoice, counts)):
            raise ValueError("qbo_register_controls_missing")

        hcp_rows = _invoice_rows(hcp_package_root.expanduser().resolve())
        statuses = Counter(str(row.get("status") or "UNKNOWN") for row in hcp_rows)
        imported_qbo_payments = sum(
            1
            for row in hcp_rows
            for item in row.get("payments", [])
            if isinstance(item, dict)
            and item.get("payment_method") == "imported_from_quickbooks"
        )
        refund_count = sum(
            len(row.get("refunds", []))
            for row in hcp_rows
            if isinstance(row.get("refunds"), list)
        )
        refunds_missing_provider_identity = sum(
            1
            for row in hcp_rows
            for item in row.get("refunds", [])
            if isinstance(item, dict) and not item.get("id")
        )
        hcp_amount_cents = sum(int(row["amount"]) for row in hcp_rows)
        hcp_due_amount_cents = sum(int(row["due_amount"]) for row in hcp_rows)
        qbo_payment_count = int(counts["payment"])
        qbo_invoice_count = int(counts["invoice"])
        discrepancies = register.get("discrepancies")
        if not isinstance(discrepancies, list):
            raise ValueError("qbo_register_discrepancies_missing")
        ar_discrepancy = _register_discrepancy(discrepancies, "D-002")
        unapplied_discrepancy = _register_discrepancy(discrepancies, "D-003")
        if ar_discrepancy is None or unapplied_discrepancy is None:
            raise ValueError("qbo_ar_discrepancies_missing")

        comparisons = [
            {
                "id": "HCP-QBO-001",
                "classification": "EXACT_ID_CROSSWALK_REQUIRED",
                "hcp_imported_qbo_payment_count": imported_qbo_payments,
                "qbo_payment_record_count": qbo_payment_count,
                "count_difference": imported_qbo_payments - qbo_payment_count,
                "resolution": (
                    "Obtain and reconcile provider payment IDs at the same cutoff; "
                    "do not aggregate HCP imported markers into QBO payments."
                ),
            },
            {
                "id": "HCP-QBO-002",
                "classification": "SOURCE_IDENTITY_EXCEPTION",
                "hcp_refund_count": refund_count,
                "hcp_refunds_missing_provider_identity": refunds_missing_provider_identity,
                "resolution": (
                    "Retain refunds outside aggregation until HCP supplies an exact "
                    "refund identity or an accountant approves a source disposition."
                ),
            },
            {
                "id": "HCP-QBO-003",
                "classification": "QBO_AR_CONTROL_BRIDGE_REQUIRED",
                "qbo_invoice_open_balance": ar_discrepancy.get("invoice_open_balance"),
                "qbo_balance_sheet_accounts_receivable": ar_discrepancy.get(
                    "balance_sheet_accounts_receivable"
                ),
                "difference": ar_discrepancy.get("dollar_difference"),
                "resolution": ar_discrepancy.get("next_action"),
            },
            {
                "id": "HCP-QBO-004",
                "classification": "QBO_UNAPPLIED_PAYMENT_REVIEW",
                "qbo_unlinked_payment_count": unapplied_discrepancy.get("count"),
                "qbo_unlinked_payment_total": unapplied_discrepancy.get("total"),
                "qbo_provider_unapplied_amount": unapplied_discrepancy.get(
                    "provider_unapplied_amount"
                ),
                "provider_unapplied_minus_unlinked": str(
                    Decimal(str(unapplied_discrepancy["provider_unapplied_amount"]))
                    - Decimal(str(unapplied_discrepancy["total"]))
                ),
                "resolution": unapplied_discrepancy.get("next_action"),
            },
        ]
        result.update(
            {
                "state": "PASS_WITH_DISCLOSED_EXCEPTIONS",
                "hcp_manifest_sha256": hcp.get("manifest_sha256"),
                "qbo_register_sha256": hashlib.sha256(register_bytes).hexdigest(),
                "qbo_cutoff": current.get("cutoff"),
                "hcp_counts": {
                    "invoice_count": len(hcp_rows),
                    "invoice_statuses": dict(sorted(statuses.items())),
                    "amount_total": _money(hcp_amount_cents),
                    "due_amount_total": _money(hcp_due_amount_cents),
                    "imported_qbo_payment_count": imported_qbo_payments,
                    "refund_count": refund_count,
                    "refunds_missing_provider_identity": refunds_missing_provider_identity,
                },
                "qbo_counts": {
                    "invoice_count": qbo_invoice_count,
                    "payment_count": qbo_payment_count,
                    "payment_total": payment.get("total_amount"),
                    "unapplied_amount": payment.get("unapplied_amount"),
                    "unlinked_payment_count": payment.get("without_links"),
                    "unlinked_payment_total": payment.get("without_links_total"),
                    "invoice_open_balance": invoice.get("open_balance"),
                },
                "comparability": {
                    "same_cutoff_proven": False,
                    "hcp_snapshot_cutoff": None,
                    "qbo_cutoff": current.get("cutoff"),
                    "reason": (
                        "The HCP current-source manifest has no source cutoff; HCP and "
                        "QBO aggregate counts are not treated as row matches."
                    ),
                },
                "exceptions": comparisons,
                "accepted_as_acp_accounting": False,
                "mutation_authority": "none",
                "external_mutations": 0,
            }
        )
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
        result["state"] = "BLOCKED_QBO_REGISTER"
        result["reason"] = str(error)
        return result

    digest_payload = {key: value for key, value in result.items() if key != "digest"}
    result["digest"] = hashlib.sha256(_canonical(digest_payload).encode()).hexdigest()
    return result
