from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
from app.core.config import Settings
from app.payments.contracts import (
    HostedCheckoutRequest,
    HostedCheckoutResult,
    ProviderRequest,
    ProviderResult,
    VerifiedWebhook,
)
from app.payments.errors import PaymentSecurityError
from app.payments.merchant_runtime import MerchantRuntime
from app.payments.models import MerchantAccountConfiguration
from app.platform.secrets import ProtectedSecretProvider, SecretMaterial


class SyntheticHostedProvider:
    name = "swipe_pay"

    async def create_checkout(
        self, request: HostedCheckoutRequest
    ) -> HostedCheckoutResult:
        raise NotImplementedError

    async def collect(self, request: ProviderRequest) -> ProviderResult:
        raise NotImplementedError

    async def refund(self, request: ProviderRequest) -> ProviderResult:
        raise NotImplementedError

    async def lookup(self, provider_operation_id: str) -> ProviderResult:
        raise NotImplementedError


class SyntheticVerifier:
    def verify(
        self,
        *,
        raw_body: bytes,
        signature: str,
        timestamp: str,
        merchant_account: str,
    ) -> VerifiedWebhook:
        raise NotImplementedError


class SyntheticSwipePayAdapter:
    name = "swipe_pay"
    api_fields = frozenset({"access_token"})
    webhook_fields = frozenset({"signature_key"})

    async def checkout_provider(
        self,
        *,
        custody: ProtectedSecretProvider,
        reference: str,
        environment: str,
        merchant_account: str,
        now: datetime,
    ) -> SyntheticHostedProvider:
        del environment, merchant_account, now
        assert custody.read(reference).values["access_token"]
        return SyntheticHostedProvider()

    def webhook_verifier(
        self, *, material: SecretMaterial, notification_url: str
    ) -> SyntheticVerifier:
        del material, notification_url
        return SyntheticVerifier()

    def webhook_headers(self, headers):
        return headers.get("x-synthetic-signature", ""), headers.get(
            "x-synthetic-timestamp", ""
        )

    def credential_ready(
        self,
        *,
        material: SecretMaterial,
        environment: str,
        merchant_account: str,
        now: datetime,
    ) -> bool:
        del environment, merchant_account, now
        return bool(material.values.get("access_token"))


@pytest.mark.asyncio
async def test_provider_adapter_is_explicitly_registered_and_tenant_scoped(
    tmp_path: Path,
) -> None:
    company_id = uuid4()
    repository = Path.cwd()
    root = tmp_path / "runtime"
    prefix = f"payments/sandbox/swipe_pay/company/{company_id}"
    configuration = cast(
        MerchantAccountConfiguration,
        SimpleNamespace(
            company_id=company_id,
            provider="swipe_pay",
            environment="sandbox",
            merchant_account="synthetic-merchant",
            api_credential_reference=f"{prefix}/api",
            webhook_secret_reference=f"{prefix}/webhook",
            webhook_notification_url="https://example.test/webhook",
            status="active",
        ),
    )
    custody = ProtectedSecretProvider(
        root=root / "secrets",
        repository_root=repository,
        environment="sandbox",
    )
    custody.write(
        configuration.api_credential_reference,
        {"access_token": "synthetic-token"},
        expected_generation=None,
    )
    custody.write(
        configuration.webhook_secret_reference,
        {"signature_key": "synthetic-key"},
        expected_generation=None,
    )
    runtime = MerchantRuntime(
        Settings(
            environment="test",
            merchant_payments_enabled=True,
            merchant_runtime_root=str(root),
            merchant_repository_root=str(repository),
            merchant_checkout_return_origin="https://example.test",
        ),
        adapters={"swipe_pay": SyntheticSwipePayAdapter()},
    )
    assert runtime.credentials_ready(configuration)
    assert (await runtime.checkout_provider(configuration)).name == "swipe_pay"
    assert runtime.webhook_headers(
        configuration,
        {
            "x-synthetic-signature": "signature",
            "x-synthetic-timestamp": "timestamp",
        },
    ) == ("signature", "timestamp")


def test_registry_rejects_mismatched_adapter_identity(tmp_path: Path) -> None:
    with pytest.raises(PaymentSecurityError, match="registry"):
        MerchantRuntime(
            Settings(
                environment="test",
                merchant_payments_enabled=True,
                merchant_runtime_root=str(tmp_path / "runtime"),
                merchant_repository_root=str(Path.cwd()),
                merchant_checkout_return_origin="https://example.test",
            ),
            adapters={"not-swipe-pay": SyntheticSwipePayAdapter()},
        )
