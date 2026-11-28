from __future__ import annotations

from pathlib import Path

from app.core.config import Settings
from app.payments.errors import PaymentSecurityError
from app.payments.merchant_provider import (
    SquareHostedCheckoutProvider,
    SquareWebhookVerifier,
)
from app.payments.models import MerchantAccountConfiguration
from app.platform.secrets import ProtectedSecretProvider, SecretProviderError


class MerchantRuntime:
    """Resolve one tenant merchant binding without exposing secret material."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def checkout_provider(
        self, configuration: MerchantAccountConfiguration
    ) -> SquareHostedCheckoutProvider:
        self._validate(configuration, require_active=True)
        material = self._secrets(configuration).read(
            configuration.api_credential_reference
        )
        token = material.values.get("access_token")
        if not token:
            raise PaymentSecurityError("Merchant API credential is incomplete.")
        return SquareHostedCheckoutProvider(
            access_token=token,
            environment=configuration.environment,
        )

    def webhook_verifier(
        self, configuration: MerchantAccountConfiguration
    ) -> SquareWebhookVerifier:
        self._validate(configuration, require_active=True)
        material = self._secrets(configuration).read(
            configuration.webhook_secret_reference
        )
        signature_key = material.values.get("signature_key")
        if not signature_key:
            raise PaymentSecurityError("Merchant webhook secret is incomplete.")
        return SquareWebhookVerifier(
            signature_key=signature_key,
            notification_url=configuration.webhook_notification_url,
            secret_version=str(material.generation),
        )

    def credentials_ready(self, configuration: MerchantAccountConfiguration) -> bool:
        try:
            self._validate(configuration, require_active=False)
            api = self._secrets(configuration).read(
                configuration.api_credential_reference
            )
            webhook = self._secrets(configuration).read(
                configuration.webhook_secret_reference
            )
            if not api.values.get("access_token") or not webhook.values.get(
                "signature_key"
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
        if (
            require_active and configuration.status != "active"
        ) or configuration.provider != "square":
            raise PaymentSecurityError("Merchant account is not active.")
        expected_prefix = f"payments/{configuration.environment}/square/company/"
        if any(
            not reference.startswith(expected_prefix)
            for reference in (
                configuration.api_credential_reference,
                configuration.webhook_secret_reference,
            )
        ):
            raise PaymentSecurityError("Merchant secret reference scope is invalid.")
        if (
            configuration.environment == "production"
            and self.settings.environment != "production"
        ):
            raise PaymentSecurityError(
                "Live merchant access is environment restricted."
            )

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
