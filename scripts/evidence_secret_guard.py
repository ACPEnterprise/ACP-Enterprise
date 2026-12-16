#!/usr/bin/env python3
"""Fail-closed guard for publishable qualification evidence.

Runtime credentials and session material belong in private custody, never in
receipts, manifests, logs, or committed evidence.  This module reports only
paths and field names; it never prints secret values.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable


FORBIDDEN_FILENAME = re.compile(
    r"(?:^|[-_.])(?:credentials?|passwords?|secrets?|tokens?|access[-_]?tokens?|"
    r"refresh[-_]?tokens?|session[-_]?bundles?)(?:$|[-_.])",
    re.IGNORECASE,
)
FORBIDDEN_KEY = re.compile(
    r"(?:^|_)(?:password|passwd|secret|refresh_token|access_token|id_token|"
    r"api_key|client_secret|private_key|credential|credentials|session_bundle)"
    r"(?:$|_)",
    re.IGNORECASE,
)
FORBIDDEN_TEXT = (
    re.compile(rb"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{20,}"),
    re.compile(rb"(?i)(?:refresh[_-]?token|access[_-]?token|password|secret|"
               rb"client[_-]?secret|api[_-]?key)\s*[:=]\s*[\"'][^\"']+"),
    re.compile(rb"(?i)(?:refresh[_-]?token|access[_-]?token|password|secret|"
               rb"client[_-]?secret|api[_-]?key)\s*[:=]\s*"
               rb"(?!(?:unavailable|none|false|null|redacted|not[_ -]?verified)\b)"
               rb"[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(rb"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
)

# These fields describe custody policy and are safe only when they contain
# metadata.  A recursive scan still rejects nested secret fields.
SAFE_METADATA_KEYS = {
    "token_path",
    "token_issued",
    "token_required_for_live_acceptance",
    "credential_custody",
    "credential_usability",
    "identity_invalidation",
    "session_revocation",
    "environment_teardown",
    "secret_custody_check",
    "client_credential_read",
    "credential_storage",
    "linux_credential_storage",
    "macos_credential_storage",
    "linux_password_store",
    "linux_password_store_basic",
    "credential_storage_flag",
}


def _nonempty(value: Any) -> bool:
    return value not in (None, "", [], {}, False)


def _json_findings(value: Any, path: str = "$") -> list[str]:
    findings: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            key_text = str(key)
            child_path = f"{path}.{key_text}"
            if FORBIDDEN_KEY.search(key_text) and key_text not in SAFE_METADATA_KEYS and _nonempty(child):
                findings.append(f"field={child_path}")
            findings.extend(_json_findings(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            findings.extend(_json_findings(child, f"{path}[{index}]"))
    return findings


def _file_findings(path: Path, *, relative: str) -> list[str]:
    findings: list[str] = []
    if any(FORBIDDEN_FILENAME.search(part) for part in path.parts):
        findings.append(f"filename={relative}")
    try:
        content = path.read_bytes()
    except OSError as error:
        return [f"unreadable={relative}:{error.__class__.__name__}"]
    for signature in FORBIDDEN_TEXT:
        if signature.search(content):
            findings.append(f"content={relative}")
            break
    if path.suffix.lower() == ".json":
        try:
            payload = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return findings
        findings.extend(f"json={relative}:{item}" for item in _json_findings(payload))
    return findings


def scan_paths(paths: Iterable[Path], *, root: Path | None = None) -> list[str]:
    findings: list[str] = []
    root = (root or Path.cwd()).resolve()
    for supplied in paths:
        path = supplied.resolve()
        if path.is_symlink():
            findings.append(f"symlink={path}")
            continue
        if path.is_file():
            files = (path,)
        elif path.is_dir():
            files = (candidate for candidate in path.rglob("*") if candidate.is_file())
        else:
            findings.append(f"missing={path}")
            continue
        for file_path in files:
            if ".git" in file_path.parts:
                continue
            try:
                relative = str(file_path.relative_to(root))
            except ValueError:
                relative = str(file_path)
            findings.extend(_file_findings(file_path, relative=relative))
    return sorted(set(findings))


def tracked_evidence_paths(repository_root: Path) -> list[Path]:
    output = subprocess.check_output(
        ("git", "-C", str(repository_root), "ls-files"), text=True
    )
    prefixes = ("docs/quality/", "docs/coordination/", "docs/evidence/")
    return [
        repository_root / relative
        for relative in output.splitlines()
        if relative.startswith(prefixes)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", action="append", type=Path, default=[])
    parser.add_argument("--repository-root", type=Path, default=Path.cwd())
    parser.add_argument("--tracked-evidence", action="store_true")
    args = parser.parse_args()
    if not args.path and not args.tracked_evidence:
        parser.error("provide --path or --tracked-evidence")
    paths = tracked_evidence_paths(args.repository_root) if args.tracked_evidence else args.path
    findings = scan_paths(paths, root=args.repository_root)
    if findings:
        print("publishable evidence rejected: secret-bearing material detected")
        for finding in findings:
            print(f"- {finding}")
        return 1
    print("publishable evidence secret guard: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
