from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urljoin
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.invoicing.contracts import PaymentApplication, PaymentReceiptFact
from app.invoicing.errors import InvoiceError
from app.invoicing.models import Invoice
from app.invoicing.service import invoice_service
from app.payments.contracts import (
    ApplyReceipt,
    CreateHostedCheckout,
    HostedCheckoutProvider,
    HostedCheckoutRequest,
    VerifiedWebhook,
)
from app.payments.errors import (
    PaymentConflict,
    PaymentNotFound,
    PaymentSecurityError,
    PaymentValidation,
)
from app.payments.models import (
    HostedCheckoutSession,
    MerchantAccountConfiguration,
    PaymentAttempt,
    PaymentIntent,
    PaymentReceipt,
    ProviderOperationRoute,
    ReceiptEvent,
    ReconciliationException,
    Refund,
)
from app.payments.service import payment_service

CENT = Decimal("0.01")


class MerchantPaymentService:
    async def active_configuration(
        self, session: AsyncSession, company_id: UUID
    ) -> MerchantAccountConfiguration | None:
        return await session.scalar(
            select(MerchantAccountConfiguration).where(
                MerchantAccountConfiguration.company_id == company_id,
                MerchantAccountConfiguration.status == "active",
            )
        )

    async def create_checkout(
        self,
        session: AsyncSession,
        *,
        spec: CreateHostedCheckout,
        configuration: MerchantAccountConfiguration,
        provider: HostedCheckoutProvider,
        return_origin: str,
    ) -> HostedCheckoutSession:
        amount = spec.amount.quantize(CENT)
        methods = tuple(sorted(set(spec.accepted_methods)))
        request_digest = _digest(
            {
                "branch_id": spec.branch_id,
                "customer_id": spec.customer_id,
                "invoice_id": spec.invoice_id,
                "amount": amount,
                "currency": spec.currency,
                "accepted_methods": methods,
            }
        )
        async with session.begin():
            await self._lock(session, spec.company_id, "checkout", spec.idempotency_key)
            prior = await session.scalar(
                select(HostedCheckoutSession).where(
                    HostedCheckoutSession.company_id == spec.company_id,
                    HostedCheckoutSession.idempotency_key == spec.idempotency_key,
                )
            )
            if prior:
                if prior.request_digest != request_digest:
                    raise PaymentConflict("Checkout idempotency key conflicts.")
                return prior
            invoice = await session.scalar(
                select(Invoice).where(
                    Invoice.company_id == spec.company_id,
                    Invoice.branch_id == spec.branch_id,
                    Invoice.customer_id == spec.customer_id,
                    Invoice.id == spec.invoice_id,
                )
            )
            if invoice is None:
                raise PaymentNotFound("Invoice was not found.")
            allowed = set(configuration.accepted_methods)
            if any(
                (
                    configuration.company_id != spec.company_id,
                    configuration.provider != provider.name,
                    configuration.status != "active",
                    amount <= 0,
                    amount > invoice.open_amount,
                    spec.currency != invoice.currency,
                    invoice.status not in {"issued", "partially_paid", "adjusted"},
                    not methods,
                    not set(methods) <= allowed,
                )
            ):
                raise PaymentValidation("Checkout violates merchant or Invoice policy.")
            intent = PaymentIntent(
                company_id=spec.company_id,
                branch_id=spec.branch_id,
                customer_id=spec.customer_id,
                invoice_id=spec.invoice_id,
                amount=amount,
                currency=spec.currency,
                status="requires_action",
                provider=configuration.provider,
                merchant_account=configuration.merchant_account,
                opaque_payment_method="opaque_hosted_checkout",
                idempotency_key=f"hosted:{spec.idempotency_key}",
                request_digest=request_digest,
                provider_idempotency_key=f"checkout_{uuid4().hex}",
                created_by_user_id=spec.actor_user_id,
            )
            session.add(intent)
            await session.flush()
            checkout = HostedCheckoutSession(
                company_id=spec.company_id,
                branch_id=spec.branch_id,
                customer_id=spec.customer_id,
                invoice_id=spec.invoice_id,
                intent_id=intent.id,
                merchant_configuration_id=configuration.id,
                provider=configuration.provider,
                merchant_account=configuration.merchant_account,
                amount=amount,
                currency=spec.currency,
                accepted_methods=list(methods),
                status="creating",
                idempotency_key=spec.idempotency_key,
                request_digest=request_digest,
                created_by_user_id=spec.actor_user_id,
            )
            session.add(checkout)
            await session.flush()

        try:
            result = await provider.create_checkout(
                HostedCheckoutRequest(
                    operation_id=checkout.id,
                    provider_idempotency_key=intent.provider_idempotency_key,
                    merchant_account=configuration.merchant_account,
                    location_id=configuration.location_id,
                    amount=amount,
                    currency=spec.currency,
                    description=f"Invoice {invoice.invoice_number}",
                    reference_id=f"invoice:{spec.invoice_id}:checkout:{checkout.id}",
                    redirect_url=urljoin(
                        return_origin.rstrip("/") + "/",
                        f"invoices/{spec.invoice_id}?payment=return",
                    ),
                    accepted_methods=methods,
                )
            )
        except Exception as error:
            async with session.begin():
                row = await session.get(HostedCheckoutSession, checkout.id)
                assert row is not None
                row.status = "reconciliation_required"
                row.updated_at = datetime.now(timezone.utc)
                self._exception(session, row, "checkout_response_unavailable")
            raise PaymentSecurityError(
                "Hosted checkout could not be confirmed."
            ) from error

        async with session.begin():
            row = await session.get(HostedCheckoutSession, checkout.id)
            intent_row = await session.get(PaymentIntent, intent.id)
            assert row is not None and intent_row is not None
            row.provider_checkout_id = result.provider_checkout_id
            row.provider_order_id = result.provider_order_id
            row.checkout_url = result.checkout_url
            row.provider_evidence_digest = result.evidence_digest
            row.status = "active"
            row.updated_at = datetime.now(timezone.utc)
            intent_row.provider_operation_id = result.provider_checkout_id
            intent_row.updated_at = datetime.now(timezone.utc)
            session.add(
                ProviderOperationRoute(
                    company_id=row.company_id,
                    branch_id=row.branch_id,
                    provider=row.provider,
                    merchant_account=row.merchant_account,
                    reference_kind="order",
                    provider_reference_id=result.provider_order_id,
                )
            )
            return row

    async def apply_webhook(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        configuration: MerchantAccountConfiguration,
        evidence: VerifiedWebhook,
    ) -> None:
        await payment_service.record_webhook(
            session, company_id, configuration.provider, evidence
        )
        if evidence.event_type in {"refund.created", "refund.updated"}:
            await self._apply_refund_webhook(session, company_id, evidence)
            return
        if evidence.event_type not in {"payment.created", "payment.updated"}:
            await self._record_unmaterialized_event(
                session, company_id, evidence, "provider_event_requires_reconciliation"
            )
            return
        order_id = evidence.allowed_evidence.get("order_id")
        if not order_id:
            raise PaymentValidation("Payment event lacks hosted checkout lineage.")
        receipt: PaymentReceipt | None = None
        async with session.begin():
            checkout = await session.scalar(
                select(HostedCheckoutSession)
                .where(
                    HostedCheckoutSession.company_id == company_id,
                    HostedCheckoutSession.provider == configuration.provider,
                    HostedCheckoutSession.merchant_account
                    == configuration.merchant_account,
                    HostedCheckoutSession.provider_order_id == order_id,
                )
                .with_for_update()
            )
            if checkout is None:
                raise PaymentNotFound("Hosted checkout was not found.")
            intent = await session.scalar(
                select(PaymentIntent)
                .where(
                    PaymentIntent.company_id == company_id,
                    PaymentIntent.id == checkout.intent_id,
                )
                .with_for_update()
            )
            assert intent is not None
            amount_minor = evidence.allowed_evidence.get("amount_minor")
            currency = evidence.allowed_evidence.get("currency")
            if amount_minor is not None and int(amount_minor) != int(
                checkout.amount * 100
            ):
                raise PaymentConflict(
                    "Provider amount conflicts with checkout authority."
                )
            if currency is not None and currency != checkout.currency:
                raise PaymentConflict(
                    "Provider currency conflicts with checkout authority."
                )
            provider_status = evidence.allowed_evidence.get("status", "").upper()
            provider_id = evidence.allowed_evidence.get("provider_operation_id")
            existing = await session.scalar(
                select(PaymentReceipt).where(
                    PaymentReceipt.company_id == company_id,
                    PaymentReceipt.intent_id == intent.id,
                )
            )
            if provider_status == "COMPLETED":
                checkout.status = "completed"
                intent.status = "captured"
                intent.provider_operation_id = provider_id
                if existing is None:
                    receipt = PaymentReceipt(
                        company_id=company_id,
                        branch_id=checkout.branch_id,
                        customer_id=checkout.customer_id,
                        intent_id=intent.id,
                        currency=checkout.currency,
                        status="unapplied",
                        captured_amount=checkout.amount,
                        available_amount=checkout.amount,
                        applied_amount=0,
                        refunded_amount=0,
                        disputed_amount=0,
                        evidence_digest=evidence.evidence_digest,
                        captured_at=evidence.occurred_at,
                    )
                    session.add(receipt)
                    await session.flush()
                    session.add(
                        PaymentAttempt(
                            company_id=company_id,
                            intent_id=intent.id,
                            sequence=1,
                            operation="hosted_capture",
                            outcome="captured",
                            provider_operation_id=provider_id,
                            evidence_digest=evidence.evidence_digest,
                        )
                    )
            elif provider_status in {"FAILED", "CANCELED"}:
                checkout.status = (
                    "failed" if provider_status == "FAILED" else "cancelled"
                )
                intent.status = "failed" if provider_status == "FAILED" else "cancelled"
            elif provider_status in {"PENDING", "APPROVED"}:
                intent.status = (
                    "requires_action" if provider_status == "PENDING" else "authorized"
                )
            else:
                checkout.status = "reconciliation_required"
                intent.status = "reconciliation_required"
                self._exception(session, checkout, "unsupported_provider_payment_state")
            intent.updated_at = checkout.updated_at = datetime.now(timezone.utc)
        if receipt is not None:
            await invoice_service.register_payment_receipt(
                session,
                PaymentReceiptFact(
                    company_id=receipt.company_id,
                    branch_id=receipt.branch_id,
                    customer_id=receipt.customer_id,
                    receipt_id=receipt.id,
                    currency=receipt.currency,
                    verified_amount=receipt.captured_amount,
                    occurred_at=receipt.captured_at,
                    evidence_digest=receipt.evidence_digest,
                ),
            )
            async with session.begin():
                current_invoice = await session.scalar(
                    select(Invoice).where(
                        Invoice.company_id == company_id,
                        Invoice.branch_id == checkout.branch_id,
                        Invoice.id == checkout.invoice_id,
                    )
                )
            if (
                current_invoice is None
                or current_invoice.open_amount < receipt.captured_amount
                or current_invoice.status
                not in {"issued", "partially_paid", "adjusted"}
            ):
                async with session.begin():
                    await self._exception_raw(
                        session,
                        company_id,
                        "hosted_checkout",
                        evidence,
                        "invoice_application_requires_reconciliation",
                    )
                return
            try:
                await payment_service.apply(
                    session,
                    ApplyReceipt(
                        company_id=company_id,
                        branch_id=receipt.branch_id,
                        receipt_id=receipt.id,
                        invoice_id=current_invoice.id,
                        amount=receipt.captured_amount,
                        expected_invoice_version=current_invoice.version,
                        idempotency_key=f"hosted-application:{checkout.id}",
                        actor_user_id=checkout.created_by_user_id,
                        occurred_at=receipt.captured_at,
                    ),
                )
            except (PaymentConflict, PaymentNotFound, PaymentValidation):
                async with session.begin():
                    await self._exception_raw(
                        session,
                        company_id,
                        "hosted_checkout",
                        evidence,
                        "invoice_application_requires_reconciliation",
                    )

    async def _apply_refund_webhook(
        self,
        session: AsyncSession,
        company_id: UUID,
        evidence: VerifiedWebhook,
    ) -> None:
        operation_id = evidence.allowed_evidence.get("provider_operation_id")
        amount_minor = evidence.allowed_evidence.get("amount_minor")
        currency = evidence.allowed_evidence.get("currency")
        provider_status = evidence.allowed_evidence.get("status", "").upper()
        if not operation_id or amount_minor is None or currency is None:
            raise PaymentValidation("Refund event lacks required financial lineage.")
        reverse_amount = Decimal(0)
        invoice: Invoice | None = None
        async with session.begin():
            refund = await session.scalar(
                select(Refund)
                .where(
                    Refund.company_id == company_id,
                    Refund.provider_operation_id == operation_id,
                )
                .with_for_update()
            )
            if refund is None:
                await self._exception_raw(
                    session,
                    company_id,
                    "provider_refund",
                    evidence,
                    "unmatched_provider_refund",
                )
                return
            receipt = await session.scalar(
                select(PaymentReceipt)
                .where(
                    PaymentReceipt.company_id == company_id,
                    PaymentReceipt.id == refund.receipt_id,
                )
                .with_for_update()
            )
            assert receipt is not None
            if (
                int(amount_minor) != int(refund.amount * 100)
                or currency != refund.currency
            ):
                await self._exception_raw(
                    session,
                    company_id,
                    "provider_refund",
                    evidence,
                    "refund_amount_or_currency_conflict",
                )
                return
            if provider_status in {"FAILED", "REJECTED", "CANCELED"}:
                refund.status = "failed"
                refund.evidence_digest = evidence.evidence_digest
                return
            elif provider_status not in {"PENDING", "COMPLETED"}:
                await self._exception_raw(
                    session,
                    company_id,
                    "provider_refund",
                    evidence,
                    "unsupported_provider_refund_state",
                )
                return
            if provider_status == "PENDING" or refund.status == "succeeded":
                return
            reverse_amount = max(Decimal(0), refund.amount - receipt.available_amount)
            intent = await session.get(PaymentIntent, receipt.intent_id)
            invoice_id = intent.invoice_id if intent is not None else None
            if reverse_amount > receipt.applied_amount or (
                reverse_amount > 0 and invoice_id is None
            ):
                await self._exception_raw(
                    session,
                    company_id,
                    "provider_refund",
                    evidence,
                    "refund_application_reversal_unavailable",
                )
                return
            if reverse_amount > 0:
                assert invoice_id is not None
                invoice = await session.scalar(
                    select(Invoice).where(
                        Invoice.company_id == company_id,
                        Invoice.id == invoice_id,
                    )
                )
                if invoice is None:
                    await self._exception_raw(
                        session,
                        company_id,
                        "provider_refund",
                        evidence,
                        "refund_application_reversal_unavailable",
                    )
                    return
            refund_id = refund.id
            receipt_id = receipt.id
            actor_user_id = refund.requested_by_user_id

        if reverse_amount > 0 and invoice is not None:
            try:
                await invoice_service.reverse_payment_application(
                    session,
                    PaymentApplication(
                        company_id=company_id,
                        branch_id=invoice.branch_id,
                        invoice_id=invoice.id,
                        receipt_id=receipt_id,
                        amount=reverse_amount,
                        expected_version=invoice.version,
                        actor_user_id=actor_user_id,
                        idempotency_key=f"refund-application-reversal:{refund_id}",
                        occurred_at=evidence.occurred_at,
                    ),
                )
            except InvoiceError:
                async with session.begin():
                    await self._exception_raw(
                        session,
                        company_id,
                        "provider_refund",
                        evidence,
                        "refund_application_reversal_failed",
                    )
                return

        async with session.begin():
            refund = await session.scalar(
                select(Refund)
                .where(Refund.company_id == company_id, Refund.id == refund_id)
                .with_for_update()
            )
            receipt = await session.scalar(
                select(PaymentReceipt)
                .where(
                    PaymentReceipt.company_id == company_id,
                    PaymentReceipt.id == receipt_id,
                )
                .with_for_update()
            )
            assert refund is not None and receipt is not None
            if refund.status == "succeeded":
                return
            if reverse_amount > 0:
                if reverse_amount > receipt.applied_amount:
                    await self._exception_raw(
                        session,
                        company_id,
                        "provider_refund",
                        evidence,
                        "refund_application_state_changed",
                    )
                    return
                receipt.applied_amount -= reverse_amount
                receipt.available_amount += reverse_amount
                session.add(
                    ReceiptEvent(
                        company_id=company_id,
                        receipt_id=receipt.id,
                        event_type="application_reversal_observed",
                        amount=reverse_amount,
                        invoice_id=invoice.id if invoice is not None else None,
                        external_identity=refund.id,
                        idempotency_key=(
                            f"provider-event:{evidence.provider_event_id}:unapply"
                        ),
                        evidence_digest=evidence.evidence_digest,
                    )
                )
            if refund.amount > receipt.available_amount:
                await self._exception_raw(
                    session,
                    company_id,
                    "provider_refund",
                    evidence,
                    "refund_exceeds_available_receipt",
                )
                return
            refund.status = "succeeded"
            refund.evidence_digest = evidence.evidence_digest
            receipt.available_amount -= refund.amount
            receipt.refunded_amount += refund.amount
            receipt.status = (
                "refunded"
                if receipt.refunded_amount == receipt.captured_amount
                else "partially_refunded"
            )
            receipt.version += 1
            session.add(
                ReceiptEvent(
                    company_id=company_id,
                    receipt_id=receipt.id,
                    event_type="refund_succeeded",
                    amount=refund.amount,
                    external_identity=refund.id,
                    idempotency_key=f"provider-event:{evidence.provider_event_id}",
                    evidence_digest=evidence.evidence_digest,
                )
            )

    async def _record_unmaterialized_event(
        self,
        session: AsyncSession,
        company_id: UUID,
        evidence: VerifiedWebhook,
        reason: str,
    ) -> None:
        async with session.begin():
            event_id = (
                UUID(evidence.provider_event_id)
                if _is_uuid(evidence.provider_event_id)
                else uuid4()
            )
            prior = await session.scalar(
                select(ReconciliationException).where(
                    ReconciliationException.company_id == company_id,
                    ReconciliationException.idempotency_key
                    == f"provider-event:{evidence.provider_event_id}:{reason}",
                )
            )
            if prior is None:
                session.add(
                    ReconciliationException(
                        company_id=company_id,
                        entity_type="provider_event",
                        entity_id=event_id,
                        reason_code=reason,
                        idempotency_key=f"provider-event:{evidence.provider_event_id}:{reason}",
                        evidence_digest=evidence.evidence_digest,
                    )
                )

    async def _exception_raw(
        self,
        session: AsyncSession,
        company_id: UUID,
        entity_type: str,
        evidence: VerifiedWebhook,
        reason: str,
    ) -> None:
        key = f"provider-event:{evidence.provider_event_id}:{reason}"
        prior = await session.scalar(
            select(ReconciliationException.id).where(
                ReconciliationException.company_id == company_id,
                ReconciliationException.idempotency_key == key,
            )
        )
        if prior is None:
            session.add(
                ReconciliationException(
                    company_id=company_id,
                    entity_type=entity_type,
                    entity_id=(
                        UUID(evidence.provider_event_id)
                        if _is_uuid(evidence.provider_event_id)
                        else uuid5(NAMESPACE_URL, evidence.provider_event_id)
                    ),
                    reason_code=reason,
                    idempotency_key=key,
                    evidence_digest=evidence.evidence_digest,
                )
            )

    async def _lock(
        self, session: AsyncSession, company_id: UUID, operation: str, key: str
    ) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"merchant:{company_id}:{operation}:{key}"},
        )

    def _exception(
        self, session: AsyncSession, checkout: HostedCheckoutSession, reason: str
    ) -> None:
        session.add(
            ReconciliationException(
                company_id=checkout.company_id,
                branch_id=checkout.branch_id,
                entity_type="hosted_checkout",
                entity_id=checkout.id,
                reason_code=reason,
                idempotency_key=f"checkout:{checkout.id}:{reason}",
                evidence_digest=checkout.provider_evidence_digest
                or checkout.request_digest,
                opened_by_user_id=checkout.created_by_user_id,
            )
        )


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _is_uuid(value: str) -> bool:
    try:
        UUID(value)
    except ValueError:
        return False
    return True


merchant_payment_service = MerchantPaymentService()
