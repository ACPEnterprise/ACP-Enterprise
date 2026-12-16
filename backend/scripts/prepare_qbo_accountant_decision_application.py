"""Create a secret-free, idempotent QBO accountant-decision receipt."""

from __future__ import annotations

import argparse
import json
import os
import stat
from pathlib import Path

from app.qbo_source.accountant_decision_application import (
    DecisionApplicationRequest,
    preview_accountant_decision_application,
    verify_decision_application_receipt,
)


def _read_request(path: Path) -> DecisionApplicationRequest:
    if path.is_symlink() or not path.is_file():
        raise ValueError("decision application input must be a regular file")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError("decision application input must be a JSON object")
    return DecisionApplicationRequest.model_validate(value)


def _canonical(value: object) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str) + "\n"
    ).encode()


def build_receipt(input_path: Path, output_path: Path) -> dict[str, object]:
    parent = output_path.parent
    if parent.is_symlink() or not parent.is_dir():
        raise ValueError("receipt output parent must be an existing directory")
    if stat.S_IMODE(parent.stat().st_mode) & 0o077:
        raise ValueError("receipt output parent must be owner-only")
    request = _read_request(input_path)
    receipt = preview_accountant_decision_application(request)
    verify_decision_application_receipt(receipt)
    value = receipt.model_dump(mode="json")
    payload = _canonical(value)
    if output_path.exists():
        if output_path.is_symlink() or output_path.read_bytes() != payload:
            raise ValueError("existing decision application receipt conflicts")
        return value
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(output_path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    receipt = build_receipt(args.input, args.output)
    print(
        json.dumps(
            {
                "state": receipt["state"],
                "ready_count": receipt["ready_count"],
                "held_count": receipt["held_count"],
                "receipt_digest": receipt["receipt_digest"],
                "financial_mutation": "not_performed",
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
