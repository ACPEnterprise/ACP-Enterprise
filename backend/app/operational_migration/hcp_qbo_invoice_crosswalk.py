"""Exact-only, read-only HCP/QBO Invoice crosswalk qualification.

This module never queries or mutates application state.  It validates a sealed
evidence export produced inside protected custody and emits only exact native
bindings or record-level holds.  Names, document numbers, dates, and amounts
are financial tie evidence; none is an identity match key.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Final
from uuid import UUID

CONTRACT: Final = "hcp-qbo-invoice-exact-crosswalk-input/v1"
RECEIPT_CONTRACT: Final = "hcp-qbo-invoice-exact-crosswalk-receipt/v1"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
PROVIDER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,190}$")
SECRET_PARTS: Final = (
    "password",
    "secret",
    "token",
    "authorization",
    "cookie",
    "credential",
)
IDENTITY_FIELDS: Final = (
    "company_id",
    "branch_id",
    "native_invoice_id",
    "native_customer_id",
    "native_location_id",
    "native_job_id",
    "hcp_customer_source_identity_id",
    "qbo_customer_source_identity_id",
    "job_source_identity_id",
    "invoice_source_identity_id",
)
SOURCE_DIGEST_FIELDS: Final = (
    "hcp_package_digest",
    "qbo_package_digest",
    "source_run_digest",
    "cutoff_digest",
)


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _sha(value: object, label: str) -> str:
    text = str(value or "")
    if not SHA256.fullmatch(text):
        raise ValueError(f"{label} must be a SHA-256 digest")
    return text


def _uuid(value: object, label: str) -> str:
    text = str(value or "")
    try:
        UUID(text)
    except ValueError as error:
        raise ValueError(f"{label} must be a UUID") from error
    return text


def _provider_id(value: object, label: str) -> str:
    text = str(value or "")
    if not PROVIDER_ID.fullmatch(text):
        raise ValueError(f"{label} must be an explicit provider identity")
    return text


def _money(value: object, label: str) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ValueError(f"{label} must be monetary") from error
    if (
        not amount.is_finite()
        or amount < 0
        or amount != amount.quantize(Decimal("0.01"))
    ):
        raise ValueError(f"{label} must be a non-negative two-decimal amount")
    return amount


def _date(value: object, label: str) -> str:
    text = str(value or "")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{label} must be an ISO timestamp") from error
    if parsed.tzinfo is None:
        raise ValueError(f"{label} must be timezone-aware")
    return text


def _reject_secret_material(value: object, path: str = "evidence") -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            name = str(key).lower()
            if any(part in name for part in SECRET_PARTS):
                raise ValueError(f"{path} contains prohibited secret material")
            _reject_secret_material(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_secret_material(item, f"{path}[{index}]")


@dataclass(frozen=True)
class CrosswalkReceipt:
    contract: str
    input_digest: str
    source_digests: dict[str, str]
    generated_at: str
    counts: dict[str, int]
    exact_bindings: tuple[dict[str, object], ...]
    held_records: tuple[dict[str, object], ...]
    authority: dict[str, object]
    digest: str

    def verify(self) -> None:
        value = asdict(self)
        expected = value.pop("digest")
        if self.contract != RECEIPT_CONTRACT or _digest(value) != expected:
            raise ValueError("Invoice crosswalk receipt digest mismatch")


def qualify_invoice_crosswalk(document: Mapping[str, Any]) -> CrosswalkReceipt:
    """Return dependency-complete bindings and explicit holds, never guesses."""
    _reject_secret_material(document)
    if document.get("contract") != CONTRACT:
        raise ValueError("unsupported Invoice crosswalk contract")
    generated_at = _date(document.get("sealed_at"), "sealed_at")
    source_digests = {
        field: _sha(document.get(field), field) for field in SOURCE_DIGEST_FIELDS
    }
    expected_digest = _sha(document.get("evidence_digest"), "evidence_digest")
    sealed = dict(document)
    sealed.pop("evidence_digest", None)
    if _digest(sealed) != expected_digest:
        raise ValueError("Invoice crosswalk evidence digest mismatch")
    records = document.get("records")
    if not isinstance(records, list):
        raise TypeError("Invoice crosswalk records must be a list")

    exact: list[dict[str, object]] = []
    held: list[dict[str, object]] = []
    seen_hcp: set[str] = set()
    seen_qbo: set[str] = set()
    seen_native: set[str] = set()
    for index, raw in enumerate(records):
        if not isinstance(raw, Mapping):
            raise TypeError("Invoice crosswalk record must be an object")
        result = _qualify_record(raw, index=index, source_digests=source_digests)
        if result[0] == "HOLD":
            held.append(result[1])
            continue
        binding = result[1]
        duplicates: list[str] = []
        for label, value, observed in (
            ("DUPLICATE_HCP_PROVIDER_ID", str(binding["hcp_invoice_id"]), seen_hcp),
            ("DUPLICATE_QBO_PROVIDER_ID", str(binding["qbo_invoice_id"]), seen_qbo),
            (
                "DUPLICATE_NATIVE_INVOICE_ID",
                str(binding["native_invoice_id"]),
                seen_native,
            ),
        ):
            if value in observed:
                duplicates.append(label)
            observed.add(value)
        if duplicates:
            held.append(_hold(raw, index, duplicates))
        else:
            exact.append(binding)

    counts = {
        "source_records": len(records),
        "exact_bindings": len(exact),
        "held_records": len(held),
    }
    authority: dict[str, object] = {
        "classification": "READ_ONLY_CROSSWALK_EVIDENCE",
        "native_mutation_authority": "none",
        "admission_authority": "none",
        "financial_posting_authority": "none",
        "prohibited_identity_methods": [
            "name",
            "document_number",
            "date",
            "amount",
            "any_combination_without_explicit_provider_link_evidence",
        ],
    }
    payload = {
        "contract": RECEIPT_CONTRACT,
        "input_digest": expected_digest,
        "source_digests": source_digests,
        "generated_at": generated_at,
        "counts": counts,
        "exact_bindings": tuple(exact),
        "held_records": tuple(held),
        "authority": authority,
    }
    receipt = CrosswalkReceipt(**payload, digest=_digest(payload))
    receipt.verify()
    return receipt


def _qualify_record(
    record: Mapping[str, Any],
    *,
    index: int,
    source_digests: Mapping[str, str],
) -> tuple[str, dict[str, object]]:
    reasons: list[str] = []
    try:
        hcp_id = _provider_id(record.get("hcp_invoice_id"), "hcp_invoice_id")
        qbo_id = _provider_id(record.get("qbo_invoice_id"), "qbo_invoice_id")
        hcp_customer_id = _provider_id(
            record.get("hcp_customer_id"), "hcp_customer_id"
        )
        qbo_customer_id = _provider_id(
            record.get("qbo_customer_id"), "qbo_customer_id"
        )
    except ValueError:
        return "HOLD", _hold(record, index, ["EXPLICIT_PROVIDER_IDENTITIES_MISSING"])

    method = record.get("binding_method")
    link = record.get("binding_evidence")
    if method not in {"EXPLICIT_PROVIDER_REFERENCE", "APPROVED_SOURCE_LINK"}:
        reasons.append("UNSUPPORTED_OR_HEURISTIC_BINDING_METHOD")
    if not isinstance(link, Mapping):
        reasons.append("BINDING_EVIDENCE_MISSING")
    else:
        try:
            _sha(link.get("evidence_digest"), "binding evidence")
        except ValueError:
            reasons.append("BINDING_EVIDENCE_INVALID")
        if (
            method == "EXPLICIT_PROVIDER_REFERENCE"
            and link.get("referenced_hcp_invoice_id") != hcp_id
        ):
            reasons.append("EXPLICIT_PROVIDER_REFERENCE_CONFLICT")
        if method == "APPROVED_SOURCE_LINK":
            try:
                _uuid(link.get("approved_by_user_id"), "source-link approver")
                _date(link.get("approved_at"), "source-link approved_at")
            except ValueError:
                reasons.append("APPROVED_SOURCE_LINK_AUTHORITY_INVALID")

    identities = record.get("identities")
    identity_values: dict[str, str] = {}
    if not isinstance(identities, Mapping):
        reasons.append("NATIVE_IDENTITY_GRAPH_MISSING")
    else:
        for field in IDENTITY_FIELDS:
            try:
                identity_values[field] = _uuid(identities.get(field), field)
            except ValueError:
                reasons.append(f"{field.upper()}_INVALID")
        expected_sources = {
            "hcp_customer_source_system": "HOUSECALL_PRO",
            "qbo_customer_source_system": "QUICKBOOKS_ONLINE",
            "job_source_system": "HOUSECALL_PRO",
            "invoice_source_system": "HOUSECALL_PRO",
        }
        for field, expected in expected_sources.items():
            if identities.get(field) != expected:
                reasons.append(f"{field.upper()}_CONFLICT")
        if identities.get("invoice_source_invoice_id") != hcp_id:
            reasons.append("NATIVE_INVOICE_SOURCE_PROVIDER_ID_CONFLICT")
        if identities.get("qbo_customer_source_customer_id") != record.get(
            "qbo_customer_id"
        ):
            reasons.append("QBO_CUSTOMER_SOURCE_PROVIDER_ID_CONFLICT")
        if identities.get("hcp_customer_source_customer_id") != record.get(
            "hcp_customer_id"
        ):
            reasons.append("HCP_CUSTOMER_SOURCE_PROVIDER_ID_CONFLICT")
        scopes = identities.get("scopes")
        if not isinstance(scopes, Mapping):
            reasons.append("IDENTITY_SCOPE_EVIDENCE_MISSING")
        elif len(identity_values) == len(IDENTITY_FIELDS):
            expected_scopes: dict[str, dict[str, str]] = {
                "hcp_customer": {
                    "company_id": identity_values["company_id"],
                    "branch_id": identity_values["branch_id"],
                    "customer_id": identity_values["native_customer_id"],
                    "source_customer_id": str(record.get("hcp_customer_id") or ""),
                },
                "qbo_customer": {
                    "company_id": identity_values["company_id"],
                    "branch_id": identity_values["branch_id"],
                    "customer_id": identity_values["native_customer_id"],
                    "source_customer_id": str(record.get("qbo_customer_id") or ""),
                },
                "job": {
                    "company_id": identity_values["company_id"],
                    "branch_id": identity_values["branch_id"],
                    "job_id": identity_values["native_job_id"],
                    "customer_id": identity_values["native_customer_id"],
                    "service_location_id": identity_values["native_location_id"],
                },
                "invoice": {
                    "company_id": identity_values["company_id"],
                    "branch_id": identity_values["branch_id"],
                    "invoice_id": identity_values["native_invoice_id"],
                    "job_id": identity_values["native_job_id"],
                    "customer_id": identity_values["native_customer_id"],
                    "service_location_id": identity_values["native_location_id"],
                    "source_invoice_id": hcp_id,
                },
            }
            for scope_name, expected_scope in expected_scopes.items():
                scope = scopes.get(scope_name)
                if not isinstance(scope, Mapping) or any(
                    str(scope.get(field) or "") != expected
                    for field, expected in expected_scope.items()
                ):
                    reasons.append(f"{scope_name.upper()}_IDENTITY_SCOPE_CONFLICT")

    financials = record.get("financials")
    normalized: dict[str, object] = {}
    if not isinstance(financials, Mapping):
        reasons.append("FINANCIAL_TIE_EVIDENCE_MISSING")
    else:
        sources = [financials.get(name) for name in ("hcp", "qbo", "native")]
        if not all(isinstance(item, Mapping) for item in sources):
            reasons.append("FINANCIAL_SOURCE_POPULATION_INCOMPLETE")
        else:
            values: list[dict[str, object]] = []
            for label, source in zip(("hcp", "qbo", "native"), sources, strict=True):
                assert isinstance(source, Mapping)
                try:
                    values.append(
                        {
                            "currency": str(source.get("currency")),
                            "invoice_date": str(source.get("invoice_date")),
                            "total": _money(source.get("total"), f"{label} total"),
                            "open_balance": _money(
                                source.get("open_balance"), f"{label} open balance"
                            ),
                            "line_total": _money(
                                source.get("line_total"), f"{label} line total"
                            ),
                            "line_count": int(source.get("line_count", 0)),
                            "line_set_digest": _sha(
                                source.get("line_set_digest"), f"{label} line set"
                            ),
                        }
                    )
                except (ValueError, TypeError):
                    reasons.append(f"{label.upper()}_FINANCIAL_EVIDENCE_INVALID")
            if len(values) == 3:
                first = values[0]
                if any(value != first for value in values[1:]):
                    reasons.append("FINANCIAL_POPULATIONS_DO_NOT_TIE")
                if first["currency"] != "USD":
                    reasons.append("CURRENCY_UNSUPPORTED")
                if first["line_count"] <= 0 or first["line_total"] != first["total"]:
                    reasons.append("LINE_TIE_INCOMPLETE")
                normalized = {
                    "currency": first["currency"],
                    "invoice_date": first["invoice_date"],
                    "total": str(first["total"]),
                    "open_balance": str(first["open_balance"]),
                    "line_count": first["line_count"],
                    "line_set_digest": first["line_set_digest"],
                }

    duplicate = record.get("duplicate_exclusion")
    if not isinstance(duplicate, Mapping):
        reasons.append("DUPLICATE_EXCLUSION_MISSING")
    else:
        if duplicate.get("disposition") != "NO_CONFLICT":
            reasons.append("DUPLICATE_EXCLUSION_NOT_CLEAR")
        try:
            _sha(duplicate.get("evidence_digest"), "duplicate exclusion")
        except ValueError:
            reasons.append("DUPLICATE_EXCLUSION_EVIDENCE_INVALID")
        checked = duplicate.get("checked_source_systems")
        if set(checked or []) != {"HOUSECALL_PRO", "QUICKBOOKS_ONLINE", "NATIVE"}:
            reasons.append("DUPLICATE_EXCLUSION_SCOPE_INCOMPLETE")
        if duplicate.get("competing_native_invoice_ids") not in ([], ()):
            reasons.append("COMPETING_NATIVE_INVOICE_EXISTS")

    for field in SOURCE_DIGEST_FIELDS:
        try:
            value = _sha(record.get(field), f"record {field}")
            if value != source_digests[field]:
                reasons.append(f"{field.upper()}_CONFLICT")
        except ValueError:
            reasons.append(f"{field.upper()}_INVALID")
    if reasons:
        return "HOLD", _hold(record, index, reasons)

    assert isinstance(link, Mapping) and isinstance(duplicate, Mapping)
    return "EXACT", {
        "hcp_invoice_id": hcp_id,
        "qbo_invoice_id": qbo_id,
        "hcp_customer_id": hcp_customer_id,
        "qbo_customer_id": qbo_customer_id,
        **identity_values,
        "binding_method": method,
        "binding_evidence_digest": str(link["evidence_digest"]),
        "duplicate_exclusion_digest": str(duplicate["evidence_digest"]),
        "financial_tie": normalized,
        **{field: str(record[field]) for field in SOURCE_DIGEST_FIELDS},
        "binding_digest": _digest(record),
    }


def _hold(
    record: Mapping[str, Any], index: int, reasons: list[str]
) -> dict[str, object]:
    return {
        "record_ordinal": index + 1,
        "hcp_invoice_id": str(record.get("hcp_invoice_id") or "") or None,
        "qbo_invoice_id": str(record.get("qbo_invoice_id") or "") or None,
        "reason_codes": sorted(set(reasons)),
        "record_digest": _digest(record),
    }


def write_immutable_receipt(path: Path, receipt: CrosswalkReceipt) -> None:
    """Create one owner-only, immutable receipt without overwriting evidence."""
    receipt.verify()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as stream:
            stream.write(_canonical(asdict(receipt)) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.fchmod(descriptor, 0o400)
    finally:
        os.close(descriptor)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def load_immutable_receipt(
    path: Path, *, expected_sha256: str
) -> CrosswalkReceipt:
    """Load one configured receipt only after exact file and embedded seals tie."""

    _sha(expected_sha256, "expected receipt SHA-256")
    if path.is_symlink() or not path.is_file():
        raise ValueError("Invoice crosswalk receipt path is invalid")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError("Invoice crosswalk receipt file digest mismatch")
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Invoice crosswalk receipt is invalid JSON") from error
    if not isinstance(value, Mapping):
        raise TypeError("Invoice crosswalk receipt must be an object")
    try:
        receipt = CrosswalkReceipt(
            contract=str(value["contract"]),
            input_digest=str(value["input_digest"]),
            source_digests=dict(value["source_digests"]),
            generated_at=str(value["generated_at"]),
            counts={str(key): int(count) for key, count in value["counts"].items()},
            exact_bindings=tuple(dict(item) for item in value["exact_bindings"]),
            held_records=tuple(dict(item) for item in value["held_records"]),
            authority=dict(value["authority"]),
            digest=str(value["digest"]),
        )
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ValueError("Invoice crosswalk receipt structure is invalid") from error
    receipt.verify()
    if (
        sum(receipt.counts.get(key, 0) for key in ("exact_bindings", "held_records"))
        != receipt.counts.get("source_records")
        or len(receipt.exact_bindings) != receipt.counts.get("exact_bindings")
        or len(receipt.held_records) != receipt.counts.get("held_records")
    ):
        raise ValueError("Invoice crosswalk receipt counts conflict")
    return receipt
