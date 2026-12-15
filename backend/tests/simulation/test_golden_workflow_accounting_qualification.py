from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "scripts"
    / "golden_workflow_accounting_qualification.py"
)
_SPEC = importlib.util.spec_from_file_location(
    "golden_workflow_accounting_qualification", _MODULE_PATH
)
assert _SPEC and _SPEC.loader
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MODULE
_SPEC.loader.exec_module(_MODULE)

from golden_workflow_accounting_qualification import (
    SCENARIO_COUNT,
    QualificationFailure,
    build_manifest,
    validate_receipt,
)


def test_manifest_contains_100_materially_distinct_scenarios() -> None:
    manifest = build_manifest("a" * 40)
    assert manifest["scenario_count"] == SCENARIO_COUNT == 100
    signatures = {
        json.dumps(row["dimensions"], sort_keys=True) for row in manifest["scenarios"]
    }
    assert len(signatures) == 100


def test_accounting_gate_fails_without_workflow_001_receipt() -> None:
    manifest = build_manifest("b" * 40)
    with pytest.raises(
        QualificationFailure, match="receipt is not the Golden Workflow"
    ):
        validate_receipt(manifest, {"contract": "synthetic-only"}, "b" * 40)


def test_accounting_gate_requires_exact_candidate_binding() -> None:
    manifest = build_manifest("c" * 40)
    receipt = {
        "contract": "twelvehats.golden-workflow-001/v1",
        "application_candidate": "d" * 40,
        "simulations": [],
    }
    with pytest.raises(QualificationFailure, match="different application candidate"):
        validate_receipt(manifest, receipt, "c" * 40)
