#!/usr/bin/env python3
"""Build the 100-scenario rendered Golden Workflow manifest.

The manifest contains only synthetic scenario metadata. It never creates
business records and never contains credentials. The qualification harness
passes each dimension set into the existing application-integrated workflow,
which records the dimensions in the per-scenario custody receipts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import stat
from pathlib import Path

from golden_workflow_accounting_qualification import SCENARIO_COUNT, _scenario


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--count", type=int, default=SCENARIO_COUNT)
    args = parser.parse_args()
    if args.count < 2 or args.count > SCENARIO_COUNT:
        raise SystemExit(f"--count must be between 2 and {SCENARIO_COUNT}")
    scenarios = []
    for index in range(args.count):
        source = _scenario(index)
        dimensions = source["dimensions"]
        materiality_id = hashlib.sha256(
            json.dumps(dimensions, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()[:24]
        scenarios.append({
            "manifest_id": f"gw001-{index + 1:03d}",
            "materiality_id": materiality_id,
            "description": "Synthetic rendered customer-to-job workflow: "
            + ", ".join(f"{key}={value}" for key, value in sorted(dimensions.items())),
            "browser_profile": "revenue_cycle",
            "revenue_cycle": True,
            "dimensions": dimensions,
        })
    payload = {
        "schema": "twelvehats.golden-workflow-scenarios/v1",
        "candidate_sha": args.candidate,
        "base_url": args.base_url.rstrip("/"),
        "scenario_count": SCENARIO_COUNT,
        "scenarios": scenarios,
    }
    if len({item["materiality_id"] for item in scenarios}) != args.count:
        raise SystemExit("scenario dimensions are not materially distinct")
    args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    args.output.chmod(stat.S_IRUSR | stat.S_IWUSR)
    print(json.dumps({"status": "PASS", "scenario_count": args.count, "output": str(args.output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
