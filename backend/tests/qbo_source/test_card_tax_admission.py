from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from app.qbo_source.card_tax_admission import (
    QboCardTaxAdmissionError,
    assert_card_tax_authority,
    historical_card_tax_draft,
    load_card_tax_binding_receipt,
)
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _snapshot() -> SnapshotIdentity:
    return SnapshotIdentity(snapshot_id="snapshot-1", realm_id="realm-1", environment="production", accounting_date_cutoff=date(2026, 12, 1), cutoff_timezone="America/New_York", started_at=datetime(2026, 12, 1, tzinfo=timezone.utc), api_minor_version=75)


def _envelope(family: str, payload: dict[str, object]) -> QboSourceEnvelope:
    return QboSourceEnvelope.from_native(snapshot=_snapshot(), native_entity_type=family, native_id=str(payload["Id"]), sync_token=str(payload["SyncToken"]), payload=payload, currency="USD")


def _card() -> QboSourceEnvelope:
    return _envelope("credit_card_payment", {"Id": "ccp-1", "SyncToken": "4", "TxnDate": "2026-11-25", "Amount": "125.50", "BankAccountRef": {"value": "bank-1"}, "CreditCardAccountRef": {"value": "card-1"}})


def _tax() -> QboSourceEnvelope:
    return _envelope("tax_payment", {"Id": "tax-1", "SyncToken": "2", "TxnDate": "2026-11-30", "Amount": "450.00", "BankAccountRef": {"value": "bank-1"}, "TaxLiabilityAccountRef": {"value": "tax-liability-1"}, "TaxAgencyRef": {"value": "agency-1"}, "TaxPeriodStart": "2026-10-01", "TaxPeriodEnd": "2026-10-31"})


def _record(family: str, provider_id: str, source_digest: str, accounts: tuple[str, str], *, tax: bool = False) -> dict[str, object]:
    value: dict[str, object] = {"family": family, "provider_id": provider_id, "disposition": "ADMIT_EXACT_SOURCE_EVIDENCE", "source_digest": source_digest, "account_mapping_digests": {key: _digest({"account": key}) for key in accounts}, "duplicate_exclusion_digest": "d" * 64, "tax_agency_source_id": "agency-1" if tax else None, "tax_period_start": "2026-10-01" if tax else None, "tax_period_end": "2026-10-31" if tax else None, "tax_liability_evidence_digest": "e" * 64 if tax else None}
    value["record_digest"] = _digest(value)
    return value


def _receipt(records: list[dict[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {"contract": "twelvehats.qbo-card-tax-payment-binding-receipt.v1", "realm_id": "realm-1", "cutoff": "2026-12-01", "currency": "USD", "source_manifest_sha256": "a" * 64, "records": records}
    value["digest"] = _digest(value)
    return value


def test_card_payment_is_balanced_liability_to_bank_evidence() -> None:
    draft = historical_card_tax_draft(_card(), cutoff=date(2026, 12, 1), currency="USD")
    assert draft.total == Decimal("125.50")
    assert [(item.source_account_id, item.direction, item.amount) for item in draft.legs] == [("card-1", "debit", Decimal("125.50")), ("bank-1", "credit", Decimal("125.50"))]


def test_card_payment_rejects_same_account() -> None:
    envelope = _card()
    payload = dict(envelope.raw_payload)
    payload["CreditCardAccountRef"] = {"value": "bank-1"}
    with pytest.raises(QboCardTaxAdmissionError, match="accounts_are_invalid"):
        historical_card_tax_draft(_envelope("credit_card_payment", payload), cutoff=date(2026, 12, 1), currency="USD")


def test_tax_payment_requires_agency_period_and_liability() -> None:
    draft = historical_card_tax_draft(_tax(), cutoff=date(2026, 12, 1), currency="USD")
    assert draft.tax_agency_source_id == "agency-1"
    assert draft.tax_period_end == date(2026, 10, 31)
    payload = dict(_tax().raw_payload)
    payload.pop("TaxAgencyRef")
    with pytest.raises(QboCardTaxAdmissionError, match="authority_is_incomplete"):
        historical_card_tax_draft(_envelope("tax_payment", payload), cutoff=date(2026, 12, 1), currency="USD")


def test_binding_receipt_is_canonical_and_exact() -> None:
    card = _card()
    tax = _tax()
    receipt = load_card_tax_binding_receipt(_receipt([_record("credit_card_payment", "ccp-1", card.raw_sha256, ("card-1", "bank-1")), _record("tax_payment", "tax-1", tax.raw_sha256, ("tax-liability-1", "bank-1"), tax=True)]))
    receipt.verify()
    assert_card_tax_authority(historical_card_tax_draft(tax, cutoff=date(2026, 12, 1), currency="USD"), receipt.records[1])


def test_binding_receipt_rejects_changed_tax_period() -> None:
    tax = _tax()
    record = _record("tax_payment", "tax-1", tax.raw_sha256, ("tax-liability-1", "bank-1"), tax=True)
    record["tax_period_end"] = "2026-11-30"
    record["record_digest"] = _digest({key: value for key, value in record.items() if key != "record_digest"})
    receipt = load_card_tax_binding_receipt(_receipt([record]))
    with pytest.raises(QboCardTaxAdmissionError, match="tax_period_or_agency_conflicts"):
        assert_card_tax_authority(historical_card_tax_draft(tax, cutoff=date(2026, 12, 1), currency="USD"), receipt.records[0])


def test_duplicate_or_ambiguous_disposition_holds_record() -> None:
    card = _card()
    record = _record("credit_card_payment", "ccp-1", card.raw_sha256, ("card-1", "bank-1"))
    record["disposition"] = "DUPLICATE_EXISTING_NATIVE"
    record["record_digest"] = _digest({key: value for key, value in record.items() if key != "record_digest"})
    receipt = load_card_tax_binding_receipt(_receipt([record]))
    with pytest.raises(QboCardTaxAdmissionError, match="requires_hold"):
        assert_card_tax_authority(historical_card_tax_draft(card, cutoff=date(2026, 12, 1), currency="USD"), receipt.records[0])
