from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

from app.lia.retrieval import GovernedRetrievalService
from app.platform.permissions.codes import AccountingPermission


def test_lia_qbo_reconciliation_adapter_preserves_exception_authority(monkeypatch):
    company_id = UUID("10000000-0000-0000-0000-000000000001")
    fact = SimpleNamespace(
        evidence_digest="e" * 64,
        cutoff="2026-11-19",
        unlinked_count=77,
        unlinked_total="108114.91",
        historical_unlinked_count=73,
        historical_unlinked_total="85414.91",
        exception_count=4,
    )
    monkeypatch.setattr(
        "app.lia.retrieval.latest_qbo_reconciliation_fact",
        lambda *, context: fact,
    )

    class Context:
        company = SimpleNamespace(id=company_id)
        active_branch = None
        authorized_branch_ids = frozenset()
        authorization_version = 9

        @staticmethod
        def has_permission(permission):
            return permission == AccountingPermission.REPORT_READ

    evidence = GovernedRetrievalService._qbo_reconciliation(
        Context(), datetime(2026, 12, 17, tzinfo=timezone.utc)
    )

    assert len(evidence) == 1
    item = evidence[0]
    assert item.domain == "qbo"
    assert item.count == 77
    assert "unlinked_total=108114.91" in (item.state or "")
    assert "not ACP posted-ledger authority" in item.limitations[0]
    assert "apply payments" in item.limitations[2]
