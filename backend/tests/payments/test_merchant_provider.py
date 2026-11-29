import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from app.payments.contracts import HostedCheckoutRequest, ProviderRequest
from app.payments.errors import PaymentSecurityError
from app.payments.merchant_provider import (
    SQUARE_API_VERSION,
    SquareHostedCheckoutProvider,
    SquareWebhookVerifier,
)


@pytest.mark.asyncio
async def test_square_checkout_uses_hosted_card_and_ach_with_idempotency() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "payment_link": {
                    "id": "link-synthetic",
                    "order_id": "order-synthetic",
                    "url": "https://square.link/u/synthetic",
                    "created_at": "2026-11-28T12:00:00Z",
                }
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = SquareHostedCheckoutProvider(
        access_token="sandbox-token-not-a-real-secret",
        environment="sandbox",
        client=client,
    )
    result = await provider.create_checkout(
        HostedCheckoutRequest(
            operation_id=uuid4(),
            provider_idempotency_key="checkout-idempotency",
            merchant_account="merchant-synthetic",
            location_id="location-synthetic",
            amount=Decimal("125.25"),
            currency="USD",
            description="Invoice INV-100001",
            reference_id="invoice:synthetic",
            redirect_url="https://example.test/invoices/synthetic?payment=return",
            accepted_methods=("card", "ach"),
        )
    )

    assert result.provider_checkout_id == "link-synthetic"
    assert result.provider_order_id == "order-synthetic"
    assert result.checkout_url.startswith("https://square.link/")
    assert len(result.evidence_digest) == 64
    assert len(requests) == 1
    request = requests[0]
    assert request.url.path == "/v2/online-checkout/payment-links"
    assert request.headers["Square-Version"] == SQUARE_API_VERSION
    assert request.headers["Authorization"] == "Bearer sandbox-token-not-a-real-secret"
    body = json.loads(request.content)
    assert body["idempotency_key"] == "checkout-idempotency"
    assert body["quick_pay"]["price_money"] == {
        "amount": 12525,
        "currency": "USD",
    }
    assert body["checkout_options"]["accepted_payment_methods"] == {
        "apple_pay": True,
        "google_pay": True,
        "cash_app_pay": False,
        "afterpay_clearpay": False,
        "bank_account": True,
    }
    serialized = json.dumps(body).lower()
    assert "card_number" not in serialized
    assert "cvv" not in serialized
    assert "account_number" not in serialized


@pytest.mark.asyncio
async def test_square_checkout_rejects_provider_url_and_api_failures() -> None:
    invalid_url = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "payment_link": {
                    "id": "link",
                    "order_id": "order",
                    "url": "https://attacker.example/collect",
                    "created_at": "2026-11-28T12:00:00Z",
                }
            },
        )
    )
    provider = SquareHostedCheckoutProvider(
        access_token="synthetic",
        environment="sandbox",
        client=httpx.AsyncClient(transport=invalid_url),
    )
    request = HostedCheckoutRequest(
        operation_id=uuid4(),
        provider_idempotency_key="stable-key",
        merchant_account="merchant",
        location_id="location",
        amount=Decimal("1.00"),
        currency="USD",
        description="Invoice",
        reference_id="invoice:1",
        redirect_url="https://example.test/return",
        accepted_methods=("card",),
    )
    with pytest.raises(PaymentSecurityError):
        await provider.create_checkout(request)


@pytest.mark.asyncio
async def test_square_refund_uses_captured_provider_identity_and_no_instrument() -> (
    None
):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"refund": {"id": "refund-synthetic", "status": "COMPLETED"}},
        )

    provider = SquareHostedCheckoutProvider(
        access_token="sandbox-token-not-a-real-secret",
        environment="sandbox",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    result = await provider.refund(
        ProviderRequest(
            operation_id=uuid4(),
            provider_idempotency_key="refund-idempotency",
            merchant_account="merchant-synthetic",
            amount=Decimal("25.25"),
            currency="USD",
            opaque_payment_method="payment-synthetic",
        )
    )

    assert result.outcome == "ambiguous"
    assert result.provider_operation_id == "refund-synthetic"
    assert len(requests) == 1
    body = json.loads(requests[0].content)
    assert body == {
        "idempotency_key": "refund-idempotency",
        "amount_money": {"amount": 2525, "currency": "USD"},
        "payment_id": "payment-synthetic",
    }
    assert "card" not in json.dumps(body).lower()


def test_square_webhook_verifies_raw_body_url_merchant_and_bounded_evidence() -> None:
    key = "synthetic-signature-key"
    url = "https://example.test/api/v1/payments/webhooks/company/config"
    body = json.dumps(
        {
            "merchant_id": "merchant-synthetic",
            "event_id": "event-synthetic",
            "type": "payment.updated",
            "created_at": "2026-11-28T12:00:00Z",
            "data": {
                "object": {
                    "payment": {
                        "id": "payment-synthetic",
                        "merchant_id": "merchant-synthetic",
                        "order_id": "order-synthetic",
                        "status": "COMPLETED",
                        "amount_money": {"amount": 12525, "currency": "USD"},
                        "card_details": {"card": {"last_4": "1111"}},
                    }
                }
            },
        },
        separators=(",", ":"),
    ).encode()
    signature = base64.b64encode(
        hmac.new(key.encode(), url.encode() + body, hashlib.sha256).digest()
    ).decode()
    verifier = SquareWebhookVerifier(
        signature_key=key, notification_url=url, secret_version="7"
    )

    evidence = verifier.verify(
        raw_body=body,
        signature=signature,
        timestamp=str(int(datetime.now(timezone.utc).timestamp())),
        merchant_account="merchant-synthetic",
    )
    assert evidence.provider_event_id == "event-synthetic"
    assert evidence.secret_version == "7"
    assert evidence.allowed_evidence == {
        "provider_operation_id": "payment-synthetic",
        "order_id": "order-synthetic",
        "status": "COMPLETED",
        "amount_minor": "12525",
        "currency": "USD",
    }
    assert "card_details" not in evidence.allowed_evidence

    with pytest.raises(PaymentSecurityError):
        verifier.verify(
            raw_body=body + b" ",
            signature=signature,
            timestamp="",
            merchant_account="merchant-synthetic",
        )
    with pytest.raises(PaymentSecurityError):
        verifier.verify(
            raw_body=body,
            signature=signature,
            timestamp="",
            merchant_account="another-merchant",
        )

    rotated = SquareWebhookVerifier(
        signature_key="synthetic-new-key",
        notification_url=url,
        secret_version="8",
        previous_signature_key=key,
        previous_secret_version="7",
    )
    overlap = rotated.verify(
        raw_body=body,
        signature=signature,
        timestamp="",
        merchant_account="merchant-synthetic",
    )
    assert overlap.secret_version == "7"


def test_square_webhook_rejects_missing_lineage_and_invalid_money() -> None:
    key = "synthetic-signature-key"
    url = "https://example.test/webhook"
    verifier = SquareWebhookVerifier(
        signature_key=key, notification_url=url, secret_version="1"
    )
    for payment in (
        {
            "id": "payment",
            "merchant_id": "merchant",
            "status": "COMPLETED",
            "amount_money": {"amount": 100, "currency": "USD"},
        },
        {
            "id": "payment",
            "merchant_id": "merchant",
            "order_id": "order",
            "status": "COMPLETED",
            "amount_money": {"amount": -1, "currency": "usd"},
        },
    ):
        body = json.dumps(
            {
                "merchant_id": "merchant",
                "event_id": "event",
                "type": "payment.updated",
                "created_at": "2026-11-28T12:00:00Z",
                "data": {"object": {"payment": payment}},
            },
            separators=(",", ":"),
        ).encode()
        signature = base64.b64encode(
            hmac.new(key.encode(), url.encode() + body, hashlib.sha256).digest()
        ).decode()
        with pytest.raises(PaymentSecurityError):
            verifier.verify(
                raw_body=body,
                signature=signature,
                timestamp="",
                merchant_account="merchant",
            )
