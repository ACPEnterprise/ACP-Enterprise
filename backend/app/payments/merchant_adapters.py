from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol

import httpx

from app.payments.contracts import HostedPaymentProvider, WebhookVerifier
from app.payments.errors import PaymentSecurityError
from app.payments.merchant_provider import (
    SQUARE_API_VERSION,
    SQUARE_PRODUCTION_API,
    SquareHostedCheckoutProvider,
    SquareWebhookVerifier,
)
from app.platform.secrets import (
    ProtectedSecretProvider,
    SecretMaterial,
    SecretProviderError,
)

_REFRESH_WINDOW = timedelta(minutes=5)


class MerchantProviderAdapter(Protocol):
    """Provider-specific protocol isolated behind the merchant runtime boundary."""

    name: str
    api_fields: frozenset[str]
    webhook_fields: frozenset[str]

    async def checkout_provider(
        self,
        *,
        custody: ProtectedSecretProvider,
        reference: str,
        environment: str,
        merchant_account: str,
        now: datetime,
    ) -> HostedPaymentProvider: ...

    def webhook_verifier(
        self,
        *,
        material: SecretMaterial,
        notification_url: str,
    ) -> WebhookVerifier: ...

    def webhook_headers(self, headers: Mapping[str, str]) -> tuple[str, str]: ...

    def credential_ready(
        self,
        *,
        material: SecretMaterial,
        environment: str,
        merchant_account: str,
        now: datetime,
    ) -> bool: ...


@dataclass(frozen=True, slots=True)
class OAuthCredential:
    access_token: str
    refresh_token: str
    client_id: str
    client_secret: str
    expires_at: datetime
    scopes: frozenset[str]
    merchant_account: str

    @classmethod
    def from_material(cls, material: SecretMaterial) -> OAuthCredential:
        values = material.values
        try:
            expires_at = datetime.fromisoformat(
                values["expires_at"].replace("Z", "+00:00")
            )
            if expires_at.tzinfo is None:
                raise ValueError("merchant OAuth expiry must be timezone-aware")
            expires_at = expires_at.astimezone(timezone.utc)
            credential = cls(
                access_token=values["access_token"],
                refresh_token=values["refresh_token"],
                client_id=values["client_id"],
                client_secret=values["client_secret"],
                expires_at=expires_at,
                scopes=frozenset(values["scopes"].split()),
                merchant_account=values["merchant_account"],
            )
        except (KeyError, ValueError) as error:
            raise PaymentSecurityError(
                "Merchant OAuth credential is incomplete."
            ) from error
        if (
            not all(
                (
                    credential.access_token,
                    credential.refresh_token,
                    credential.client_id,
                    credential.client_secret,
                    credential.scopes,
                    credential.merchant_account,
                )
            )
            or values.get("credential_type") != "oauth2"
            or values.get("token_type") != "Bearer"
        ):
            raise PaymentSecurityError("Merchant OAuth credential is incomplete.")
        return credential


class SquareMerchantAdapter:
    """Reference adapter; no Square account is required by the platform contract."""

    name = "square"
    api_fields = frozenset({"access_token"})
    webhook_fields = frozenset({"signature_key"})
    production_scopes = frozenset(
        {
            "MERCHANT_PROFILE_READ",
            "ORDERS_READ",
            "ORDERS_WRITE",
            "PAYMENTS_READ",
            "PAYMENTS_WRITE",
            "PAYOUTS_READ",
        }
    )

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client

    async def checkout_provider(
        self,
        *,
        custody: ProtectedSecretProvider,
        reference: str,
        environment: str,
        merchant_account: str,
        now: datetime,
    ) -> HostedPaymentProvider:
        material = custody.read(reference)
        if environment == "production":
            material = await self._production_material(
                custody=custody,
                reference=reference,
                material=material,
                now=now,
                merchant_account=merchant_account,
            )
        token = material.values.get("access_token")
        if not token:
            raise PaymentSecurityError("Merchant API credential is incomplete.")
        return SquareHostedCheckoutProvider(
            access_token=token,
            environment=environment,
            client=self._client,
        )

    def webhook_verifier(
        self,
        *,
        material: SecretMaterial,
        notification_url: str,
    ) -> WebhookVerifier:
        signature_key = material.values.get("signature_key")
        if not signature_key:
            raise PaymentSecurityError("Merchant webhook secret is incomplete.")
        return SquareWebhookVerifier(
            signature_key=signature_key,
            notification_url=notification_url,
            secret_version=material.values.get(
                "signature_key_version", str(material.generation)
            ),
            previous_signature_key=material.values.get("previous_signature_key"),
            previous_secret_version=material.values.get(
                "previous_signature_key_version"
            ),
        )

    def webhook_headers(self, headers: Mapping[str, str]) -> tuple[str, str]:
        return headers.get("x-square-hmacsha256-signature", ""), ""

    def credential_ready(
        self,
        *,
        material: SecretMaterial,
        environment: str,
        merchant_account: str,
        now: datetime,
    ) -> bool:
        if not self.api_fields <= material.values.keys():
            return False
        if environment != "production":
            return bool(material.values.get("access_token"))
        try:
            credential = OAuthCredential.from_material(material)
        except PaymentSecurityError:
            return False
        return (
            self.production_scopes <= credential.scopes
            and credential.expires_at > now
            and credential.merchant_account == merchant_account
        )

    async def _production_material(
        self,
        *,
        custody: ProtectedSecretProvider,
        reference: str,
        material: SecretMaterial,
        now: datetime,
        merchant_account: str,
    ) -> SecretMaterial:
        credential = OAuthCredential.from_material(material)
        if not self.production_scopes <= credential.scopes:
            raise PaymentSecurityError("Merchant OAuth scope is insufficient.")
        if credential.merchant_account != merchant_account:
            raise PaymentSecurityError("Merchant OAuth account binding is invalid.")
        if credential.expires_at > now + _REFRESH_WINDOW:
            return material
        refreshed = await self._refresh(credential)
        try:
            return custody.write(
                reference,
                refreshed,
                expected_generation=material.generation,
            )
        except SecretProviderError as error:
            if error.code != "secret_generation_conflict":
                raise PaymentSecurityError(
                    "Merchant credential rotation failed."
                ) from error
            concurrent = custody.read(reference)
            concurrent_credential = OAuthCredential.from_material(concurrent)
            if (
                concurrent_credential.expires_at <= now + _REFRESH_WINDOW
                or not self.production_scopes <= concurrent_credential.scopes
            ):
                raise PaymentSecurityError(
                    "Merchant credential rotation conflicted."
                ) from error
            return concurrent

    async def _refresh(self, credential: OAuthCredential) -> dict[str, str]:
        try:
            response = await self._refresh_request(credential)
            response.raise_for_status()
            document = response.json()
            expires_at = datetime.fromisoformat(
                str(document["expires_at"]).replace("Z", "+00:00")
            )
            if expires_at.tzinfo is None:
                raise ValueError("merchant OAuth expiry must be timezone-aware")
            expires_at = expires_at.astimezone(timezone.utc)
            access_token_value = document["access_token"]
            refresh_token_value = document.get("refresh_token")
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise PaymentSecurityError(
                "Merchant credential refresh unavailable."
            ) from error
        if not isinstance(access_token_value, str) or not access_token_value:
            raise PaymentSecurityError("Merchant credential refresh was invalid.")
        refresh_token = (
            refresh_token_value
            if isinstance(refresh_token_value, str) and refresh_token_value
            else credential.refresh_token
        )
        if expires_at <= datetime.now(timezone.utc):
            raise PaymentSecurityError("Merchant credential refresh was invalid.")
        return {
            "credential_type": "oauth2",
            "token_type": "Bearer",
            "access_token": access_token_value,
            "refresh_token": refresh_token,
            "client_id": credential.client_id,
            "client_secret": credential.client_secret,
            "expires_at": expires_at.isoformat(),
            "scopes": " ".join(sorted(credential.scopes)),
            "merchant_account": credential.merchant_account,
        }

    async def _refresh_request(self, credential: OAuthCredential) -> httpx.Response:
        headers = {
            "Square-Version": SQUARE_API_VERSION,
            "Content-Type": "application/json",
        }
        document = {
            "client_id": credential.client_id,
            "client_secret": credential.client_secret,
            "grant_type": "refresh_token",
            "refresh_token": credential.refresh_token,
        }
        if self._client is not None:
            return await self._client.post(
                f"{SQUARE_PRODUCTION_API}/oauth2/token",
                headers=headers,
                json=document,
            )
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30), follow_redirects=False
        ) as client:
            return await client.post(
                f"{SQUARE_PRODUCTION_API}/oauth2/token",
                headers=headers,
                json=document,
            )


def default_merchant_adapters() -> dict[str, MerchantProviderAdapter]:
    return {"square": SquareMerchantAdapter()}
