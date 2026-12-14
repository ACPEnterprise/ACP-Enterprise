from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from golden_workflow_qualification import (  # noqa: E402
    QualificationFailure,
    load_manifest,
    validate_browser_receipt,
)


SHA = "a" * 40


def write_private(path: Path, value: object) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")
    path.chmod(0o600)


def manifest(*scenarios: dict[str, object]) -> dict[str, object]:
    return {
        "schema": "twelvehats.golden-workflow-scenarios/v1",
        "candidate_sha": SHA,
        "base_url": "http://127.0.0.1:18181",
        "scenarios": list(scenarios),
    }


class GoldenWorkflowHarnessTests(unittest.TestCase):
    def test_requires_materially_distinct_scenarios(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            write_private(path, manifest({
                "manifest_id": "customer-history-v1",
                "materiality_id": "same",
                "description": "history",
                "browser_profile": "default",
            }, {
                "manifest_id": "revenue-v1",
                "materiality_id": "same",
                "description": "revenue",
                "browser_profile": "revenue_cycle",
                "revenue_cycle": True,
            }))
            with self.assertRaisesRegex(QualificationFailure, "materially distinct"):
                load_manifest(path)

    def test_accepts_distinct_profiles_and_ids(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            write_private(path, manifest({
                "manifest_id": "customer-history-v1",
                "materiality_id": "history",
                "description": "history",
                "browser_profile": "default",
            }, {
                "manifest_id": "revenue-v1",
                "materiality_id": "revenue-cycle",
                "description": "revenue",
                "browser_profile": "revenue_cycle",
                "revenue_cycle": True,
            }))
            loaded = load_manifest(path)
            self.assertEqual([item.manifest_id for item in loaded.scenarios], ["customer-history-v1", "revenue-v1"])

    def test_browser_receipt_requires_authenticated_rendered_evidence(self) -> None:
        scenario = load_manifest_from_object({
            "manifest_id": "history-v1", "materiality_id": "history",
            "description": "history", "browser_profile": "default",
        })
        with tempfile.TemporaryDirectory() as directory:
            receipt = Path(directory) / "browser.json"
            write_private(receipt, {
                "schema": "twelvehats.om2b.real-browser-workflow.v1",
                "authenticated": True,
                "all_county_operational_acceptance": False,
                "serving_sha": SHA,
                "scenario_id": "history-v1",
                "phase": "initial",
                "fixture": "SYNTHETIC_DISPOSABLE",
                "results": [{"status": "PASS"}],
                "artifacts": [],
            })
            with self.assertRaisesRegex(QualificationFailure, "no rendered artifacts"):
                validate_browser_receipt(receipt, SHA, scenario)

    def test_browser_sha_mismatch_fails_closed_before_artifact_use(self) -> None:
        scenario = load_manifest_from_object({
            "manifest_id": "history-v1", "materiality_id": "history",
            "description": "history", "browser_profile": "default",
        })
        with tempfile.TemporaryDirectory() as directory:
            receipt = Path(directory) / "browser.json"
            write_private(receipt, {
                "schema": "twelvehats.om2b.real-browser-workflow.v1",
                "authenticated": True,
                "all_county_operational_acceptance": False,
                "serving_sha": "b" * 40,
                "phase": "initial",
                "fixture": "SYNTHETIC_DISPOSABLE",
                "results": [{"status": "PASS"}],
                "artifacts": [],
            })
            with self.assertRaisesRegex(QualificationFailure, "serving SHA"):
                validate_browser_receipt(receipt, SHA, scenario)


def load_manifest_from_object(scenario: dict[str, object]):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "manifest.json"
        write_private(path, manifest(scenario, {
            "manifest_id": "second-v1", "materiality_id": "second",
            "description": "second", "browser_profile": "qbo_historical",
        }))
        return load_manifest(path).scenarios[0]


if __name__ == "__main__":
    unittest.main()
