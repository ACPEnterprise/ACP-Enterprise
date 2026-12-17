from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity
from app.qbo_source.deposit_transfer_admission import (
    QboDepositTransferAdmissionError,
    assert_duplicate_disposition,
    historical_cash_draft,
    load_duplicate_exclusion_register,
    load_duplicate_exclusion_register_file,
)


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _snapshot() -> SnapshotIdentity:
    return SnapshotIdentity(
        snapshot_id="snapshot-1",
        realm_id="realm-1",
        environment="production",
        accounting_date_cutoff=date(2026, 12, 1),
        cutoff_timezone="America/New_York",
        started_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        api_minor_version=75,
    )


def _envelope(family: str, payload: dict[str, object]) -> QboSourceEnvelope:
    return QboSourceEnvelope.from_native(
        snapshot=_snapshot(),
        native_entity_type=family,
        native_id=str(payload["Id"]),
        sync_token=str(payload["SyncToken"]),
        payload=payload,
        currency="USD",
    )


def _deposit(*, linked: bool = True) -> QboSourceEnvelope:
    lines: list[dict[str, object]] = [
        {
            "Id": "line-1",
            "DetailType": "DepositLineDetail",
            "Amount": "80.00",
            "DepositLineDetail": {"AccountRef": {"value": "income-1"}},
            "LinkedTxn": (
                [{"TxnId": "payment-1", "TxnType": "Payment"}] if linked else []
            ),
        },
        {
            "Id": "line-2",
            "DetailType": "DepositLineDetail",
            "Amount": "20.00",
            "DepositLineDetail": {"AccountRef": {"value": "income-2"}},
            "LinkedTxn": (
                [{"TxnId": "payment-2", "TxnType": "Payment"}] if linked else []
            ),
        },
    ]
    return _envelope(
        "deposit",
        {
            "Id": "deposit-1",
            "SyncToken": "2",
            "TxnDate": "2026-11-30",
            "DepositToAccountRef": {"value": "bank-1"},
            "TotalAmt": "100.00",
            "Line": lines,
        },
    )


def _transfer() -> QboSourceEnvelope:
    return _envelope(
        "transfer",
        {
            "Id": "transfer-1",
            "SyncToken": "3",
            "TxnDate": "2026-11-29",
            "FromAccountRef": {"value": "bank-1"},
            "ToAccountRef": {"value": "bank-2"},
            "Amount": "250.00",
        },
    )


def _register_record(
    *,
    family: str,
    provider_id: str,
    disposition: str,
    links: list[str],
    related: str | None,
) -> dict[str, object]:
    return {
        "family": family,
        "provider_id": provider_id,
        "disposition": disposition,
        "linked_transaction_ids": links,
        "related_provider_transaction_id": related,
        "evidence_digest": "a" * 64,
    }


def _register(records: list[dict[str, object]]) -> dict[str, object]:
    unsigned: dict[str, object] = {
        "contract": "twelvehats.qbo-deposit-transfer-duplicate-register.v1",
        "realm_id": "realm-1",
        "cutoff": "2026-12-01",
        "source_manifest_sha256": "b" * 64,
        "records": records,
    }
    return {**unsigned, "digest": _digest(unsigned)}


def test_deposit_requires_exact_balanced_lines_and_preserves_links() -> None:
    draft = historical_cash_draft(
        _deposit(), cutoff=date(2026, 12, 1), currency="USD"
    )

    assert draft.family == "deposit"
    assert draft.total == Decimal("100.00")
    assert draft.primary_account_id == "bank-1"
    assert tuple(item.amount for item in draft.legs) == (
        Decimal("80.00"),
        Decimal("20.00"),
    )
    assert draft.legs[0].linked_transaction_ids == ("Payment:payment-1",)


def test_deposit_rejects_unbalanced_lines() -> None:
    envelope = _deposit()
    payload = dict(envelope.raw_payload)
    payload["TotalAmt"] = "101.00"
    conflicting = _envelope("deposit", payload)

    with pytest.raises(QboDepositTransferAdmissionError, match="do_not_tie"):
        historical_cash_draft(
            conflicting, cutoff=date(2026, 12, 1), currency="USD"
        )


def test_deposit_rejects_cash_account_as_source_leg() -> None:
    envelope = _deposit()
    payload = dict(envelope.raw_payload)
    lines = [dict(item) for item in payload["Line"]]  # type: ignore[arg-type]
    lines[0]["DepositLineDetail"] = {"AccountRef": {"value": "bank-1"}}
    payload["Line"] = lines
    conflicting = _envelope("deposit", payload)

    with pytest.raises(QboDepositTransferAdmissionError, match="incomplete"):
        historical_cash_draft(
            conflicting, cutoff=date(2026, 12, 1), currency="USD"
        )


def test_transfer_is_exact_balanced_two_leg_evidence() -> None:
    draft = historical_cash_draft(
        _transfer(), cutoff=date(2026, 12, 1), currency="USD"
    )

    assert draft.family == "transfer"
    assert draft.primary_account_id == "bank-2"
    assert [(item.direction, item.amount) for item in draft.legs] == [
        ("out", Decimal("250.00")),
        ("in", Decimal("250.00")),
    ]


def test_transfer_rejects_same_account() -> None:
    payload = dict(_transfer().raw_payload)
    payload["ToAccountRef"] = {"value": "bank-1"}

    with pytest.raises(QboDepositTransferAdmissionError, match="legs_are_invalid"):
        historical_cash_draft(
            _envelope("transfer", payload),
            cutoff=date(2026, 12, 1),
            currency="USD",
        )


def test_source_currency_and_cutoff_are_fail_closed() -> None:
    payload = dict(_transfer().raw_payload)
    payload["CurrencyRef"] = {"value": "CAD"}
    with pytest.raises(QboDepositTransferAdmissionError, match="payload_currency"):
        historical_cash_draft(
            _envelope("transfer", payload),
            cutoff=date(2026, 12, 1),
            currency="USD",
        )

    with pytest.raises(QboDepositTransferAdmissionError, match="cutoff"):
        historical_cash_draft(
            _transfer(), cutoff=date(2026, 11, 30), currency="USD"
        )


def test_register_is_digest_bound_and_population_unique() -> None:
    records = [
        _register_record(
            family="deposit",
            provider_id="deposit-1",
            disposition="DEPOSIT_OF_EXISTING_RECEIPTS",
            links=["Payment:payment-1", "Payment:payment-2"],
            related=None,
        )
    ]
    parsed = load_duplicate_exclusion_register(_register(records))

    assert parsed.digest == _register(records)["digest"]
    assert parsed.records[0].provider_id == "deposit-1"

    duplicate = _register(records + records)
    with pytest.raises(QboDepositTransferAdmissionError, match="duplicate_source"):
        load_duplicate_exclusion_register(duplicate)

    wrong_contract = _register(records)
    wrong_contract["contract"] = "wrong"
    with pytest.raises(QboDepositTransferAdmissionError, match="contract"):
        load_duplicate_exclusion_register(wrong_contract)


def test_register_file_requires_exact_sha_and_rejects_symlink(
    tmp_path: Path,
) -> None:
    path = tmp_path / "deposit-transfer-duplicate-register.json"
    value = _register(
        [
            _register_record(
                family="transfer",
                provider_id="transfer-1",
                disposition="INTER_ACCOUNT_TRANSFER",
                links=[],
                related="statement-side-1",
            )
        ]
    )
    payload = json.dumps(value, sort_keys=True).encode()
    path.write_bytes(payload)

    parsed = load_duplicate_exclusion_register_file(
        path, expected_sha256=hashlib.sha256(payload).hexdigest()
    )
    assert parsed.digest == value["digest"]

    with pytest.raises(QboDepositTransferAdmissionError, match="file_digest"):
        load_duplicate_exclusion_register_file(path, expected_sha256="0" * 64)

    link = path.parent / "linked-register.json"
    link.symlink_to(path)
    with pytest.raises(QboDepositTransferAdmissionError, match="file_is_invalid"):
        load_duplicate_exclusion_register_file(
            link, expected_sha256=hashlib.sha256(payload).hexdigest()
        )


def test_deposit_links_must_equal_duplicate_register_links() -> None:
    draft = historical_cash_draft(
        _deposit(), cutoff=date(2026, 12, 1), currency="USD"
    )
    record = load_duplicate_exclusion_register(
        _register(
            [
                _register_record(
                    family="deposit",
                    provider_id="deposit-1",
                    disposition="DEPOSIT_OF_EXISTING_RECEIPTS",
                    links=["Payment:payment-1"],
                    related=None,
                )
            ]
        )
    ).records[0]

    with pytest.raises(QboDepositTransferAdmissionError, match="payment_links"):
        assert_duplicate_disposition(draft, record)


def test_unlinked_deposit_requires_unique_external_disposition() -> None:
    draft = historical_cash_draft(
        _deposit(linked=False), cutoff=date(2026, 12, 1), currency="USD"
    )
    parsed = load_duplicate_exclusion_register(
        _register(
            [
                _register_record(
                    family="deposit",
                    provider_id="deposit-1",
                    disposition="UNIQUE_EXTERNAL_DEPOSIT",
                    links=[],
                    related=None,
                )
            ]
        )
    )

    assert_duplicate_disposition(draft, parsed.records[0])


def test_transfer_requires_inter_account_duplicate_disposition_and_counterpart() -> None:
    draft = historical_cash_draft(
        _transfer(), cutoff=date(2026, 12, 1), currency="USD"
    )
    valid = load_duplicate_exclusion_register(
        _register(
            [
                _register_record(
                    family="transfer",
                    provider_id="transfer-1",
                    disposition="INTER_ACCOUNT_TRANSFER",
                    links=[],
                    related="bank-statement-transfer-1",
                )
            ]
        )
    ).records[0]
    assert_duplicate_disposition(draft, valid)

    invalid = load_duplicate_exclusion_register(
        _register(
            [
                _register_record(
                    family="transfer",
                    provider_id="transfer-1",
                    disposition="INTER_ACCOUNT_TRANSFER",
                    links=[],
                    related=None,
                )
            ]
        )
    ).records[0]
    with pytest.raises(QboDepositTransferAdmissionError, match="incomplete"):
        assert_duplicate_disposition(draft, invalid)


def test_ambiguous_or_duplicate_dispositions_are_holds() -> None:
    draft = historical_cash_draft(
        _transfer(), cutoff=date(2026, 12, 1), currency="USD"
    )
    for disposition in ("AMBIGUOUS_HELD", "DUPLICATE_EXISTING_NATIVE"):
        record = load_duplicate_exclusion_register(
            _register(
                [
                    _register_record(
                        family="transfer",
                        provider_id="transfer-1",
                        disposition=disposition,
                        links=[],
                        related="counterpart",
                    )
                ]
            )
        ).records[0]
        with pytest.raises(QboDepositTransferAdmissionError, match="requires_hold"):
            assert_duplicate_disposition(draft, record)
