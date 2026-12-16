"""Produce an owner-only, non-posting QBO opening-control authority document."""

from __future__ import annotations

import argparse
import json
import os
import stat
from pathlib import Path

from app.qbo_source.bounded_evidence import latest_bounded_evidence
from app.qbo_source.opening_control_package import (
    OpeningControlPackageBuildRequest,
    build_opening_control_authority,
    verify_opening_control_authority,
)


def _canonical(value: object) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str) + "\n"
    ).encode()


def _read_request(path: Path) -> OpeningControlPackageBuildRequest:
    if path.is_symlink() or not path.is_file():
        raise ValueError("opening package input must be a regular file")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError("opening package input must be a JSON object")
    return OpeningControlPackageBuildRequest.model_validate(value)


def build_package(input_path: Path, evidence_root: Path) -> dict[str, object]:
    """Validate protected custody and write one deterministic authority document."""
    root = evidence_root.expanduser().resolve()
    if evidence_root.is_symlink() or not root.is_dir():
        raise ValueError("QBO evidence root must be an existing regular directory")
    request = _read_request(input_path)
    packet = latest_bounded_evidence(root)
    if packet is None:
        raise ValueError("a sealed QBO source package is required")
    scope = request.decision_receipt.scope
    if (
        packet.manifest.get("run_id") != scope.package_identity
        or packet.bounded_manifest.get("realm_id") != scope.realm_id
        or packet.manifest_sha256 != scope.source_manifest_digest
    ):
        raise ValueError("sealed QBO package lineage conflicts with opening evidence")

    authority = build_opening_control_authority(request)
    verify_opening_control_authority(authority)
    controls = root / "controls"
    if controls.is_symlink():
        raise ValueError("opening control directory cannot be a symlink")
    if not controls.exists():
        controls.mkdir(mode=0o700)
    if not controls.is_dir() or stat.S_IMODE(controls.stat().st_mode) & 0o077:
        raise ValueError("opening control directory must be owner-only")
    output = controls / f"opening-{scope.package_identity}.json"
    payload = _canonical(authority)
    if output.exists():
        if output.is_symlink() or not output.is_file() or output.read_bytes() != payload:
            raise ValueError("existing opening control authority conflicts")
        return authority
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(output, flags, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return authority


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    args = parser.parse_args()
    result = build_package(args.input, args.evidence_root)
    print(
        json.dumps(
            {
                "package_identity": result["package_identity"],
                "authority_digest": result["authority_digest"],
                "opening_control_request_digest": result[
                    "opening_control_request_digest"
                ],
                "held_count": len(result["unresolved_holds"]),
                "financial_mutation": "not_performed",
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
