from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from scripts.execute_six_cycle_payroll_qualification import retain_browser_artifacts


def test_retains_digest_verified_private_browser_artifacts(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    content = b"synthetic-browser-image"
    (source / "cycle-1-payroll.png").write_bytes(content)
    target = tmp_path / "retained"
    artifacts = [
        {
            "name": "cycle-1-payroll",
            "sha256": hashlib.sha256(content).hexdigest(),
            "bytes": len(content),
        }
    ]

    assert retain_browser_artifacts(
        artifacts, source_directory=source, target_directory=target
    ) == artifacts
    assert (target / "cycle-1-payroll.png").read_bytes() == content
    assert os.stat(target).st_mode & 0o777 == 0o700
    assert os.stat(target / "cycle-1-payroll.png").st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "artifacts",
    [
        [],
        [{"name": "../escape", "sha256": "a" * 64}],
        [{"name": "cycle-1-payroll", "sha256": "a" * 64}],
    ],
)
def test_rejects_missing_unsafe_or_tampered_browser_artifacts(
    tmp_path: Path, artifacts: list[dict[str, object]]
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "cycle-1-payroll.png").write_bytes(b"different")

    with pytest.raises((RuntimeError, FileNotFoundError)):
        retain_browser_artifacts(
            artifacts,
            source_directory=source,
            target_directory=tmp_path / "retained",
        )
