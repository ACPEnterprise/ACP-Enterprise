from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from app.invoicing.contracts import InvoiceMutation
from app.invoicing.service import InvoiceService
from app.payments.contracts import (
    CreateHostedCheckout,
    HostedCheckoutRequest,
    HostedCheckoutResult,
    VerifiedWebhook,
)
from app.payments.errors import PaymentValidation
from app.payments.merchant_service import MerchantPaymentService
from app.payments.models import (
    HostedCheckoutSession,
    MerchantAccountConfiguration,
    PaymentIntent,
    PaymentReceipt,
    ProviderOperationRoute,
    ReceiptEvent,
    ReconciliationException,
    Refund,
    WebhookReceipt,
)
from sqlalchemy import func, select
from tests.estimates.test_estimate_foundation import (
    estimate_fixture as estimate_foundation_fixture,  # noqa: F401
)
from tests.invoicing.test_revenue_cycle_completion import direct_spec


class HostedProviderStub:
    name = "square"

    def __init__(self) -> None:
        self.calls = 0

    async def create_checkout(
        self, request: HostedCheckoutRequest
    ) -> HostedCheckoutResult:
        self.calls += 1
        return HostedCheckoutResult(
            provider_checkout_id="link-synthetic",
            provider_order_id="order-synthetic",
            checkout_url="https://square.link/u/synthetic",
            created_at=datetime(2026, 11, 28, 12, tzinfo=timezone.utc),
            evidence_digest="a" * 64,
        )


@pytest.mark.asyncio
async def test_hosted_checkout_and_verified_webhook_materialize_one_receipt(
    estimate_foundation_fixture,  # noqa: F811
) -> None:
    factory, company, branch, actor, customer, location, _ = estimate_foundation_fixture
    invoice_service = InvoiceService()
    async with factory() as session:
        invoice = await invoice_service.create_direct(
            session,
            direct_spec(company, branch, actor, customer, location),
        )
    async with factory() as session:
        invoice = await invoice_service.issue(
            session,
            InvoiceMutation(
                company_id=company.id,
                branch_id=branch.id,
                invoice_id=invoice.id,
                expected_version=invoice.version,
                actor_user_id=actor.id,
                idempotency_key="merchant-invoice-issue-001",
                occurred_at=datetime.now(timezone.utc),
            ),
        )
    async with factory() as session, session.begin():
        configuration = MerchantAccountConfiguration(
            company_id=company.id,
            provider="square",
            environment="sandbox",
            merchant_account="merchant-synthetic",
            location_id="location-synthetic",
            api_credential_reference=(
                f"payments/sandbox/square/company/{company.id}/api"
            ),
            webhook_secret_reference=(
                f"payments/sandbox/square/company/{company.id}/webhook"
            ),
            webhook_notification_url=(
                "https://example.test/api/v1/payments/webhooks/company/config"
            ),
            accepted_methods=["card", "ach"],
            status="active",
            activated_by_user_id=actor.id,
            activated_at=datetime.now(timezone.utc),
        )
        session.add(configuration)
        await session.flush()

    service = MerchantPaymentService()
    provider = HostedProviderStub()
    command = CreateHostedCheckout(
        company_id=company.id,
        branch_id=branch.id,
        customer_id=customer.id,
        invoice_id=invoice.id,
        amount=Decimal("125.25"),
        currency="USD",
        accepted_methods=("card", "ach"),
        idempotency_key="hosted-checkout-001",
        actor_user_id=actor.id,
    )
    async with factory() as session:
        checkout = await service.create_checkout(
            session,
            spec=command,
            configuration=configuration,
            provider=provider,
            return_origin="https://example.test",
        )
    async with factory() as session:
        replay = await service.create_checkout(
            session,
            spec=command,
            configuration=configuration,
            provider=provider,
            return_origin="https://example.test",
        )
    assert replay.id == checkout.id
    assert provider.calls == 1
    assert checkout.status == "active"
    assert checkout.checkout_url == "https://square.link/u/synthetic"

    completed = VerifiedWebhook(
        provider_event_id="event-synthetic",
        merchant_account="merchant-synthetic",
        event_type="payment.updated",
        occurred_at=datetime.now(timezone.utc),
        allowed_evidence={
            "provider_operation_id": "payment-synthetic",
            "order_id": "order-synthetic",
            "status": "COMPLETED",
            "amount_minor": "12525",
            "currency": "USD",
        },
        evidence_digest="b" * 64,
        secret_version="1",
    )
    async with factory() as session:
        await service.apply_webhook(
            session,
            company_id=company.id,
            configuration=configuration,
            evidence=completed,
        )
    async with factory() as session:
        await service.apply_webhook(
            session,
            company_id=company.id,
            configuration=configuration,
            evidence=completed,
        )
    async with factory() as session:
        stored_checkout = await session.get(HostedCheckoutSession, checkout.id)
        intent = await session.get(PaymentIntent, checkout.intent_id)
        receipts = await session.scalar(
            select(func.count(PaymentReceipt.id)).where(
                PaymentReceipt.intent_id == checkout.intent_id
            )
        )
        webhooks = await session.scalar(
            select(func.count(WebhookReceipt.id)).where(
                WebhookReceipt.provider_event_id == "event-synthetic"
            )
        )
        route = await session.scalar(
            select(ProviderOperationRoute).where(
                ProviderOperationRoute.provider_reference_id == "order-synthetic"
            )
        )
    assert stored_checkout is not None and stored_checkout.status == "completed"
    assert intent is not None and intent.status == "captured"
    assert receipts == 1
    assert webhooks == 1
    assert route is not None and route.branch_id == branch.id

    async with factory() as session, session.begin():
        receipt = await session.scalar(
            select(PaymentReceipt).where(PaymentReceipt.intent_id == checkout.intent_id)
        )
        assert receipt is not None
        refund = Refund(
            company_id=company.id,
            branch_id=branch.id,
            receipt_id=receipt.id,
            amount=Decimal("25.25"),
            currency="USD",
            status="reconciliation_required",
            reason="Synthetic authorized refund",
            idempotency_key="refund-synthetic",
            request_digest="c" * 64,
            provider_operation_id="refund-provider-synthetic",
            requested_by_user_id=actor.id,
        )
        session.add(refund)
        await session.flush()
        receipt_id = receipt.id
    refund_completed = VerifiedWebhook(
        provider_event_id="refund-event-synthetic",
        merchant_account="merchant-synthetic",
        event_type="refund.updated",
        occurred_at=datetime.now(timezone.utc),
        allowed_evidence={
            "provider_operation_id": "refund-provider-synthetic",
            "order_id": "",
            "status": "COMPLETED",
            "amount_minor": "2525",
            "currency": "USD",
        },
        evidence_digest="d" * 64,
        secret_version="1",
    )
    async with factory() as session:
        await service.apply_webhook(
            session,
            company_id=company.id,
            configuration=configuration,
            evidence=refund_completed,
        )
    async with factory() as session:
        await service.apply_webhook(
            session,
            company_id=company.id,
            configuration=configuration,
            evidence=refund_completed,
        )
    async with factory() as session:
        stored_receipt = await session.get(PaymentReceipt, receipt_id)
        stored_refund = await session.get(Refund, refund.id)
        refund_events = await session.scalar(
            select(func.count(ReceiptEvent.id)).where(
                ReceiptEvent.receipt_id == receipt_id,
                ReceiptEvent.event_type == "refund_succeeded",
            )
        )
    assert stored_receipt is not None
    assert stored_receipt.refunded_amount == Decimal("25.25")
    assert stored_refund is not None and stored_refund.status == "succeeded"
    assert refund_events == 1

    for event_id, event_type, operation_id in (
        ("payout-event-synthetic", "payout.paid", "payout-synthetic"),
        ("dispute-event-synthetic", "dispute.created", "dispute-synthetic"),
    ):
        event = VerifiedWebhook(
            provider_event_id=event_id,
            merchant_account="merchant-synthetic",
            event_type=event_type,
            occurred_at=datetime.now(timezone.utc),
            allowed_evidence={
                "provider_operation_id": operation_id,
                "order_id": "",
                "status": "OPEN",
                "amount_minor": "1000",
                "currency": "USD",
            },
            evidence_digest=("e" if event_type.startswith("payout") else "f") * 64,
            secret_version="1",
        )
        async with factory() as session:
            await service.apply_webhook(
                session,
                company_id=company.id,
                configuration=configuration,
                evidence=event,
            )
    async with factory() as session:
        reconciliation_events = await session.scalar(
            select(func.count(ReconciliationException.id)).where(
                ReconciliationException.company_id == company.id,
                ReconciliationException.reason_code
                == "provider_event_requires_reconciliation",
            )
        )
    assert reconciliation_events == 2


@pytest.mark.asyncio
async def test_hosted_checkout_rejects_overcollection(
    estimate_foundation_fixture,  # noqa: F811
) -> None:
    factory, company, branch, actor, customer, location, _ = estimate_foundation_fixture
    invoice_service = InvoiceService()
    async with factory() as session:
        invoice = await invoice_service.create_direct(
            session, direct_spec(company, branch, actor, customer, location)
        )
    async with factory() as session:
        invoice = await invoice_service.issue(
            session,
            InvoiceMutation(
                company_id=company.id,
                branch_id=branch.id,
                invoice_id=invoice.id,
                expected_version=invoice.version,
                actor_user_id=actor.id,
                idempotency_key=f"issue-{uuid4()}",
                occurred_at=datetime.now(timezone.utc),
            ),
        )
    configuration = MerchantAccountConfiguration(
        company_id=company.id,
        provider="square",
        environment="sandbox",
        merchant_account="merchant",
        location_id="location",
        api_credential_reference=f"payments/sandbox/square/company/{company.id}/api",
        webhook_secret_reference=(
            f"payments/sandbox/square/company/{company.id}/webhook"
        ),
        webhook_notification_url="https://example.test/webhook",
        accepted_methods=["card"],
        status="active",
    )
    async with factory() as session, session.begin():
        session.add(configuration)
        await session.flush()
    service = MerchantPaymentService()
    overcollection = CreateHostedCheckout(
        company_id=company.id,
        branch_id=branch.id,
        customer_id=customer.id,
        invoice_id=invoice.id,
        amount=invoice.open_amount + Decimal("0.01"),
        currency="USD",
        accepted_methods=("card",),
        idempotency_key="overcollection-001",
        actor_user_id=actor.id,
    )
    with pytest.raises(PaymentValidation):
        async with factory() as session:
            await service.create_checkout(
                session,
                spec=overcollection,
                configuration=configuration,
                provider=HostedProviderStub(),
                return_origin="https://example.test",
            )
