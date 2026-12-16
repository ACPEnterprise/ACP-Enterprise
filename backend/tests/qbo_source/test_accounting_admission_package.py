from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from app.qbo_source.accounting_admission_package import (
    build_accountant_register,
    build_family_admission_plan,
    payment_decision_record,
)
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity

SNAPSHOT = SnapshotIdentity(
    snapshot_id="all-county-corrected",
    realm_id="all-county",
    environment="production",
    accounting_date_cutoff=date(2026, 11, 19),
    cutoff_timezone="America/New_York",
    started_at=datetime(2026, 11, 19, tzinfo=timezone.utc),
    api_minor_version=75,
)


def _payment(
    identity: str,
    amount: str,
    *,
    linked: bool = False,
    overrides: dict[str, object] | None = None,
) -> QboSourceEnvelope:
    payload: dict[str, object] = {
        "Id": identity,
        "TxnDate": "2026-01-02",
        "TotalAmt": amount,
        "UnappliedAmt": amount,
        "CurrencyRef": {"value": "USD"},
        "CustomerRef": {"value": f"customer-{identity}", "name": "Synthetic"},
    }
    if linked:
        payload["Line"] = [
            {"LinkedTxn": [{"TxnType": "Invoice", "TxnId": "invoice-1"}]}
        ]
    payload.update(overrides or {})
    return QboSourceEnvelope.from_native(
        snapshot=SNAPSHOT,
        native_entity_type="payment",
        native_id=identity,
        payload=payload,
        acquired_at=datetime(2026, 11, 19, tzinfo=timezone.utc),
    )


def test_register_contains_every_unlinked_payment_and_preserves_hold() -> None:
    envelopes = [
        (f"{index:064x}", _payment(str(index), "1000.00")) for index in range(1, 73)
    ]
    envelopes.append((f"{73:064x}", _payment("73", "13414.91")))
    envelopes.append((f"{74:064x}", _payment("linked", "45.00", linked=True)))

    register = build_accountant_register(
        envelopes,
        invoice_open_balance=Decimal("500584.34"),
        balance_sheet_ar=Decimal("399782.43"),
        provider_unapplied_amount=Decimal("87544.91"),
    )

    assert register["decision_count"] == 74
    assert len(register["payment_decisions"]) == 73
    assert register["aggregate_ar_bridge"]["bridge_difference"] == "100801.91"
    assert register["payment_decisions"][0]["proposed_treatment"] == (
        "HOLD_PENDING_ACCOUNTANT"
    )


def test_register_fails_closed_when_payment_population_changes() -> None:
    with pytest.raises(ValueError, match="unlinked_payment_count_mismatch"):
        build_accountant_register(
            [("a" * 64, _payment("1", "1.00"))],
            invoice_open_balance=Decimal("500584.34"),
            balance_sheet_ar=Decimal("399782.43"),
            provider_unapplied_amount=Decimal("87544.91"),
        )


def test_family_plan_separates_exact_bindings_from_contract_holds() -> None:
    account = QboSourceEnvelope.from_native(
        snapshot=SNAPSHOT,
        native_entity_type="account",
        native_id="account-1",
        payload={"Id": "account-1"},
    )
    invoice = QboSourceEnvelope.from_native(
        snapshot=SNAPSHOT,
        native_entity_type="invoice",
        native_id="invoice-1",
        payload={"Id": "invoice-1"},
    )

    plan = build_family_admission_plan((("a" * 64, account), ("b" * 64, invoice)))

    by_family = {item["family"]: item for item in plan["families"]}
    assert by_family["account"]["disposition"] == (
        "ADMIT_ONLY_EXACT_EXISTING_NATIVE_BINDINGS"
    )
    assert by_family["invoice"]["disposition"] == (
        "HOLD_PENDING_NATIVE_TRANSACTION_CONTRACT"
    )


def test_linked_payment_needs_no_unlinked_decision() -> None:
    assert payment_decision_record("a" * 64, _payment("1", "20", linked=True)) is None


def test_register_rejects_duplicate_payment_provider_identity() -> None:
    duplicate = _payment("same-provider-id", "1.00")
    with pytest.raises(ValueError, match="duplicate_qbo_payment_provider_identity"):
        build_accountant_register(
            (("a" * 64, duplicate), ("b" * 64, duplicate)),
            invoice_open_balance=Decimal("500584.34"),
            balance_sheet_ar=Decimal("399782.43"),
            provider_unapplied_amount=Decimal("87544.91"),
        )


@pytest.mark.parametrize(
    "field,value",
    [("TotalAmt", None), ("TotalAmt", "NaN"), ("UnappliedAmt", None)],
)
def test_payment_decision_rejects_missing_or_invalid_amount(
    field: str, value: object
) -> None:
    payment = _payment("invalid-amount", "1.00", overrides={field: value})
    with pytest.raises(ValueError, match="qbo_payment_amount_invalid"):
        payment_decision_record("a" * 64, payment)


@pytest.mark.parametrize(
    "currency,error",
    [
        (None, "qbo_payment_currency_invalid"),
        ({"value": "EU"}, "qbo_payment_currency_invalid"),
        ({"value": "EUR"}, "qbo_payment_currency_unsupported"),
    ],
)
def test_payment_decision_rejects_missing_invalid_or_unsupported_currency(
    currency: object, error: str
) -> None:
    payment = _payment("invalid-currency", "1.00", overrides={"CurrencyRef": currency})
    with pytest.raises(ValueError, match=error):
        payment_decision_record("a" * 64, payment)


def test_payment_decision_rejects_empty_invoice_link() -> None:
    payment = _payment(
        "empty-link",
        "1.00",
        overrides={"Line": [{"LinkedTxn": [{"TxnType": "Invoice", "TxnId": ""}]}]},
    )
    with pytest.raises(ValueError, match="qbo_payment_invoice_link_invalid"):
        payment_decision_record("a" * 64, payment)


def test_linked_payment_does_not_bypass_amount_or_currency_validation() -> None:
    payment = _payment(
        "linked-invalid",
        "1.00",
        linked=True,
        overrides={"TotalAmt": None},
    )
    with pytest.raises(ValueError, match="qbo_payment_amount_invalid"):
        payment_decision_record("a" * 64, payment)


def test_zero_unapplied_amount_is_valid_payment_evidence() -> None:
    payment = _payment(
        "fully-applied", "1.00", linked=True, overrides={"UnappliedAmt": "0.00"}
    )
    assert payment_decision_record("a" * 64, payment) is None


def test_payment_decision_rejects_sub_cent_precision() -> None:
    payment = _payment("sub-cent", "1.005")
    with pytest.raises(ValueError, match="qbo_payment_amount_invalid"):
        payment_decision_record("a" * 64, payment)


def test_payment_decision_rejects_unapplied_amount_above_total() -> None:
    payment = _payment("over-unapplied", "1.00", overrides={"UnappliedAmt": "2.00"})
    with pytest.raises(ValueError, match="qbo_payment_unapplied_exceeds_total"):
        payment_decision_record("a" * 64, payment)
