from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import httpx
import pytest
from app.core.config import Settings
from app.payments.errors import PaymentSecurityError
from app.payments.merchant_adapters import SquareMerchantAdapter
from app.payments.merchant_runtime import MerchantRuntime
from app.payments.models import MerchantAccountConfiguration
from app.platform.secrets import ProtectedSecretProvider


def _configuration(
    company_id, *, merchant_account: str = "merchant-authorized"
) -> MerchantAccountConfiguration:
    prefix = f"payments/production/square/company/{company_id}"
    return cast(
        MerchantAccountConfiguration,
        SimpleNamespace(
            company_id=company_id,
            provider="square",
            environment="production",
            merchant_account=merchant_account,
            location_id="location-authorized",
            api_credential_reference=f"{prefix}/api",
            webhook_secret_reference=f"{prefix}/webhook",
            webhook_notification_url="https://example.test/webhook",
            accepted_methods=["card", "ach"],
            status="active",
        ),
    )


def _values(*, expires_at: datetime, merchant_account: str = "merchant-authorized"):
    return {
        "credential_type": "oauth2",
        "token_type": "Bearer",
        "access_token": "synthetic-access-token",
        "refresh_token": "synthetic-refresh-token",
        "client_id": "synthetic-client-id",
        "client_secret": "synthetic-client-secret",
        "expires_at": expires_at.isoformat(),
        "scopes": "MERCHANT_PROFILE_READ ORDERS_READ ORDERS_WRITE PAYMENTS_READ "
        "PAYMENTS_WRITE PAYOUTS_READ",
        "merchant_account": merchant_account,
    }


def _settings(runtime_root: Path, repository: Path) -> Settings:
    settings = Settings(
        environment="test",
        merchant_payments_enabled=True,
        merchant_runtime_root=str(runtime_root),
        merchant_repository_root=str(repository),
        merchant_checkout_return_origin="https://example.test",
    )
    # Exercise the production merchant boundary without inventing unrelated
    # release-manifest authority required by the complete production Settings.
    settings.environment = "production"
    return settings


@pytest.mark.asyncio
async def test_production_oauth_refresh_rotates_with_compare_and_swap(
    tmp_path: Path,
) -> None:
    company_id = uuid4()
    repository = Path.cwd()
    runtime_root = tmp_path / "runtime"
    configuration = _configuration(company_id)
    custody = ProtectedSecretProvider(
        root=runtime_root / "secrets",
        repository_root=repository,
        environment="production",
    )
    now = datetime.now(timezone.utc)
    custody.write(
        configuration.api_credential_reference,
        _values(expires_at=now + timedelta(seconds=30)),
        expected_generation=None,
    )
    custody.write(
        configuration.webhook_secret_reference,
        {"signature_key": "synthetic-signature-key"},
        expected_generation=None,
    )

    def refresh(request: httpx.Request) -> httpx.Response:
        document = json.loads(request.content)
        assert document["refresh_token"] == "synthetic-refresh-token"
        assert "synthetic-client-secret" in request.content.decode()
        return httpx.Response(
            200,
            json={
                "access_token": "rotated-access-token",
                "refresh_token": "rotated-refresh-token",
                "expires_at": (now + timedelta(hours=1)).isoformat(),
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(refresh))
    runtime = MerchantRuntime(
        _settings(runtime_root, repository),
        adapters={"square": SquareMerchantAdapter(client)},
    )
    assert runtime.credentials_ready(configuration)
    provider = await runtime.checkout_provider(configuration)
    assert provider.name == "square"
    rotated = custody.read(configuration.api_credential_reference)
    assert rotated.generation == 2
    assert rotated.values["access_token"] == "rotated-access-token"
    assert rotated.values["refresh_token"] == "rotated-refresh-token"
    await client.aclose()


@pytest.mark.asyncio
async def test_production_oauth_binding_scope_and_type_fail_closed(
    tmp_path: Path,
) -> None:
    company_id = uuid4()
    repository = Path.cwd()
    runtime_root = tmp_path / "runtime"
    configuration = _configuration(company_id)
    custody = ProtectedSecretProvider(
        root=runtime_root / "secrets",
        repository_root=repository,
        environment="production",
    )
    values = _values(
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        merchant_account="another-merchant",
    )
    values["scopes"] = "PAYMENTS_READ"
    custody.write(
        configuration.api_credential_reference, values, expected_generation=None
    )
    custody.write(
        configuration.webhook_secret_reference,
        {"signature_key": "synthetic-signature-key"},
        expected_generation=None,
    )
    runtime = MerchantRuntime(_settings(runtime_root, repository))
    assert not runtime.credentials_ready(configuration)
    with pytest.raises(PaymentSecurityError):
        await runtime.checkout_provider(configuration)


@pytest.mark.asyncio
async def test_production_oauth_naive_expiry_fails_closed(tmp_path: Path) -> None:
    company_id = uuid4()
    repository = Path.cwd()
    runtime_root = tmp_path / "runtime"
    configuration = _configuration(company_id)
    custody = ProtectedSecretProvider(
        root=runtime_root / "secrets",
        repository_root=repository,
        environment="production",
    )
    values = _values(expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
    values["expires_at"] = "2026-11-29T12:00:00"
    custody.write(
        configuration.api_credential_reference, values, expected_generation=None
    )
    custody.write(
        configuration.webhook_secret_reference,
        {"signature_key": "synthetic-signature-key"},
        expected_generation=None,
    )

    runtime = MerchantRuntime(_settings(runtime_root, repository))
    assert not runtime.credentials_ready(configuration)
    with pytest.raises(PaymentSecurityError):
        await runtime.checkout_provider(configuration)
