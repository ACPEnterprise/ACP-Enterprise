from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.qbo_source import router
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity
from app.qbo_source.linked_payment_admission import (
    LinkedPaymentBindingReceipt,
    QboHistoricalLinkedPaymentAdmissionError,
    historical_linked_payment_draft,
    load_linked_payment_binding_receipt,
)


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _snapshot() -> SnapshotIdentity:
    return SnapshotIdentity(
        snapshot_id="qbo-history",
        realm_id="realm-1",
        environment="production",
        accounting_date_cutoff=date(2026, 12, 1),
        cutoff_timezone="America/New_York",
        started_at=datetime(2026, 12, 2, tzinfo=timezone.utc),
        api_minor_version=75,
    )


def _payment(**changes: object) -> QboSourceEnvelope:
    payload: dict[str, object] = {
        "Id": "payment-1",
        "SyncToken": "7",
        "CustomerRef": {"value": "customer-1"},
        "TxnDate": "2026-11-30",
        "CurrencyRef": {"value": "USD"},
        "TotalAmt": "125.00",
        "UnappliedAmt": "0.00",
        "Line": [
            {
                "Amount": "100.00",
                "LinkedTxn": [{"TxnType": "Invoice", "TxnId": "invoice-1"}],
            },
            {
                "Amount": "25.00",
                "LinkedTxn": [{"TxnType": "Invoice", "TxnId": "invoice-2"}],
            },
        ],
    }
    payload.update(changes)
    return QboSourceEnvelope.from_native(
        snapshot=_snapshot(),
        native_entity_type="payment",
        native_id="payment-1",
        sync_token="7",
        payload=payload,
        currency="USD",
    )


def _binding() -> dict[str, object]:
    value: dict[str, object] = {
        "company_id": str(uuid4()),
        "branch_id": str(uuid4()),
        "qbo_payment_id": "payment-1",
        "qbo_customer_id": "customer-1",
        "native_receipt_id": str(uuid4()),
        "native_customer_id": str(uuid4()),
        "payment_date": "2026-11-30",
        "currency": "USD",
        "total_amount": "125.00",
        "applications": [
            {
                "qbo_invoice_id": "invoice-1",
                "native_invoice_id": str(uuid4()),
                "native_receipt_event_id": str(uuid4()),
                "amount": "100.00",
            },
            {
                "qbo_invoice_id": "invoice-2",
                "native_invoice_id": str(uuid4()),
                "native_receipt_event_id": str(uuid4()),
                "amount": "25.00",
            },
        ],
        "duplicate_exclusions": {
            source: {
                "disposition": "NO_CONFLICTING_RECEIPT",
                "evidence_digest": token * 64,
            }
            for source, token in (("hcp", "a"), ("manual", "b"), ("processor", "c"))
        },
    }
    value["binding_digest"] = _digest(value)
    return value


def _receipt() -> LinkedPaymentBindingReceipt:
    payload: dict[str, object] = {
        "contract": "twelvehats.qbo-linked-payment-binding-receipt.v1",
        "source_manifest_sha256": "d" * 64,
        "invoice_crosswalk_digest": "e" * 64,
        "generated_at": "2026-12-16T00:00:00Z",
        "bindings": (_binding(),),
        "held_records": (),
        "authority": {
            "classification": "READ_ONLY_EXACT_PAYMENT_APPLICATION_BINDING",
            "native_mutation_authority": "none",
            "financial_posting_authority": "none",
            "provider_write_authority": "none",
        },
    }
    return LinkedPaymentBindingReceipt(**payload, digest=_digest(payload))  # type: ignore[arg-type]


def test_parses_exact_fully_linked_payment() -> None:
    draft = historical_linked_payment_draft(
        _payment(), cutoff=date(2026, 12, 1), currency="USD"
    )

    assert draft.provider_version == "7"
    assert draft.total == Decimal("125.00")
    assert draft.unapplied == Decimal("0.00")
    assert [(item.provider_invoice_id, item.amount) for item in draft.applications] == [
        ("invoice-1", Decimal("100.00")),
        ("invoice-2", Decimal("25.00")),
    ]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"UnappliedAmt": "1.00"}, "not_fully_applied"),
        ({"TxnDate": "2026-12-02"}, "header_is_invalid"),
        ({"ProcessingFee": "1.00"}, "fee_refund_or_discount"),
        (
            {
                "Line": [
                    {
                        "Amount": "125.00",
                        "LinkedTxn": [{"TxnType": "CreditMemo", "TxnId": "cm-1"}],
                    }
                ]
            },
            "incomplete_or_unsupported",
        ),
        (
            {
                "Line": [
                    {
                        "Amount": "124.99",
                        "LinkedTxn": [
                            {"TxnType": "Invoice", "TxnId": "invoice-1"}
                        ],
                    }
                ]
            },
            "do_not_tie",
        ),
    ],
)
def test_holds_partial_future_fee_noninvoice_and_untied_payment(
    change: dict[str, object], reason: str
) -> None:
    with pytest.raises(QboHistoricalLinkedPaymentAdmissionError, match=reason):
        historical_linked_payment_draft(
            _payment(**change), cutoff=date(2026, 12, 1), currency="USD"
        )


def test_binding_receipt_requires_exact_duplicate_exclusions_and_digest() -> None:
    receipt = _receipt()
    receipt.verify()

    bad_binding = _binding()
    exclusions = dict(bad_binding["duplicate_exclusions"])  # type: ignore[arg-type]
    exclusions.pop("manual")
    bad_binding["duplicate_exclusions"] = exclusions
    bad_binding["binding_digest"] = _digest(
        {key: value for key, value in bad_binding.items() if key != "binding_digest"}
    )
    payload = asdict(receipt)
    payload["bindings"] = (bad_binding,)
    payload.pop("digest")
    invalid = LinkedPaymentBindingReceipt(**payload, digest=_digest(payload))

    with pytest.raises(
        QboHistoricalLinkedPaymentAdmissionError, match="exclusions_are_incomplete"
    ):
        invalid.verify()


def test_loads_only_exact_immutable_binding_artifact(tmp_path) -> None:
    receipt = _receipt()
    path = tmp_path / "linked-payment-binding-receipt.json"
    payload = json.dumps(asdict(receipt), sort_keys=True, separators=(",", ":")).encode()
    path.write_bytes(payload)

    loaded = load_linked_payment_binding_receipt(
        path, expected_sha256=hashlib.sha256(payload).hexdigest()
    )
    assert loaded.digest == receipt.digest

    with pytest.raises(
        QboHistoricalLinkedPaymentAdmissionError, match="sha256_mismatch"
    ):
        load_linked_payment_binding_receipt(path, expected_sha256="0" * 64)


@pytest.mark.asyncio
async def test_router_fails_closed_without_configured_payment_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id = uuid4()
    monkeypatch.setattr(router.settings, "qbo_production_acp_company_id", company_id)
    monkeypatch.setattr(router.settings, "qbo_production_evidence_root", "/protected")
    monkeypatch.setattr(router.settings, "qbo_accounting_admission_root", "/package")
    monkeypatch.setattr(
        router.settings,
        "qbo_historical_invoice_crosswalk_receipt_sha256",
        "6" * 64,
    )
    monkeypatch.setattr(
        router.settings, "qbo_historical_linked_payment_receipt_sha256", None
    )
    command = router.QboHistoricalLinkedPaymentAdmissionRequest(
        source_manifest_sha256="1" * 64,
        bounded_snapshot_sha256="2" * 64,
        admission_plan_sha256="3" * 64,
        admission_plan_digest="4" * 64,
        family_plan_digest="5" * 64,
        invoice_crosswalk_file_sha256="6" * 64,
        invoice_crosswalk_digest="7" * 64,
        payment_binding_file_sha256="8" * 64,
        payment_binding_receipt_digest="9" * 64,
    )

    response = await router.admit_qbo_historical_linked_payment_evidence(
        command,
        SimpleNamespace(company=SimpleNamespace(id=company_id)),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )

    assert response.status_code == 409
    assert response.headers["cache-control"] == "private, no-store"
