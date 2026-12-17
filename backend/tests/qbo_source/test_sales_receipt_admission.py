from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity
from app.qbo_source.sales_receipt_admission import (
    QboSalesReceiptAdmissionError,
    SalesItemAuthority,
    load_sales_receipt_binding_receipt,
    sales_receipt_draft,
)

DIGEST = "a" * 64


def _snapshot():
    return SnapshotIdentity(
        snapshot_id="s",
        realm_id="realm",
        environment="production",
        accounting_date_cutoff=date(2026, 12, 1),
        cutoff_timezone="America/New_York",
        started_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        api_minor_version=75,
    )


def _payload():
    return {
        "Id": "sr-1",
        "TxnDate": "2026-11-30",
        "CustomerRef": {"value": "cust-1"},
        "DepositToAccountRef": {"value": "bank-1"},
        "PaymentMethodRef": {"value": "pm-1"},
        "TotalAmt": "125.00",
        "TxnTaxDetail": {"TotalTax": 0},
        "Line": [
            {
                "Id": "line-1",
                "DetailType": "SalesItemLineDetail",
                "Description": "source",
                "Amount": "125.00",
                "SalesItemLineDetail": {
                    "ItemRef": {"value": "item-1"},
                    "Qty": "1",
                    "UnitPrice": "125.00",
                    "TaxCodeRef": {"value": "NON"},
                },
            }
        ],
    }


def _envelope(payload):
    return QboSourceEnvelope.from_native(
        snapshot=_snapshot(),
        native_entity_type="sales_receipt",
        native_id="sr-1",
        payload=payload,
        sync_token="4",
        currency="USD",
    )


def _item():
    return SalesItemAuthority("item-1", "3", DIGEST, "income-1")


def test_parser_preserves_source_evidence():
    result = sales_receipt_draft(
        _envelope(_payload()),
        cutoff=date(2026, 12, 1),
        currency="USD",
        items={"item-1": _item()},
    )
    assert (
        result.source_customer_id,
        result.source_deposit_account_id,
        str(result.total),
    ) == ("cust-1", "bank-1", "125.00")
    assert result.lines[0].source_income_account_id == "income-1"


@pytest.mark.parametrize(
    "mutation,reason",
    [
        (lambda p: p["TxnTaxDetail"].update({"TotalTax": 10}), "taxed_sales_receipt"),
        (
            lambda p: p["Line"].append(
                {"Id": "d", "DetailType": "DiscountLineDetail", "Amount": 1}
            ),
            "discount_fee",
        ),
        (lambda p: p.pop("DepositToAccountRef"), "header_is_incomplete"),
        (
            lambda p: p["Line"][0]["SalesItemLineDetail"].update(
                {"TaxCodeRef": {"value": "TAX"}}
            ),
            "tax_authority",
        ),
    ],
)
def test_parser_holds_unsafe_source(mutation, reason):
    payload = _payload()
    mutation(payload)
    with pytest.raises(QboSalesReceiptAdmissionError, match=reason):
        sales_receipt_draft(
            _envelope(payload),
            cutoff=date(2026, 12, 1),
            currency="USD",
            items={"item-1": _item()},
        )


def _receipt():
    line = {
        "position": 1,
        "source_item_id": "item-1",
        "source_income_account_id": "income-1",
        "native_income_account_id": str(uuid4()),
        "item_authority_digest": DIGEST,
        "account_mapping_digest": "b" * 64,
        "tax_mapping_digest": "c" * 64,
    }
    binding = {
        "provider_transaction_id": "sr-1",
        "provider_version": "4",
        "source_digest": "d" * 64,
        "source_customer_id": "cust-1",
        "source_deposit_account_id": "bank-1",
        "source_payment_method_id": "pm-1",
        "customer_source_identity_id": str(uuid4()),
        "native_customer_id": str(uuid4()),
        "native_service_location_id": str(uuid4()),
        "native_job_id": str(uuid4()),
        "customer_mapping_digest": "e" * 64,
        "location_mapping_digest": "f" * 64,
        "job_mapping_digest": "1" * 64,
        "duplicate_disposition": "PROVEN_UNIQUE",
        "duplicate_exclusion_digest": "2" * 64,
        "payment_disposition": "LINKED_TO_EXACT_DEPOSIT_EVIDENCE",
        "deposit_reference_id": "deposit-1",
        "payment_link_digest": "3" * 64,
        "line_mappings": [line],
    }
    binding["binding_digest"] = hashlib.sha256(
        json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    value = {
        "contract": "twelvehats.qbo-sales-receipt-binding-receipt.v1",
        "company_id": str(uuid4()),
        "branch_id": str(uuid4()),
        "realm_id": "realm",
        "cutoff": "2026-12-01",
        "currency": "USD",
        "source_manifest_sha256": "4" * 64,
        "family_plan_digest": "5" * 64,
        "exact_bindings": [binding],
        "held_records": [],
    }
    value["digest"] = hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return value


def test_binding_receipt_is_sha_and_digest_bound(tmp_path: Path):
    value = _receipt()
    path = tmp_path / "receipt.json"
    payload = json.dumps(value).encode()
    path.write_bytes(payload)
    receipt = load_sales_receipt_binding_receipt(
        path, expected_sha256=hashlib.sha256(payload).hexdigest()
    )
    assert receipt.exact_bindings[0]["deposit_reference_id"] == "deposit-1"


def test_binding_receipt_rejects_inconclusive_duplicate(tmp_path: Path):
    value = _receipt()
    binding = value["exact_bindings"][0]
    binding["duplicate_disposition"] = "AMBIGUOUS"
    binding["binding_digest"] = hashlib.sha256(
        json.dumps(
            {k: v for k, v in binding.items() if k != "binding_digest"},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    value["digest"] = hashlib.sha256(
        json.dumps(
            {k: v for k, v in value.items() if k != "digest"},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    path = tmp_path / "r.json"
    payload = json.dumps(value).encode()
    path.write_bytes(payload)
    with pytest.raises(QboSalesReceiptAdmissionError, match="duplicate_exclusion"):
        load_sales_receipt_binding_receipt(
            path, expected_sha256=hashlib.sha256(payload).hexdigest()
        )
