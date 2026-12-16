from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPOSITORY_ROOT / "scripts/evidence_secret_guard.py"


def _run(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        (sys.executable, str(SCRIPT), "--path", str(path), "--repository-root", str(path.parent)),
        check=False,
        text=True,
        capture_output=True,
    )


def test_guard_accepts_nonsecret_custody_metadata(tmp_path: Path) -> None:
    receipt = tmp_path / "receipt.json"
    receipt.write_text(
        json.dumps(
            {
                "candidate_sha": "a" * 40,
                "token_path": "/run/acp-release/acceptance-reader/access-token",
                "token_issued": False,
                "token_required_for_live_acceptance": True,
                "credential_custody": {"mode": "0600", "storage": "container-volume"},
            }
        ),
        encoding="utf-8",
    )

    result = _run(receipt)

    assert result.returncode == 0
    assert "PASS" in result.stdout


def test_guard_rejects_sensitive_json_without_printing_value(tmp_path: Path) -> None:
    receipt = tmp_path / "receipt.json"
    secret = "synthetic-refresh-value-that-must-not-print"
    receipt.write_text(json.dumps({"refresh_token": secret}), encoding="utf-8")

    result = _run(receipt)

    assert result.returncode == 1
    assert "field=$.refresh_token" in result.stdout
    assert secret not in result.stdout


def test_guard_rejects_credential_bearing_filename(tmp_path: Path) -> None:
    credential_file = tmp_path / "technician-credentials.json"
    credential_file.write_text("{}\n", encoding="utf-8")

    result = _run(credential_file)

    assert result.returncode == 1
    assert "technician-credentials.json" in result.stdout


def test_guard_rejects_token_custody_filename(tmp_path: Path) -> None:
    token_file = tmp_path / "smoke-token"
    token_file.write_text("synthetic-token-placeholder\n", encoding="utf-8")

    result = _run(token_file)

    assert result.returncode == 1
    assert "smoke-token" in result.stdout


def test_guard_rejects_unquoted_secret_assignment(tmp_path: Path) -> None:
    receipt = tmp_path / "receipt.txt"
    receipt.write_text("password=unquoted-secret-value\n", encoding="utf-8")

    result = _run(receipt)

    assert result.returncode == 1
    assert "receipt.txt" in result.stdout
