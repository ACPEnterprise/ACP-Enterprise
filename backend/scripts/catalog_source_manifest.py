"""Create a read-only manifest for subscriber-owned XLSX catalog sources."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.price_book.catalog_source import build_active_catalog_manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--services", type=Path, required=True)
    parser.add_argument("--materials", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    manifest = build_active_catalog_manifest(
        services=args.services,
        materials=args.materials,
    )
    payload = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(payload)
    else:
        print(payload, end="")


if __name__ == "__main__":
    main()
