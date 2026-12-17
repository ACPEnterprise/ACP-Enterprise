import hashlib
import json
from datetime import date, datetime, timezone

import pytest
from app.qbo_source.billpayment_check_admission import (
    QboBillPaymentCheckAdmissionError,
    decide_billpayment_check,
    load_binding,
    parse_billpayment_check,
)
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity

D = "d" * 64


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _envelope(*, amount: str = "100.00", lines: list[dict] | None = None, void: bool = False):
    payload = {
        "Id": "bp-1", "SyncToken": "2", "TxnDate": "2026-11-30",
        "VendorRef": {"value": "vendor-1"}, "BankAccountRef": {"value": "bank-1"},
        "TotalAmt": amount, "PayType": "Check", "Void": void,
        "Line": lines or [{"Amount": amount, "NativeBillId": "11111111-1111-1111-1111-111111111111", "NativeApplicationEvidenceDigest": D, "LinkedTxn": [{"TxnId": "bill-1", "TxnType": "Bill"}]}],
    }
    snapshot = SnapshotIdentity("snap", "realm", "production", date(2026, 12, 1), "America/New_York", datetime(2026, 12, 1, tzinfo=timezone.utc), 75)
    return QboSourceEnvelope.from_native(snapshot=snapshot, native_entity_type="bill_payment", native_id="bp-1", sync_token="2", payload=payload, currency="USD")


def _binding(draft):
    unsigned = {
        "contract": "twelvehats.qbo-billpayment-check-binding.v1",
        "family": draft.family, "provider_id": draft.provider_id, "provider_version": draft.provider_version,
        "native_vendor_id": "22222222-2222-2222-2222-222222222222",
        "native_disbursement_id": "33333333-3333-3333-3333-333333333333",
        "native_payment_account_id": "44444444-4444-4444-4444-444444444444",
        "native_bill_ids": ["11111111-1111-1111-1111-111111111111"],
        "duplicate_disposition": "UNIQUE_EXISTING_NATIVE_DISBURSEMENT",
        "provider_package_digest": D, "vendor_mapping_digest": D,
        "disbursement_evidence_digest": D, "account_mapping_digest": D,
        "allocation_set_digest": D, "duplicate_exclusion_digest": D,
    }
    return load_binding({**unsigned, "digest": _digest(unsigned)})


def test_exact_billpayment_is_bound_without_mutation():
    draft = parse_billpayment_check(_envelope(), cutoff=date(2026, 12, 1), currency="USD")
    decision = decide_billpayment_check(draft, _binding(draft))
    assert decision.disposition == "BOUND_SOURCE_EVIDENCE_NO_POSTING"
    assert decision.hold_code is None


@pytest.mark.parametrize("envelope", [
    _envelope(void=True),
    _envelope(amount="100.00", lines=[{"Amount": "90.00", "NativeBillId": "11111111-1111-1111-1111-111111111111", "NativeApplicationEvidenceDigest": D, "LinkedTxn": [{"TxnId": "bill-1", "TxnType": "Bill"}]}]),
    _envelope(lines=[{"Amount": "100.00", "NativeBillId": "11111111-1111-1111-1111-111111111111", "NativeApplicationEvidenceDigest": D, "LinkedTxn": []}]),
])
def test_void_partial_or_unlinked_source_fails_closed(envelope):
    with pytest.raises(QboBillPaymentCheckAdmissionError):
        parse_billpayment_check(envelope, cutoff=date(2026, 12, 1), currency="USD")


def test_changed_native_bill_binding_is_held():
    draft = parse_billpayment_check(_envelope(), cutoff=date(2026, 12, 1), currency="USD")
    # Frozen slots intentionally prevent casual mutation; load an independently sealed bad binding.
    unsigned = {
        "contract": "twelvehats.qbo-billpayment-check-binding.v1", "family": draft.family,
        "provider_id": draft.provider_id, "provider_version": draft.provider_version,
        "native_vendor_id": "2", "native_disbursement_id": "3", "native_payment_account_id": "4",
        "native_bill_ids": ["different"], "duplicate_disposition": "UNIQUE_EXISTING_NATIVE_DISBURSEMENT",
        "provider_package_digest": D, "vendor_mapping_digest": D, "disbursement_evidence_digest": D,
        "account_mapping_digest": D, "allocation_set_digest": D, "duplicate_exclusion_digest": D,
    }
    bad = load_binding({**unsigned, "digest": _digest(unsigned)})
    assert decide_billpayment_check(draft, bad).disposition == "HOLD"
