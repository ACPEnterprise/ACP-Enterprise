from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

import httpx

from app.payments.contracts import (
    HostedCheckoutRequest,
    HostedCheckoutResult,
    ProviderOutcome,
    ProviderRequest,
    ProviderResult,
    VerifiedWebhook,
)
from app.payments.errors import PaymentSecurityError

SQUARE_API_VERSION = "2026-11-18"
SQUARE_PRODUCTION_API = "https://connect.squareup.com"
SQUARE_SANDBOX_API = "https://connect.squareupsandbox.com"
_SQUARE_CHECKOUT_HOSTS = frozenset({"square.link", "checkout.square.site"})
_SQUARE_SANDBOX_CHECKOUT_HOSTS = frozenset(
    {"square.link", "checkout.square.site", "sandbox.square.link"}
)


class SquareHostedCheckoutProvider:
    """Square-hosted card/ACH checkout using an injected protected token."""

    name = "square"

    def __init__(
        self,
        *,
        access_token: str,
        environment: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if environment not in {"sandbox", "production"}:
            raise PaymentSecurityError("Unsupported merchant environment.")
        if not access_token.strip():
            raise PaymentSecurityError("Merchant credential is unavailable.")
        self.environment = environment
        self._token = access_token
        self._base_url = (
            SQUARE_SANDBOX_API if environment == "sandbox" else SQUARE_PRODUCTION_API
        )
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(30), follow_redirects=False
        )

    async def create_checkout(
        self, request: HostedCheckoutRequest
    ) -> HostedCheckoutResult:
        amount_minor = _minor_units(request.amount, request.currency)
        accepted = set(request.accepted_methods)
        if not accepted or not accepted <= {"card", "ach"}:
            raise PaymentSecurityError("Unsupported hosted payment method.")
        payload: dict[str, Any] = {
            "idempotency_key": request.provider_idempotency_key,
            "quick_pay": {
                "name": request.description,
                "price_money": {
                    "amount": amount_minor,
                    "currency": request.currency,
                },
                "location_id": request.location_id,
            },
            "description": request.reference_id,
            "payment_note": request.reference_id,
            "checkout_options": {
                "redirect_url": request.redirect_url,
                "accepted_payment_methods": {
                    "apple_pay": "card" in accepted,
                    "google_pay": "card" in accepted,
                    "cash_app_pay": False,
                    "afterpay_clearpay": False,
                    "bank_account": "ach" in accepted,
                },
            },
        }
        try:
            response = await self._client.post(
                f"{self._base_url}/v2/online-checkout/payment-links",
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Square-Version": SQUARE_API_VERSION,
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            document = response.json()
            link = document["payment_link"]
            checkout_id = str(link["id"])
            order_id = str(link["order_id"])
            checkout_url = str(link["url"])
            created_at = datetime.fromisoformat(
                str(link["created_at"]).replace("Z", "+00:00")
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise PaymentSecurityError(
                "Hosted checkout provider unavailable."
            ) from error
        allowed_hosts = (
            _SQUARE_SANDBOX_CHECKOUT_HOSTS
            if self.environment == "sandbox"
            else _SQUARE_CHECKOUT_HOSTS
        )
        parsed = urlparse(checkout_url)
        if parsed.scheme != "https" or parsed.hostname not in allowed_hosts:
            raise PaymentSecurityError("Hosted checkout URL failed validation.")
        evidence = {
            "provider": self.name,
            "checkout_id": checkout_id,
            "order_id": order_id,
            "amount_minor": amount_minor,
            "currency": request.currency,
            "merchant_account": request.merchant_account,
        }
        return HostedCheckoutResult(
            provider_checkout_id=checkout_id,
            provider_order_id=order_id,
            checkout_url=checkout_url,
            created_at=created_at,
            evidence_digest=_digest(evidence),
        )

    async def collect(self, request: ProviderRequest) -> ProviderResult:
        del request
        raise PaymentSecurityError("Direct payment collection is not permitted.")

    async def refund(self, request: ProviderRequest) -> ProviderResult:
        """Refund a captured hosted payment without handling payment instruments."""
        amount_minor = _minor_units(request.amount, request.currency)
        payload = {
            "idempotency_key": request.provider_idempotency_key,
            "amount_money": {
                "amount": amount_minor,
                "currency": request.currency,
            },
            "payment_id": request.opaque_payment_method,
        }
        try:
            response = await self._client.post(
                f"{self._base_url}/v2/refunds",
                headers=self._headers(),
                json=payload,
            )
            response.raise_for_status()
            refund = response.json()["refund"]
            operation_id = str(refund["id"])
            status = str(refund["status"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise PaymentSecurityError("Refund provider unavailable.") from error
        evidence = {
            "provider": self.name,
            "operation_id": operation_id,
            "payment_id": request.opaque_payment_method,
            "amount_minor": amount_minor,
            "currency": request.currency,
            "status": status,
        }
        return ProviderResult(
            # A synchronous refund response proves submission, not the final
            # signed economic event. Completion is materialized by webhook.
            outcome=_square_refund_outcome(status),
            provider_operation_id=operation_id,
            provider_code=status,
            evidence_digest=_digest(evidence),
        )

    async def lookup(self, provider_operation_id: str) -> ProviderResult:
        try:
            response = await self._client.get(
                f"{self._base_url}/v2/payments/{provider_operation_id}",
                headers=self._headers(),
            )
            response.raise_for_status()
            payment = response.json()["payment"]
            operation_id = str(payment["id"])
            status = str(payment["status"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise PaymentSecurityError("Payment lookup unavailable.") from error
        return ProviderResult(
            outcome=_square_outcome(status),
            provider_operation_id=operation_id,
            provider_code=status,
            evidence_digest=_digest(
                {"provider": self.name, "operation_id": operation_id, "status": status}
            ),
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Square-Version": SQUARE_API_VERSION,
            "Content-Type": "application/json",
        }


class SquareWebhookVerifier:
    """Verify the exact raw body before exposing a bounded event projection."""

    def __init__(
        self,
        *,
        signature_key: str,
        notification_url: str,
        secret_version: str,
    ) -> None:
        parsed = urlparse(notification_url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise PaymentSecurityError("Merchant webhook URL is invalid.")
        if not signature_key or not secret_version:
            raise PaymentSecurityError("Merchant webhook secret is unavailable.")
        self._key = signature_key.encode()
        self._url = notification_url
        self._version = secret_version

    def verify(
        self,
        *,
        raw_body: bytes,
        signature: str,
        timestamp: str,
        merchant_account: str,
    ) -> VerifiedWebhook:
        del timestamp  # Square binds the signature to URL + exact raw body.
        expected = base64.b64encode(
            hmac.new(self._key, self._url.encode() + raw_body, hashlib.sha256).digest()
        ).decode()
        if not signature or not hmac.compare_digest(expected, signature):
            raise PaymentSecurityError("Invalid merchant webhook signature.")
        try:
            document = json.loads(raw_body)
            event_id = str(document["event_id"])
            event_type = str(document["type"])
            occurred_at = datetime.fromisoformat(
                str(document["created_at"]).replace("Z", "+00:00")
            )
            object_wrapper = document["data"]["object"]
            provider_object = _square_event_object(object_wrapper)
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            raise PaymentSecurityError("Malformed merchant webhook payload.") from error
        provider_merchant = str(
            document.get("merchant_id") or provider_object.get("merchant_id") or ""
        )
        if provider_merchant != merchant_account:
            raise PaymentSecurityError("Merchant webhook account mismatch.")
        allowed = _allowed_square_evidence(event_type, provider_object)
        return VerifiedWebhook(
            provider_event_id=event_id,
            merchant_account=merchant_account,
            event_type=event_type,
            occurred_at=occurred_at.astimezone(timezone.utc),
            allowed_evidence=allowed,
            evidence_digest=hashlib.sha256(raw_body).hexdigest(),
            secret_version=self._version,
        )


def _square_event_object(wrapper: object) -> dict[str, object]:
    if not isinstance(wrapper, dict):
        raise TypeError("invalid object wrapper")
    for name in ("payment", "refund", "payout", "dispute"):
        value = wrapper.get(name)
        if isinstance(value, dict):
            return value
    raise KeyError("unsupported Square webhook object")


def _allowed_square_evidence(
    event_type: str, provider_object: dict[str, object]
) -> dict[str, str]:
    if event_type not in {
        "payment.created",
        "payment.updated",
        "refund.created",
        "refund.updated",
        "payout.sent",
        "payout.paid",
        "payout.failed",
        "dispute.created",
        "dispute.state.updated",
    }:
        raise PaymentSecurityError("Unsupported merchant webhook event.")
    money = provider_object.get("amount_money")
    amount = currency = None
    if isinstance(money, dict):
        amount = money.get("amount")
        currency = money.get("currency")
    evidence = {
        "provider_operation_id": str(provider_object.get("id") or ""),
        "order_id": str(provider_object.get("order_id") or ""),
        "status": str(provider_object.get("status") or ""),
    }
    if amount is not None:
        evidence["amount_minor"] = str(amount)
    if currency is not None:
        evidence["currency"] = str(currency)
    return evidence


def _minor_units(amount: Decimal, currency: str) -> int:
    if currency != "USD" or amount <= 0 or amount != amount.quantize(Decimal("0.01")):
        raise PaymentSecurityError("Hosted checkout amount or currency is invalid.")
    return int(amount * 100)


def _square_outcome(status: str) -> ProviderOutcome:
    if status == "COMPLETED":
        return "captured"
    if status == "APPROVED":
        return "authorized"
    if status in {"FAILED", "CANCELED", "REJECTED"}:
        return "failed"
    return "ambiguous"


def _square_refund_outcome(status: str) -> ProviderOutcome:
    if status in {"FAILED", "CANCELED", "REJECTED"}:
        return "failed"
    return "ambiguous"


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
