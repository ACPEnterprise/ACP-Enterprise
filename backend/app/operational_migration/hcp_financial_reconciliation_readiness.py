"""Read-only HCP/QBO financial reconciliation and acceptance evidence.

The analyzer deliberately keeps provider evidence in separate authority lanes.
It does not match on names, dates, or amounts and never treats source evidence
as an ACP Accounting posting.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from app.operational_migration.hcp_customer_source_history import (
    HcpCustomerSourceHistoryError,
    _validate_source_page_integrity,
)
from app.qbo_source.accounting_evidence_projection import QboEvidenceProjectionError
from app.qbo_source.source_report import project_profit_and_loss

CONTRACT: Final = "hcp-qbo-financial-reconciliation-readiness/v2"
JOURNEY_COUNT: Final = 50
MAY_CONTROL_ID: Final = "qbo-may-2026-profit-loss-cash-v1"
EXPECTED_COMPANY_NAME: Final = "All County Plumbing and Leak"


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _collection(root: Path, name: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in sorted((root / "raw" / name).glob("page-*.json")):
        page = json.loads(path.read_bytes())
        records.extend(page[name])
    return records


def _verified_json(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    value = json.loads(raw)
    return value, hashlib.sha256(raw).hexdigest()


def _finite_decimal(value: object, *, field: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except Exception as error:
        raise ValueError(f"{field} must be a finite decimal") from error
    if not result.is_finite():
        raise ValueError(f"{field} must be a finite decimal")
    return result


def _cent_decimal(value: object, *, field: str) -> Decimal:
    result = _finite_decimal(value, field=field)
    if result != result.quantize(Decimal("0.01")):
        raise ValueError(f"{field} must use exact cents")
    return result


def _aware_time(value: object, *, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} is invalid")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field} is invalid") from error
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError(f"{field} is invalid")
    return result


def _source_cents(value: object) -> int:
    amount = _finite_decimal(value or 0, field="HCP invoice due amount")
    if amount != amount.to_integral_value():
        raise ValueError("HCP invoice due amount must be integral source cents")
    return int(amount)


@dataclass(frozen=True)
class FinancialReconciliationReadiness:
    contract: str
    source_manifest_sha256: str
    ar_control_sha256: str
    ar_readiness: dict[str, object]
    may_report_evidence: dict[str, object]
    journey_counts: dict[str, int]
    journeys: tuple[dict[str, object], ...]
    accountant_exceptions: dict[str, object]
    authority: dict[str, object]
    digest: str

    def verify(self) -> None:
        payload = asdict(self)
        expected = payload.pop("digest")
        if self.contract != CONTRACT or expected != _digest(payload):
            raise ValueError("financial reconciliation readiness digest mismatch")


def build_financial_reconciliation_readiness(
    *,
    source_root: Path,
    qbo_controls_root: Path,
) -> FinancialReconciliationReadiness:
    """Build deterministic, non-mutating financial readiness evidence."""

    manifest_path = source_root / "acquisition-package-manifest.json"
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    if manifest.get("contract") != "hcp-source-4-acquisition-package/v1":
        raise ValueError("unsupported HCP source package")
    if manifest.get("request_methods") != ["GET"]:
        raise ValueError("HCP source package is not read-only")
    try:
        _validate_source_page_integrity(source_root, require_seal=True)
    except HcpCustomerSourceHistoryError as error:
        raise ValueError(f"HCP source page evidence is invalid: {error}") from error

    customers = _collection(source_root, "customers")
    jobs = _collection(source_root, "jobs")
    estimates = _collection(source_root, "estimates")
    invoices = _collection(source_root, "invoices")
    customer_ids = {str(item["id"]) for item in customers}
    jobs_by_id = {str(item["id"]): item for item in jobs}
    estimate_ids = [str(item["id"]) for item in estimates]
    invoice_ids = [str(item["id"]) for item in invoices]
    if (
        len(customer_ids) != len(customers)
        or len(jobs_by_id) != len(jobs)
        or len(set(estimate_ids)) != len(estimate_ids)
        or len(set(invoice_ids)) != len(invoice_ids)
    ):
        raise ValueError("duplicate HCP source identity")

    estimates_by_customer: defaultdict[str, list[str]] = defaultdict(list)
    estimate_by_option: dict[str, tuple[str, str]] = {}
    for estimate in estimates:
        customer_id = str((estimate.get("customer") or {}).get("id") or "")
        if customer_id:
            estimates_by_customer[customer_id].append(str(estimate["id"]))
        for option in estimate.get("options") or []:
            option_id = str(option.get("id") or "") if isinstance(option, dict) else ""
            if not option_id:
                continue
            if option_id in estimate_by_option:
                raise ValueError("duplicate HCP Estimate option identity")
            estimate_by_option[option_id] = (str(estimate["id"]), customer_id)

    linked_estimates_by_job: defaultdict[str, set[str]] = defaultdict(set)
    for job_id, job in jobs_by_id.items():
        customer_id = str((job.get("customer") or {}).get("id") or "")
        option_ids = list(job.get("original_estimate_uuids") or [])
        if not option_ids and job.get("original_estimate_id"):
            option_ids = [job["original_estimate_id"]]
        for option_id in option_ids:
            resolved = estimate_by_option.get(str(option_id))
            if resolved is not None and resolved[1] == customer_id:
                linked_estimates_by_job[job_id].add(resolved[0])

    invoices_by_customer: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    missing_parent_invoice_ids: list[str] = []
    qbo_overlap_payment_ids: list[str] = []
    missing_refund_provider_identity: list[dict[str, str]] = []
    payment_parent_by_id: dict[str, str] = {}
    hcp_open_balance_cents = 0
    for invoice in invoices:
        job = jobs_by_id.get(str(invoice.get("job_id") or ""))
        if job is None:
            missing_parent_invoice_ids.append(str(invoice["id"]))
        else:
            customer_id = str((job.get("customer") or {}).get("id") or "")
            if customer_id in customer_ids:
                invoices_by_customer[customer_id].append(invoice)
        if invoice.get("status") == "open":
            hcp_open_balance_cents += _source_cents(invoice.get("due_amount"))
        for payment in invoice.get("payments", []):
            payment_id = payment.get("id")
            if not isinstance(payment_id, str) or not payment_id:
                raise ValueError("HCP Payment identity is missing")
            if payment_id in payment_parent_by_id:
                raise ValueError("duplicate HCP Payment identity")
            payment_parent_by_id[payment_id] = str(invoice["id"])
            if payment.get("payment_method") == "imported_from_quickbooks":
                qbo_overlap_payment_ids.append(payment_id)
        for ordinal, refund in enumerate(invoice.get("refunds", []), start=1):
            if not refund.get("id"):
                missing_refund_provider_identity.append(
                    {"invoice_source_id": str(invoice["id"]), "ordinal": str(ordinal)}
                )

    journeys = _journeys(
        customer_ids=customer_ids,
        estimates_by_customer=estimates_by_customer,
        invoices_by_customer=invoices_by_customer,
        linked_estimates_by_job=linked_estimates_by_job,
    )
    journey_counts = dict(
        sorted(Counter(str(item["classification"]) for item in journeys).items())
    )

    ar_path = qbo_controls_root / "qbo-cutoff-ar-aging-control-2026-08-31-v1.json"
    ar_control, ar_sha256 = _verified_json(ar_path)
    if ar_control.get("schema_version") != "qbo-ar-aging-control-analysis/v1":
        raise ValueError("unsupported QBO A/R control")
    expected_ar_digest = ar_control.get("evidence_digest")
    digest_payload = dict(ar_control)
    digest_payload.pop("evidence_digest", None)
    if expected_ar_digest != _digest(digest_payload):
        raise ValueError("QBO A/R control semantic digest mismatch")
    if ar_control.get("cutoff") != "2026-08-31":
        raise ValueError("QBO A/R cutoff is invalid")
    if ar_control.get("post_cutoff_rows") != 0:
        raise ValueError("QBO A/R control contains post-cutoff rows")

    type_balances = ar_control.get("type_open_balances") or {}
    required_types = {
        "Invoice",
        "Payment",
        "Deposit",
    }
    if not isinstance(type_balances, dict) or set(type_balances) != required_types:
        raise ValueError("QBO A/R type balances are incomplete")
    invoice_amount = _cent_decimal(
        type_balances["Invoice"], field="QBO Invoice open balance"
    )
    payment_amount = _cent_decimal(
        type_balances["Payment"], field="QBO Payment open balance"
    )
    deposit_amount = _cent_decimal(
        type_balances["Deposit"], field="QBO Deposit open balance"
    )
    report_amount = _cent_decimal(
        ar_control.get("open_balance"), field="QBO report open balance"
    )
    if invoice_amount + payment_amount + deposit_amount != report_amount:
        raise ValueError("QBO A/R component balances do not tie to report open balance")
    invoice_open = str(invoice_amount)
    payment_open = str(payment_amount)
    deposit_open = str(deposit_amount)
    report_open = str(report_amount)
    current_amount = _cent_decimal(
        ar_control.get("observed_current_balance"),
        field="QBO observed current balance",
    )
    variance_amount = _cent_decimal(
        ar_control.get("cutoff_to_current_variance"),
        field="QBO cutoff-to-current variance",
    )
    if report_amount - current_amount != variance_amount:
        raise ValueError("QBO cutoff-to-current variance does not tie")
    ar_readiness: dict[str, object] = {
        "gross_open_ready": True,
        "gross_open_qbo_invoice_balance": invoice_open,
        "gross_open_hcp_assertion_balance": str(
            (Decimal(hcp_open_balance_cents) / Decimal(100)).quantize(Decimal("0.01"))
        ),
        "credits_ready": False,
        "unapplied_ready": False,
        "net_ar_ready": False,
        "reconciliation_required": True,
        "qbo_payment_open_evidence": payment_open,
        "qbo_deposit_open_evidence": deposit_open,
        "qbo_report_net_open_balance": report_open,
        "reason": (
            "QBO aging supplies exact gross and negative source rows, but payment/"
            "deposit application and ledger-tie authority remain unresolved"
        ),
    }

    may_report_evidence = _may_evidence(qbo_controls_root)
    accountant_exceptions: dict[str, object] = {
        "hcp_invoices_missing_source_job": {
            "count": len(missing_parent_invoice_ids),
            "source_ids": sorted(missing_parent_invoice_ids),
        },
        "qbo_imported_hcp_payments_held_from_aggregation": {
            "count": len(qbo_overlap_payment_ids),
            "source_ids": sorted(qbo_overlap_payment_ids),
        },
        "refunds_missing_provider_identity": {
            "count": len(missing_refund_provider_identity),
            "records": sorted(
                missing_refund_provider_identity,
                key=lambda item: (item["invoice_source_id"], item["ordinal"]),
            ),
        },
        "ar_controls": {
            "negative_open_item_count": ar_control["negative_open_item_count"],
            "cutoff_to_current_variance": ar_control["cutoff_to_current_variance"],
            "ledger_tie_required": True,
            "payment_application_authority_required": True,
        },
        "rules": {
            "weak_field_matching_permitted": False,
            "hcp_qbo_aggregation_permitted": False,
            "accounting_posting_authorized": False,
        },
    }
    authority: dict[str, object] = {
        "classification": "SOURCE_BACKED_RECONCILIATION_EVIDENCE",
        "accepted_as_acp_accounting": False,
        "mutation_authority": "none",
        "matching_basis": "EXACT_PROVIDER_SOURCE_GRAPH_ONLY",
    }
    payload = {
        "contract": CONTRACT,
        "source_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "ar_control_sha256": ar_sha256,
        "ar_readiness": ar_readiness,
        "may_report_evidence": may_report_evidence,
        "journey_counts": journey_counts,
        "journeys": tuple(journeys),
        "accountant_exceptions": accountant_exceptions,
        "authority": authority,
    }
    return FinancialReconciliationReadiness(
        contract=CONTRACT,
        source_manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        ar_control_sha256=ar_sha256,
        ar_readiness=ar_readiness,
        may_report_evidence=may_report_evidence,
        journey_counts=journey_counts,
        journeys=tuple(journeys),
        accountant_exceptions=accountant_exceptions,
        authority=authority,
        digest=_digest(payload),
    )


def _journeys(
    *,
    customer_ids: set[str],
    estimates_by_customer: dict[str, list[str]],
    invoices_by_customer: dict[str, list[dict[str, Any]]],
    linked_estimates_by_job: dict[str, set[str]],
) -> list[dict[str, object]]:
    candidates: list[dict[str, object]] = []
    for customer_id in sorted(customer_ids & invoices_by_customer.keys()):
        invoices = invoices_by_customer[customer_id]
        payment_ids = sorted(
            str(payment["id"])
            for invoice in invoices
            for payment in invoice.get("payments", [])
        )
        refund_refs = sorted(
            str(
                refund.get("id")
                or f"{invoice['id']}:unidentified-refund:{ordinal}"
            )
            for invoice in invoices
            for ordinal, refund in enumerate(invoice.get("refunds", []), start=1)
        )
        overlap = any(
            payment.get("payment_method") == "imported_from_quickbooks"
            for invoice in invoices
            for payment in invoice.get("payments", [])
        )
        estimate_ids = sorted(estimates_by_customer.get(customer_id, []))
        event_links = sorted(
            (
                {
                    "estimate_source_id": estimate_id,
                    "job_source_id": str(invoice.get("job_id")),
                    "invoice_source_id": str(invoice["id"]),
                    "payment_source_id": str(payment["id"]),
                }
                for invoice in invoices
                for estimate_id in linked_estimates_by_job.get(
                    str(invoice.get("job_id") or ""), set()
                )
                for payment in invoice.get("payments", [])
                if payment.get("status") == "succeeded"
            ),
            key=lambda item: (
                item["estimate_source_id"],
                item["job_source_id"],
                item["invoice_source_id"],
                item["payment_source_id"],
            ),
        )
        if overlap:
            classification = "FINANCIAL_OVERLAP_HOLD"
        elif event_links:
            classification = "COMPLETE_EVENT_LINKED_SOURCE_HISTORY"
        elif estimate_ids and payment_ids:
            classification = "CUSTOMER_LEVEL_SOURCE_COVERAGE"
        else:
            classification = "PARTIAL_SOURCE_HISTORY"
        candidates.append(
            {
                "customer_source_id": customer_id,
                "estimate_source_ids": estimate_ids,
                "invoice_source_ids": sorted(
                    str(invoice["id"]) for invoice in invoices
                ),
                "payment_source_ids": payment_ids,
                "refund_source_references": refund_refs,
                "event_linked_relationships": event_links,
                "open_invoice_source_ids": sorted(
                    str(invoice["id"])
                    for invoice in invoices
                    if invoice.get("status") == "open"
                ),
                "classification": classification,
                "authority": "HCP_SOURCE_BACKED_NOT_ACCOUNTING_POSTING",
            }
        )
    rank = {
        "COMPLETE_EVENT_LINKED_SOURCE_HISTORY": 0,
        "CUSTOMER_LEVEL_SOURCE_COVERAGE": 0,
        "FINANCIAL_OVERLAP_HOLD": 1,
        "PARTIAL_SOURCE_HISTORY": 2,
    }
    candidates.sort(
        key=lambda item: (rank[str(item["classification"])], item["customer_source_id"])
    )
    if len(candidates) < JOURNEY_COUNT:
        raise ValueError("fewer than 50 exact Customer financial journeys")
    return candidates[:JOURNEY_COUNT]


def _may_evidence(root: Path) -> dict[str, object]:
    registrations: list[dict[str, Any]] = []
    control_ids: set[str] = set()
    for path in sorted(root.glob("*.json")):
        raw = path.read_bytes()
        value = json.loads(raw)
        if value.get("schema_version") == "qbo-control-registration/v1":
            control_id = value.get("control_id")
            if not isinstance(control_id, str) or not control_id or control_id in control_ids:
                raise ValueError("QBO control registration identity is missing or duplicated")
            control_ids.add(control_id)
            value["_registration_sha256"] = hashlib.sha256(raw).hexdigest()
            registrations.append(value)
    may_pnl = [
        item
        for item in registrations
        if item.get("kind") == "profit_and_loss"
        and (item.get("safe_report_parameters") or {}).get("start_date") == "2026-05-01"
        and (item.get("safe_report_parameters") or {}).get("end_date") == "2026-05-31"
        and item.get("accounting_basis") == "cash"
    ]
    if len(may_pnl) > 1:
        raise ValueError("May QBO ProfitAndLoss control registration is ambiguous")
    may_details = _validate_may_registration(root, may_pnl[0]) if may_pnl else None
    general_ledger = [
        item for item in registrations if item.get("kind") == "general_ledger"
    ]
    return {
        "provider_may_profit_and_loss_registered": bool(may_pnl),
        "may_profit_and_loss_control_ids": sorted(
            str(item["control_id"]) for item in may_pnl
        ),
        "may_profit_and_loss_evidence": may_details,
        "general_ledger_controls_present": len(general_ledger),
        "general_ledger_is_not_profit_and_loss": True,
        "broad_profit_and_loss_may_not_be_sliced_as_provider_report": True,
        "required_external_acquisition": None
        if may_pnl
        else "QBO ProfitAndLoss 2026-05-01..2026-05-31 CASH",
    }


def _validate_may_registration(
    root: Path, registration: dict[str, Any]
) -> dict[str, object]:
    parameters = registration.get("safe_report_parameters")
    if not isinstance(parameters, dict):
        raise TypeError("May QBO ProfitAndLoss registration parameters are invalid")
    required_parameters = {
        "start_date",
        "end_date",
        "report_name",
        "realm_id",
        "company_name",
        "currency",
        "acquired_at",
        "provider_environment",
    }
    if not required_parameters.issubset(parameters) or any(
        not isinstance(parameters.get(key), str) or not parameters[key].strip()
        for key in required_parameters
    ):
        raise ValueError("May QBO ProfitAndLoss registration scope is incomplete")
    if (
        registration.get("control_id") != MAY_CONTROL_ID
        or registration.get("report_end_date") != "2026-05-31"
        or parameters.get("start_date") != "2026-05-01"
        or parameters.get("end_date") != "2026-05-31"
        or parameters.get("report_name") != "ProfitAndLoss"
        or parameters.get("provider_environment") != "production"
        or parameters.get("company_name") != EXPECTED_COMPANY_NAME
        or str(registration.get("accounting_basis") or "").lower() != "cash"
    ):
        raise ValueError("May QBO ProfitAndLoss registration scope is invalid")
    digest = registration.get("raw_sha256")
    byte_size = registration.get("byte_size")
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
        or not isinstance(byte_size, int)
        or isinstance(byte_size, bool)
        or byte_size < 1
        or registration.get("storage_reference")
        != f"evidence://controls/raw/{digest}.json"
    ):
        raise ValueError("May QBO ProfitAndLoss custody registration is invalid")
    raw_path = root / "raw" / f"{digest}.json"
    if not raw_path.is_file():
        raise ValueError("May QBO ProfitAndLoss evidence body is unavailable")
    raw = raw_path.read_bytes()
    if len(raw) != byte_size or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("May QBO ProfitAndLoss evidence body does not match registration")
    document = json.loads(raw)
    header = document.get("Header") if isinstance(document, dict) else None
    if not isinstance(header, dict) or (
        header.get("ReportName") != "ProfitAndLoss"
        or header.get("StartPeriod") != "2026-05-01"
        or header.get("EndPeriod") != "2026-05-31"
        or str(header.get("ReportBasis") or "").lower() != "cash"
        or header.get("Currency") != parameters.get("currency")
    ):
        raise ValueError("May QBO ProfitAndLoss evidence body scope is invalid")
    acquired = _aware_time(
        parameters.get("acquired_at"),
        field="May QBO ProfitAndLoss acquisition time",
    )
    report_time = _aware_time(
        header.get("Time"), field="May QBO ProfitAndLoss provider report time"
    )
    registered_report_time = _aware_time(
        registration.get("generated_at"),
        field="May QBO ProfitAndLoss registered report time",
    )
    if report_time != registered_report_time:
        raise ValueError("May QBO ProfitAndLoss provider report time does not match registration")
    try:
        projection = project_profit_and_loss(
            document,
            realm_id=str(parameters["realm_id"]),
            expected_company_name=EXPECTED_COMPANY_NAME,
        )
    except QboEvidenceProjectionError as error:
        raise ValueError("May QBO ProfitAndLoss evidence body is invalid") from error
    if not projection.get("rows"):
        raise ValueError("May QBO ProfitAndLoss evidence body has no report rows")
    monetary_values = 0
    for row in projection["rows"]:
        if not isinstance(row, dict) or row.get("kind") not in {"data", "summary"}:
            continue
        values = row.get("values")
        if not isinstance(values, list):
            continue
        for value in values[1:]:
            if value in (None, ""):
                continue
            _cent_decimal(value, field="May QBO ProfitAndLoss monetary value")
            monetary_values += 1
    if monetary_values == 0:
        raise ValueError("May QBO ProfitAndLoss evidence body has no monetary rows")
    return {
        "control_id": MAY_CONTROL_ID,
        "registration_sha256": registration["_registration_sha256"],
        "raw_sha256": digest,
        "realm_id": parameters["realm_id"],
        "company_name": EXPECTED_COMPANY_NAME,
        "currency": parameters["currency"],
        "acquired_at": acquired.isoformat(),
        "provider_report_time": report_time.isoformat(),
        "report_start_date": "2026-05-01",
        "report_end_date": "2026-05-31",
        "accounting_basis": "cash",
    }
