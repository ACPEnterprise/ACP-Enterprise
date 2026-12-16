from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest
from app.qbo_source.accounting_evidence_projection import (
    QboEvidenceProjectionError,
    project_latest_qbo_workspace,
    unavailable_qbo_workspace,
)
from app.qbo_source.snapshot_policy import (
    SNAPSHOT_POLICY_VERSION,
    TRANSACTION_DATE_FIELDS,
)

_SNAPSHOT = {
    "environment": "production",
    "snapshot_id": "run-1",
    "realm_id": "realm-1",
    "api_minor_version": 75,
    "accounting_date_cutoff": "2026-09-10",
    "cutoff_timezone": "America/New_York",
    "started_at": "2026-09-10T19:00:00+00:00",
}


def _write_json(path: Path, value: object) -> bytes:
    content = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return content


def _reseal_bounded(root: Path) -> None:
    bounded_path = root / "runs" / "run-1" / "bounded-manifest.json"
    manifest_path = root / "runs" / "run-1" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["bounded_snapshot_sha256"] = hashlib.sha256(
        bounded_path.read_bytes()
    ).hexdigest()
    _write_json(manifest_path, manifest)


def _source(
    root: Path,
    kind: str,
    row: dict[str, object],
    *,
    envelope_native_id: str | None = None,
) -> dict[str, str]:
    content = json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(content).hexdigest()
    path = root / "blobs" / digest[:2] / digest
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    currency_ref = row.get("CurrencyRef")
    currency = currency_ref.get("value") if isinstance(currency_ref, dict) else None
    native_id = envelope_native_id or str(row["Id"])
    envelope = {
        "schema_version": "qbo-source-envelope/v1",
        "provider": "quickbooks_online",
        "snapshot": _SNAPSHOT,
        "native_entity_type": kind,
        "native_id": native_id,
        "sync_token": row.get("SyncToken"),
        "source_created_at": None,
        "source_updated_at": None,
        "acquired_at": "2026-09-10T19:30:00+00:00",
        "raw_sha256": digest,
        "relationship_ids": [],
        "currency": currency,
        "source_status": None,
        "source_accounting_meaning": {},
    }
    envelope_bytes = json.dumps(
        envelope, sort_keys=True, separators=(",", ":")
    ).encode()
    envelope_digest = hashlib.sha256(envelope_bytes).hexdigest()
    _write_json(root / "envelopes" / f"{envelope_digest}.json", envelope)
    record = {
        "entity_kind": kind,
        "native_id": native_id,
        "raw_sha256": digest,
        "envelope_sha256": envelope_digest,
        "source_identity_digest": hashlib.sha256(
            f"{kind}:{native_id}".encode()
        ).hexdigest(),
    }
    fields = TRANSACTION_DATE_FIELDS.get(kind)
    if fields is not None:
        value = next(
            (row[field] for field in fields if row.get(field) is not None), None
        )
        if value is not None:
            record["authoritative_transaction_date"] = str(value)
    return record


def _evidence_root(
    tmp_path: Path,
    *,
    invoice_count: int = 1,
    duplicate_invoice: bool = False,
    invoice_balance_missing: bool = False,
    invoice_balance: str = "2.00",
    payment_overrides: dict[str, object] | None = None,
    payment_envelope_native_id: str | None = None,
) -> tuple[Path, Path]:
    root = tmp_path / "protected"
    runtime = tmp_path / "runtime"
    invoice: dict[str, object] = {
        "Id": "i-1",
        "DocNumber": "1001",
        "TxnDate": "2026-09-01",
        "TotalAmt": "12.00",
        "Balance": invoice_balance,
        "CustomerRef": {"value": "c-1", "name": "Customer label"},
        "CurrencyRef": {"value": "USD"},
    }
    if invoice_balance_missing:
        invoice.pop("Balance")
    payment: dict[str, object] = {
        "Id": "p-1",
        "TxnDate": "2026-09-02",
        "TotalAmt": "10.00",
        "CurrencyRef": {"value": "USD"},
        "Line": [{"LinkedTxn": [{"TxnId": "i-1"}]}],
    }
    payment.update(payment_overrides or {})
    entities = [
        _source(
            root,
            "company_info",
            {"Id": "company-123456", "CompanyName": "All County Example"},
        ),
        _source(
            root,
            "account",
            {
                "Id": "a-1",
                "Name": "Checking",
                "AccountType": "Bank",
                "CurrentBalance": "10.00",
                "CurrencyRef": {"value": "USD"},
            },
        ),
        *([_source(root, "invoice", invoice)] if invoice_count else []),
        _source(
            root,
            "payment",
            payment,
            envelope_native_id=payment_envelope_native_id,
        ),
        _source(
            root, "vendor", {"Id": "v-1", "DisplayName": "Vendor label", "Active": True}
        ),
        _source(
            root,
            "bill",
            {
                "Id": "b-1",
                "DocNumber": "B-1",
                "TxnDate": "2026-09-03",
                "DueDate": "2026-10-03",
                "TotalAmt": "5.00",
                "Balance": "5.00",
                "VendorRef": {"value": "v-1", "name": "Vendor label"},
                "CurrencyRef": {"value": "USD"},
            },
        ),
    ]
    for index in range(2, invoice_count + 1):
        entities.append(
            _source(
                root,
                "invoice",
                {
                    **invoice,
                    "Id": f"i-{index}",
                    "DocNumber": str(1000 + index),
                },
            )
        )
    if duplicate_invoice:
        entities.append(
            _source(
                root,
                "invoice",
                {
                    **invoice,
                    "DocNumber": "duplicate",
                    "TotalAmt": "99.00",
                    "Balance": "99.00",
                },
            )
        )
    bounded = {
        "schema_version": "qbo-bounded-accounting-snapshot/v1",
        "state": "BOUNDED_COMPLETE",
        "snapshot_policy_version": SNAPSHOT_POLICY_VERSION,
        "source_run_id": "run-1",
        "realm_id": "realm-1",
        "environment": "production",
        "accounting_date_cutoff": "2026-09-10",
        "included_counts": dict(Counter(item["entity_kind"] for item in entities)),
        "included_entities": [
            {
                "entity_kind": item["entity_kind"],
                "raw_sha256": item["raw_sha256"],
                "envelope_sha256": item["envelope_sha256"],
                "source_identity_digest": item["source_identity_digest"],
                **(
                    {
                        "authoritative_transaction_date": item[
                            "authoritative_transaction_date"
                        ]
                    }
                    if "authoritative_transaction_date" in item
                    else {}
                ),
            }
            for item in entities
        ],
    }
    bounded_bytes = _write_json(
        root / "runs" / "run-1" / "bounded-manifest.json", bounded
    )
    _write_json(
        root / "runs" / "run-1" / "manifest.json",
        {
            "run_id": "run-1",
            "state": "complete",
            "ended_at": "2026-09-10T20:00:00+00:00",
            "snapshot_policy_version": SNAPSHOT_POLICY_VERSION,
            "bounded_snapshot_sha256": hashlib.sha256(bounded_bytes).hexdigest(),
            "snapshot": _SNAPSHOT,
            "company_name": "All County Example",
            "entities": entities,
            "entity_counts": {
                "account": 1,
                "bill": 1,
                "company_info": 1,
                "invoice": invoice_count + int(duplicate_invoice),
                "payment": 1,
                "vendor": 1,
            },
            "pages": [
                {"entity_kind": "account", "page": 1},
                {"entity_kind": "invoice", "page": 1},
                {"entity_kind": "payment", "page": 1},
            ],
            "catalog_dispositions": [
                {
                    "entity_kind": "time_activity",
                    "requirement": "OPTIONAL_PROVIDER_DEPENDENT",
                    "disposition": "PROVIDER_FAMILY_UNAVAILABLE",
                }
            ],
        },
    )
    _write_json(
        root / "controls" / "p-and-l.json",
        {
            "schema_version": "qbo-control-registration/v1",
            "control_id": "p-and-l",
            "kind": "profit_and_loss",
            "accounting_basis": "cash",
            "report_end_date": "2026-09-10",
        },
    )
    _write_json(
        runtime / "connections" / "verified.json",
        {
            "environment": "production",
            "acquisition_eligible": True,
            "realm_id": "realm-1",
            "company_name": "All County Example",
            "company_info_id": "company-123456",
            "api_minor_version": 75,
            "company_info_verified_at": "2026-09-10T19:59:00+00:00",
        },
    )
    return root, runtime


def test_projection_matches_om2b_contract_without_promoting_accounting_truth(
    tmp_path: Path,
) -> None:
    root, runtime = _evidence_root(tmp_path)
    result = project_latest_qbo_workspace(
        evidence_root=root, runtime_root=runtime, basis="cash"
    )
    assert result["source"] == "quickbooks_online"
    assert result["contract_version"] == "qbo-accounting-evidence/v1"
    assert result["mode"] == "live"
    assert result["provider_environment"] == "production"
    assert len(result["company_identity_sha256"]) == 64
    assert result["company_info_verified_at"] == "2026-09-10T19:59:00+00:00"
    assert result["realm_company_identity"] == result["company_identity_sha256"]
    assert result["source_manifest_sha256"] == result["snapshot_digest"]
    assert result["source_company_label"] == "All County Example"
    assert result["source_company_id_masked"] == "…3456"
    assert result["refresh_state"] == "available"
    assert result["provider_authorization"] == "verified_current"
    assert result["evidence_mode"] == "current_authorized_snapshot"
    assert result["completeness"] == "complete"
    assert result["entity_counts"]["invoice"] == 1
    assert result["page_counts"]["invoice"] == 1
    assert result["catalog_dispositions"][0]["entity_kind"] == "time_activity"
    assert result["is_live"] is False
    assert result["mutation_authority"] == "none"
    assert result["accounts"][0]["balance"]["amount"] == "10.00"
    assert result["invoices"][0]["open_balance"]["amount"] == "2.00"
    assert result["ar"]["total_open"]["amount"] == "2.00"
    assert result["ar"]["invoice_evidence_count"] == 1
    assert result["ar"]["open_invoice_count"] == 1
    assert result["ar"]["closed_invoice_count"] == 0
    assert result["ar"]["overdue"]["amount"] is None
    assert result["payments"][0]["applied_document_ids"] == ["i-1"]
    assert result["vendors"][0]["source_evidence_only"] is True
    assert result["bills"][0]["open_balance"]["amount"] == "5.00"
    assert result["reports"][0]["basis"] == "cash"
    invoice_record = next(
        item for item in result["records"] if item["record_type"] == "invoice"
    )
    assert invoice_record == {
        "source": "QBO",
        "realm_company_identity": result["company_identity_sha256"],
        "record_type": "invoice",
        "source_record_id": "i-1",
        "provider_version": None,
        "value": {"amount": "12.00", "currency": "USD", "state": "available"},
        "accounting_basis": "cash",
        "source_as_of": "2026-09-10",
        "acquired_at": "2026-09-10T20:00:00+00:00",
        "completeness": "complete",
        "conflict_state": "none",
        "refresh_state": "available",
        "source_authority": "quickbooks_online_source_reported",
        "accepted_as_acp_accounting": False,
    }
    assert "qbo_source_reported_not_posted_acp_ledger" in result["limitations"]


def test_projection_preserves_payment_date_fallback(tmp_path: Path) -> None:
    root, runtime = _evidence_root(
        tmp_path,
        payment_overrides={"TxnDate": None, "PaymentDate": "2026-09-02"},
    )
    result = project_latest_qbo_workspace(
        evidence_root=root, runtime_root=runtime, basis="cash"
    )
    assert result["payments"][0]["transaction_date"] == "2026-09-02"


@pytest.mark.parametrize(
    ("payment_overrides", "envelope_native_id", "error"),
    [
        ({"TxnDate": "2026-09-11"}, None, "transaction_date_conflict"),
        ({"TxnDate": "not-a-date"}, None, "transaction_date_invalid"),
        ({"TxnDate": None, "Date": "2026-09-02"}, None, "transaction_date_missing"),
        ({"CurrencyRef": {"value": "EUR"}}, None, "currency_conflict"),
        ({}, "different-payment", "native_identity_conflict"),
    ],
)
def test_projection_rejects_untrusted_envelope_evidence(
    tmp_path: Path,
    payment_overrides: dict[str, object],
    envelope_native_id: str | None,
    error: str,
) -> None:
    root, runtime = _evidence_root(
        tmp_path,
        payment_overrides=payment_overrides,
        payment_envelope_native_id=envelope_native_id,
    )
    with pytest.raises(QboEvidenceProjectionError, match=error):
        project_latest_qbo_workspace(
            evidence_root=root, runtime_root=runtime, basis="cash"
        )


def test_projection_rejects_corrupt_included_blob(tmp_path: Path) -> None:
    root, runtime = _evidence_root(tmp_path)
    bounded = json.loads(
        (root / "runs" / "run-1" / "bounded-manifest.json").read_text()
    )
    payment = next(
        row for row in bounded["included_entities"] if row["entity_kind"] == "payment"
    )
    digest = payment["raw_sha256"]
    (root / "blobs" / digest[:2] / digest).write_bytes(b"{}")
    with pytest.raises(QboEvidenceProjectionError, match="source_blob_digest_conflict"):
        project_latest_qbo_workspace(
            evidence_root=root, runtime_root=runtime, basis="cash"
        )


def test_projection_rejects_duplicate_invoice_identity(tmp_path: Path) -> None:
    root, runtime = _evidence_root(tmp_path, duplicate_invoice=True)
    with pytest.raises(QboEvidenceProjectionError, match="duplicate_identity"):
        project_latest_qbo_workspace(
            evidence_root=root, runtime_root=runtime, basis="cash"
        )


def test_missing_or_negative_invoice_balance_holds_ar_total(tmp_path: Path) -> None:
    missing_root, missing_runtime = _evidence_root(
        tmp_path / "missing", invoice_balance_missing=True
    )
    missing = project_latest_qbo_workspace(
        evidence_root=missing_root, runtime_root=missing_runtime, basis="cash"
    )
    assert missing["ar"]["total_open"]["state"] == "unavailable"
    assert missing["ar"]["closed_invoice_count"] == 0
    assert "invoice_balance_evidence_incomplete" in missing["limitations"]

    negative_root, negative_runtime = _evidence_root(
        tmp_path / "negative", invoice_balance="-2.00"
    )
    negative = project_latest_qbo_workspace(
        evidence_root=negative_root, runtime_root=negative_runtime, basis="cash"
    )
    assert negative["ar"]["total_open"]["state"] == "unavailable"
    assert negative["ar"]["irregular_invoice_count"] == 1
    assert negative["invoices"][0]["balance_disposition"] == (
        "held_negative_source_balance"
    )
    assert "negative_invoice_balance_held" in negative["limitations"]


def test_projection_sums_complete_invoice_population(tmp_path: Path) -> None:
    root, runtime = _evidence_root(tmp_path, invoice_count=2, invoice_balance="10.00")
    result = project_latest_qbo_workspace(
        evidence_root=root, runtime_root=runtime, basis="cash"
    )
    assert result["ar"]["total_open"]["amount"] == "20.00"


def test_truncated_invoice_population_never_reports_complete_total(
    tmp_path: Path,
) -> None:
    root, runtime = _evidence_root(tmp_path, invoice_count=2001)
    result = project_latest_qbo_workspace(
        evidence_root=root, runtime_root=runtime, basis="cash"
    )
    assert result["completeness"] == "partial"
    assert result["ar"]["total_open"]["state"] == "unavailable"
    assert result["ar"]["invoice_evidence_count"] == 2000
    assert "response_family_limit_reached_2000" in result["limitations"]


def test_projection_rejects_bounded_included_count_mismatch(tmp_path: Path) -> None:
    root, runtime = _evidence_root(tmp_path, invoice_count=2)
    bounded_path = root / "runs" / "run-1" / "bounded-manifest.json"
    bounded = json.loads(bounded_path.read_text())
    bounded["included_counts"]["invoice"] = 3
    _write_json(bounded_path, bounded)
    _reseal_bounded(root)
    with pytest.raises(QboEvidenceProjectionError, match="included_counts_conflict"):
        project_latest_qbo_workspace(
            evidence_root=root, runtime_root=runtime, basis="cash"
        )


def test_nonproduction_snapshot_is_rejected(tmp_path: Path) -> None:
    root, runtime = _evidence_root(tmp_path)
    path = root / "runs" / "run-1" / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["snapshot"]["environment"] = "sandbox"
    _write_json(path, manifest)
    with pytest.raises(QboEvidenceProjectionError, match="non_production"):
        project_latest_qbo_workspace(
            evidence_root=root, runtime_root=runtime, basis="cash"
        )


def test_absent_evidence_is_unknown_not_zero_or_live(tmp_path: Path) -> None:
    result = project_latest_qbo_workspace(
        evidence_root=tmp_path / "absent", basis="accrual"
    )
    assert result == unavailable_qbo_workspace(
        basis="accrual", limitation="production_qbo_evidence_unavailable"
    )
    assert result["ar"]["total_open"]["amount"] is None
    assert result["is_live"] is False
    assert result["mode"] == "blocked"
    assert result["records"] == []
    assert result["realm_company_identity"] is None


def test_preserved_snapshot_is_stale_not_live_when_current_oauth_is_absent(
    tmp_path: Path,
) -> None:
    root, _ = _evidence_root(tmp_path)
    result = project_latest_qbo_workspace(evidence_root=root, basis="cash")
    assert result["refresh_state"] == "stale"
    assert result["mode"] == "historical"
    assert result["company_info_verified_at"] is None
    assert result["provider_authorization"] == "unverified"
    assert result["evidence_mode"] == "historical_snapshot"
    assert (
        "current_provider_authorization_unverified_historical_snapshot"
        in result["limitations"]
    )


def test_verified_realm_conflict_fails_closed(tmp_path: Path) -> None:
    root, runtime = _evidence_root(tmp_path)
    marker_path = runtime / "connections" / "verified.json"
    marker = json.loads(marker_path.read_text())
    marker["realm_id"] = "other-realm"
    _write_json(marker_path, marker)
    with pytest.raises(QboEvidenceProjectionError, match="authorization_conflict"):
        project_latest_qbo_workspace(
            evidence_root=root, runtime_root=runtime, basis="cash"
        )


def test_newer_companyinfo_probe_cannot_displace_bounded_financial_snapshot(
    tmp_path: Path,
) -> None:
    root, runtime = _evidence_root(tmp_path)
    probe = _source(
        root,
        "company_info",
        {"Id": "company-123456", "CompanyName": "All County Example"},
    )
    _write_json(
        root / "runs" / "company-info-probe-newer" / "manifest.json",
        {
            "run_id": "company-info-probe-newer",
            "state": "complete",
            "ended_at": "2026-09-10T21:00:00+00:00",
            "snapshot": {
                "environment": "production",
                "snapshot_id": "company-info-probe-newer",
                "realm_id": "realm-1",
                "api_minor_version": 75,
                "accounting_date_cutoff": "2026-09-10",
            },
            "company_name": "All County Example",
            "entities": [probe],
            "entity_counts": {"company_info": 1},
            "pages": [{"entity_kind": "company_info", "page": 1}],
            "catalog_dispositions": [],
        },
    )

    result = project_latest_qbo_workspace(
        evidence_root=root, runtime_root=runtime, basis="cash"
    )

    assert result["snapshot_id"] == "run-1"
    assert len(result["accounts"]) == 1
    assert len(result["invoices"]) == 1


def test_bounded_snapshot_digest_conflict_fails_closed(tmp_path: Path) -> None:
    root, runtime = _evidence_root(tmp_path)
    path = root / "runs" / "run-1" / "bounded-manifest.json"
    bounded = json.loads(path.read_text())
    bounded["included_entities"] = []
    _write_json(path, bounded)

    with pytest.raises(QboEvidenceProjectionError, match="digest_conflict"):
        project_latest_qbo_workspace(
            evidence_root=root, runtime_root=runtime, basis="cash"
        )


def test_projection_uses_only_bounded_included_entities(tmp_path: Path) -> None:
    root, runtime = _evidence_root(tmp_path)
    excluded = _source(
        root,
        "invoice",
        {
            "Id": "post-cutoff-invoice",
            "TxnDate": "2026-09-11",
            "TotalAmt": "99.00",
            "Balance": "99.00",
            "CurrencyRef": {"value": "USD"},
        },
    )
    path = root / "runs" / "run-1" / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["entities"].append(excluded)
    manifest["entity_counts"]["invoice"] = 2
    _write_json(path, manifest)

    result = project_latest_qbo_workspace(
        evidence_root=root, runtime_root=runtime, basis="cash"
    )

    assert [row["source_id"] for row in result["invoices"]] == ["i-1"]


def test_report_control_with_incompatible_date_is_not_composed(
    tmp_path: Path,
) -> None:
    root, runtime = _evidence_root(tmp_path)
    _write_json(
        root / "controls" / "older-cash-report.json",
        {
            "schema_version": "qbo-control-registration/v1",
            "control_id": "older-cash-report",
            "kind": "profit_and_loss",
            "accounting_basis": "cash",
            "report_end_date": "2026-08-31",
        },
    )

    result = project_latest_qbo_workspace(
        evidence_root=root, runtime_root=runtime, basis="cash"
    )

    assert [report["report_key"] for report in result["reports"]] == ["p-and-l"]
    assert "incompatible_report_date_excluded" in result["limitations"]
