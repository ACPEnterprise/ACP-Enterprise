from __future__ import annotations

import hashlib
import json
from pathlib import Path

from backend.scripts import qualify_protected_intelligence_admission as admission


def _qualified() -> dict[str, object]:
    return {
        "state": "REGISTER_ADMITTED_CROSSWALK_PENDING",
        "source_run_id": "run-1",
        "source_manifest_sha256": "a" * 64,
        "source_cutoff": "2026-11-19",
        "unlinked_payments": {"count": 77, "total": {"amount": "108114.91"}},
        "historical_unlinked_payments": {
            "count": 73,
            "total": {"amount": "85414.91"},
        },
    }


def test_protected_admission_requires_exact_expected_controls(monkeypatch, tmp_path: Path):
    register = tmp_path / "reconciliation-register.json"
    register.write_text(json.dumps({"test": "register"}), encoding="utf-8")
    digest = hashlib.sha256(register.read_bytes()).hexdigest()
    monkeypatch.setattr(admission, "qualify_qbo", lambda root: _qualified())

    receipt = admission.qualify(
        tmp_path,
        expected_source_manifest_sha256="a" * 64,
        expected_register_sha256=digest,
    )

    assert receipt["state"] == "PASS_PROTECTED_QBO_INTELLIGENCE_ADMISSION"
    assert receipt["mutation_authority"] == "none"
    assert all(receipt["checks"].values())


def test_protected_admission_rejects_historical_or_wrong_register(monkeypatch, tmp_path: Path):
    register = tmp_path / "reconciliation-register.json"
    register.write_text(json.dumps({"test": "old"}), encoding="utf-8")
    monkeypatch.setattr(admission, "qualify_qbo", lambda root: _qualified())

    receipt = admission.qualify(
        tmp_path,
        expected_source_manifest_sha256="b" * 64,
        expected_register_sha256="c" * 64,
    )

    assert receipt["state"] == "BLOCKED_EXPECTED_EVIDENCE_MISMATCH"
    assert receipt["mutation_authority"] == "none"
    assert receipt["qbo_qualification"]["checks"]["source_manifest_sha256"] is False
