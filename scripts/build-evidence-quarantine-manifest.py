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
    r"(?:^|[-_.])(?:credentials?|passwords?|secrets?|tokens?|access[-_]?tokens?|"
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
    parser.add_argument(
        "--path",
        action="append",
        type=Path,
        default=[],
        help="Private runtime custody file or directory to inventory by hash only.",
    )
    parser.add_argument("--environment-id", default=None)
    parser.add_argument(
        "--origin-environment-id",
        default=None,
        help="Origin environment for every supplied private custody path.",
    )
    parser.add_argument("--identity-invalidation", default="NOT_VERIFIED")
    parser.add_argument("--session-revocation", default="NOT_VERIFIED")
    parser.add_argument("--environment-teardown", default="NOT_VERIFIED")
    parser.add_argument("--credential-usability", default="UNKNOWN_ASSUME_POTENTIALLY_USABLE")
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

    # Runtime custody is deliberately outside the repository.  When a
    # qualification run is contained, callers may supply the private custody
    # paths explicitly.  Only filename-matched credential/session material is
    # recorded, and only its metadata and digest are emitted.
    runtime_root = root
    for supplied in args.path:
        path = supplied.resolve()
        if path.is_symlink():
            continue
        candidates = (path,) if path.is_file() else path.rglob("*") if path.is_dir() else ()
        for candidate in candidates:
            if not candidate.is_file() or not UNSAFE_NAME.search(candidate.name):
                continue
            stat_result = candidate.stat()
            try:
                relative = str(candidate.relative_to(runtime_root))
            except ValueError:
                relative = str(candidate)
            files.append(
                {
                    "path": relative,
                    "sha256": sha256(candidate),
                    "bytes": stat_result.st_size,
                    "mode": f"{stat_result.st_mode & 0o777:04o}",
                    "publishable": False,
                    "content_preserved_by_hash_only": True,
                    "custody_origin": "private_runtime_custody",
                    **(
                        {"origin_environment_id": args.origin_environment_id}
                        if args.origin_environment_id
                        else {}
                    ),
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
        "environment_id": args.environment_id,
        "publishable": False,
        "identity_invalidation": args.identity_invalidation,
        "session_revocation": args.session_revocation,
        "environment_teardown": args.environment_teardown,
        "credential_usability": args.credential_usability,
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
