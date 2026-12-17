from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID

from app.core.config import settings
from app.qbo_source import intelligence
from app.qbo_source.intelligence import latest_qbo_reconciliation_fact


def test_latest_qbo_reconciliation_fact_projects_validated_register(monkeypatch, tmp_path):
    company_id = UUID("10000000-0000-0000-0000-000000000001")
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    register_path = tmp_path / "reconciliation-register.json"
    register_path.write_text('{"source_manifest_sha256":"' + "a" * 64 + '"}', encoding="utf-8")
    packet = SimpleNamespace(
        manifest_path=manifest,
        manifest={"run_id": "synthetic-run"},
    )
    register = {
        "source_manifest_sha256": "a" * 64,
        "source_cutoff": "2026-11-19",
        "fresh_record_count": 20_864,
        "historical_bounded_record_count": 20_748,
        "unlinked_payments": {"count": 77, "total": {"amount": "108114.91"}},
        "historical_unlinked_payments": {
            "count": 73,
            "total": {"amount": "85414.91"},
        },
        "exceptions": [{"classification": "UNRESOLVED"}],
    }
    monkeypatch.setattr(settings, "qbo_production_evidence_root", str(tmp_path))
    monkeypatch.setattr(settings, "qbo_production_acp_company_id", company_id)
    monkeypatch.setattr(intelligence, "latest_bounded_evidence", lambda root: packet)
    monkeypatch.setattr(
        intelligence, "load_reconciliation_register", lambda **kwargs: register
    )

    fact = latest_qbo_reconciliation_fact(
        context=SimpleNamespace(company=SimpleNamespace(id=company_id))
    )

    assert fact is not None
    assert fact.unlinked_count == 77
    assert fact.unlinked_total == "108114.91"
    assert fact.historical_unlinked_count == 73
    assert fact.exception_classifications == ("UNRESOLVED",)
    assert fact.mutation_authority == "none"
    assert len(fact.evidence_digest) == 64
