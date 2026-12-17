"""Verify authenticated native-accounting readback without mutating accounting."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
from collections.abc import Mapping
from pathlib import Path

from app.qbo_source.post_admission_verification import (
    build_native_migration_verification,
)


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _canonical(value: object) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("duplicate verification field")
    return result


def _load(path: Path, *, expected_sha256: str) -> Mapping[str, object]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("verification input must be a regular file")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("verification input must be owner-only")
    payload = path.read_bytes()
    if _sha256(payload) != expected_sha256:
        raise ValueError("verification input digest mismatch")
    value = json.loads(payload, object_pairs_hook=_unique_fields)
    if not isinstance(value, Mapping):
        raise TypeError("verification input must be an object")
    return value


def _write_idempotent(path: Path, value: object) -> str:
    payload = _canonical(value)
    if path.exists():
        if (
            path.is_symlink()
            or not path.is_file()
            or stat.S_IMODE(path.stat().st_mode) & 0o077
            or path.read_bytes() != payload
        ):
            raise ValueError("existing verification receipt conflicts")
        return _sha256(payload)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return _sha256(payload)


def verify_file(
    *, input_path: Path, expected_input_sha256: str, output_dir: Path
) -> dict[str, object]:
    output_dir = output_dir.expanduser().absolute()
    if not output_dir.is_dir() or output_dir.is_symlink():
        raise ValueError("output directory must be a real directory")
    if stat.S_IMODE(output_dir.stat().st_mode) & 0o077:
        raise ValueError("output directory must be owner-only")
    value = _load(
        input_path.expanduser().absolute(), expected_sha256=expected_input_sha256
    )
    receipt = build_native_migration_verification(value)
    receipt_sha = _write_idempotent(
        output_dir / "native-migration-verification-receipt.json", receipt
    )
    return {**receipt, "receipt_sha256": receipt_sha, "output": str(output_dir)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--expected-input-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            verify_file(
                input_path=args.input,
                expected_input_sha256=args.expected_input_sha256,
                output_dir=args.output_dir,
            ),
            sort_keys=True,
            separators=(",", ":"),
        )
    )


if __name__ == "__main__":
    main()
