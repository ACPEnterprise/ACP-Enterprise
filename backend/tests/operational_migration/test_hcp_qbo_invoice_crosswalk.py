from __future__ import annotations

import hashlib
import json
import stat
from pathlib import Path
from uuid import uuid4

import pytest
from app.operational_migration.hcp_qbo_invoice_crosswalk import (
    CONTRACT,
    load_immutable_receipt,
    qualify_invoice_crosswalk,
    write_immutable_receipt,
)

DIGEST = "a" * 64
LINE_DIGEST = "b" * 64


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def record(**changes):  # type: ignore[no-untyped-def]
    native_customer_id = str(uuid4())
    company_id = str(uuid4())
    branch_id = str(uuid4())
    native_invoice_id = str(uuid4())
    native_location_id = str(uuid4())
    native_job_id = str(uuid4())
    value = {
        "hcp_invoice_id": "invoice_11111111111111111111111111111111",
        "qbo_invoice_id": "98765",
        "hcp_customer_id": "customer_11111111111111111111111111111111",
        "qbo_customer_id": "31415",
        "binding_method": "EXPLICIT_PROVIDER_REFERENCE",
        "binding_evidence": {
            "referenced_hcp_invoice_id": "invoice_11111111111111111111111111111111",
            "evidence_digest": "c" * 64,
        },
        "identities": {
            "company_id": company_id,
            "branch_id": branch_id,
            "native_invoice_id": native_invoice_id,
            "native_customer_id": native_customer_id,
            "native_location_id": native_location_id,
            "native_job_id": native_job_id,
            "hcp_customer_source_identity_id": str(uuid4()),
            "qbo_customer_source_identity_id": str(uuid4()),
            "job_source_identity_id": str(uuid4()),
            "invoice_source_identity_id": str(uuid4()),
            "hcp_customer_source_system": "HOUSECALL_PRO",
            "qbo_customer_source_system": "QUICKBOOKS_ONLINE",
            "job_source_system": "HOUSECALL_PRO",
            "invoice_source_system": "HOUSECALL_PRO",
            "invoice_source_invoice_id": "invoice_11111111111111111111111111111111",
            "hcp_customer_source_customer_id": "customer_11111111111111111111111111111111",
            "qbo_customer_source_customer_id": "31415",
            "scopes": {
                "hcp_customer": {
                    "company_id": company_id,
                    "branch_id": branch_id,
                    "customer_id": native_customer_id,
                    "source_customer_id": "customer_11111111111111111111111111111111",
                },
                "qbo_customer": {
                    "company_id": company_id,
                    "branch_id": branch_id,
                    "customer_id": native_customer_id,
                    "source_customer_id": "31415",
                },
                "job": {
                    "company_id": company_id,
                    "branch_id": branch_id,
                    "job_id": native_job_id,
                    "customer_id": native_customer_id,
                    "service_location_id": native_location_id,
                },
                "invoice": {
                    "company_id": company_id,
                    "branch_id": branch_id,
                    "invoice_id": native_invoice_id,
                    "job_id": native_job_id,
                    "customer_id": native_customer_id,
                    "service_location_id": native_location_id,
                    "source_invoice_id": "invoice_11111111111111111111111111111111",
                },
            },
        },
        "financials": {
            source: {
                "currency": "USD",
                "invoice_date": "2026-03-04",
                "total": "125.00",
                "open_balance": "25.00",
                "line_total": "125.00",
                "line_count": 2,
                "line_set_digest": LINE_DIGEST,
            }
            for source in ("hcp", "qbo", "native")
        },
        "duplicate_exclusion": {
            "disposition": "NO_CONFLICT",
            "evidence_digest": "d" * 64,
            "checked_source_systems": [
                "HOUSECALL_PRO",
                "QUICKBOOKS_ONLINE",
                "NATIVE",
            ],
            "competing_native_invoice_ids": [],
        },
        "hcp_package_digest": DIGEST,
        "qbo_package_digest": DIGEST,
        "source_run_digest": DIGEST,
        "cutoff_digest": DIGEST,
    }
    value.update(changes)
    return value


def document(*records):  # type: ignore[no-untyped-def]
    value = {
        "contract": CONTRACT,
        "sealed_at": "2026-12-16T22:00:00Z",
        "hcp_package_digest": DIGEST,
        "qbo_package_digest": DIGEST,
        "source_run_digest": DIGEST,
        "cutoff_digest": DIGEST,
        "records": list(records),
    }
    value["evidence_digest"] = _digest(value)
    return value


def test_emits_only_dependency_complete_exact_binding() -> None:
    result = qualify_invoice_crosswalk(document(record()))
    result.verify()

    assert result.counts == {
        "source_records": 1,
        "exact_bindings": 1,
        "held_records": 0,
    }
    binding = result.exact_bindings[0]
    assert binding["hcp_invoice_id"].startswith("invoice_")
    assert binding["qbo_invoice_id"] == "98765"
    assert binding["hcp_customer_id"].startswith("customer_")
    assert binding["qbo_customer_id"] == "31415"
    assert binding["financial_tie"]["total"] == "125.00"  # type: ignore[index]
    assert result.authority["native_mutation_authority"] == "none"


def test_name_document_date_amount_method_is_held() -> None:
    weak = record(binding_method="DOCUMENT_NUMBER_DATE_AMOUNT_NAME")
    result = qualify_invoice_crosswalk(document(weak))

    assert result.counts["exact_bindings"] == 0
    assert (
        "UNSUPPORTED_OR_HEURISTIC_BINDING_METHOD"
        in result.held_records[0]["reason_codes"]
    )


def test_financial_or_source_population_mismatch_is_held() -> None:
    mismatched = record()
    mismatched["financials"]["qbo"]["open_balance"] = "24.99"
    mismatched["source_run_digest"] = "e" * 64
    result = qualify_invoice_crosswalk(document(mismatched))

    reasons = result.held_records[0]["reason_codes"]
    assert "FINANCIAL_POPULATIONS_DO_NOT_TIE" in reasons
    assert "SOURCE_RUN_DIGEST_CONFLICT" in reasons


def test_approved_source_link_requires_independent_authority() -> None:
    linked = record(
        binding_method="APPROVED_SOURCE_LINK",
        binding_evidence={"evidence_digest": "c" * 64},
    )
    result = qualify_invoice_crosswalk(document(linked))

    assert (
        "APPROVED_SOURCE_LINK_AUTHORITY_INVALID"
        in result.held_records[0]["reason_codes"]
    )


def test_identity_parent_scope_conflict_is_held() -> None:
    conflicted = record()
    conflicted["identities"]["scopes"]["invoice"]["service_location_id"] = str(uuid4())
    result = qualify_invoice_crosswalk(document(conflicted))

    assert "INVOICE_IDENTITY_SCOPE_CONFLICT" in result.held_records[0]["reason_codes"]


def test_duplicate_provider_or_native_identity_is_held() -> None:
    first = record()
    second = record()
    second["identities"]["native_invoice_id"] = first["identities"]["native_invoice_id"]
    second["identities"]["scopes"]["invoice"]["invoice_id"] = first["identities"][
        "native_invoice_id"
    ]
    result = qualify_invoice_crosswalk(document(first, second))

    assert result.counts == {
        "source_records": 2,
        "exact_bindings": 1,
        "held_records": 1,
    }
    assert set(result.held_records[0]["reason_codes"]) == {
        "DUPLICATE_HCP_PROVIDER_ID",
        "DUPLICATE_QBO_PROVIDER_ID",
        "DUPLICATE_NATIVE_INVOICE_ID",
    }


def test_rejects_tampered_seal_and_secret_fields() -> None:
    tampered = document(record())
    tampered["records"][0]["qbo_invoice_id"] = "changed"
    with pytest.raises(ValueError, match="digest mismatch"):
        qualify_invoice_crosswalk(tampered)

    unsafe = document(record())
    unsafe["password"] = "do-not-accept"
    unsafe["evidence_digest"] = _digest(
        {key: value for key, value in unsafe.items() if key != "evidence_digest"}
    )
    with pytest.raises(ValueError, match="secret material"):
        qualify_invoice_crosswalk(unsafe)


def test_receipt_is_owner_read_only_and_never_overwritten(tmp_path: Path) -> None:
    receipt = qualify_invoice_crosswalk(document(record()))
    path = tmp_path / "receipt.json"
    write_immutable_receipt(path, receipt)

    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    persisted = json.loads(path.read_bytes())
    assert persisted["digest"] == receipt.digest
    with pytest.raises(FileExistsError):
        write_immutable_receipt(path, receipt)

    loaded = load_immutable_receipt(
        path, expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest()
    )
    assert loaded == receipt


def test_receipt_loader_rejects_wrong_file_digest(tmp_path: Path) -> None:
    receipt = qualify_invoice_crosswalk(document(record()))
    path = tmp_path / "receipt.json"
    write_immutable_receipt(path, receipt)

    with pytest.raises(ValueError, match="file digest mismatch"):
        load_immutable_receipt(path, expected_sha256="f" * 64)
