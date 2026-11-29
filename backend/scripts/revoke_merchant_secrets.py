#!/usr/bin/env python3
"""Fail-closed revocation of one tenant merchant credential binding."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from uuid import UUID

from app.platform.secrets import ProtectedSecretProvider, SecretProviderError


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-root", type=Path, required=True)
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument(
        "--environment", choices=("sandbox", "production"), required=True
    )
    parser.add_argument("--provider", required=True)
    parser.add_argument("--company-id", type=UUID, required=True)
    parser.add_argument("--api-generation", type=int, required=True)
    parser.add_argument("--webhook-generation", type=int, required=True)
    args = parser.parse_args()

    if re.fullmatch(r"[a-z][a-z0-9_]{1,31}", args.provider) is None:
        raise SecretProviderError("merchant_provider_invalid")
    custody = ProtectedSecretProvider(
        root=args.runtime_root / "secrets",
        repository_root=args.repository_root,
        environment=args.environment,
    )
    prefix = f"payments/{args.environment}/{args.provider}/company/{args.company_id}"
    # Removing webhook verification first makes any partial revocation fail closed.
    custody.revoke(f"{prefix}/webhook", expected_generation=args.webhook_generation)
    custody.revoke(f"{prefix}/api", expected_generation=args.api_generation)
    print(
        json.dumps(
            {
                "status": "REVOKED",
                "provider": args.provider,
                "environment": args.environment,
                "company_id": str(args.company_id),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, SecretProviderError, ValueError) as error:
        print(
            json.dumps(
                {
                    "status": "REJECTED",
                    "code": getattr(error, "code", "custody_unavailable"),
                },
                sort_keys=True,
            )
        )
        raise SystemExit(2) from None
