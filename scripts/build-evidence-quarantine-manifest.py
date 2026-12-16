#!/usr/bin/env python3
"""Create a hash-only quarantine inventory for unsafe evidence files.

The inventory never copies or prints credential values.  It records enough
metadata to preserve provenance and failure history while preventing the
affected files from being treated as publishable evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path


UNSAFE_NAME = re.compile(
    r"(?:^|[-_.])(?:credentials?|passwords?|secrets?|access[-_]?tokens?|"
    r"refresh[-_]?tokens?|session[-_]?bundles?)(?:$|[-_.])",
    re.IGNORECASE,
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository-root", type=Path, default=Path.cwd())
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    root = args.repository_root.resolve()
    tracked = subprocess.check_output(("git", "-C", str(root), "ls-files"), text=True)
    files = []
    for relative in tracked.splitlines():
        if not relative.startswith(("docs/quality/", "docs/coordination/", "docs/evidence/")):
            continue
        path = root / relative
        if not path.is_file() or not UNSAFE_NAME.search(path.name):
            continue
        stat_result = path.stat()
        files.append(
            {
                "path": relative,
                "sha256": sha256(path),
                "bytes": stat_result.st_size,
                "mode": f"{stat_result.st_mode & 0o777:04o}",
                "publishable": False,
                "content_preserved_by_hash_only": True,
            }
        )

    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.parent.chmod(0o700)
    payload = {
        "schema": "twelvehats.evidence-quarantine/v1",
        "status": "QUARANTINED",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "repository_head": subprocess.check_output(
            ("git", "-C", str(root), "rev-parse", "HEAD"), text=True
        ).strip(),
        "candidate_sha": args.candidate_sha,
        "publishable": False,
        "identity_invalidation": "NOT_VERIFIED",
        "session_revocation": "NOT_VERIFIED",
        "environment_teardown": "NOT_VERIFIED",
        "credential_usability": "UNKNOWN_ASSUME_POTENTIALLY_USABLE",
        "files": sorted(files, key=lambda item: item["path"]),
    }
    output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(output, 0o600)
    print(f"quarantine_files={len(files)}")
    print(f"manifest={output}")
    print(f"manifest_sha256={sha256(output)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
