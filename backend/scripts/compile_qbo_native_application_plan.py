"""Compile an owner-only QBO native application proposal without executing it."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
from collections.abc import Mapping
from pathlib import Path

from app.qbo_source.native_application_plan import compile_native_application_plan


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _canonical(value: object) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def _load(path: Path, *, expected_sha256: str) -> Mapping[str, object]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("application plan input must be a regular file")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("application plan input must be owner-only")
    payload = path.read_bytes()
    if _sha256(payload) != expected_sha256:
        raise ValueError("application plan input digest mismatch")
    value = json.loads(payload)
    if not isinstance(value, Mapping):
        raise TypeError("application plan input must be an object")
    return value


def _write_idempotent(path: Path, value: object) -> str:
    payload = _canonical(value)
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.read_bytes() != payload:
            raise ValueError("existing application plan conflicts")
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


def compile_file(
    *, input_path: Path, expected_input_sha256: str, output_dir: Path
) -> dict[str, object]:
    destination = output_dir.expanduser().resolve()
    if not destination.is_dir() or destination.is_symlink():
        raise ValueError("output directory must be a real directory")
    if stat.S_IMODE(destination.stat().st_mode) & 0o077:
        raise ValueError("output directory must be owner-only")
    value = _load(
        input_path.expanduser().resolve(), expected_sha256=expected_input_sha256
    )
    receipt = compile_native_application_plan(value)
    receipt_sha = _write_idempotent(
        destination / "qbo-native-application-plan-receipt.json", receipt
    )
    return {
        **receipt,
        "receipt_sha256": receipt_sha,
        "output": str(destination),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--expected-input-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            compile_file(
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
