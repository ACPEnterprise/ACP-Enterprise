#!/usr/bin/env python3
"""Provision tenant merchant secrets without printing or persisting their values."""

from __future__ import annotations

import argparse
import json
import stat
from pathlib import Path
from uuid import UUID

from app.platform.secrets import ProtectedSecretProvider, SecretProviderError


def protected_value(path: Path) -> str:
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or stat.S_IMODE(metadata.st_mode) & 0o077:
        raise SecretProviderError("secret_source_permissions_invalid")
    value = path.read_text(encoding="utf-8").strip()
    if not value or "\n" in value or "\r" in value:
        raise SecretProviderError("secret_source_invalid")
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-root", type=Path, required=True)
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument(
        "--environment", choices=("sandbox", "production"), required=True
    )
    parser.add_argument("--company-id", type=UUID, required=True)
    parser.add_argument("--access-token-file", type=Path, required=True)
    parser.add_argument("--webhook-signature-key-file", type=Path, required=True)
    parser.add_argument("--expected-api-generation", type=int)
    parser.add_argument("--expected-webhook-generation", type=int)
    args = parser.parse_args()

    provider = ProtectedSecretProvider(
        root=args.runtime_root / "secrets",
        repository_root=args.repository_root,
        environment=args.environment,
    )
    prefix = f"payments/{args.environment}/square/company/{args.company_id}"
    api = provider.write(
        f"{prefix}/api",
        {"access_token": protected_value(args.access_token_file)},
        expected_generation=args.expected_api_generation,
    )
    webhook = provider.write(
        f"{prefix}/webhook",
        {"signature_key": protected_value(args.webhook_signature_key_file)},
        expected_generation=args.expected_webhook_generation,
    )
    print(
        json.dumps(
            {
                "status": "PROVISIONED",
                "provider": "square",
                "environment": args.environment,
                "company_id": str(args.company_id),
                "api_generation": api.generation,
                "webhook_generation": webhook.generation,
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
