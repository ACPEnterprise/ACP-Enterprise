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


def _payment(identity: str, amount: str, *, linked: bool = False) -> QboSourceEnvelope:
    payload: dict[str, object] = {
        "Id": identity,
        "TxnDate": "2026-01-02",
        "TotalAmt": amount,
        "UnappliedAmt": amount,
        "CustomerRef": {"value": f"customer-{identity}", "name": "Synthetic"},
    }
    if linked:
        payload["Line"] = [
            {"LinkedTxn": [{"TxnType": "Invoice", "TxnId": "invoice-1"}]}
        ]
    return QboSourceEnvelope.from_native(
        snapshot=SNAPSHOT,
        native_entity_type="payment",
        native_id=identity,
        payload=payload,
        acquired_at=datetime(2026, 11, 19, tzinfo=timezone.utc),
    )


def test_register_contains_every_unlinked_payment_and_preserves_hold() -> None:
    envelopes = [
        (f"{index:064x}", _payment(str(index), "1000.00"))
        for index in range(1, 73)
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
