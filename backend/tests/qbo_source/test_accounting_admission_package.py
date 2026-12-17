import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from app.qbo_source.accounting_admission_package import (
    build_accountant_register,
    build_family_admission_plan,
    payment_decision_record,
    validate_population_reconciliation,
)
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity
from app.qbo_source.population_authority import (
    QboPopulationAuthority,
    QboPopulationControls,
    QboPopulationCounts,
)

SNAPSHOT = SnapshotIdentity(
    snapshot_id="all-county-corrected",
    realm_id="all-county",
    environment="production",
    accounting_date_cutoff=date(2026, 11, 19),
    cutoff_timezone="America/New_York",
    started_at=datetime(2026, 11, 19, tzinfo=timezone.utc),
    api_minor_version=75,
)


def _authority(
    *, unlinked_count: int = 73, unlinked_total: str = "85414.91"
) -> QboPopulationAuthority:
    return QboPopulationAuthority(
        authority_id="synthetic-qbo-population",
        version=1,
        company_id="company-1",
        realm_id="all-county",
        source_run_id="run-1",
        accounting_date_cutoff="2026-11-19",
        currency="USD",
        accounting_basis="accrual",
        source_manifest_sha256="a" * 64,
        bounded_snapshot_sha256="b" * 64,
        counts=QboPopulationCounts(archive=1, bounded=2, bounded_only=1),
        controls=QboPopulationControls(
            invoice_open_balance=Decimal("500584.34"),
            balance_sheet_accounts_receivable=Decimal("399782.43"),
            ar_bridge=Decimal("100801.91"),
            provider_unapplied_amount=Decimal("87544.91"),
            unlinked_payment_count=unlinked_count,
            unlinked_payment_total=Decimal(unlinked_total),
        ),
        approved_by="synthetic-reviewer",
        approved_at="2026-12-16T00:00:00Z",
        authority_digest="c" * 64,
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


def _population_evidence(records: list[dict[str, object]]) -> dict[str, object]:
    counts: dict[str, int] = {}
    for row in records:
        family = str(row["family"])
        counts[family] = counts.get(family, 0) + 1
    value: dict[str, object] = {
        "contract": "all-county-qbo-population-reconciliation/v1",
        "scope": {
            "source_run_id": "run-1",
            "realm_id": "all-county",
            "accounting_date_cutoff": "2026-11-19",
            "source_manifest_sha256": "a" * 64,
            "bounded_snapshot_sha256": "b" * 64,
        },
        "family_counts": counts,
        "records": records,
    }
    value["reconciliation_digest"] = hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    return value


def _population_envelopes() -> tuple[tuple[str, QboSourceEnvelope], ...]:
    return tuple(
        (
            digest * 64,
            QboSourceEnvelope.from_native(
                snapshot=SNAPSHOT,
                native_entity_type=family,
                native_id=identity,
                payload={"Id": identity},
            ),
        )
        for digest, family, identity in (
            ("a", "account", "account-1"),
            ("b", "invoice", "invoice-1"),
        )
    )


def test_population_reconciliation_requires_exact_family_and_identity_sets() -> None:
    evidence = _population_evidence(
        [
            {
                "family": "account",
                "provider_id": "account-1",
                "disposition": "MATCHED_ARCHIVE",
                "archive_identity": "archive-account-1",
            },
            {
                "family": "invoice",
                "provider_id": "invoice-1",
                "disposition": "BOUNDED_ONLY_EXPLAINED",
                "reason": "new corrected acquisition evidence",
            },
        ]
    )
    validated = validate_population_reconciliation(
        _population_envelopes(),
        evidence,
        source_run_id="run-1",
        realm_id="all-county",
        accounting_date_cutoff="2026-11-19",
        source_manifest_sha256="a" * 64,
        bounded_snapshot_sha256="b" * 64,
        expected_archive_records=1,
        expected_bounded_records=2,
    )
    assert validated["family_counts"] == {"account": 1, "invoice": 1}


def test_population_reconciliation_rejects_shifted_family_with_same_total() -> None:
    evidence = _population_evidence(
        [
            {
                "family": "account",
                "provider_id": "account-1",
                "disposition": "MATCHED_ARCHIVE",
                "archive_identity": "archive-account-1",
            },
            {
                "family": "invoice",
                "provider_id": "invoice-1",
                "disposition": "BOUNDED_ONLY_EXPLAINED",
                "reason": "new evidence",
            },
        ]
    )
    evidence["family_counts"] = {"account": 2}
    unsigned = dict(evidence)
    unsigned.pop("reconciliation_digest")
    evidence["reconciliation_digest"] = hashlib.sha256(
        json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with pytest.raises(ValueError, match="family_counts_mismatch"):
        validate_population_reconciliation(
            _population_envelopes(),
            evidence,
            source_run_id="run-1",
            realm_id="all-county",
            accounting_date_cutoff="2026-11-19",
            source_manifest_sha256="a" * 64,
            bounded_snapshot_sha256="b" * 64,
            expected_archive_records=1,
            expected_bounded_records=2,
        )


def test_population_reconciliation_rejects_missing_bounded_only_disposition() -> None:
    evidence = _population_evidence(
        [
            {
                "family": family,
                "provider_id": identity,
                "disposition": "MATCHED_ARCHIVE",
                "archive_identity": f"archive-{identity}",
            }
            for family, identity in (("account", "account-1"), ("invoice", "invoice-1"))
        ]
    )
    with pytest.raises(ValueError, match="archive_count_mismatch"):
        validate_population_reconciliation(
            _population_envelopes(),
            evidence,
            source_run_id="run-1",
            realm_id="all-county",
            accounting_date_cutoff="2026-11-19",
            source_manifest_sha256="a" * 64,
            bounded_snapshot_sha256="b" * 64,
            expected_archive_records=1,
            expected_bounded_records=2,
        )


def test_population_reconciliation_rejects_wrong_custody_scope() -> None:
    evidence = _population_evidence(
        [
            {
                "family": "account",
                "provider_id": "account-1",
                "disposition": "MATCHED_ARCHIVE",
                "archive_identity": "archive-account-1",
            },
            {
                "family": "invoice",
                "provider_id": "invoice-1",
                "disposition": "BOUNDED_ONLY_EXPLAINED",
                "reason": "new evidence",
            },
        ]
    )
    with pytest.raises(ValueError, match="scope_mismatch"):
        validate_population_reconciliation(
            _population_envelopes(),
            evidence,
            source_run_id="different-run",
            realm_id="all-county",
            accounting_date_cutoff="2026-11-19",
            source_manifest_sha256="a" * 64,
            bounded_snapshot_sha256="b" * 64,
            expected_archive_records=1,
            expected_bounded_records=2,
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
        authority=_authority(),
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
            authority=_authority(),
        )


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("provider_unapplied_amount", Decimal("NaN"), "archive_control_invalid"),
        ("invoice_open_balance", Decimal("Infinity"), "archive_control_invalid"),
        ("balance_sheet_ar", Decimal("399782.431"), "archive_control_invalid"),
    ],
)
def test_register_rejects_nonfinite_or_ambiguous_archive_controls(
    field: str, value: Decimal, error: str
) -> None:
    values = {
        "invoice_open_balance": Decimal("500584.34"),
        "balance_sheet_ar": Decimal("399782.43"),
        "provider_unapplied_amount": Decimal("87544.91"),
    }
    values[field] = value
    with pytest.raises(ValueError, match=error):
        build_accountant_register(
            [],
            **values,
            authority=_authority(unlinked_count=0, unlinked_total="0.00"),
        )


def test_register_rejects_equally_shifted_ar_controls() -> None:
    with pytest.raises(ValueError, match="qbo_archive_control_mismatch"):
        build_accountant_register(
            [],
            invoice_open_balance=Decimal("500585.34"),
            balance_sheet_ar=Decimal("399783.43"),
            provider_unapplied_amount=Decimal("87544.91"),
            authority=_authority(unlinked_count=0, unlinked_total="0.00"),
        )


def test_family_plan_separates_exact_bindings_from_contract_holds() -> None:
    account = QboSourceEnvelope.from_native(
        snapshot=SNAPSHOT,
        native_entity_type="account",
        native_id="account-1",
        payload={"Id": "account-1"},
        currency="USD",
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
        "ADMIT_SOURCE_BACKED_NATIVE_ACCOUNTS"
    )
    assert by_family["invoice"]["disposition"] == (
        "HOLD_PENDING_NATIVE_TRANSACTION_CONTRACT"
    )
    assert by_family["invoice"]["readiness_state"] == "HOLD"
    assert by_family["invoice"]["native_application_authority"] == "none"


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
            authority=_authority(),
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


def test_payment_decision_binds_payment_date_fallback() -> None:
    payment = _payment(
        "fallback-date",
        "1.00",
        overrides={"TxnDate": None, "PaymentDate": "2026-01-03"},
    )
    record = payment_decision_record("a" * 64, payment)
    assert record is not None
    assert record["transaction_date"] == "2026-01-03"
    assert record["transaction_date_field"] == "PaymentDate"


def test_register_binds_payment_date_fallback_for_all_73_rows() -> None:
    envelopes = [
        (
            f"{index:064x}",
            _payment(
                str(index),
                "1000.00",
                overrides={"TxnDate": None, "PaymentDate": "2026-01-02"},
            ),
        )
        for index in range(1, 73)
    ]
    envelopes.append(
        (
            f"{73:064x}",
            _payment(
                "73",
                "13414.91",
                overrides={"TxnDate": None, "PaymentDate": "2026-01-03"},
            ),
        )
    )
    register = build_accountant_register(
        envelopes,
        invoice_open_balance=Decimal("500584.34"),
        balance_sheet_ar=Decimal("399782.43"),
        provider_unapplied_amount=Decimal("87544.91"),
        authority=_authority(),
    )
    assert {row["transaction_date_field"] for row in register["payment_decisions"]} == {
        "PaymentDate"
    }
    assert register["payment_decisions"][-1]["transaction_date"] == "2026-01-03"


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        (
            {"TxnDate": "2026-11-20"},
            "qbo_payment_transaction_date_after_cutoff",
        ),
        ({"TxnDate": None, "Date": "2026-01-02"}, "transaction_date_missing"),
        ({"TxnDate": "not-a-date"}, "transaction_date_invalid"),
    ],
)
def test_payment_decision_revalidates_transaction_date(
    overrides: dict[str, object], error: str
) -> None:
    with pytest.raises((ValueError, RuntimeError), match=error):
        payment_decision_record(
            "a" * 64,
            _payment("date-invalid", "1.00", overrides=overrides),
        )
