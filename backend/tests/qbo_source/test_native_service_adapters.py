from __future__ import annotations

from collections.abc import Mapping

import pytest
from app.qbo_source.native_application_executor import (
    NativeApplicationExecutionError,
    NativeApplicationRuntime,
    canonical_digest,
)
from app.qbo_source.native_service_adapters import (
    NativeAdapterServices,
    build_disposable_native_service_gateway,
)


def _runtime(**changes: object) -> NativeApplicationRuntime:
    values: dict[str, object] = {
        "candidate_sha": "a" * 40,
        "company_id": "company-1",
        "branch_id": "branch-1",
        "migration_head": "head-1",
    }
    values.update(changes)
    return NativeApplicationRuntime(**values)  # type: ignore[arg-type]


def _operation(operation_type: str) -> dict[str, object]:
    value: dict[str, object] = {
        "operation_type": operation_type,
        "source_record_id": "qbo-1",
        "effective_date": "2026-11-25",
        "currency": "USD",
        "amount": "100.00",
        "native_entity": None,
        "application": None,
        "account_entries": [],
        "bank_links": [],
        "source_operation_digest": "1" * 64,
    }
    if operation_type.startswith("VERIFY"):
        value["amount"] = "0.00"
        value["native_entity"] = {
            "entity_type": "invoice",
            "entity_id": "invoice-1",
            "version": "3",
        }
    value["operation_digest"] = canonical_digest(value)
    return value


def _context(operation: Mapping[str, object], **changes: object) -> dict[str, object]:
    value: dict[str, object] = {
        "company_id": "company-1",
        "branch_id": "branch-1",
        "currency": "USD",
        "accounting_date_cutoff": "2026-11-25",
        "source_version": "source-v1",
        "source_digest": "2" * 64,
        "evidence_receipt_digest": "3" * 64,
        "evidence_record_digest": "4" * 64,
        "idempotency_key": "5" * 64,
        "operation_digest": operation["operation_digest"],
        "journal_posting_authority": "none",
        "provider_write_authority": "none",
        "notification_authority": "none",
    }
    value.update(changes)
    return value


def _service_result(operation: Mapping[str, object], context: Mapping[str, object]) -> dict[str, object]:
    return {
        "company_id": context["company_id"],
        "branch_id": context["branch_id"],
        "currency": operation["currency"],
        "effective_date": operation["effective_date"],
        "source_record_id": operation["source_record_id"],
        "source_version": context["source_version"],
        "source_digest": context["source_digest"],
        "idempotency_key": context["idempotency_key"],
    }


class IdentityService:
    async def verify_existing(self, *, operation: Mapping[str, object], context: Mapping[str, object]) -> Mapping[str, object]:
        entity = operation["native_entity"]
        assert isinstance(entity, Mapping)
        return _service_result(operation, context) | dict(entity) | {"exists": True}


class ApplicationService:
    def __init__(self, *, capabilities: bool = True) -> None:
        self.historical_capabilities = {
            "historical": capabilities,
            "idempotent": capabilities,
            "no_notification": capabilities,
            "evidence_bound": capabilities,
        }

    async def apply_historical(self, *, operation: Mapping[str, object], context: Mapping[str, object]) -> Mapping[str, object]:
        return _service_result(operation, context) | {
            "historical": True,
            "idempotent": True,
            "notification_sent": False,
            "evidence_record_digest": context["evidence_record_digest"],
        }


class JournalService:
    def __init__(self, prepared_status: str = "prepared") -> None:
        self.prepared_status = prepared_status

    async def create_journal_proposal(self, *, operation: Mapping[str, object], context: Mapping[str, object]) -> Mapping[str, object]:
        return _service_result(operation, context) | {"journal_id": "journal-1", "status": "draft"}

    async def prepare_journal_proposal(self, *, journal: Mapping[str, object], context: Mapping[str, object]) -> Mapping[str, object]:
        return dict(journal) | {
            "status": self.prepared_status,
            "approved_at": None if self.prepared_status == "prepared" else "2026-12-16T00:00:00Z",
            "posted_at": None,
        }


class BankService:
    async def persist_link_evidence(self, *, operation: Mapping[str, object], context: Mapping[str, object]) -> Mapping[str, object]:
        return _service_result(operation, context) | {
            "state": "EVIDENCE_PERSISTED",
            "bank_transaction_mutated": False,
        }


@pytest.mark.asyncio
async def test_exact_native_identity_returns_canonical_safe_receipt() -> None:
    operation = _operation("VERIFY_EXISTING_INVOICE")
    gateway = build_disposable_native_service_gateway(
        services=NativeAdapterServices(identities=IdentityService()), runtime=_runtime()
    )
    result = await gateway.apply(
        operation_type="VERIFY_EXISTING_INVOICE",
        operation=operation,
        context=_context(operation),
    )
    assert result["disposition"] == "VERIFIED"
    assert result["journal_posted"] is False
    unsigned = dict(result)
    assert unsigned.pop("result_digest") == canonical_digest(unsigned)


@pytest.mark.asyncio
async def test_historical_application_requires_explicit_service_capabilities() -> None:
    operation = _operation("APPLY_AR_PAYMENT")
    gateway = build_disposable_native_service_gateway(
        services=NativeAdapterServices(ar=ApplicationService(capabilities=False)),
        runtime=_runtime(),
    )
    with pytest.raises(
        NativeApplicationExecutionError, match="historical_service_capability_missing"
    ):
        await gateway.apply(
            operation_type="APPLY_AR_PAYMENT",
            operation=operation,
            context=_context(operation),
        )


@pytest.mark.asyncio
async def test_historical_application_accepts_exact_evidence_bound_service() -> None:
    operation = _operation("APPLY_AP_PAYMENT")
    gateway = build_disposable_native_service_gateway(
        services=NativeAdapterServices(ap=ApplicationService()), runtime=_runtime()
    )
    result = await gateway.apply(
        operation_type="APPLY_AP_PAYMENT",
        operation=operation,
        context=_context(operation),
    )
    assert result["disposition"] == "APPLICATION_APPLIED"
    assert result["notification_sent"] is False


@pytest.mark.asyncio
async def test_posted_or_approved_journal_is_rejected() -> None:
    operation = _operation("PROPOSE_GENERAL_JOURNAL")
    gateway = build_disposable_native_service_gateway(
        services=NativeAdapterServices(journals=JournalService("approved")),
        runtime=_runtime(),
    )
    with pytest.raises(
        NativeApplicationExecutionError, match="journal_proposal_not_prepared"
    ):
        await gateway.apply(
            operation_type="PROPOSE_GENERAL_JOURNAL",
            operation=operation,
            context=_context(operation),
        )


@pytest.mark.asyncio
async def test_bank_adapter_persists_evidence_only() -> None:
    operation = _operation("LINK_BANK_TRANSFER")
    gateway = build_disposable_native_service_gateway(
        services=NativeAdapterServices(bank_evidence=BankService()), runtime=_runtime()
    )
    result = await gateway.apply(
        operation_type="LINK_BANK_TRANSFER",
        operation=operation,
        context=_context(operation),
    )
    assert result["disposition"] == "BANK_EVIDENCE_LINKED"
    assert result["external_mutation"] is False


@pytest.mark.asyncio
async def test_scope_mismatch_and_missing_service_are_held() -> None:
    operation = _operation("VERIFY_EXISTING_BILL")
    gateway = build_disposable_native_service_gateway(
        services=NativeAdapterServices(), runtime=_runtime()
    )
    with pytest.raises(NativeApplicationExecutionError, match="currency_mismatch"):
        await gateway.apply(
            operation_type="VERIFY_EXISTING_BILL",
            operation=operation,
            context=_context(operation, currency="CAD"),
        )
    with pytest.raises(NativeApplicationExecutionError, match="identity_verification_held"):
        await gateway.apply(
            operation_type="VERIFY_EXISTING_BILL",
            operation=operation,
            context=_context(operation),
        )


def test_registry_rejects_non_disposable_runtime() -> None:
    with pytest.raises(NativeApplicationExecutionError, match="runtime_not_disposable"):
        build_disposable_native_service_gateway(
            services=NativeAdapterServices(), runtime=_runtime(is_protected=True)
        )
