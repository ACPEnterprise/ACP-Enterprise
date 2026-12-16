from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.qbo_source import router
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity
from app.qbo_source.historical_invoice_admission import (
    QboHistoricalInvoiceAdmissionError,
    historical_invoice_draft,
    item_income_authorities,
)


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


def _invoice(**changes: object) -> QboSourceEnvelope:
    payload: dict[str, object] = {
        "Id": "invoice-1",
        "SyncToken": "4",
        "CustomerRef": {"value": "customer-1"},
        "TxnDate": "2026-11-30",
        "CurrencyRef": {"value": "USD"},
        "TotalAmt": "125.00",
        "Balance": "25.00",
        "TxnTaxDetail": {"TotalTax": "0.00"},
        "Line": [
            {
                "Id": "line-1",
                "DetailType": "SalesItemLineDetail",
                "Description": "Leak detection",
                "Amount": "100.00",
                "SalesItemLineDetail": {
                    "ItemRef": {"value": "item-1"},
                    "Qty": "1",
                    "UnitPrice": "100.00",
                },
            },
            {
                "Id": "line-2",
                "DetailType": "SalesItemLineDetail",
                "Description": "Material",
                "Amount": "25.00",
                "SalesItemLineDetail": {
                    "ItemRef": {"value": "item-2"},
                    "Qty": "2",
                    "UnitPrice": "12.50",
                },
            },
            {"DetailType": "SubTotalLineDetail", "Amount": "125.00"},
        ],
    }
    payload.update(changes)
    return QboSourceEnvelope.from_native(
        snapshot=_snapshot(),
        native_entity_type="invoice",
        native_id="invoice-1",
        sync_token="4",
        payload=payload,
        currency="USD",
    )


def _item(item_id: str, account_id: str, *, version: str = "2") -> QboSourceEnvelope:
    return QboSourceEnvelope.from_native(
        snapshot=_snapshot(),
        native_entity_type="item",
        native_id=item_id,
        sync_token=version,
        payload={
            "Id": item_id,
            "SyncToken": version,
            "Type": "Service",
            "IncomeAccountRef": {"value": account_id},
        },
        currency="USD",
    )


def test_parses_exact_zero_tax_invoice_and_current_item_mappings() -> None:
    invoice = _invoice()
    draft = historical_invoice_draft(invoice, cutoff=date(2026, 12, 1), currency="USD")
    mappings = item_income_authorities(
        (("a", _item("item-1", "income-1")), ("b", _item("item-2", "income-2"))),
        cutoff=date(2026, 12, 1),
        currency="USD",
    )

    assert draft.provider_version == "4"
    assert draft.total == Decimal("125.00")
    assert draft.open_amount == Decimal("25.00")
    assert [line.source_line_id for line in draft.lines] == ["line-1", "line-2"]
    assert mappings["item-1"].source_account_id == "income-1"
    assert len(mappings["item-1"].source_digest) == 64


@pytest.mark.parametrize(
    ("change", "reason"),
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
        ({"CustomerRef": {}}, "header_is_invalid"),
        ({"TxnDate": "2026-12-02"}, "header_is_invalid"),
    ],
)
def test_holds_tax_discount_missing_parent_and_future_invoice(
    change: dict[str, object], reason: str
) -> None:
    with pytest.raises(QboHistoricalInvoiceAdmissionError, match=reason):
        historical_invoice_draft(
            _invoice(**change), cutoff=date(2026, 12, 1), currency="USD"
        )


def test_rejects_line_total_and_item_authority_conflicts() -> None:
    broken = _invoice(TotalAmt="124.99")
    with pytest.raises(QboHistoricalInvoiceAdmissionError, match="lines_do_not_tie"):
        historical_invoice_draft(broken, cutoff=date(2026, 12, 1), currency="USD")

    duplicate = _item("item-1", "income-1")
    with pytest.raises(QboHistoricalInvoiceAdmissionError, match="duplicate"):
        item_income_authorities(
            (("a", duplicate), ("b", duplicate)),
            cutoff=date(2026, 12, 1),
            currency="USD",
        )


def test_rejects_stale_item_snapshot_and_missing_income_mapping() -> None:
    stale_snapshot = SnapshotIdentity(
        snapshot_id="stale",
        realm_id="realm-1",
        environment="production",
        accounting_date_cutoff=date(2026, 11, 30),
        cutoff_timezone="America/New_York",
        started_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        api_minor_version=75,
    )
    stale = QboSourceEnvelope.from_native(
        snapshot=stale_snapshot,
        native_entity_type="item",
        native_id="item-1",
        sync_token="1",
        payload={
            "Id": "item-1",
            "Type": "Service",
            "IncomeAccountRef": {"value": "income-1"},
        },
        currency="USD",
    )
    with pytest.raises(QboHistoricalInvoiceAdmissionError, match="scope_is_invalid"):
        item_income_authorities(
            (("a", stale),), cutoff=date(2026, 12, 1), currency="USD"
        )

    missing = QboSourceEnvelope.from_native(
        snapshot=_snapshot(),
        native_entity_type="item",
        native_id="item-1",
        sync_token="1",
        payload={"Id": "item-1", "Type": "Service"},
        currency="USD",
    )
    with pytest.raises(QboHistoricalInvoiceAdmissionError, match="reference_is_missing"):
        item_income_authorities(
            (("a", missing),), cutoff=date(2026, 12, 1), currency="USD"
        )


@pytest.mark.asyncio
async def test_router_fails_closed_without_configured_crosswalk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id = uuid4()
    monkeypatch.setattr(router.settings, "qbo_production_acp_company_id", company_id)
    monkeypatch.setattr(router.settings, "qbo_production_evidence_root", "/protected")
    monkeypatch.setattr(router.settings, "qbo_accounting_admission_root", "/package")
    monkeypatch.setattr(
        router.settings, "qbo_historical_invoice_crosswalk_receipt_sha256", None
    )
    command = router.QboHistoricalInvoiceAdmissionRequest(
        source_manifest_sha256="1" * 64,
        bounded_snapshot_sha256="2" * 64,
        admission_plan_sha256="3" * 64,
        admission_plan_digest="4" * 64,
        family_plan_digest="5" * 64,
        crosswalk_receipt_file_sha256="6" * 64,
        crosswalk_receipt_digest="7" * 64,
    )

    response = await router.admit_qbo_historical_invoice_evidence(
        command,
        SimpleNamespace(company=SimpleNamespace(id=company_id)),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )

    assert response.status_code == 409
    assert response.headers["cache-control"] == "private, no-store"
