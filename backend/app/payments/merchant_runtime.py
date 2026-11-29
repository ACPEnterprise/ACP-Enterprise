from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType

from app.core.config import Settings
from app.payments.contracts import HostedPaymentProvider, WebhookVerifier
from app.payments.errors import PaymentSecurityError
from app.payments.merchant_adapters import (
    MerchantProviderAdapter,
    default_merchant_adapters,
)
from app.payments.models import MerchantAccountConfiguration
from app.platform.secrets import ProtectedSecretProvider, SecretProviderError


class MerchantRuntime:
    """Resolve one tenant merchant binding without exposing secret material."""

    def __init__(
        self,
        settings: Settings,
        adapters: Mapping[str, MerchantProviderAdapter] | None = None,
    ) -> None:
        self.settings = settings
        selected = dict(adapters or default_merchant_adapters())
        if any(name != adapter.name for name, adapter in selected.items()):
            raise PaymentSecurityError("Merchant adapter registry is invalid.")
        self.adapters: Mapping[str, MerchantProviderAdapter] = MappingProxyType(
            selected
        )

    async def checkout_provider(
        self, configuration: MerchantAccountConfiguration
    ) -> HostedPaymentProvider:
        self._validate(configuration, require_active=True)
        return await self._adapter(configuration).checkout_provider(
            custody=self._secrets(configuration),
            reference=configuration.api_credential_reference,
            environment=configuration.environment,
            merchant_account=configuration.merchant_account,
            now=datetime.now(timezone.utc),
        )

    def webhook_verifier(
        self, configuration: MerchantAccountConfiguration
    ) -> WebhookVerifier:
        self._validate(configuration, require_active=True)
        material = self._secrets(configuration).read(
            configuration.webhook_secret_reference
        )
        return self._adapter(configuration).webhook_verifier(
            material=material,
            notification_url=configuration.webhook_notification_url,
        )

    def webhook_headers(
        self,
        configuration: MerchantAccountConfiguration,
        headers: Mapping[str, str],
    ) -> tuple[str, str]:
        self._validate(configuration, require_active=True)
        return self._adapter(configuration).webhook_headers(headers)

    def supports_provider(self, provider: str) -> bool:
        return provider in self.adapters

    def credentials_ready(self, configuration: MerchantAccountConfiguration) -> bool:
        try:
            self._validate(configuration, require_active=False)
            api = self._secrets(configuration).read(
                configuration.api_credential_reference
            )
            webhook = self._secrets(configuration).read(
                configuration.webhook_secret_reference
            )
            adapter = self._adapter(configuration)
            if (
                not adapter.credential_ready(
                    material=api,
                    environment=configuration.environment,
                    merchant_account=configuration.merchant_account,
                    now=datetime.now(timezone.utc),
                )
                or not adapter.webhook_fields <= webhook.values.keys()
                or any(not webhook.values[field] for field in adapter.webhook_fields)
            ):
                raise PaymentSecurityError("Merchant credential is incomplete.")
        except (PaymentSecurityError, SecretProviderError):
            return False
        return True

    def _validate(
        self, configuration: MerchantAccountConfiguration, *, require_active: bool
    ) -> None:
        if not self.settings.merchant_payments_enabled:
            raise PaymentSecurityError("Merchant payments are not enabled.")
        if require_active and configuration.status != "active":
            raise PaymentSecurityError("Merchant account is not active.")
        if not self.supports_provider(configuration.provider):
            raise PaymentSecurityError("Merchant provider is not supported.")
        expected_base = (
            f"payments/{configuration.environment}/{configuration.provider}/company/"
            f"{configuration.company_id}"
        )
        if (
            configuration.api_credential_reference != f"{expected_base}/api"
            or configuration.webhook_secret_reference != f"{expected_base}/webhook"
        ):
            raise PaymentSecurityError("Merchant secret reference scope is invalid.")
        if (
            configuration.environment == "production"
            and self.settings.environment != "production"
        ):
            raise PaymentSecurityError(
                "Live merchant access is environment restricted."
            )

    def _adapter(
        self, configuration: MerchantAccountConfiguration
    ) -> MerchantProviderAdapter:
        adapter = self.adapters.get(configuration.provider)
        if adapter is None:
            raise PaymentSecurityError("Merchant provider is not supported.")
        return adapter

    def _secrets(
        self, configuration: MerchantAccountConfiguration
    ) -> ProtectedSecretProvider:
        root = self.settings.merchant_runtime_root
        if root is None:
            raise PaymentSecurityError("Merchant secret custody is unavailable.")
        return ProtectedSecretProvider(
            root=Path(root) / "secrets",
            repository_root=Path(self.settings.merchant_repository_root),
            environment=configuration.environment,
        )
