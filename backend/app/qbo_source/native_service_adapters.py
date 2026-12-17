"""Fail-closed adapters from reviewed QBO operations to governed native services.

The registry is deliberately constructed only for a disposable, disconnected
runtime.  It does not appear in the executor CLI's default composition.
Services are injected explicitly so protected-host composition can bind the
existing tenant-aware implementations without importing or enabling a provider.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from app.qbo_source.native_application_executor import (
    ExistingNativeServiceGateway,
    NativeApplicationExecutionError,
    NativeApplicationRuntime,
    canonical_digest,
)

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_VERIFY = {
    "VERIFY_EXISTING_INVOICE",
    "VERIFY_EXISTING_BILL",
    "VERIFY_EXISTING_ITEM",
    "VERIFY_EXISTING_CLASS",
    "VERIFY_EXISTING_DEPARTMENT",
    "VERIFY_EXISTING_TERM",
    "VERIFY_EXISTING_PAYMENT_METHOD",
    "VERIFY_EXISTING_TAX_AGENCY",
}
_APPLICATION = {
    "APPLY_AR_PAYMENT",
    "APPLY_AR_CREDIT",
    "LINK_AR_REFUND",
    "APPLY_AP_PAYMENT",
    "APPLY_AP_CHECK",
}
_JOURNAL = {
    "PROPOSE_PURCHASE_JOURNAL",
    "PROPOSE_GENERAL_JOURNAL",
    "PROPOSE_SALES_RECEIPT_JOURNAL",
    "PROPOSE_CREDIT_CARD_PAYMENT_JOURNAL",
    "PROPOSE_TAX_PAYMENT_JOURNAL",
}
_BANK = {"LINK_BANK_DEPOSIT", "LINK_BANK_TRANSFER"}


class NativeIdentityService(Protocol):
    async def verify_existing(
        self, *, operation: Mapping[str, object], context: Mapping[str, object]
    ) -> Mapping[str, object]: ...


class HistoricalApplicationService(Protocol):
    @property
    def historical_capabilities(self) -> Mapping[str, bool]: ...

    async def apply_historical(
        self, *, operation: Mapping[str, object], context: Mapping[str, object]
    ) -> Mapping[str, object]: ...


class JournalProposalService(Protocol):
    async def create_journal_proposal(
        self, *, operation: Mapping[str, object], context: Mapping[str, object]
    ) -> Mapping[str, object]: ...

    async def prepare_journal_proposal(
        self,
        *,
        journal: Mapping[str, object],
        context: Mapping[str, object],
    ) -> Mapping[str, object]: ...


class BankEvidenceService(Protocol):
    async def persist_link_evidence(
        self, *, operation: Mapping[str, object], context: Mapping[str, object]
    ) -> Mapping[str, object]: ...


@dataclass(frozen=True)
class NativeAdapterServices:
    identities: NativeIdentityService | None = None
    ar: HistoricalApplicationService | None = None
    ap: HistoricalApplicationService | None = None
    journals: JournalProposalService | None = None
    bank_evidence: BankEvidenceService | None = None


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise NativeApplicationExecutionError(f"adapter_{label}_invalid")
    return value.strip()


def _digest(value: object, label: str) -> str:
    result = _text(value, label)
    if _DIGEST.fullmatch(result) is None:
        raise NativeApplicationExecutionError(f"adapter_{label}_invalid")
    return result


def _validated_scope(
    operation_type: str,
    operation: Mapping[str, object],
    context: Mapping[str, object],
) -> dict[str, str]:
    if operation.get("operation_type") != operation_type:
        raise NativeApplicationExecutionError("adapter_operation_type_mismatch")
    operation_unsigned = dict(operation)
    declared_operation_digest = _digest(
        operation_unsigned.pop("operation_digest", None), "operation_digest"
    )
    if canonical_digest(operation_unsigned) != declared_operation_digest:
        raise NativeApplicationExecutionError("adapter_operation_digest_mismatch")
    effective_date = _text(operation.get("effective_date"), "effective_date")
    cutoff = _text(context.get("accounting_date_cutoff"), "date_cutoff")
    currency = _text(operation.get("currency"), "currency")
    if _DATE.fullmatch(effective_date) is None or effective_date > cutoff:
        raise NativeApplicationExecutionError("adapter_effective_date_out_of_scope")
    if currency != context.get("currency"):
        raise NativeApplicationExecutionError("adapter_currency_mismatch")
    if declared_operation_digest != context.get("operation_digest"):
        raise NativeApplicationExecutionError("adapter_context_operation_mismatch")
    result = {
        "company_id": _text(context.get("company_id"), "company_id"),
        "branch_id": _text(context.get("branch_id"), "branch_id"),
        "currency": currency,
        "effective_date": effective_date,
        "source_record_id": _text(
            operation.get("source_record_id"), "source_record_id"
        ),
        "source_version": _text(context.get("source_version"), "source_version"),
        "source_digest": _digest(context.get("source_digest"), "source_digest"),
        "evidence_receipt_digest": _digest(
            context.get("evidence_receipt_digest"), "evidence_receipt_digest"
        ),
        "evidence_record_digest": _digest(
            context.get("evidence_record_digest"), "evidence_record_digest"
        ),
        "idempotency_key": _digest(
            context.get("idempotency_key"), "idempotency_key"
        ),
        "operation_digest": declared_operation_digest,
    }
    if any(
        context.get(field) != "none"
        for field in (
            "journal_posting_authority",
            "provider_write_authority",
            "notification_authority",
        )
    ):
        raise NativeApplicationExecutionError("adapter_authority_not_disabled")
    return result


def _receipt(
    scope: Mapping[str, str],
    *,
    disposition: str,
    service_result: Mapping[str, object],
) -> dict[str, object]:
    value: dict[str, object] = {
        "contract": "twelvehats.qbo-native-service-adapter-receipt.v1",
        "disposition": disposition,
        **scope,
        "service_result_digest": canonical_digest(dict(service_result)),
        "provider_write": False,
        "external_mutation": False,
        "notification_sent": False,
        "journal_posted": False,
    }
    value["result_digest"] = canonical_digest(value)
    return value


def _assert_exact_service_scope(
    result: Mapping[str, object], scope: Mapping[str, str]
) -> None:
    for field in (
        "company_id",
        "branch_id",
        "currency",
        "effective_date",
        "source_record_id",
        "source_version",
        "source_digest",
        "idempotency_key",
    ):
        if result.get(field) != scope[field]:
            raise NativeApplicationExecutionError(f"adapter_service_{field}_mismatch")


def _runtime_is_disposable(runtime: NativeApplicationRuntime) -> bool:
    return (
        runtime.target_kind == "DISPOSABLE_ISOLATED"
        and not runtime.is_live
        and not runtime.is_protected
        and not runtime.is_production
        and not runtime.provider_enabled
        and not runtime.notifications_enabled
        and not runtime.external_connectivity_enabled
    )


def build_disposable_native_service_gateway(
    *, services: NativeAdapterServices, runtime: NativeApplicationRuntime
) -> ExistingNativeServiceGateway:
    """Build the explicit disposable-runtime registry; never execute a plan."""

    if not _runtime_is_disposable(runtime):
        raise NativeApplicationExecutionError("adapter_runtime_not_disposable")

    async def verify(operation: Mapping[str, object], context: Mapping[str, object]) -> Mapping[str, object]:
        operation_type = _text(operation.get("operation_type"), "operation_type")
        scope = _validated_scope(operation_type, operation, context)
        if services.identities is None:
            raise NativeApplicationExecutionError("identity_verification_held")
        result = await services.identities.verify_existing(
            operation=operation, context=context
        )
        _assert_exact_service_scope(result, scope)
        entity = operation.get("native_entity")
        if not isinstance(entity, Mapping) or any(
            result.get(field) != entity.get(field)
            for field in ("entity_type", "entity_id", "version")
        ):
            raise NativeApplicationExecutionError("native_identity_not_exact")
        if result.get("exists") is not True:
            raise NativeApplicationExecutionError("native_identity_missing")
        return _receipt(scope, disposition="VERIFIED", service_result=result)

    async def application(operation: Mapping[str, object], context: Mapping[str, object]) -> Mapping[str, object]:
        operation_type = _text(operation.get("operation_type"), "operation_type")
        scope = _validated_scope(operation_type, operation, context)
        service = services.ar if operation_type.startswith(("APPLY_AR", "LINK_AR")) else services.ap
        if service is None:
            raise NativeApplicationExecutionError("historical_application_held")
        capabilities = service.historical_capabilities
        required = {"historical", "idempotent", "no_notification", "evidence_bound"}
        if any(capabilities.get(item) is not True for item in required):
            raise NativeApplicationExecutionError("historical_service_capability_missing")
        result = await service.apply_historical(operation=operation, context=context)
        _assert_exact_service_scope(result, scope)
        if (
            result.get("historical") is not True
            or result.get("idempotent") is not True
            or result.get("notification_sent") is not False
            or result.get("evidence_record_digest") != scope["evidence_record_digest"]
        ):
            raise NativeApplicationExecutionError("historical_application_unverified")
        return _receipt(scope, disposition="APPLICATION_APPLIED", service_result=result)

    async def journal(operation: Mapping[str, object], context: Mapping[str, object]) -> Mapping[str, object]:
        operation_type = _text(operation.get("operation_type"), "operation_type")
        scope = _validated_scope(operation_type, operation, context)
        if services.journals is None:
            raise NativeApplicationExecutionError("journal_proposal_held")
        created = await services.journals.create_journal_proposal(
            operation=operation, context=context
        )
        _assert_exact_service_scope(created, scope)
        if created.get("status") != "draft":
            raise NativeApplicationExecutionError("journal_create_not_draft")
        prepared = await services.journals.prepare_journal_proposal(
            journal=created, context=context
        )
        _assert_exact_service_scope(prepared, scope)
        if prepared.get("status") != "prepared":
            raise NativeApplicationExecutionError("journal_proposal_not_prepared")
        if prepared.get("posted_at") is not None or prepared.get("approved_at") is not None:
            raise NativeApplicationExecutionError("journal_proposal_crossed_authority")
        return _receipt(
            scope, disposition="JOURNAL_PROPOSED_NOT_POSTED", service_result=prepared
        )

    async def bank(operation: Mapping[str, object], context: Mapping[str, object]) -> Mapping[str, object]:
        operation_type = _text(operation.get("operation_type"), "operation_type")
        scope = _validated_scope(operation_type, operation, context)
        if services.bank_evidence is None:
            raise NativeApplicationExecutionError("bank_evidence_link_held")
        result = await services.bank_evidence.persist_link_evidence(
            operation=operation, context=context
        )
        _assert_exact_service_scope(result, scope)
        if result.get("state") != "EVIDENCE_PERSISTED" or result.get("bank_transaction_mutated") is not False:
            raise NativeApplicationExecutionError("bank_link_mutation_not_evidence_only")
        return _receipt(scope, disposition="BANK_EVIDENCE_LINKED", service_result=result)

    handlers = {operation: verify for operation in _VERIFY}
    handlers.update({operation: application for operation in _APPLICATION})
    handlers.update({operation: journal for operation in _JOURNAL})
    handlers.update({operation: bank for operation in _BANK})
    return ExistingNativeServiceGateway(handlers)
