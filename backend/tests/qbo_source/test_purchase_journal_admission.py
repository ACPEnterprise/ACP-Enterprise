from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity
from app.qbo_source.purchase_journal_admission import (
    PurchaseItemAuthority,
    PurchaseJournalBindingReceipt,
    QboPurchaseJournalAdmissionError,
    load_purchase_journal_binding_receipt,
    purchase_journal_draft,
)
from app.qbo_source.purchase_journal_router import (
    QboHistoricalPurchaseJournalAdmissionRequest,
    admit_qbo_historical_purchase_journal_evidence,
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


def _envelope(family: str, payload: dict[str, object]) -> QboSourceEnvelope:
    return QboSourceEnvelope.from_native(
        snapshot=_snapshot(),
        native_entity_type=family,
        native_id=str(payload["Id"]),
        sync_token=str(payload["SyncToken"]),
        payload=payload,
        currency="USD",
    )


def _purchase(**changes: object) -> QboSourceEnvelope:
    payload: dict[str, object] = {
        "Id": "purchase-1",
        "SyncToken": "9",
        "TxnDate": "2026-11-30",
        "PaymentType": "CreditCard",
        "AccountRef": {"value": "card-1"},
        "EntityRef": {"value": "vendor-1", "type": "Vendor"},
        "CurrencyRef": {"value": "USD"},
        "TotalAmt": "150.00",
        "TxnTaxDetail": {"TotalTax": "0.00"},
        "Line": [
            {
                "Id": "line-1",
                "Amount": "100.00",
                "DetailType": "AccountBasedExpenseLineDetail",
                "AccountBasedExpenseLineDetail": {
                    "AccountRef": {"value": "expense-1"},
                    "ClassRef": {"value": "class-1"},
                    "TaxCodeRef": {"value": "NON"},
                },
            },
            {
                "Id": "line-2",
                "Amount": "50.00",
                "DetailType": "ItemBasedExpenseLineDetail",
                "ItemBasedExpenseLineDetail": {
                    "ItemRef": {"value": "item-1"},
                    "DepartmentRef": {"value": "location-1"},
                },
            },
        ],
    }
    payload.update(changes)
    return _envelope("purchase", payload)


def _journal(**changes: object) -> QboSourceEnvelope:
    payload: dict[str, object] = {
        "Id": "journal-1",
        "SyncToken": "3",
        "TxnDate": "2026-11-29",
        "CurrencyRef": {"value": "USD"},
        "Line": [
            {
                "Id": "debit-1",
                "Amount": "75.00",
                "DetailType": "JournalEntryLineDetail",
                "JournalEntryLineDetail": {
                    "PostingType": "Debit",
                    "AccountRef": {"value": "expense-1"},
                    "ClassRef": {"value": "class-1"},
                },
            },
            {
                "Id": "credit-1",
                "Amount": "75.00",
                "DetailType": "JournalEntryLineDetail",
                "JournalEntryLineDetail": {
                    "PostingType": "Credit",
                    "AccountRef": {"value": "liability-1"},
                },
            },
        ],
    }
    payload.update(changes)
    return _envelope("journal_entry", payload)


def test_purchase_parses_exact_payee_accounts_item_and_balancing_leg() -> None:
    draft = purchase_journal_draft(
        _purchase(),
        cutoff=date(2026, 12, 1),
        currency="USD",
        items={
            "item-1": PurchaseItemAuthority(
                "item-1", "4", "a" * 64, "inventory-expense-1"
            )
        },
    )

    assert draft.total == Decimal("150.00")
    assert draft.source_payee_id == "vendor-1"
    assert [(item.direction, item.source_account_id, item.amount) for item in draft.lines] == [
        ("debit", "expense-1", Decimal("100.00")),
        ("debit", "inventory-expense-1", Decimal("50.00")),
        ("credit", "card-1", Decimal("150.00")),
    ]
    assert draft.lines[0].source_class_id == "class-1"
    assert draft.lines[1].source_location_id == "location-1"


def test_journal_requires_exact_balanced_debit_credit_lines() -> None:
    draft = purchase_journal_draft(
        _journal(), cutoff=date(2026, 12, 1), currency="USD"
    )
    assert draft.total == Decimal("75.00")
    assert [line.direction for line in draft.lines] == ["debit", "credit"]

    unbalanced = _journal(
        Line=[
            {
                "Id": "d",
                "Amount": "75.00",
                "DetailType": "JournalEntryLineDetail",
                "JournalEntryLineDetail": {
                    "PostingType": "Debit",
                    "AccountRef": {"value": "expense-1"},
                },
            },
            {
                "Id": "c",
                "Amount": "74.99",
                "DetailType": "JournalEntryLineDetail",
                "JournalEntryLineDetail": {
                    "PostingType": "Credit",
                    "AccountRef": {"value": "liability-1"},
                },
            },
        ]
    )
    with pytest.raises(QboPurchaseJournalAdmissionError, match="unbalanced"):
        purchase_journal_draft(
            unbalanced, cutoff=date(2026, 12, 1), currency="USD"
        )


@pytest.mark.parametrize(
    ("envelope", "reason"),
    [
        (_purchase(TxnTaxDetail={"TotalTax": "5.00"}), "tax_mapping"),
        (_purchase(EntityRef={}), "header_is_invalid"),
        (
            _purchase(
                Line=[
                    {
                        "Id": "discount",
                        "Amount": "150.00",
                        "DetailType": "DiscountLineDetail",
                        "DiscountLineDetail": {},
                    }
                ]
            ),
            "line_type_is_unsupported",
        ),
        (
            _journal(
                Line=[
                    {
                        "Id": "d",
                        "Amount": "75.00",
                        "DetailType": "JournalEntryLineDetail",
                        "JournalEntryLineDetail": {
                            "PostingType": "Debit",
                            "AccountRef": {"value": "expense-1"},
                            "Entity": {"EntityRef": {"value": "vendor-1"}},
                        },
                    },
                    {
                        "Id": "c",
                        "Amount": "75.00",
                        "DetailType": "JournalEntryLineDetail",
                        "JournalEntryLineDetail": {
                            "PostingType": "Credit",
                            "AccountRef": {"value": "liability-1"},
                        },
                    },
                ]
            ),
            "entity_mapping_requires_separate_authority",
        ),
    ],
)
def test_unsupported_or_incomplete_records_fail_closed(
    envelope: QboSourceEnvelope, reason: str
) -> None:
    with pytest.raises(QboPurchaseJournalAdmissionError, match=reason):
        purchase_journal_draft(
            envelope,
            cutoff=date(2026, 12, 1),
            currency="USD",
            items={
                "item-1": PurchaseItemAuthority(
                    "item-1", "4", "a" * 64, "inventory-expense-1"
                )
            },
        )


def _binding(family: str, provider: str, *, purchase: bool) -> dict[str, object]:
    line_mappings: list[dict[str, object]] = []
    for position in range(1, 4 if purchase else 3):
        mapping: dict[str, object] = {
            "position": position,
            "source_class_id": "class-1" if position == 1 else None,
            "native_class_id": str(uuid4()) if position == 1 else None,
            "source_location_id": "location-1" if purchase and position == 2 else None,
            "native_location_id": str(uuid4()) if purchase and position == 2 else None,
        }
        mapping["dimension_mapping_digest"] = _digest(mapping)
        line_mappings.append(mapping)
    value: dict[str, object] = {
        "family": family,
        "provider_transaction_id": provider,
        "provider_version": "9" if purchase else "3",
        "source_digest": "c" * 64,
        "line_mappings": line_mappings,
        "duplicate_disposition": "NO_CONFLICTING_NATIVE_TRANSACTION",
        "duplicate_exclusion_digest": "d" * 64,
    }
    if purchase:
        value.update(
            {
                "source_payee_id": "vendor-1",
                "native_payee_id": str(uuid4()),
                "payee_type": "vendor",
                "payee_mapping_digest": "e" * 64,
            }
        )
    value["binding_digest"] = _digest(value)
    return value


def _receipt() -> PurchaseJournalBindingReceipt:
    exact = (
        _binding("purchase", "purchase-1", purchase=True),
        _binding("journal_entry", "journal-1", purchase=False),
    )
    payload: dict[str, object] = {
        "contract": "twelvehats.qbo-purchase-journal-binding-receipt.v1",
        "company_id": str(uuid4()),
        "branch_id": str(uuid4()),
        "realm_id": "realm-1",
        "cutoff": "2026-12-01",
        "currency": "USD",
        "source_manifest_sha256": "a" * 64,
        "family_plan_digest": "b" * 64,
        "exact_bindings": list(exact),
        "held_records": [],
    }
    return PurchaseJournalBindingReceipt(
        company_id=str(payload["company_id"]),
        branch_id=str(payload["branch_id"]),
        realm_id="realm-1",
        cutoff="2026-12-01",
        currency="USD",
        source_manifest_sha256="a" * 64,
        family_plan_digest="b" * 64,
        exact_bindings=exact,
        held_records=(),
        digest=_digest(payload),
    )


def test_binding_receipt_binds_payee_dimensions_duplicates_and_digest() -> None:
    _receipt().verify()

    receipt = _receipt()
    changed = [dict(item) for item in receipt.exact_bindings]
    changed[0]["duplicate_exclusion_digest"] = "f" * 64
    invalid = PurchaseJournalBindingReceipt(
        company_id=receipt.company_id,
        branch_id=receipt.branch_id,
        realm_id=receipt.realm_id,
        cutoff=receipt.cutoff,
        currency=receipt.currency,
        source_manifest_sha256=receipt.source_manifest_sha256,
        family_plan_digest=receipt.family_plan_digest,
        exact_bindings=tuple(changed),
        held_records=receipt.held_records,
        digest=receipt.digest,
    )
    with pytest.raises(QboPurchaseJournalAdmissionError, match="receipt_digest"):
        invalid.verify()


def test_binding_receipt_loader_requires_exact_file_hash(tmp_path) -> None:
    receipt = _receipt()
    value = {
        "contract": "twelvehats.qbo-purchase-journal-binding-receipt.v1",
        "company_id": receipt.company_id,
        "branch_id": receipt.branch_id,
        "realm_id": receipt.realm_id,
        "cutoff": receipt.cutoff,
        "currency": receipt.currency,
        "source_manifest_sha256": receipt.source_manifest_sha256,
        "family_plan_digest": receipt.family_plan_digest,
        "exact_bindings": list(receipt.exact_bindings),
        "held_records": list(receipt.held_records),
        "digest": receipt.digest,
    }
    path = tmp_path / "purchase-journal-binding-receipt.json"
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    path.write_bytes(payload)
    loaded = load_purchase_journal_binding_receipt(
        path, expected_sha256=hashlib.sha256(payload).hexdigest()
    )
    assert loaded.digest == receipt.digest
    with pytest.raises(QboPurchaseJournalAdmissionError, match="sha256_mismatch"):
        load_purchase_journal_binding_receipt(path, expected_sha256="0" * 64)


@pytest.mark.asyncio
async def test_endpoint_fails_closed_while_protected_receipt_is_unconfigured() -> None:
    token = "a" * 64
    response = await admit_qbo_historical_purchase_journal_evidence(
        QboHistoricalPurchaseJournalAdmissionRequest(
            source_manifest_sha256=token,
            bounded_snapshot_sha256=token,
            admission_plan_sha256=token,
            admission_plan_digest=token,
            family_plan_digest=token,
            binding_receipt_file_sha256=token,
            binding_receipt_digest=token,
        ),
        SimpleNamespace(company=SimpleNamespace(id=uuid4())),
        None,  # type: ignore[arg-type]
    )
    assert response.status_code == 409
    assert b"could not be admitted safely" in response.body
