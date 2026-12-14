from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[3]


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, _ROOT / "scripts" / filename)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_QUALIFICATION = _load(
    "golden_workflow_accounting_qualification",
    "golden_workflow_accounting_qualification.py",
)
_MODULE = _load("golden_workflow_reconciliation", "golden_workflow_reconciliation.py")

from golden_workflow_accounting_qualification import build_manifest
from golden_workflow_reconciliation import ReconciliationFailure, reconcile_scenario


def test_reconciliation_fails_closed_without_real_operational_receipt() -> None:
    manifest = build_manifest("a" * 40)
    with pytest.raises(ReconciliationFailure, match="Golden Workflow #001 contract"):
        reconcile_scenario(manifest, {"contract": "synthetic-only"}, "a" * 40)


def test_reconciliation_requires_all_operational_id_fields() -> None:
    manifest = build_manifest("b" * 40)
    receipt = {
        "contract": "twelvehats.golden-workflow-001/v1",
        "application_candidate": "b" * 40,
        "scenario_id": "GW001-001",
        "authenticated_rendered_ui": True,
        "company_id": "company-from-runtime",
        "branch_id": "branch-from-runtime",
        "operational_ids": {"customer_id": "actual-customer-id"},
    }
    with pytest.raises(ReconciliationFailure, match="operational_ids.job_id"):
        reconcile_scenario(manifest, receipt, "b" * 40)


def test_reconciliation_requires_provenance_before_accounting_facts() -> None:
    manifest = build_manifest("c" * 40)
    receipt = {
        "contract": "twelvehats.golden-workflow-001/v1",
        "application_candidate": "c" * 40,
        "scenario_id": "GW001-001",
        "authenticated_rendered_ui": True,
        "company_id": "company-from-runtime",
        "branch_id": "branch-from-runtime",
        "operational_ids": {
            field: f"actual-{field}"
            for field in (
                "customer_id",
                "job_id",
                "estimate_id",
                "invoice_id",
                "payment_id",
                "inventory_issue_id",
                "timekeeping_entry_id",
                "commission_id",
                "lia_report_id",
            )
        },
    }
    with pytest.raises(ReconciliationFailure, match="provenance is missing"):
        reconcile_scenario(manifest, receipt, "c" * 40)
