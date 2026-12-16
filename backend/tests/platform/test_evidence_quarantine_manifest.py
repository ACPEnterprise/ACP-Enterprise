from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPOSITORY_ROOT / "scripts/build-evidence-quarantine-manifest.py"


def test_manifest_hashes_explicit_private_runtime_paths_without_copying_content(
    tmp_path: Path,
) -> None:
    custody = tmp_path / "runtime-custody"
    custody.mkdir()
    credential = custody / "technician-credentials.json"
    secret = "do-not-print-this-value"
    credential.write_text(
        json.dumps({"email": "synthetic@example.invalid", "password": secret}),
        encoding="utf-8",
    )
    output = tmp_path / "quarantine.json"

    result = subprocess.run(
        (
            sys.executable,
            str(SCRIPT),
            "--repository-root",
            str(REPOSITORY_ROOT),
            "--candidate-sha",
            "a" * 40,
            "--environment-id",
            "acp_application_acceptance_test",
            "--origin-environment-id",
            "acp_application_acceptance_test",
            "--path",
            str(custody),
            "--output",
            str(output),
        ),
        check=False,
        text=True,
        capture_output=True,
    )

    assert result.returncode == 0
    rendered = output.read_text(encoding="utf-8")
    payload = json.loads(rendered)
    assert payload["files"][0]["sha256"] == hashlib.sha256(
        credential.read_bytes()
    ).hexdigest()
    assert secret not in rendered
    assert payload["files"][0]["publishable"] is False
    assert payload["files"][0]["origin_environment_id"] == "acp_application_acceptance_test"
