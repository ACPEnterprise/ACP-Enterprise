from __future__ import annotations

import pytest
from app.qbo_source.native_application_executor import (
    ExistingNativeServiceGateway,
    InMemoryExecutionLedger,
    NativeApplicationExecutionError,
    NativeApplicationRuntime,
    canonical_digest,
    execute_native_application_plan,
)


def _operation(operation_type: str, source_id: str) -> dict[str, object]:
    value: dict[str, object] = {
        "operation_type": operation_type,
        "source_record_id": source_id,
        "effective_date": "2026-11-25",
        "currency": "USD",
        "amount": "0.00" if operation_type.startswith("VERIFY") else "100.00",
        "native_entity": (
            {"entity_type": "invoice", "entity_id": f"native-{source_id}", "version": "3"}
            if operation_type.startswith("VERIFY")
            else None
        ),
        "application": None,
        "account_entries": [],
        "bank_links": [],
        "source_operation_digest": "a" * 64,
    }
    value["operation_digest"] = canonical_digest(value)
    return value


def _plan(operation_types: list[str] | None = None) -> dict[str, object]:
    operations = operation_types or ["VERIFY_EXISTING_INVOICE"]
    phases = []
    for sequence, operation_type in enumerate(operations, start=1):
        source_id = f"qbo-{sequence}"
        phases.append(
            {
                "sequence": sequence,
                "record_key": f"invoice:{source_id}",
                "dependencies": [],
                "source_version": "1",
                "source_digest": "b" * 64,
                "evidence_receipt_digest": "c" * 64,
                "evidence_record_digest": "d" * 64,
                "idempotency_key": f"{sequence:064x}",
                "operation": _operation(operation_type, source_id),
                "rollback_boundary": "INDEPENDENT_COMMIT_COMPENSATING_REVERSAL_ONLY",
                "execution_authority": "none",
            }
        )
    value: dict[str, object] = {
        "contract": "twelvehats.qbo-native-application-plan-receipt.v1",
        "state": "APPLICATION_PLAN_REVIEWED",
        "scope": {
            "company_id": "company-1",
            "branch_id": "branch-1",
            "candidate_sha": "6" * 40,
            "currency": "USD",
            "accounting_date_cutoff": "2026-11-25",
            "package_receipt_sha256": "7" * 64,
            "admission_run_id": "run-1",
            "admission_completion_receipt_digest": "8" * 64,
            "population_authority_version": "all-county-v1",
            "population_authority_digest": "9" * 64,
        },
        "authorities": {},
        "readiness_digest": "1" * 64,
        "readiness_register_digest": "2" * 64,
        "subject_digest": "3" * 64,
        "actor_assignments": {
            "preparer": "actor-preparer",
            "approver": "actor-approver",
            "poster": "actor-poster",
            "reviewer": "actor-reviewer",
        },
        "actor_requirements": {},
        "phases": phases,
        "holds": [],
        "issues": [],
        "independent_review": {
            "decision": "APPROVED",
            "reviewed_by": "actor-reviewer",
            "reviewed_at": "2026-12-16T20:00:00Z",
            "reviewed_evidence_digest": "3" * 64,
            "reviewer_session_receipt_digest": "4" * 64,
            "reviewer_attestation_digest": "5" * 64,
        },
        "rollback_policy": "NO_ROLLBACK_ACROSS_COMMITTED_PHASES_USE_GOVERNED_REVERSAL",
        "external_mutation": False,
        "database_write_authority": "none",
        "financial_posting_authority": "none",
        "provider_write_authority": "none",
    }
    value["plan_digest"] = canonical_digest(value)
    return value


def _environment() -> dict[str, object]:
    value: dict[str, object] = {
        "contract": "twelvehats.disposable-native-application-environment.v1",
        "state": "READY",
        "target_kind": "DISPOSABLE_ISOLATED",
        "candidate_sha": "6" * 40,
        "company_id": "company-1",
        "branch_id": "branch-1",
        "migration_head": "z8b0d2f4h6j8",
        "database_identity_digest": "a" * 64,
        "is_live": False,
        "is_protected": False,
        "is_production": False,
        "provider_enabled": False,
        "notifications_enabled": False,
        "external_connectivity_enabled": False,
    }
    value["environment_receipt_digest"] = canonical_digest(value)
    return value


def _authorization(plan: dict[str, object], environment: dict[str, object]) -> dict[str, object]:
    phases = plan["phases"]
    assert isinstance(phases, list)
    allowed_operation_types = sorted(
        {
            phase["operation"]["operation_type"]
            for phase in phases
            if isinstance(phase, dict) and isinstance(phase.get("operation"), dict)
        }
    )
    scope = {
        "candidate_sha": "6" * 40,
        "package_receipt_sha256": "7" * 64,
        "admission_run_id": "run-1",
        "population_authority_digest": "9" * 64,
        "readiness_digest": "1" * 64,
        "company_id": "company-1",
        "branch_id": "branch-1",
        "migration_head": "z8b0d2f4h6j8",
    }
    actors = dict(plan["actor_assignments"])
    subject = {
        "plan_digest": plan["plan_digest"],
        "environment_receipt_digest": environment["environment_receipt_digest"],
        "scope": scope,
        "actor_assignments": actors,
        "allowed_operation_types": allowed_operation_types,
        "native_database_write_authority": "isolated_candidate_only",
        "financial_posting_authority": "none",
        "provider_write_authority": "none",
        "notification_authority": "none",
    }
    attestation = {
        "authorized_by": "laptop-master",
        "authorized_at": "2026-12-16T21:00:00Z",
        "authorization_session_receipt_digest": "e" * 64,
        "authorization_subject_digest": canonical_digest(subject),
    }
    value: dict[str, object] = {
        "contract": "twelvehats.qbo-native-application-execution-authorization.v1",
        "state": "APPROVED",
        "execution_mode": "DISPOSABLE_ISOLATED_ONLY",
        "plan_digest": plan["plan_digest"],
        "environment_receipt_digest": environment["environment_receipt_digest"],
        "reviewer_attestation_digest": "5" * 64,
        **scope,
        "actor_assignments": dict(plan["actor_assignments"]),
        "allowed_operation_types": allowed_operation_types,
        "native_database_write_authority": "isolated_candidate_only",
        "financial_posting_authority": "none",
        "provider_write_authority": "none",
        "notification_authority": "none",
        **attestation,
        "authorization_attestation_digest": canonical_digest(
            attestation
            | {
                "plan_digest": plan["plan_digest"],
                "environment_receipt_digest": environment[
                    "environment_receipt_digest"
                ],
            }
        ),
    }
    value["authorization_digest"] = canonical_digest(value)
    return value


def _runtime(**changes: object) -> NativeApplicationRuntime:
    values: dict[str, object] = {
        "candidate_sha": "6" * 40,
        "company_id": "company-1",
        "branch_id": "branch-1",
        "migration_head": "z8b0d2f4h6j8",
    }
    values.update(changes)
    return NativeApplicationRuntime(**values)  # type: ignore[arg-type]


class FakeGateway:
    def __init__(self, *, fail_on_call: int | None = None, journal_posted: bool = False) -> None:
        self.calls = 0
        self.fail_on_call = fail_on_call
        self.journal_posted = journal_posted

    async def apply(self, *, operation_type: str, operation: dict, context: dict) -> dict:
        self.calls += 1
        if self.fail_on_call == self.calls:
            raise RuntimeError("synthetic failure")
        disposition = (
            "VERIFIED"
            if operation_type.startswith("VERIFY")
            else "JOURNAL_PROPOSED_NOT_POSTED"
            if operation_type.startswith("PROPOSE")
            else "APPLICATION_APPLIED"
            if operation_type.startswith("APPLY") or operation_type == "LINK_AR_REFUND"
            else "BANK_EVIDENCE_LINKED"
        )
        value = {
            "disposition": disposition,
            "idempotency_key": context["idempotency_key"],
            "operation_digest": context["operation_digest"],
            "company_id": context["company_id"],
            "branch_id": context["branch_id"],
            "native_entity_id": "native-result",
            "native_entity_version": "1",
            "provider_write": False,
            "external_mutation": False,
            "notification_sent": False,
            "journal_posted": self.journal_posted,
        }
        value["result_digest"] = canonical_digest(value)
        return value


async def _run(
    plan: dict[str, object],
    *,
    gateway: FakeGateway,
    ledger: InMemoryExecutionLedger,
    runtime: NativeApplicationRuntime | None = None,
    execute: bool = True,
    authorization: dict[str, object] | None = None,
) -> dict[str, object]:
    environment = _environment()
    return await execute_native_application_plan(
        plan_receipt=plan,
        authorization_receipt=authorization or _authorization(plan, environment),
        environment_receipt=environment,
        runtime=runtime or _runtime(),
        gateway=gateway,
        ledger=ledger,
        execute=execute,
    )


@pytest.mark.asyncio
async def test_dry_run_is_default_and_writes_nothing() -> None:
    gateway = FakeGateway()
    ledger = InMemoryExecutionLedger()
    receipt = await _run(_plan(), gateway=gateway, ledger=ledger, execute=False)

    assert receipt["state"] == "DRY_RUN_READY"
    assert receipt["financial_posting"] is False
    assert gateway.calls == 0
    assert ledger.identity is None
    assert ledger.items == []


@pytest.mark.asyncio
async def test_execution_is_idempotent_and_replay_skips_completed_phase() -> None:
    plan = _plan()
    gateway = FakeGateway()
    ledger = InMemoryExecutionLedger()

    first = await _run(plan, gateway=gateway, ledger=ledger)
    second = await _run(plan, gateway=gateway, ledger=ledger)

    assert first["state"] == second["state"] == "EXECUTION_COMPLETED"
    assert gateway.calls == 1
    assert [item["state"] for item in ledger.items] == ["STARTED", "COMPLETED"]
    completed = ledger.items[1]
    assert completed["service_result_receipt"]["result_digest"] == completed["result_digest"]
    assert first["completed_event_digests"] == [completed["event_digest"]]
    assert first["event_chain_root"] == canonical_digest(
        first["completed_event_digests"]
    )


@pytest.mark.asyncio
async def test_resume_rejects_self_attested_completed_event_without_service_receipt() -> None:
    plan = _plan()
    ledger = InMemoryExecutionLedger()
    await _run(plan, gateway=FakeGateway(), ledger=ledger)
    completed = ledger.items[1]
    del completed["service_result_receipt"]
    unsigned = dict(completed)
    unsigned.pop("event_digest")
    completed["event_digest"] = canonical_digest(unsigned)

    with pytest.raises(
        NativeApplicationExecutionError,
        match="completed_service_result_receipt_invalid",
    ):
        await _run(plan, gateway=FakeGateway(), ledger=ledger)


@pytest.mark.asyncio
async def test_resume_rejects_completed_event_without_matching_start() -> None:
    plan = _plan()
    ledger = InMemoryExecutionLedger()
    await _run(plan, gateway=FakeGateway(), ledger=ledger)
    ledger.items.pop(0)

    with pytest.raises(
        NativeApplicationExecutionError, match="completed_event_start_missing"
    ):
        await _run(plan, gateway=FakeGateway(), ledger=ledger)


@pytest.mark.asyncio
async def test_resume_rejects_changed_service_receipt_and_event_chain() -> None:
    plan = _plan(["VERIFY_EXISTING_INVOICE", "VERIFY_EXISTING_INVOICE"])
    ledger = InMemoryExecutionLedger()
    await _run(plan, gateway=FakeGateway(), ledger=ledger)
    completed = ledger.items[-1]
    receipt = completed["service_result_receipt"]
    assert isinstance(receipt, dict)
    receipt["native_entity_id"] = "fabricated-native-target"

    with pytest.raises(
        NativeApplicationExecutionError,
        match="native_service_result_digest_mismatch",
    ):
        await _run(plan, gateway=FakeGateway(), ledger=ledger)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "operation_type",
    [
        "PROPOSE_CREDIT_CARD_PAYMENT_JOURNAL",
        "PROPOSE_TAX_PAYMENT_JOURNAL",
        "VERIFY_EXISTING_ITEM",
        "VERIFY_EXISTING_CLASS",
        "VERIFY_EXISTING_DEPARTMENT",
        "VERIFY_EXISTING_TERM",
        "VERIFY_EXISTING_PAYMENT_METHOD",
        "VERIFY_EXISTING_TAX_AGENCY",
    ],
)
async def test_extended_plan_operations_have_explicit_executor_dispositions(
    operation_type: str,
) -> None:
    receipt = await _run(
        _plan([operation_type]),
        gateway=FakeGateway(),
        ledger=InMemoryExecutionLedger(),
    )

    assert receipt["state"] == "EXECUTION_COMPLETED"
    assert receipt["financial_posting"] is False


@pytest.mark.asyncio
async def test_failure_halts_without_rollback_and_resume_keeps_prior_commit() -> None:
    plan = _plan(["VERIFY_EXISTING_INVOICE", "VERIFY_EXISTING_INVOICE"])
    ledger = InMemoryExecutionLedger()
    failing = FakeGateway(fail_on_call=2)

    halted = await _run(plan, gateway=failing, ledger=ledger)
    resumed_gateway = FakeGateway()
    resumed = await _run(plan, gateway=resumed_gateway, ledger=ledger)

    assert halted["state"] == "EXECUTION_HALTED"
    assert halted["completed_count"] == 1
    assert halted["rollback_performed"] is False
    assert resumed["state"] == "EXECUTION_COMPLETED"
    assert resumed_gateway.calls == 1
    assert [item["state"] for item in ledger.items] == [
        "STARTED",
        "COMPLETED",
        "STARTED",
        "FAILED",
        "STARTED",
        "COMPLETED",
    ]


@pytest.mark.asyncio
async def test_changed_plan_cannot_reuse_bound_ledger() -> None:
    ledger = InMemoryExecutionLedger()
    first = _plan()
    await _run(first, gateway=FakeGateway(), ledger=ledger)
    changed = _plan(["VERIFY_EXISTING_INVOICE", "VERIFY_EXISTING_INVOICE"])

    with pytest.raises(
        NativeApplicationExecutionError, match="execution_ledger_identity_conflict"
    ):
        await _run(changed, gateway=FakeGateway(), ledger=ledger)


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", ["is_live", "is_protected", "is_production", "provider_enabled"])
async def test_unsafe_runtime_is_rejected(flag: str) -> None:
    with pytest.raises(
        NativeApplicationExecutionError, match="runtime_environment_mismatch"
    ):
        await _run(
            _plan(),
            gateway=FakeGateway(),
            ledger=InMemoryExecutionLedger(),
            runtime=_runtime(**{flag: True}),
        )


@pytest.mark.asyncio
async def test_missing_exact_authorization_is_rejected() -> None:
    plan = _plan()
    environment = _environment()
    authorization = _authorization(plan, environment)
    authorization["state"] = "PENDING"
    authorization["authorization_digest"] = canonical_digest(
        {key: value for key, value in authorization.items() if key != "authorization_digest"}
    )

    with pytest.raises(
        NativeApplicationExecutionError, match="authorization_not_approved"
    ):
        await _run(
            plan,
            gateway=FakeGateway(),
            ledger=InMemoryExecutionLedger(),
            authorization=authorization,
        )


@pytest.mark.asyncio
async def test_authorization_must_bind_exact_package_scope() -> None:
    plan = _plan()
    environment = _environment()
    authorization = _authorization(plan, environment)
    authorization["package_receipt_sha256"] = "f" * 64
    authorization["authorization_digest"] = canonical_digest(
        {key: value for key, value in authorization.items() if key != "authorization_digest"}
    )

    with pytest.raises(
        NativeApplicationExecutionError, match="authorization_scope_mismatch"
    ):
        await _run(
            plan,
            gateway=FakeGateway(),
            ledger=InMemoryExecutionLedger(),
            authorization=authorization,
        )


@pytest.mark.asyncio
async def test_protected_environment_receipt_is_rejected_before_gateway() -> None:
    plan = _plan()
    environment = _environment()
    environment["is_protected"] = True
    environment["environment_receipt_digest"] = canonical_digest(
        {
            key: value
            for key, value in environment.items()
            if key != "environment_receipt_digest"
        }
    )
    authorization = _authorization(plan, environment)

    with pytest.raises(
        NativeApplicationExecutionError, match="environment_safeguard_not_disabled"
    ):
        await execute_native_application_plan(
            plan_receipt=plan,
            authorization_receipt=authorization,
            environment_receipt=environment,
            runtime=_runtime(),
            gateway=FakeGateway(),
            ledger=InMemoryExecutionLedger(),
            execute=True,
        )


@pytest.mark.asyncio
async def test_gateway_cannot_post_journal() -> None:
    plan = _plan(["PROPOSE_GENERAL_JOURNAL"])
    operation = plan["phases"][0]["operation"]  # type: ignore[index]
    operation["amount"] = "100.00"
    operation["account_entries"] = [
        {"account_id": "expense", "debit": "100.00", "credit": "0.00", "line_evidence_digest": "6" * 64},
        {"account_id": "cash", "debit": "0.00", "credit": "100.00", "line_evidence_digest": "7" * 64},
    ]
    operation["operation_digest"] = canonical_digest(
        {key: value for key, value in operation.items() if key != "operation_digest"}
    )
    plan["plan_digest"] = canonical_digest(
        {key: value for key, value in plan.items() if key != "plan_digest"}
    )

    result = await _run(
        plan,
        gateway=FakeGateway(journal_posted=True),
        ledger=InMemoryExecutionLedger(),
    )
    assert result["state"] == "EXECUTION_HALTED"
    assert result["financial_posting"] is False


def test_existing_service_gateway_requires_explicit_handlers() -> None:
    with pytest.raises(
        NativeApplicationExecutionError, match="gateway_handler_unsupported"
    ):
        ExistingNativeServiceGateway({"UNSAFE_PROVIDER_WRITE": lambda *_: None})  # type: ignore[arg-type]
