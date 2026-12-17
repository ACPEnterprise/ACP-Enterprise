"""Candidate-bound, resumable executor for reviewed QBO native plans.

This module deliberately contains no database or provider adapter.  Existing
native services are supplied through :class:`NativeServiceGateway`; the
default CLI gateway is disabled.  Execution is possible only for a reviewed
plan, an exact owner-approved authorization, and a disposable isolated
environment receipt.  Every operation is independently committed and
checkpointed.  A later failure never implies that an earlier commit rolled
back.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class NativeApplicationExecutionError(RuntimeError):
    pass


_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_GIT_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_JOURNAL_OPERATIONS = {
    "PROPOSE_PURCHASE_JOURNAL",
    "PROPOSE_GENERAL_JOURNAL",
    "PROPOSE_SALES_RECEIPT_JOURNAL",
    "PROPOSE_CREDIT_CARD_PAYMENT_JOURNAL",
    "PROPOSE_TAX_PAYMENT_JOURNAL",
}
_VERIFY_OPERATIONS = {
    "VERIFY_EXISTING_INVOICE",
    "VERIFY_EXISTING_BILL",
    "VERIFY_EXISTING_ITEM",
    "VERIFY_EXISTING_CLASS",
    "VERIFY_EXISTING_DEPARTMENT",
    "VERIFY_EXISTING_TERM",
    "VERIFY_EXISTING_PAYMENT_METHOD",
    "VERIFY_EXISTING_TAX_AGENCY",
}
_APPLICATION_OPERATIONS = {
    "APPLY_AR_PAYMENT",
    "APPLY_AR_CREDIT",
    "LINK_AR_REFUND",
    "APPLY_AP_PAYMENT",
    "APPLY_AP_CHECK",
}
_BANK_OPERATIONS = {"LINK_BANK_DEPOSIT", "LINK_BANK_TRANSFER"}
_SUPPORTED_OPERATIONS = (
    _JOURNAL_OPERATIONS
    | _VERIFY_OPERATIONS
    | _APPLICATION_OPERATIONS
    | _BANK_OPERATIONS
)


def canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise NativeApplicationExecutionError(f"{label}_invalid")
    return value


def _sequence(value: object, label: str) -> Sequence[object]:
    if not isinstance(value, list):
        raise NativeApplicationExecutionError(f"{label}_invalid")
    return value


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise NativeApplicationExecutionError(f"{label}_invalid")
    return value.strip()


def _digest(value: object, label: str) -> str:
    result = _text(value, label)
    if _HEX64.fullmatch(result) is None:
        raise NativeApplicationExecutionError(f"{label}_invalid")
    return result


@dataclass(frozen=True)
class NativeApplicationRuntime:
    candidate_sha: str
    company_id: str
    branch_id: str
    migration_head: str
    target_kind: str = "DISPOSABLE_ISOLATED"
    is_live: bool = False
    is_protected: bool = False
    is_production: bool = False
    provider_enabled: bool = False
    notifications_enabled: bool = False
    external_connectivity_enabled: bool = False


class NativeServiceGateway(Protocol):
    async def apply(
        self,
        *,
        operation_type: str,
        operation: Mapping[str, object],
        context: Mapping[str, object],
    ) -> Mapping[str, object]: ...


class ExecutionLedger(Protocol):
    async def bind(self, identity: Mapping[str, object]) -> None: ...

    async def events(self) -> Sequence[Mapping[str, object]]: ...

    async def append(self, event: Mapping[str, object]) -> None: ...


NativeOperationHandler = Callable[
    [Mapping[str, object], Mapping[str, object]],
    Awaitable[Mapping[str, object]],
]


class ExistingNativeServiceGateway:
    """Dispatch exact operations to explicitly injected existing services.

    No reflection or dynamic imports are used.  A deployment must wire every
    authorized operation to a reviewed native service handler.  Journal
    handlers may create a proposal, but this gateway never exposes a posting
    operation.
    """

    def __init__(self, handlers: Mapping[str, NativeOperationHandler]) -> None:
        unsupported = set(handlers) - _SUPPORTED_OPERATIONS
        if unsupported:
            raise NativeApplicationExecutionError("gateway_handler_unsupported")
        self._handlers = dict(handlers)

    async def apply(
        self,
        *,
        operation_type: str,
        operation: Mapping[str, object],
        context: Mapping[str, object],
    ) -> Mapping[str, object]:
        handler = self._handlers.get(operation_type)
        if handler is None:
            raise NativeApplicationExecutionError("native_service_handler_unavailable")
        return await handler(operation, context)


class DisabledNativeServiceGateway:
    async def apply(
        self,
        *,
        operation_type: str,
        operation: Mapping[str, object],
        context: Mapping[str, object],
    ) -> Mapping[str, object]:
        del operation_type, operation, context
        raise NativeApplicationExecutionError("native_service_gateway_disabled")


class InMemoryExecutionLedger:
    """Test/reference append-only ledger; production adapters use same contract."""

    def __init__(self) -> None:
        self.identity: dict[str, object] | None = None
        self.items: list[dict[str, object]] = []

    async def bind(self, identity: Mapping[str, object]) -> None:
        normalized = dict(identity)
        if self.identity is None:
            self.identity = normalized
        elif self.identity != normalized:
            raise NativeApplicationExecutionError("execution_ledger_identity_conflict")

    async def events(self) -> Sequence[Mapping[str, object]]:
        return tuple(dict(item) for item in self.items)

    async def append(self, event: Mapping[str, object]) -> None:
        normalized = dict(event)
        if normalized in self.items:
            raise NativeApplicationExecutionError("execution_event_duplicate")
        self.items.append(normalized)


class OwnerOnlyFileExecutionLedger:
    """Owner-only immutable event files for protected-host execution support."""

    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()
        if not self.root.is_dir() or self.root.is_symlink():
            raise NativeApplicationExecutionError("execution_ledger_directory_invalid")
        if stat.S_IMODE(self.root.stat().st_mode) & 0o077:
            raise NativeApplicationExecutionError("execution_ledger_directory_not_owner_only")

    @staticmethod
    def _payload(value: object) -> bytes:
        return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()

    @staticmethod
    def _write_once(path: Path, value: object) -> None:
        payload = OwnerOnlyFileExecutionLedger._payload(value)
        if path.exists():
            if path.is_symlink() or not path.is_file() or path.read_bytes() != payload:
                raise NativeApplicationExecutionError("execution_ledger_file_conflict")
            return
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

    async def bind(self, identity: Mapping[str, object]) -> None:
        self._write_once(self.root / "execution-identity.json", dict(identity))

    async def events(self) -> Sequence[Mapping[str, object]]:
        values: list[Mapping[str, object]] = []
        for path in sorted(self.root.glob("event-*.json")):
            if path.is_symlink() or not path.is_file():
                raise NativeApplicationExecutionError("execution_event_file_invalid")
            value = json.loads(path.read_bytes())
            values.append(_mapping(value, "execution_event"))
        return tuple(values)

    async def append(self, event: Mapping[str, object]) -> None:
        sequence = int(event["sequence"])
        attempt = int(event["attempt"])
        state = _text(event.get("state"), "execution_event_state").lower()
        name = f"event-{sequence:06d}-{attempt:04d}-{state}.json"
        self._write_once(self.root / name, dict(event))


def _validate_plan(value: Mapping[str, object]) -> dict[str, object]:
    if value.get("contract") != "twelvehats.qbo-native-application-plan-receipt.v1":
        raise NativeApplicationExecutionError("plan_contract_invalid")
    unsigned = dict(value)
    declared = _digest(unsigned.pop("plan_digest", None), "plan_digest")
    if canonical_digest(unsigned) != declared:
        raise NativeApplicationExecutionError("plan_digest_mismatch")
    if (
        value.get("state") != "APPLICATION_PLAN_REVIEWED"
        or value.get("issues") != []
        or value.get("holds") != []
    ):
        raise NativeApplicationExecutionError("plan_not_reviewed")
    if value.get("database_write_authority") != "none":
        raise NativeApplicationExecutionError("plan_has_write_authority")
    if value.get("financial_posting_authority") != "none":
        raise NativeApplicationExecutionError("plan_has_posting_authority")
    if value.get("provider_write_authority") != "none" or value.get("external_mutation") is not False:
        raise NativeApplicationExecutionError("plan_has_external_authority")
    actors = _mapping(value.get("actor_assignments"), "plan_actors")
    normalized_actors = {
        role: _text(actors.get(role), f"plan_{role}")
        for role in ("preparer", "approver", "poster", "reviewer")
    }
    if len(set(normalized_actors.values())) != 4:
        raise NativeApplicationExecutionError("plan_actors_not_distinct")
    phases: list[dict[str, object]] = []
    prior_keys: set[str] = set()
    for expected_sequence, raw in enumerate(
        _sequence(value.get("phases"), "plan_phases"), start=1
    ):
        phase = _mapping(raw, "plan_phase")
        if phase.get("sequence") != expected_sequence:
            raise NativeApplicationExecutionError("plan_phase_sequence_invalid")
        key = _text(phase.get("record_key"), "plan_record_key")
        operation = _mapping(phase.get("operation"), "plan_operation")
        operation_type = _text(operation.get("operation_type"), "operation_type")
        if operation_type not in _SUPPORTED_OPERATIONS:
            raise NativeApplicationExecutionError("operation_type_unsupported")
        operation_unsigned = dict(operation)
        operation_digest = _digest(
            operation_unsigned.pop("operation_digest", None), "operation_digest"
        )
        if canonical_digest(operation_unsigned) != operation_digest:
            raise NativeApplicationExecutionError("operation_digest_mismatch")
        dependencies = [
            _text(item, "phase_dependency")
            for item in _sequence(phase.get("dependencies"), "phase_dependencies")
        ]
        if any(item not in prior_keys for item in dependencies):
            raise NativeApplicationExecutionError("phase_dependency_order_invalid")
        if phase.get("execution_authority") != "none":
            raise NativeApplicationExecutionError("phase_has_execution_authority")
        phases.append(
            {
                **dict(phase),
                "record_key": key,
                "dependencies": dependencies,
                "operation": dict(operation),
                "operation_type": operation_type,
                "operation_digest": operation_digest,
                "idempotency_key": _digest(
                    phase.get("idempotency_key"), "phase_idempotency_key"
                ),
            }
        )
        prior_keys.add(key)
    return {
        "plan_digest": declared,
        "scope": dict(_mapping(value.get("scope"), "plan_scope")),
        "readiness_digest": _digest(
            value.get("readiness_digest"), "plan_readiness_digest"
        ),
        "readiness_register_digest": _digest(
            value.get("readiness_register_digest"),
            "plan_readiness_register_digest",
        ),
        "actors": normalized_actors,
        "review": dict(_mapping(value.get("independent_review"), "plan_review")),
        "phases": phases,
    }


def _validate_environment(value: Mapping[str, object]) -> dict[str, object]:
    if value.get("contract") != "twelvehats.disposable-native-application-environment.v1":
        raise NativeApplicationExecutionError("environment_contract_invalid")
    unsigned = dict(value)
    declared = _digest(unsigned.pop("environment_receipt_digest", None), "environment_receipt_digest")
    if canonical_digest(unsigned) != declared:
        raise NativeApplicationExecutionError("environment_receipt_digest_mismatch")
    if value.get("state") != "READY" or value.get("target_kind") != "DISPOSABLE_ISOLATED":
        raise NativeApplicationExecutionError("environment_not_disposable")
    false_fields = (
        "is_live",
        "is_protected",
        "is_production",
        "provider_enabled",
        "notifications_enabled",
        "external_connectivity_enabled",
    )
    if any(value.get(field) is not False for field in false_fields):
        raise NativeApplicationExecutionError("environment_safeguard_not_disabled")
    return {**dict(value), "environment_receipt_digest": declared}


def _validate_authorization(
    value: Mapping[str, object],
    *,
    plan: Mapping[str, object],
    environment: Mapping[str, object],
) -> dict[str, object]:
    if value.get("contract") != "twelvehats.qbo-native-application-execution-authorization.v1":
        raise NativeApplicationExecutionError("authorization_contract_invalid")
    unsigned = dict(value)
    declared = _digest(unsigned.pop("authorization_digest", None), "authorization_digest")
    if canonical_digest(unsigned) != declared:
        raise NativeApplicationExecutionError("authorization_digest_mismatch")
    if value.get("state") != "APPROVED" or value.get("execution_mode") != "DISPOSABLE_ISOLATED_ONLY":
        raise NativeApplicationExecutionError("authorization_not_approved")
    if value.get("plan_digest") != plan["plan_digest"]:
        raise NativeApplicationExecutionError("authorization_plan_mismatch")
    if value.get("environment_receipt_digest") != environment["environment_receipt_digest"]:
        raise NativeApplicationExecutionError("authorization_environment_mismatch")
    if value.get("reviewer_attestation_digest") != plan["review"].get("reviewer_attestation_digest"):
        raise NativeApplicationExecutionError("authorization_reviewer_mismatch")
    scope = _mapping(plan.get("scope"), "plan_scope")
    expected_scope = {
        "candidate_sha": scope.get("candidate_sha"),
        "package_receipt_sha256": scope.get("package_receipt_sha256"),
        "admission_run_id": scope.get("admission_run_id"),
        "population_authority_digest": scope.get("population_authority_digest"),
        "readiness_digest": plan.get("readiness_digest"),
        "company_id": scope.get("company_id"),
        "branch_id": scope.get("branch_id"),
        "migration_head": environment.get("migration_head"),
    }
    if any(value.get(key) != expected for key, expected in expected_scope.items()):
        raise NativeApplicationExecutionError("authorization_scope_mismatch")
    authorization_actors = _mapping(
        value.get("actor_assignments"), "authorization_actor_assignments"
    )
    if dict(authorization_actors) != plan["actors"]:
        raise NativeApplicationExecutionError("authorization_actor_mismatch")
    if value.get("native_database_write_authority") != "isolated_candidate_only":
        raise NativeApplicationExecutionError("authorization_write_scope_invalid")
    if value.get("financial_posting_authority") != "none":
        raise NativeApplicationExecutionError("authorization_posting_scope_invalid")
    if value.get("provider_write_authority") != "none" or value.get("notification_authority") != "none":
        raise NativeApplicationExecutionError("authorization_external_scope_invalid")
    allowed = sorted(
        {
            _text(item, "allowed_operation_type")
            for item in _sequence(value.get("allowed_operation_types"), "allowed_operation_types")
        }
    )
    phase_types = sorted({str(item["operation_type"]) for item in plan["phases"]})
    if allowed != phase_types:
        raise NativeApplicationExecutionError("authorization_operation_scope_mismatch")
    authorization_attestation = {
        "authorized_by": _text(value.get("authorized_by"), "authorized_by"),
        "authorized_at": _text(value.get("authorized_at"), "authorized_at"),
        "authorization_session_receipt_digest": _digest(
            value.get("authorization_session_receipt_digest"),
            "authorization_session_receipt_digest",
        ),
        "authorization_subject_digest": _digest(
            value.get("authorization_subject_digest"),
            "authorization_subject_digest",
        ),
    }
    subject = {
        "plan_digest": plan["plan_digest"],
        "environment_receipt_digest": environment["environment_receipt_digest"],
        "scope": expected_scope,
        "actor_assignments": dict(authorization_actors),
        "allowed_operation_types": allowed,
        "native_database_write_authority": "isolated_candidate_only",
        "financial_posting_authority": "none",
        "provider_write_authority": "none",
        "notification_authority": "none",
    }
    if authorization_attestation["authorization_subject_digest"] != canonical_digest(subject):
        raise NativeApplicationExecutionError("authorization_subject_mismatch")
    expected_attestation = canonical_digest(
        authorization_attestation
        | {
            "plan_digest": plan["plan_digest"],
            "environment_receipt_digest": environment["environment_receipt_digest"],
        }
    )
    if value.get("authorization_attestation_digest") != expected_attestation:
        raise NativeApplicationExecutionError("authorization_attestation_mismatch")
    return {**dict(value), "authorization_digest": declared}


def _runtime_identity(
    *,
    plan: Mapping[str, object],
    authorization: Mapping[str, object],
    environment: Mapping[str, object],
    runtime: NativeApplicationRuntime,
) -> dict[str, object]:
    scope = _mapping(plan.get("scope"), "plan_scope")
    expected = {
        "candidate_sha": _text(scope.get("candidate_sha"), "candidate_sha"),
        "company_id": _text(scope.get("company_id"), "company_id"),
        "branch_id": _text(scope.get("branch_id"), "branch_id"),
    }
    if _GIT_SHA.fullmatch(runtime.candidate_sha) is None:
        raise NativeApplicationExecutionError("runtime_candidate_sha_invalid")
    if (
        runtime.candidate_sha != expected["candidate_sha"]
        or runtime.company_id != expected["company_id"]
        or runtime.branch_id != expected["branch_id"]
        or runtime.migration_head != environment.get("migration_head")
        or runtime.target_kind != "DISPOSABLE_ISOLATED"
        or runtime.is_live
        or runtime.is_protected
        or runtime.is_production
        or runtime.provider_enabled
        or runtime.notifications_enabled
        or runtime.external_connectivity_enabled
    ):
        raise NativeApplicationExecutionError("runtime_environment_mismatch")
    return {
        **expected,
        "currency": _text(scope.get("currency"), "currency"),
        "accounting_date_cutoff": _text(
            scope.get("accounting_date_cutoff"), "accounting_date_cutoff"
        ),
        "migration_head": runtime.migration_head,
        "package_receipt_sha256": scope.get("package_receipt_sha256"),
        "admission_run_id": scope.get("admission_run_id"),
        "admission_completion_receipt_digest": scope.get(
            "admission_completion_receipt_digest"
        ),
        "population_authority_version": scope.get("population_authority_version"),
        "population_authority_digest": scope.get("population_authority_digest"),
        "readiness_digest": plan.get("readiness_digest"),
        "plan_digest": plan["plan_digest"],
        "authorization_digest": authorization["authorization_digest"],
        "environment_receipt_digest": environment["environment_receipt_digest"],
    }


def _completed_event_chain(
    completed: Mapping[int, Mapping[str, object]],
) -> tuple[list[str], str]:
    digests = [
        _digest(completed[sequence].get("event_digest"), "execution_event_digest")
        for sequence in sorted(completed)
    ]
    return digests, canonical_digest(digests)


def _completed_events(
    events: Sequence[Mapping[str, object]],
    *,
    identity_digest: str,
    phases: Sequence[Mapping[str, object]],
    identity: Mapping[str, object],
) -> tuple[dict[int, Mapping[str, object]], dict[int, int]]:
    completed: dict[int, Mapping[str, object]] = {}
    attempts: dict[int, int] = {}
    seen: set[tuple[int, int, str]] = set()
    started: dict[tuple[int, int], Mapping[str, object]] = {}
    for raw in events:
        event = _mapping(raw, "execution_event")
        if event.get("identity_digest") != identity_digest:
            raise NativeApplicationExecutionError("execution_event_identity_conflict")
        sequence = event.get("sequence")
        attempt = event.get("attempt")
        state = event.get("state")
        if not isinstance(sequence, int) or sequence < 1 or not isinstance(attempt, int) or attempt < 1:
            raise NativeApplicationExecutionError("execution_event_position_invalid")
        state_text = _text(state, "execution_event_state")
        if state_text not in {"STARTED", "COMPLETED", "FAILED"}:
            raise NativeApplicationExecutionError("execution_event_state_invalid")
        key = (sequence, attempt, state_text)
        if key in seen:
            raise NativeApplicationExecutionError("execution_event_duplicate")
        seen.add(key)
        attempts[sequence] = max(attempts.get(sequence, 0), attempt)
        if state_text == "STARTED":
            started[(sequence, attempt)] = event
        if state_text == "COMPLETED":
            prior = completed.get(sequence)
            if prior is not None:
                raise NativeApplicationExecutionError("completed_event_conflict")
            completed[sequence] = event
    phase_by_sequence = {int(phase["sequence"]): phase for phase in phases}
    prior_event_digest: str | None = None
    for sequence in sorted(completed):
        event = completed[sequence]
        phase = phase_by_sequence.get(sequence)
        if phase is None:
            raise NativeApplicationExecutionError("completed_phase_unknown")
        if (
            event.get("record_key") != phase["record_key"]
            or event.get("idempotency_key") != phase["idempotency_key"]
            or event.get("operation_digest") != phase["operation_digest"]
        ):
            raise NativeApplicationExecutionError("completed_phase_conflict")
        attempt = int(event["attempt"])
        started_event = started.get((sequence, attempt))
        if started_event is None or any(
            started_event.get(key) != event.get(key)
            for key in (
                "identity_digest",
                "record_key",
                "idempotency_key",
                "operation_digest",
            )
        ):
            raise NativeApplicationExecutionError("completed_event_start_missing")
        receipt = _validate_result(
            _mapping(
                event.get("service_result_receipt"),
                "completed_service_result_receipt",
            ),
            phase=phase,
            identity=identity,
        )
        if (
            event.get("result_digest") != receipt["result_digest"]
            or event.get("result_disposition") != receipt["disposition"]
            or event.get("previous_completed_event_digest") != prior_event_digest
        ):
            raise NativeApplicationExecutionError("completed_service_receipt_mismatch")
        unsigned_event = dict(event)
        event_digest = _digest(
            unsigned_event.pop("event_digest", None), "execution_event_digest"
        )
        if canonical_digest(unsigned_event) != event_digest:
            raise NativeApplicationExecutionError("execution_event_digest_mismatch")
        prior_event_digest = event_digest
    return completed, attempts


def _validate_result(
    value: Mapping[str, object],
    *,
    phase: Mapping[str, object],
    identity: Mapping[str, object],
) -> dict[str, object]:
    operation_type = str(phase["operation_type"])
    expected_disposition = (
        "VERIFIED"
        if operation_type in _VERIFY_OPERATIONS
        else "JOURNAL_PROPOSED_NOT_POSTED"
        if operation_type in _JOURNAL_OPERATIONS
        else "APPLICATION_APPLIED"
        if operation_type in _APPLICATION_OPERATIONS
        else "BANK_EVIDENCE_LINKED"
    )
    if value.get("disposition") != expected_disposition:
        raise NativeApplicationExecutionError("native_service_disposition_invalid")
    if (
        value.get("idempotency_key") != phase["idempotency_key"]
        or value.get("operation_digest") != phase["operation_digest"]
        or value.get("company_id") != identity["company_id"]
        or value.get("branch_id") != identity["branch_id"]
    ):
        raise NativeApplicationExecutionError("native_service_receipt_scope_mismatch")
    if (
        value.get("provider_write") is not False
        or value.get("external_mutation") is not False
        or value.get("notification_sent") is not False
        or value.get("journal_posted") is not False
    ):
        raise NativeApplicationExecutionError("native_service_safeguard_violation")
    normalized = dict(value)
    declared = _digest(normalized.pop("result_digest", None), "native_service_result_digest")
    if canonical_digest(normalized) != declared:
        raise NativeApplicationExecutionError("native_service_result_digest_mismatch")
    return {**normalized, "result_digest": declared}


async def execute_native_application_plan(
    *,
    plan_receipt: Mapping[str, object],
    authorization_receipt: Mapping[str, object],
    environment_receipt: Mapping[str, object],
    runtime: NativeApplicationRuntime,
    gateway: NativeServiceGateway,
    ledger: ExecutionLedger,
    execute: bool = False,
) -> dict[str, object]:
    """Validate or execute a reviewed plan in one disposable native replica."""

    plan = _validate_plan(plan_receipt)
    environment = _validate_environment(environment_receipt)
    authorization = _validate_authorization(
        authorization_receipt, plan=plan, environment=environment
    )
    identity = _runtime_identity(
        plan=plan,
        authorization=authorization,
        environment=environment,
        runtime=runtime,
    )
    identity_digest = canonical_digest(identity)
    phases = list(plan["phases"])
    if not execute:
        return {
            "contract": "twelvehats.qbo-native-application-execution-receipt.v1",
            "state": "DRY_RUN_READY",
            "identity": identity,
            "identity_digest": identity_digest,
            "phase_count": len(phases),
            "completed_count": 0,
            "remaining_count": len(phases),
            "execute_requested": False,
            "provider_write": False,
            "external_mutation": False,
            "financial_posting": False,
            "rollback_policy": "NO_ROLLBACK_ACROSS_COMMITTED_PHASES_USE_GOVERNED_REVERSAL",
        }

    await ledger.bind(identity | {"identity_digest": identity_digest})
    completed, attempts = _completed_events(
        await ledger.events(),
        identity_digest=identity_digest,
        phases=phases,
        identity=identity,
    )
    completed_keys = {
        str(event["record_key"])
        for event in completed.values()
    }
    for phase in phases:
        sequence = int(phase["sequence"])
        existing = completed.get(sequence)
        if existing is not None:
            if (
                existing.get("record_key") != phase["record_key"]
                or existing.get("idempotency_key") != phase["idempotency_key"]
                or existing.get("operation_digest") != phase["operation_digest"]
            ):
                raise NativeApplicationExecutionError("completed_phase_conflict")
            continue
        if any(str(item) not in completed_keys for item in phase["dependencies"]):
            raise NativeApplicationExecutionError("execution_dependency_incomplete")
        attempt = attempts.get(sequence, 0) + 1
        common = {
            "identity_digest": identity_digest,
            "sequence": sequence,
            "attempt": attempt,
            "record_key": phase["record_key"],
            "idempotency_key": phase["idempotency_key"],
            "operation_digest": phase["operation_digest"],
        }
        await ledger.append(common | {"state": "STARTED"})
        context = {
            **identity,
            "identity_digest": identity_digest,
            "record_key": phase["record_key"],
            "idempotency_key": phase["idempotency_key"],
            "operation_digest": phase["operation_digest"],
            "source_version": phase.get("source_version"),
            "source_digest": phase.get("source_digest"),
            "evidence_receipt_digest": phase.get("evidence_receipt_digest"),
            "evidence_record_digest": phase.get("evidence_record_digest"),
            "actors": plan["actors"],
            "journal_posting_authority": "none",
            "provider_write_authority": "none",
            "notification_authority": "none",
        }
        try:
            raw_result = await gateway.apply(
                operation_type=str(phase["operation_type"]),
                operation=phase["operation"],
                context=context,
            )
            result = _validate_result(
                _mapping(raw_result, "native_service_result"),
                phase=phase,
                identity=identity,
            )
        # Native service adapters may surface domain, validation, or database
        # exceptions.  All must become a held phase rather than escaping after
        # an earlier independent commit.
        except Exception as error:  # noqa: BLE001
            reason = canonical_digest(
                {
                    "error_type": type(error).__name__,
                    "error": str(error),
                    "operation_digest": phase["operation_digest"],
                }
            )
            await ledger.append(
                common | {"state": "FAILED", "failure_reason_digest": reason}
            )
            event_digests, event_chain_root = _completed_event_chain(completed)
            halted = {
                "contract": "twelvehats.qbo-native-application-execution-receipt.v1",
                "state": "EXECUTION_HALTED",
                "identity": identity,
                "identity_digest": identity_digest,
                "failed_sequence": sequence,
                "failed_record_key": phase["record_key"],
                "failure_reason_digest": reason,
                "completed_count": len(completed),
                "remaining_count": len(phases) - len(completed),
                "rollback_performed": False,
                "rollback_policy": "NO_ROLLBACK_ACROSS_COMMITTED_PHASES_USE_GOVERNED_REVERSAL",
                "provider_write": False,
                "external_mutation": False,
                "financial_posting": False,
                "completed_event_digests": event_digests,
                "event_chain_root": event_chain_root,
            }
            halted["execution_receipt_digest"] = canonical_digest(halted)
            return halted
        prior_event_digest = (
            _digest(
                completed[max(completed)].get("event_digest"),
                "execution_event_digest",
            )
            if completed
            else None
        )
        completed_event = common | {
            "state": "COMPLETED",
            "result_digest": result["result_digest"],
            "result_disposition": result["disposition"],
            "service_result_receipt": result,
            "previous_completed_event_digest": prior_event_digest,
        }
        completed_event["event_digest"] = canonical_digest(completed_event)
        await ledger.append(completed_event)
        completed[sequence] = completed_event
        completed_keys.add(str(phase["record_key"]))
    event_digests, event_chain_root = _completed_event_chain(completed)
    final = {
        "contract": "twelvehats.qbo-native-application-execution-receipt.v1",
        "state": "EXECUTION_COMPLETED",
        "identity": identity,
        "identity_digest": identity_digest,
        "phase_count": len(phases),
        "completed_count": len(phases),
        "remaining_count": 0,
        "rollback_performed": False,
        "rollback_policy": "NO_ROLLBACK_ACROSS_COMMITTED_PHASES_USE_GOVERNED_REVERSAL",
        "provider_write": False,
        "external_mutation": False,
        "financial_posting": False,
        "completed_event_digests": event_digests,
        "event_chain_root": event_chain_root,
    }
    final["execution_receipt_digest"] = canonical_digest(final)
    return final
