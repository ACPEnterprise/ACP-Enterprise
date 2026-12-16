#!/usr/bin/env python3
"""Build an exact-only HCP/QBO Invoice crosswalk receipt."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.operational_migration.hcp_qbo_invoice_crosswalk import (
    qualify_invoice_crosswalk,
    write_immutable_receipt,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    arguments = parser.parse_args()
    document = json.loads(arguments.evidence.read_bytes())
    if not isinstance(document, dict):
        raise TypeError("Invoice crosswalk evidence must be an object")
    receipt = qualify_invoice_crosswalk(document)
    write_immutable_receipt(arguments.receipt, receipt)
    print(
        json.dumps(
            {
                "status": "QUALIFIED",
                "exact_bindings": receipt.counts["exact_bindings"],
                "held_records": receipt.counts["held_records"],
                "receipt_digest": receipt.digest,
                "mutation_authority": "none",
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
