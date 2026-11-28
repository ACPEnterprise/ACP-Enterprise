"""Normalize owner-downloaded HCP Price Book exports without mutating sources."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime
from pathlib import Path

from app.price_book.hcp_export import build_hcp_import_bundle


def _write_private(path: Path, value: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        output.write(value)


def _custody(path: Path, sha256: str) -> dict[str, object]:
    stat = path.stat()
    return {
        "observed_identity": path.name,
        "bytes": stat.st_size,
        "modified_at_epoch": stat.st_mtime,
        "sha256": sha256,
        "source_modified": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a governed draft-only Price Book CSV from HCP exports"
    )
    parser.add_argument("--services", type=Path, required=True)
    parser.add_argument("--materials", type=Path, required=True)
    parser.add_argument("--corroborating-services", type=Path)
    parser.add_argument(
        "--draft-effective-at", type=datetime.fromisoformat, required=True
    )
    parser.add_argument("--normalized-output", type=Path, required=True)
    parser.add_argument("--receipt-output", type=Path, required=True)
    args = parser.parse_args()
    bundle = build_hcp_import_bundle(
        services=args.services.read_bytes(),
        materials=args.materials.read_bytes(),
        corroborating_services=(
            args.corroborating_services.read_bytes()
            if args.corroborating_services is not None
            else None
        ),
        draft_effective_at=args.draft_effective_at,
    )
    sources = bundle.receipt["sources"]
    if not isinstance(sources, dict):
        raise TypeError("HCP reconciliation source receipt is invalid")
    custody = [
        _custody(args.services, str(sources["services"]["sha256"])),  # type: ignore[index]
        _custody(args.materials, str(sources["materials"]["sha256"])),  # type: ignore[index]
    ]
    if args.corroborating_services is not None:
        custody.append(
            _custody(
                args.corroborating_services,
                str(sources["services_corroboration"]["sha256"]),  # type: ignore[index]
            )
        )
    bundle.receipt["custody"] = {
        "originals_preserved_read_only": True,
        "files": sorted(custody, key=lambda item: str(item["observed_identity"])),
    }
    _write_private(args.normalized_output, bundle.normalized_csv)
    _write_private(
        args.receipt_output,
        json.dumps(bundle.receipt, indent=2, sort_keys=True) + "\n",
    )
    print(
        json.dumps(
            {
                "status": "PASS",
                "normalized_output": str(args.normalized_output),
                "receipt_output": str(args.receipt_output),
                "counts": bundle.receipt["counts"],
                "normalization": bundle.receipt["normalization"],
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
