import hashlib
import json
from pathlib import Path

from app.operational_migration.hcp_qbo_financial_reconciliation import (
    build_reconciliation,
)

from backend.tests.operational_migration.test_hcp_current_provider_qualification import (
    _write_package,
)


def _add_invoice(root: Path) -> None:
    path = root / "raw" / "invoices" / "page-0001.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "invoices": [
                    {
                        "id": "invoice-1",
                        "status": "open",
                        "amount": 12500,
                        "due_amount": 5000,
                        "payments": [
                            {
                                "id": "payment-1",
                                "payment_method": "imported_from_quickbooks",
                            }
                        ],
                        "refunds": [{}],
                    }
                ]
            }
        )
    )
    manifest_path = root / "current-source-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["counts"]["invoices"] = 1
    manifest["files"].append(
        {
            "family": "invoices",
            "file": "raw/invoices/page-0001.json",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    )
    manifest_path.write_text(json.dumps(manifest))


def _register(tmp_path: Path) -> Path:
    path = tmp_path / "reconciliation-register.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "twelvehats-qbo-reconciliation-register/v1",
                "current_acquisition": {
                    "cutoff": "2026-11-19",
                    "counts": {"invoice": 1, "payment": 2},
                    "invoice": {"open_balance": "100.00"},
                    "payment": {
                        "total_amount": "200.00",
                        "unapplied_amount": "20.00",
                        "without_links": 1,
                        "without_links_total": "20.00",
                    },
                },
                "discrepancies": [
                    {
                        "id": "D-002",
                        "invoice_open_balance": "100.00",
                        "balance_sheet_accounts_receivable": "90.00",
                        "dollar_difference": "10.00",
                        "next_action": "Build the A/R bridge.",
                    },
                    {
                        "id": "D-003",
                        "count": 1,
                        "total": "20.00",
                        "provider_unapplied_amount": "20.00",
                        "next_action": "Review the unapplied payment.",
                    },
                ],
            }
        )
    )
    return path


def test_builds_read_only_cross_source_exceptions(tmp_path: Path) -> None:
    hcp_root = _write_package(tmp_path)
    _add_invoice(hcp_root)

    receipt = build_reconciliation(
        hcp_package_root=hcp_root,
        qbo_register_path=_register(tmp_path),
        expected_company_id="company-1",
    )

    assert receipt["state"] == "PASS_WITH_DISCLOSED_EXCEPTIONS"
    assert receipt["hcp_counts"]["imported_qbo_payment_count"] == 1
    assert receipt["hcp_counts"]["refunds_missing_provider_identity"] == 1
    assert receipt["exceptions"][0]["count_difference"] == -1
    assert receipt["accepted_as_acp_accounting"] is False
    assert receipt["external_mutations"] == 0
    assert len(receipt["digest"]) == 64


def test_blocks_missing_qbo_register_after_hcp_qualification(tmp_path: Path) -> None:
    hcp_root = _write_package(tmp_path)

    receipt = build_reconciliation(
        hcp_package_root=hcp_root,
        qbo_register_path=tmp_path / "missing-register.json",
    )

    assert receipt["state"] == "BLOCKED_QBO_REGISTER"
    assert receipt["external_mutations"] == 0
