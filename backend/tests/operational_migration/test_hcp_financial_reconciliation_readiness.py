import hashlib
import json
from pathlib import Path

import pytest
from app.operational_migration.hcp_financial_reconciliation_readiness import (
    _digest,
    build_financial_reconciliation_readiness,
)


def _page(root: Path, name: str, records: list[dict[str, object]]) -> None:
    target = root / "raw" / name
    target.mkdir(parents=True)
    (target / "page-0001.json").write_text(json.dumps({name: records}))


def _seal_pages(root: Path) -> None:
    collections: dict[str, object] = {}
    for name in ("customers", "jobs", "estimates", "invoices"):
        pages = sorted((root / "raw" / name).glob("page-*.json"))
        count = sum(len(json.loads(path.read_text())[name]) for path in pages)
        collections[name] = {
            "page_sha256s": [
                hashlib.sha256(path.read_bytes()).hexdigest() for path in pages
            ],
            "page_count": len(pages),
            "record_count": count,
        }
    collection_path = root / "collection-manifest.json"
    collection_path.write_text(json.dumps({"collections": collections}))
    package_path = root / "acquisition-package-manifest.json"
    package = json.loads(package_path.read_text())
    package["collection_manifest_sha256"] = hashlib.sha256(
        collection_path.read_bytes()
    ).hexdigest()
    package_path.write_text(json.dumps(package))


def _register_may_report(
    controls: Path, *, control_id: str = "qbo-may-2026-profit-loss-cash-v1"
) -> Path:
    report = {
        "Header": {
            "ReportName": "ProfitAndLoss",
            "StartPeriod": "2026-05-01",
            "EndPeriod": "2026-05-31",
            "ReportBasis": "Cash",
            "Currency": "USD",
            "Time": "2026-09-15T14:00:00Z",
        },
        "Columns": {"Column": [{"ColTitle": "Account"}, {"ColTitle": "Total"}]},
        "Rows": {
            "Row": [
                {
                    "type": "Section",
                    "Summary": {
                        "ColData": [
                            {"value": "Total Income"},
                            {"value": "100.00"},
                        ]
                    },
                }
            ]
        },
    }
    raw = json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(raw).hexdigest()
    raw_root = controls / "raw"
    raw_root.mkdir(exist_ok=True)
    (raw_root / f"{digest}.json").write_bytes(raw)
    registration = {
        "schema_version": "qbo-control-registration/v1",
        "control_id": control_id,
        "kind": "profit_and_loss",
        "raw_sha256": digest,
        "byte_size": len(raw),
        "storage_reference": f"evidence://controls/raw/{digest}.json",
        "report_end_date": "2026-05-31",
        "accounting_basis": "cash",
        "generated_at": "2026-09-15T14:00:00+00:00",
        "safe_report_parameters": {
            "start_date": "2026-05-01",
            "end_date": "2026-05-31",
            "report_name": "ProfitAndLoss",
            "realm_id": "realm-1",
            "company_name": "All County Plumbing and Leak",
            "currency": "USD",
            "acquired_at": "2026-09-15T14:00:00+00:00",
            "provider_environment": "production",
        },
    }
    path = controls / f"{control_id}.json"
    path.write_text(json.dumps(registration))
    return path


def _evidence(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "source"
    source.mkdir(parents=True)
    (source / "acquisition-package-manifest.json").write_text(
        json.dumps(
            {
                "contract": "hcp-source-4-acquisition-package/v1",
                "request_methods": ["GET"],
            }
        )
    )
    customers = [{"id": f"customer-{index:02d}"} for index in range(50)]
    jobs = [
        {
            "id": f"job-{index:02d}",
            "customer": {"id": f"customer-{index:02d}"},
            "original_estimate_uuids": []
            if index == 2
            else [f"option-{index:02d}"],
        }
        for index in range(50)
    ]
    estimates = [
        {
            "id": f"estimate-{index:02d}",
            "customer": {"id": f"customer-{index:02d}"},
            "options": [{"id": f"option-{index:02d}"}],
        }
        for index in range(50)
    ]
    invoices = [
        {
            "id": f"invoice-{index:02d}",
            "job_id": f"job-{index:02d}",
            "status": "open" if index == 0 else "paid",
            "due_amount": 1250 if index == 0 else 0,
            "payments": [
                {
                    "id": f"payment-{index:02d}",
                    "payment_method": "imported_from_quickbooks"
                    if index == 1
                    else "cash",
                    "status": "succeeded",
                }
            ],
            "refunds": [{"id": None}, {"id": None}] if index == 2 else [],
        }
        for index in range(50)
    ]
    for name, records in (
        ("customers", customers),
        ("jobs", jobs),
        ("estimates", estimates),
        ("invoices", invoices),
    ):
        _page(source, name, records)
    _seal_pages(source)

    controls = tmp_path / "controls"
    controls.mkdir(parents=True)
    ar = {
        "schema_version": "qbo-ar-aging-control-analysis/v1",
        "open_balance": "80.00",
        "type_open_balances": {
            "Invoice": "100.00",
            "Payment": "-15.00",
            "Deposit": "-5.00",
        },
        "negative_open_item_count": 2,
        "cutoff": "2026-08-31",
        "post_cutoff_rows": 0,
        "observed_current_balance": "77.00",
        "cutoff_to_current_variance": "3.00",
    }
    from app.operational_migration.hcp_financial_reconciliation_readiness import _digest

    ar["evidence_digest"] = _digest(ar)
    (controls / "qbo-cutoff-ar-aging-control-2026-08-31-v1.json").write_text(
        json.dumps(ar)
    )
    (controls / "broad-pnl.json").write_text(
        json.dumps(
            {
                "schema_version": "qbo-control-registration/v1",
                "control_id": "broad-pnl",
                "kind": "profit_and_loss",
                "report_end_date": "2026-08-31",
                "accounting_basis": "cash",
                "safe_report_parameters": {
                    "start_date": "2022-01-01",
                    "end_date": "2026-08-31",
                },
            }
        )
    )
    return source, controls


def test_builds_exact_source_journeys_and_fail_closed_ar_readiness(
    tmp_path: Path,
) -> None:
    source, controls = _evidence(tmp_path)
    result = build_financial_reconciliation_readiness(
        source_root=source, qbo_controls_root=controls
    )
    result.verify()

    assert result.contract == "hcp-qbo-financial-reconciliation-readiness/v2"
    assert len(result.journeys) == 50
    assert result.journey_counts == {
        "COMPLETE_EVENT_LINKED_SOURCE_HISTORY": 48,
        "CUSTOMER_LEVEL_SOURCE_COVERAGE": 1,
        "FINANCIAL_OVERLAP_HOLD": 1,
    }
    exact = next(
        item
        for item in result.journeys
        if item["classification"] == "COMPLETE_EVENT_LINKED_SOURCE_HISTORY"
    )
    assert exact["event_linked_relationships"]
    customer_level = next(
        item
        for item in result.journeys
        if item["classification"] == "CUSTOMER_LEVEL_SOURCE_COVERAGE"
    )
    assert customer_level["event_linked_relationships"] == []
    assert customer_level["refund_source_references"] == [
        "invoice-02:unidentified-refund:1",
        "invoice-02:unidentified-refund:2",
    ]
    assert result.ar_readiness["gross_open_ready"] is True
    assert result.ar_readiness["gross_open_hcp_assertion_balance"] == "12.50"
    assert result.ar_readiness["net_ar_ready"] is False
    assert (
        result.may_report_evidence["provider_may_profit_and_loss_registered"] is False
    )
    assert result.authority["accepted_as_acp_accounting"] is False


def test_rejects_tampered_ar_control(tmp_path: Path) -> None:
    source, controls = _evidence(tmp_path)
    path = controls / "qbo-cutoff-ar-aging-control-2026-08-31-v1.json"
    value = json.loads(path.read_text())
    value["open_balance"] = "81.00"
    path.write_text(json.dumps(value))

    with pytest.raises(ValueError, match="semantic digest mismatch"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )


def test_event_link_requires_succeeded_payment(tmp_path: Path) -> None:
    source, controls = _evidence(tmp_path)
    path = source / "raw" / "invoices" / "page-0001.json"
    page = json.loads(path.read_text())
    page["invoices"][3]["payments"][0]["status"] = "failed"
    path.write_text(json.dumps(page))
    _seal_pages(source)

    result = build_financial_reconciliation_readiness(
        source_root=source, qbo_controls_root=controls
    )

    customer = next(
        item
        for item in result.journeys
        if item["customer_source_id"] == "customer-03"
    )
    assert customer["classification"] == "CUSTOMER_LEVEL_SOURCE_COVERAGE"
    assert customer["event_linked_relationships"] == []


def test_accepts_only_fully_bound_may_report_registration(tmp_path: Path) -> None:
    source, controls = _evidence(tmp_path)
    _register_may_report(controls)

    result = build_financial_reconciliation_readiness(
        source_root=source, qbo_controls_root=controls
    )

    assert result.may_report_evidence["provider_may_profit_and_loss_registered"] is True
    assert result.may_report_evidence["required_external_acquisition"] is None
    assert result.may_report_evidence["may_profit_and_loss_evidence"]["raw_sha256"]


@pytest.mark.parametrize(
    "mutation,error",
    [
        (lambda value: value.pop("raw_sha256"), "custody registration"),
        (lambda value: value.update(report_end_date="2026-06-01"), "scope is invalid"),
        (
            lambda value: value["safe_report_parameters"].pop("realm_id"),
            "scope is incomplete",
        ),
    ],
)
def test_rejects_incomplete_or_conflicting_may_registration(
    tmp_path: Path, mutation, error: str
) -> None:
    source, controls = _evidence(tmp_path)
    path = _register_may_report(controls)
    value = json.loads(path.read_text())
    mutation(value)
    path.write_text(json.dumps(value))

    with pytest.raises(ValueError, match=error):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )


def test_rejects_missing_may_body_and_duplicate_control_identity(tmp_path: Path) -> None:
    source, controls = _evidence(tmp_path)
    path = _register_may_report(controls)
    value = json.loads(path.read_text())
    (controls / "raw" / f"{value['raw_sha256']}.json").unlink()
    with pytest.raises(ValueError, match="body is unavailable"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )

    _register_may_report(controls)
    (controls / "duplicate.json").write_text(path.read_text())
    with pytest.raises(ValueError, match="identity is missing or duplicated"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )


def test_rejects_unsealed_extra_invoice_page_and_nonfinite_ar(tmp_path: Path) -> None:
    source, controls = _evidence(tmp_path)
    invoice = json.loads((source / "raw" / "invoices" / "page-0001.json").read_text())[
        "invoices"
    ][0]
    (source / "raw" / "invoices" / "page-0002.json").write_text(
        json.dumps({"invoices": [{**invoice, "id": "invoice-extra"}]})
    )
    with pytest.raises(ValueError, match="source page evidence is invalid"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )

    (source / "raw" / "invoices" / "page-0002.json").write_text(
        json.dumps({"invoices": [invoice]})
    )
    _seal_pages(source)
    with pytest.raises(ValueError, match="duplicate HCP source identity"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )

    (source / "raw" / "invoices" / "page-0002.json").unlink()
    _seal_pages(source)
    path = controls / "qbo-cutoff-ar-aging-control-2026-08-31-v1.json"
    value = json.loads(path.read_text())
    value["open_balance"] = float("nan")
    value["evidence_digest"] = _digest(
        {key: item for key, item in value.items() if key != "evidence_digest"}
    )
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="finite decimal"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )


def test_may_report_digest_binds_rows_realm_and_registration(tmp_path: Path) -> None:
    source, controls = _evidence(tmp_path)
    registration_path = _register_may_report(controls)
    original = build_financial_reconciliation_readiness(
        source_root=source, qbo_controls_root=controls
    )
    registration = json.loads(registration_path.read_text())
    raw_path = controls / "raw" / f"{registration['raw_sha256']}.json"
    document = json.loads(raw_path.read_text())
    document["Rows"]["Row"][0]["Summary"]["ColData"][1]["value"] = "101.00"
    raw = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    new_digest = hashlib.sha256(raw).hexdigest()
    (controls / "raw" / f"{new_digest}.json").write_bytes(raw)
    registration["raw_sha256"] = new_digest
    registration["byte_size"] = len(raw)
    registration["storage_reference"] = f"evidence://controls/raw/{new_digest}.json"
    registration["safe_report_parameters"]["realm_id"] = "realm-2"
    registration_path.write_text(json.dumps(registration))

    changed = build_financial_reconciliation_readiness(
        source_root=source, qbo_controls_root=controls
    )

    assert changed.digest != original.digest
    assert changed.may_report_evidence["may_profit_and_loss_evidence"] != (
        original.may_report_evidence["may_profit_and_loss_evidence"]
    )


def test_rejects_header_only_wrong_tenant_or_invalid_acquisition_time(
    tmp_path: Path,
) -> None:
    source, controls = _evidence(tmp_path)
    registration_path = _register_may_report(controls)
    registration = json.loads(registration_path.read_text())
    raw_path = controls / "raw" / f"{registration['raw_sha256']}.json"
    document = json.loads(raw_path.read_text())
    raw = json.dumps({"Header": document["Header"]}, separators=(",", ":")).encode()
    digest = hashlib.sha256(raw).hexdigest()
    (controls / "raw" / f"{digest}.json").write_bytes(raw)
    registration.update(
        raw_sha256=digest,
        byte_size=len(raw),
        storage_reference=f"evidence://controls/raw/{digest}.json",
    )
    registration_path.write_text(json.dumps(registration))
    with pytest.raises(ValueError, match="evidence body is invalid"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )

    _register_may_report(controls)
    registration = json.loads(registration_path.read_text())
    registration["safe_report_parameters"]["company_name"] = "Other Company"
    registration_path.write_text(json.dumps(registration))
    with pytest.raises(ValueError, match="scope is invalid"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )

    _register_may_report(controls)
    registration = json.loads(registration_path.read_text())
    registration["safe_report_parameters"]["acquired_at"] = "not-a-time"
    registration_path.write_text(json.dumps(registration))
    with pytest.raises(ValueError, match="acquisition time is invalid"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )

    registration_path = _register_may_report(controls)
    registration = json.loads(registration_path.read_text())
    raw_path = controls / "raw" / f"{registration['raw_sha256']}.json"
    document = json.loads(raw_path.read_text())
    document["Header"]["Time"] = "not-a-time"
    raw = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(raw).hexdigest()
    (controls / "raw" / f"{digest}.json").write_bytes(raw)
    registration.update(
        raw_sha256=digest,
        byte_size=len(raw),
        storage_reference=f"evidence://controls/raw/{digest}.json",
    )
    registration_path.write_text(json.dumps(registration))
    with pytest.raises(ValueError, match="provider report time is invalid"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )


def test_rejects_incomplete_or_untied_ar_and_duplicate_payment(tmp_path: Path) -> None:
    source, controls = _evidence(tmp_path)
    ar_path = controls / "qbo-cutoff-ar-aging-control-2026-08-31-v1.json"
    ar = json.loads(ar_path.read_text())
    ar["type_open_balances"].pop("Invoice")
    ar["evidence_digest"] = _digest(
        {key: value for key, value in ar.items() if key != "evidence_digest"}
    )
    ar_path.write_text(json.dumps(ar))
    with pytest.raises(ValueError, match="type balances are incomplete"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )

    source, controls = _evidence(tmp_path / "untied")
    ar_path = controls / "qbo-cutoff-ar-aging-control-2026-08-31-v1.json"
    ar = json.loads(ar_path.read_text())
    ar["open_balance"] = "999.00"
    ar["evidence_digest"] = _digest(
        {key: value for key, value in ar.items() if key != "evidence_digest"}
    )
    ar_path.write_text(json.dumps(ar))
    with pytest.raises(ValueError, match="do not tie"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )

    source, controls = _evidence(tmp_path / "duplicate-payment")
    invoice_path = source / "raw" / "invoices" / "page-0001.json"
    page = json.loads(invoice_path.read_text())
    page["invoices"][3]["payments"][0]["id"] = page["invoices"][0]["payments"][0][
        "id"
    ]
    invoice_path.write_text(json.dumps(page))
    _seal_pages(source)
    with pytest.raises(ValueError, match="duplicate HCP Payment identity"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )


@pytest.mark.parametrize(
    "mutation,error",
    [
        (lambda value: value.update(cutoff="2026-11-01"), "cutoff is invalid"),
        (lambda value: value.update(post_cutoff_rows=1), "post-cutoff rows"),
        (
            lambda value: value["type_open_balances"].update({"Credit Memo": "-5.00"}),
            "type balances are incomplete",
        ),
        (
            lambda value: value.update(
                open_balance="80.001",
                observed_current_balance="77.000",
                cutoff_to_current_variance="3.001",
            ),
            "exact cents",
        ),
        (
            lambda value: value.update(cutoff_to_current_variance="999.00"),
            "variance does not tie",
        ),
    ],
)
def test_rejects_invalid_cutoff_component_or_variance_controls(
    tmp_path: Path, mutation, error: str
) -> None:
    source, controls = _evidence(tmp_path)
    path = controls / "qbo-cutoff-ar-aging-control-2026-08-31-v1.json"
    value = json.loads(path.read_text())
    mutation(value)
    value["evidence_digest"] = _digest(
        {key: item for key, item in value.items() if key != "evidence_digest"}
    )
    path.write_text(json.dumps(value))

    with pytest.raises(ValueError, match=error):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )


@pytest.mark.parametrize("amount", ["NaN", "bad"])
def test_rejects_nonfinite_or_invalid_may_report_amount(
    tmp_path: Path, amount: str
) -> None:
    source, controls = _evidence(tmp_path)
    registration_path = _register_may_report(controls)
    registration = json.loads(registration_path.read_text())
    raw_path = controls / "raw" / f"{registration['raw_sha256']}.json"
    document = json.loads(raw_path.read_text())
    document["Rows"]["Row"][0]["Summary"]["ColData"][1]["value"] = amount
    raw = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(raw).hexdigest()
    (controls / "raw" / f"{digest}.json").write_bytes(raw)
    registration.update(
        raw_sha256=digest,
        byte_size=len(raw),
        storage_reference=f"evidence://controls/raw/{digest}.json",
    )
    registration_path.write_text(json.dumps(registration))

    with pytest.raises(ValueError, match="monetary value"):
        build_financial_reconciliation_readiness(
            source_root=source, qbo_controls_root=controls
        )
