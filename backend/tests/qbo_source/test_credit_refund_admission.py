from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.qbo_source import credit_refund_router
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity
from app.qbo_source.credit_refund_admission import (
    CreditRefundBindingReceipt,
    QboHistoricalCreditRefundAdmissionError,
    credit_refund_draft,
)


def _snapshot() -> SnapshotIdentity:
    return SnapshotIdentity(
        snapshot_id="protected-qbo",
        realm_id="realm-1",
        environment="production",
        accounting_date_cutoff=date(2026, 12, 1),
        cutoff_timezone="America/New_York",
        started_at=datetime(2026, 12, 2, tzinfo=timezone.utc),
        api_minor_version=75,
    )


def _source(family: str = "credit_memo", **changes: object) -> QboSourceEnvelope:
    payload: dict[str, object] = {
        "Id": "credit-1",
        "CustomerRef": {"value": "customer-1"},
        "TxnDate": "2026-11-30",
        "TotalAmt": "125.00",
        "TxnTaxDetail": {"TotalTax": "0.00"},
        "Line": [
            {
                "Id": "line-1",
                "DetailType": "SalesItemLineDetail",
                "Amount": "125.00",
                "LinkedTxn": [{"TxnType": "Invoice", "TxnId": "invoice-1"}],
                "SalesItemLineDetail": {
                    "ItemRef": {"value": "item-1"},
                    "Qty": "1",
                    "UnitPrice": "125.00",
                },
            }
        ],
    }
    payload.update(changes)
    return QboSourceEnvelope.from_native(
        snapshot=_snapshot(),
        native_entity_type=family,
        native_id="credit-1",
        sync_token="7",
        payload=payload,
        currency="USD",
    )


@pytest.mark.parametrize("family", ["credit_memo", "refund_receipt"])
def test_parses_exact_credit_and_refund_allocation(family: str) -> None:
    draft = credit_refund_draft(
        _source(family), cutoff=date(2026, 12, 1), currency="USD"
    )

    assert draft.source_family == family
    assert draft.source_invoice_id == "invoice-1"
    assert draft.total == draft.allocation_amount == Decimal("125.00")
    assert draft.provider_version == "7"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"TxnTaxDetail": {"TotalTax": "1.00"}}, "tax_account_mapping"),
        (
            {
                "Line": [
                    {
                        "Id": "discount",
                        "DetailType": "DiscountLineDetail",
                        "Amount": "1.00",
                    }
                ]
            },
            "discount_or_line_type",
        ),
        (
            {
                "Line": [
                    {
                        "Id": "line-1",
                        "DetailType": "SalesItemLineDetail",
                        "Amount": "125.00",
                        "SalesItemLineDetail": {
                            "ItemRef": {"value": "item-1"},
                            "Qty": "1",
                            "UnitPrice": "125.00",
                        },
                    }
                ]
            },
            "exact_invoice_allocation",
        ),
        ({"TxnDate": "2026-12-02"}, "source_header"),
    ],
)
def test_unsafe_credit_or_refund_becomes_record_hold(
    changes: dict[str, object], reason: str
) -> None:
    with pytest.raises(QboHistoricalCreditRefundAdmissionError, match=reason):
        credit_refund_draft(
            _source(**changes), cutoff=date(2026, 12, 1), currency="USD"
        )


def test_rejects_split_or_incomplete_invoice_allocation() -> None:
    lines = [
        {
            "Id": "line-1",
            "DetailType": "SalesItemLineDetail",
            "Amount": "100.00",
            "LinkedTxn": [{"TxnType": "Invoice", "TxnId": "invoice-1"}],
            "SalesItemLineDetail": {
                "ItemRef": {"value": "item-1"},
                "Qty": "1",
                "UnitPrice": "100.00",
            },
        },
        {
            "Id": "line-2",
            "DetailType": "SalesItemLineDetail",
            "Amount": "25.00",
            "LinkedTxn": [{"TxnType": "Invoice", "TxnId": "invoice-2"}],
            "SalesItemLineDetail": {
                "ItemRef": {"value": "item-1"},
                "Qty": "1",
                "UnitPrice": "25.00",
            },
        },
    ]
    with pytest.raises(
        QboHistoricalCreditRefundAdmissionError,
        match="exact_invoice_allocation",
    ):
        credit_refund_draft(
            _source(Line=lines), cutoff=date(2026, 12, 1), currency="USD"
        )


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _receipt(*, duplicate: bool = False) -> CreditRefundBindingReceipt:
    binding = {
        "source_family": "credit_memo",
        "provider_transaction_id": "credit-1",
        "provider_version": "7",
        "source_digest": "a" * 64,
        "native_effect_id": "00000000-0000-0000-0000-000000000001",
        "binding_digest": "b" * 64,
        "duplicate_exclusion_digest": "c" * 64,
    }
    bindings = [binding, dict(binding)] if duplicate else [binding]
    canonical = {
        "contract": "twelvehats.qbo-credit-refund-binding-receipt.v1",
        "company_id": "company",
        "branch_id": "branch",
        "realm_id": "realm-1",
        "cutoff": "2026-12-01",
        "currency": "USD",
        "source_manifest_sha256": "d" * 64,
        "family_plan_digest": "e" * 64,
        "exact_bindings": bindings,
        "held_records": [],
    }
    return CreditRefundBindingReceipt(
        company_id="company",
        branch_id="branch",
        realm_id="realm-1",
        cutoff="2026-12-01",
        currency="USD",
        source_manifest_sha256="d" * 64,
        family_plan_digest="e" * 64,
        exact_bindings=tuple(bindings),
        held_records=(),
        digest=_digest(canonical),
    )


def test_binding_receipt_requires_unique_source_and_native_effect() -> None:
    _receipt().verify()
    with pytest.raises(QboHistoricalCreditRefundAdmissionError, match="duplicate"):
        _receipt(duplicate=True).verify()


def test_binding_receipt_is_tamper_evident() -> None:
    receipt = _receipt()
    tampered = replace(receipt, currency="CAD")
    with pytest.raises(QboHistoricalCreditRefundAdmissionError, match="digest"):
        tampered.verify()


@pytest.mark.asyncio
async def test_endpoint_fails_closed_without_configured_binding_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id = uuid4()
    monkeypatch.setattr(
        credit_refund_router.settings, "qbo_production_acp_company_id", company_id
    )
    monkeypatch.setattr(
        credit_refund_router.settings, "qbo_production_evidence_root", "/protected"
    )
    monkeypatch.setattr(
        credit_refund_router.settings, "qbo_accounting_admission_root", "/package"
    )
    monkeypatch.setattr(
        credit_refund_router.settings,
        "qbo_historical_credit_refund_receipt_sha256",
        None,
    )
    command = credit_refund_router.QboHistoricalCreditRefundAdmissionRequest(
        source_manifest_sha256="1" * 64,
        bounded_snapshot_sha256="2" * 64,
        admission_plan_sha256="3" * 64,
        admission_plan_digest="4" * 64,
        family_plan_digest="5" * 64,
        binding_receipt_file_sha256="6" * 64,
        binding_receipt_digest="7" * 64,
    )

    response = await credit_refund_router.admit_qbo_historical_credit_refund_evidence(
        command,
        SimpleNamespace(company=SimpleNamespace(id=company_id)),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )

    assert response.status_code == 409
