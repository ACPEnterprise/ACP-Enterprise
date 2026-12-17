from __future__ import annotations

from pathlib import Path

from backend.scripts.qualify_qbo_reconciliation_register import qualify


def test_qualification_reports_missing_bounded_source_without_writes(
    tmp_path: Path,
) -> None:
    result = qualify(tmp_path)

    assert result["state"] == "BLOCKED_SOURCE_UNAVAILABLE"
    assert result["mutation_authority"] == "none"
    assert result["external_mutations"] == 0
