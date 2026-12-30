"""Qualify a sealed GET-only current HCP provider package without mutation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.operational_migration.hcp_current_provider_qualification import (
    qualify_current_provider_package,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-root", type=Path, required=True)
    parser.add_argument("--expected-company-id")
    parser.add_argument("--expected-source-provider", default="housecall_pro")
    args = parser.parse_args()
    receipt = qualify_current_provider_package(
        args.package_root,
        expected_company_id=args.expected_company_id,
        expected_source_provider=args.expected_source_provider,
    )
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0 if str(receipt["state"]).startswith("PASS_") else 2


if __name__ == "__main__":
    raise SystemExit(main())
