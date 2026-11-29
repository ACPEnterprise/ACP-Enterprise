#!/usr/bin/env python3
"""Provision tenant merchant secrets without printing or persisting their values."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
from pathlib import Path
from uuid import UUID

from app.platform.secrets import ProtectedSecretProvider, SecretProviderError


def protected_value(path: Path) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise SecretProviderError("secret_source_unavailable") from error
    try:
        metadata = os.fstat(descriptor)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or stat.S_IMODE(metadata.st_mode) & 0o077
            or metadata.st_uid != os.geteuid()
            or metadata.st_nlink != 1
            or metadata.st_size > 65_536
        ):
            raise SecretProviderError("secret_source_permissions_invalid")
        raw_value = os.read(descriptor, 65_537)
        if len(raw_value) != metadata.st_size:
            raise SecretProviderError("secret_source_invalid")
        value = raw_value.decode("utf-8").strip()
    finally:
        os.close(descriptor)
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
    parser.add_argument("--provider", default="square")
    parser.add_argument("--company-id", type=UUID, required=True)
    parser.add_argument("--merchant-account")
    parser.add_argument("--access-token-file", type=Path, required=True)
    parser.add_argument("--webhook-signature-key-file", type=Path, required=True)
    parser.add_argument("--refresh-token-file", type=Path)
    parser.add_argument("--client-id-file", type=Path)
    parser.add_argument("--client-secret-file", type=Path)
    parser.add_argument("--expires-at")
    parser.add_argument("--scopes", nargs="*")
    parser.add_argument("--expected-api-generation", type=int)
    parser.add_argument("--expected-webhook-generation", type=int)
    args = parser.parse_args()

    provider = ProtectedSecretProvider(
        root=args.runtime_root / "secrets",
        repository_root=args.repository_root,
        environment=args.environment,
    )
    if re.fullmatch(r"[a-z][a-z0-9_]{1,31}", args.provider) is None:
        raise SecretProviderError("merchant_provider_invalid")
    oauth_values = (
        args.refresh_token_file,
        args.client_id_file,
        args.client_secret_file,
        args.expires_at,
        args.scopes,
        args.merchant_account,
    )
    if args.environment == "production" and not all(oauth_values):
        raise SecretProviderError("merchant_oauth_material_incomplete")
    if any(oauth_values) and not all(oauth_values):
        raise SecretProviderError("merchant_oauth_material_incomplete")
    prefix = f"payments/{args.environment}/{args.provider}/company/{args.company_id}"
    webhook_values = {
        "signature_key": protected_value(args.webhook_signature_key_file),
        "signature_key_version": str((args.expected_webhook_generation or 0) + 1),
    }
    if args.expected_webhook_generation is not None:
        current_webhook = provider.read(f"{prefix}/webhook")
        if current_webhook.generation != args.expected_webhook_generation:
            raise SecretProviderError("secret_generation_conflict")
        current_signature = current_webhook.values.get("signature_key")
        if not current_signature:
            raise SecretProviderError("merchant_webhook_material_incomplete")
        webhook_values.update(
            {
                "previous_signature_key": current_signature,
                "previous_signature_key_version": current_webhook.values.get(
                    "signature_key_version", str(current_webhook.generation)
                ),
            }
        )
    # Webhook rotation is written first with bounded previous-key overlap. If the
    # API CAS then conflicts, both the old and new webhook keys remain accepted.
    webhook = provider.write(
        f"{prefix}/webhook",
        webhook_values,
        expected_generation=args.expected_webhook_generation,
    )
    api_values = {"access_token": protected_value(args.access_token_file)}
    if all(oauth_values):
        assert args.refresh_token_file is not None
        assert args.client_id_file is not None
        assert args.client_secret_file is not None
        assert args.expires_at is not None
        assert args.scopes is not None
        assert args.merchant_account is not None
        api_values.update(
            {
                "credential_type": "oauth2",
                "token_type": "Bearer",
                "refresh_token": protected_value(args.refresh_token_file),
                "client_id": protected_value(args.client_id_file),
                "client_secret": protected_value(args.client_secret_file),
                "expires_at": args.expires_at,
                "scopes": " ".join(sorted(set(args.scopes))),
                "merchant_account": args.merchant_account,
            }
        )
    api = provider.write(
        f"{prefix}/api",
        api_values,
        expected_generation=args.expected_api_generation,
    )
    print(
        json.dumps(
            {
                "status": "PROVISIONED",
                "provider": args.provider,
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
