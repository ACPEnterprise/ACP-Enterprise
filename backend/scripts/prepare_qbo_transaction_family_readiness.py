"""Produce a read-only QBO transaction-family readiness register."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from app.qbo_source.admission_authority import load_qbo_admission_authority
from app.qbo_source.transaction_family_readiness import (
    load_transaction_family_readiness,
)


def _write_owner_only(path: Path, value: object) -> None:
    payload = (
        json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()
    if path.exists():
        if path.is_symlink() or path.read_bytes() != payload:
            raise ValueError("existing readiness register conflicts")
        return
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--admission-root", type=Path, required=True)
    parser.add_argument("--package-receipt-sha256", required=True)
    parser.add_argument("--source-manifest-sha256", required=True)
    parser.add_argument("--bounded-snapshot-sha256", required=True)
    parser.add_argument("--evidence-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    authority = load_qbo_admission_authority(
        args.admission_root,
        expected_receipt_sha256=args.package_receipt_sha256,
        expected_source_manifest_sha256=args.source_manifest_sha256,
        expected_bounded_snapshot_sha256=args.bounded_snapshot_sha256,
    )
    register = load_transaction_family_readiness(
        args.evidence_manifest, authority=authority
    )
    _write_owner_only(args.output, register)
    print(
        json.dumps(
            {
                "state": register["state"],
                "readiness_digest": register["readiness_digest"],
                "record_count": len(register["records"]),
                "external_mutation": False,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
