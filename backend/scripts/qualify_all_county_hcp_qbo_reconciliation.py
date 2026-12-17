"""Qualify All County HCP/QBO evidence without provider or accounting writes."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.operational_migration.hcp_qbo_financial_reconciliation import (
    build_reconciliation,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hcp-package-root", type=Path, required=True)
    parser.add_argument("--qbo-register", type=Path, required=True)
    parser.add_argument("--expected-company-id")
    args = parser.parse_args()
    receipt = build_reconciliation(
        hcp_package_root=args.hcp_package_root,
        qbo_register_path=args.qbo_register,
        expected_company_id=args.expected_company_id,
    )
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0 if str(receipt["state"]).startswith("PASS_") else 2


if __name__ == "__main__":
    raise SystemExit(main())
