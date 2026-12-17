"""Durable checkpoints for independently committing QBO admission phases."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.permissions.authorization import AuthorizationContext

from .application_models import QboAdmissionRun, QboAdmissionRunPhase

LEGACY_PHASES = (
    "provider_unavailable",
    "chart_admission",
    "vendor_admission",
    "bill_admission",
    "vendor_credit_admission",
    "unapplied_receipt_admission",
    "clean_majority_disposition",
)
# Public compatibility alias.  These seven phases only prove that the original
# disposition package ran; they never prove native migration completion.
PHASES = LEGACY_PHASES

NATIVE_SUBORDINATE_PHASES = (
    "historical_invoice_evidence",
    "linked_payment_evidence",
    "credit_refund_evidence",
    "deposit_transfer_evidence",
    "purchase_journal_evidence",
    "billpayment_check_evidence",
    "sales_receipt_evidence",
    "card_tax_evidence",
    "dimension_master_evidence",
    "transaction_family_readiness",
    "native_application_plan",
    "native_application_execution",
    "authenticated_native_readback",
    "post_admission_verification",
)
NATIVE_VERIFICATION_PHASES = LEGACY_PHASES + NATIVE_SUBORDINATE_PHASES
_PHASE_ORDER = {
    name: index for index, name in enumerate(NATIVE_VERIFICATION_PHASES, start=1)
}
_RECEIPT_KINDS = {
    "historical_invoice_evidence": "qbo_historical_invoice_evidence",
    "linked_payment_evidence": "qbo_linked_payment_evidence",
    "credit_refund_evidence": "qbo_credit_refund_evidence",
    "deposit_transfer_evidence": "qbo_deposit_transfer_evidence",
    "purchase_journal_evidence": "qbo_purchase_journal_evidence",
    "billpayment_check_evidence": "qbo_billpayment_check_evidence",
    "sales_receipt_evidence": "qbo_sales_receipt_evidence",
    "card_tax_evidence": "qbo_card_tax_evidence",
    "dimension_master_evidence": "qbo_dimension_master_evidence",
    "transaction_family_readiness": "qbo_transaction_family_readiness",
    "native_application_plan": "qbo_native_application_plan",
    "native_application_execution": "qbo_native_application_execution",
    "authenticated_native_readback": "qbo_authenticated_native_readback",
    "post_admission_verification": "qbo_post_admission_verification",
}
_RECEIPT_STATES = {
    **{name: "EVIDENCE_BOUND" for name in NATIVE_SUBORDINATE_PHASES[:9]},
    "transaction_family_readiness": "COMPLETE",
    "native_application_plan": "REVIEWED",
    "native_application_execution": "COMPLETED",
    "authenticated_native_readback": "PINNED_AUTHENTICATED",
    "post_admission_verification": "NATIVE_MIGRATION_VERIFIED",
}


class QboAdmissionRunLedgerError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class AdmissionRunHandle:
    id: UUID
    company_id: UUID
    branch_id: UUID
    package_digest: str
    status: str
    completion_receipt_digest: str | None


@dataclass(frozen=True, slots=True)
class AdmissionPhaseDecision:
    phase_name: str
    attempt: int
    execute: bool
    result_payload: dict[str, object] | None
    result_digest: str | None
    result_counts: dict[str, int] | None = None


def _canonical_digest(value: Mapping[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def package_identity(
    *, company_id: UUID, branch_id: UUID, authority_digests: Mapping[str, str]
) -> tuple[str, str]:
    """Return exact package and authority digests for a tenant/branch scope."""
    authority = {key: authority_digests[key] for key in sorted(authority_digests)}
    authority_digest = _canonical_digest(authority)
    package_digest = _canonical_digest(
        {
            "company_id": str(company_id),
            "branch_id": str(branch_id),
            "authority_digest": authority_digest,
            "authority_digests": authority,
        }
    )
    return package_digest, authority_digest


def phase_result_digest(
    *,
    run_id: UUID,
    package_digest: str,
    phase_name: str,
    attempt: int,
    result_counts: Mapping[str, int],
    result_payload: Mapping[str, object],
) -> str:
    return _canonical_digest(
        {
            "run_id": str(run_id),
            "package_digest": package_digest,
            "phase_name": phase_name,
            "attempt": attempt,
            "result_counts": dict(result_counts),
            "result_payload": dict(result_payload),
        }
    )


def completion_receipt_digest(
    *, run: AdmissionRunHandle, completed_phase_digests: Mapping[str, str]
) -> str:
    if tuple(completed_phase_digests) != PHASES:
        raise QboAdmissionRunLedgerError("admission_run_is_not_phase_complete")
    return _canonical_digest(
        {
            "contract": "twelvehats.qbo-admission-run-receipt.v1",
            "run_id": str(run.id),
            "company_id": str(run.company_id),
            "branch_id": str(run.branch_id),
            "package_digest": run.package_digest,
            "phase_digests": dict(completed_phase_digests),
            "rollback_performed": False,
            "independent_phase_commits": True,
        }
    )


def native_verification_receipt_digest(
    *,
    run: AdmissionRunHandle,
    completed_phase_digests: Mapping[str, str],
    subordinate_receipt_digests: Mapping[str, str],
) -> str:
    """Derive the v2 receipt from every immutable phase and subordinate receipt.

    The legacy completion receipt remains the authority for the first seven
    independently committed phases.  A v2 receipt is a separate derived fact;
    it cannot be produced by a legacy-only run.
    """
    if tuple(completed_phase_digests) != NATIVE_VERIFICATION_PHASES:
        raise QboAdmissionRunLedgerError("native_migration_run_is_not_phase_complete")
    if tuple(subordinate_receipt_digests) != NATIVE_SUBORDINATE_PHASES:
        raise QboAdmissionRunLedgerError(
            "native_migration_subordinate_receipts_are_incomplete"
        )
    if run.completion_receipt_digest is None:
        raise QboAdmissionRunLedgerError("legacy_completion_receipt_is_missing")
    if any(
        not _is_sha256(value)
        for value in (
            *completed_phase_digests.values(),
            *subordinate_receipt_digests.values(),
        )
    ):
        raise QboAdmissionRunLedgerError("native_migration_receipt_digest_is_invalid")
    return _canonical_digest(
        {
            "contract": "twelvehats.qbo-admission-run-receipt.v2",
            "phase_graph_version": 2,
            "run_id": str(run.id),
            "company_id": str(run.company_id),
            "branch_id": str(run.branch_id),
            "package_digest": run.package_digest,
            "legacy_completion_receipt_digest": run.completion_receipt_digest,
            "phase_digests": dict(completed_phase_digests),
            "subordinate_receipt_digests": dict(subordinate_receipt_digests),
            "rollback_performed": False,
            "independent_phase_commits": True,
            "native_migration_state": "NATIVE_MIGRATION_VERIFIED",
        }
    )


def _receipt_scope(run: AdmissionRunHandle) -> dict[str, str]:
    if run.completion_receipt_digest is None:
        raise QboAdmissionRunLedgerError("legacy_completion_receipt_is_missing")
    return {
        "company_id": str(run.company_id),
        "branch_id": str(run.branch_id),
        "package_digest": run.package_digest,
        "admission_completion_receipt_digest": run.completion_receipt_digest,
    }


def _validate_subordinate_payload(
    *, run: AdmissionRunHandle, phase_name: str, payload: Mapping[str, object]
) -> str:
    expected_keys = {
        "contract",
        "phase_graph_version",
        "receipt_kind",
        "receipt_digest",
        "receipt_scope",
        "receipt_status",
    }
    if set(payload) != expected_keys:
        raise QboAdmissionRunLedgerError("subordinate_receipt_payload_is_not_canonical")
    if (
        payload.get("contract") != "twelvehats.qbo-admission-subordinate-receipt.v2"
        or payload.get("phase_graph_version") != 2
        or payload.get("receipt_kind") != _RECEIPT_KINDS.get(phase_name)
        or payload.get("receipt_status") != _RECEIPT_STATES.get(phase_name)
        or payload.get("receipt_scope") != _receipt_scope(run)
    ):
        raise QboAdmissionRunLedgerError("subordinate_receipt_authority_mismatch")
    digest = payload.get("receipt_digest")
    if not _is_sha256(digest):
        raise QboAdmissionRunLedgerError("subordinate_receipt_digest_is_invalid")
    return digest


def _native_verification_summary(
    *, run: AdmissionRunHandle, events: list[QboAdmissionRunPhase]
) -> dict[str, object]:
    completed: dict[str, QboAdmissionRunPhase] = {}
    for event in events:
        if event.state != "COMPLETED":
            continue
        if (
            event.phase_name not in _PHASE_ORDER
            or event.phase_order != _PHASE_ORDER[event.phase_name]
        ):
            return {
                "phase_graph_version": 2,
                "state": "REVIEW_REQUIRED",
                "receipt_digest": None,
                "reason": "admission_phase_order_or_identity_mismatch",
            }
        expected_digest = phase_result_digest(
            run_id=run.id,
            package_digest=run.package_digest,
            phase_name=event.phase_name,
            attempt=event.attempt,
            result_counts=event.result_counts,
            result_payload=event.result_payload,
        )
        if event.result_digest != expected_digest:
            return {
                "phase_graph_version": 2,
                "state": "REVIEW_REQUIRED",
                "receipt_digest": None,
                "reason": "completed_phase_evidence_digest_mismatch",
            }
        if event.phase_name in completed:
            return {
                "phase_graph_version": 2,
                "state": "REVIEW_REQUIRED",
                "receipt_digest": None,
                "reason": "admission_phase_has_multiple_completions",
            }
        completed[event.phase_name] = event
    missing = [name for name in NATIVE_VERIFICATION_PHASES if name not in completed]
    if missing:
        return {
            "phase_graph_version": 2,
            "state": "REVIEW_REQUIRED",
            "receipt_digest": None,
            "missing_phases": missing,
        }
    try:
        subordinate = {
            name: _validate_subordinate_payload(
                run=run,
                phase_name=name,
                payload=completed[name].result_payload,
            )
            for name in NATIVE_SUBORDINATE_PHASES
        }
        ordered = {
            name: str(completed[name].result_digest)
            for name in NATIVE_VERIFICATION_PHASES
        }
        receipt = native_verification_receipt_digest(
            run=run,
            completed_phase_digests=ordered,
            subordinate_receipt_digests=subordinate,
        )
    except QboAdmissionRunLedgerError as error:
        return {
            "phase_graph_version": 2,
            "state": "REVIEW_REQUIRED",
            "receipt_digest": None,
            "reason": str(error),
        }
    return {
        "phase_graph_version": 2,
        "state": "NATIVE_MIGRATION_VERIFIED",
        "receipt_digest": receipt,
        "missing_phases": [],
    }


class QboAdmissionRunLedger:
    async def latest_status(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
    ) -> dict[str, object] | None:
        """Read the latest checkpoint without implying rollback or completion."""
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            return None
        async with factory() as session:
            run = await session.scalar(
                select(QboAdmissionRun)
                .where(
                    QboAdmissionRun.company_id == context.company.id,
                    QboAdmissionRun.branch_id == branch.id,
                )
                .order_by(QboAdmissionRun.created_at.desc())
                .limit(1)
            )
            if run is None:
                return None
            events = list(
                (
                    await session.scalars(
                        select(QboAdmissionRunPhase)
                        .where(
                            QboAdmissionRunPhase.company_id == context.company.id,
                            QboAdmissionRunPhase.run_id == run.id,
                        )
                        .order_by(
                            QboAdmissionRunPhase.phase_order,
                            QboAdmissionRunPhase.attempt,
                            QboAdmissionRunPhase.recorded_at,
                        )
                    )
                ).all()
            )
        handle = self._handle(run)
        native_verification = _native_verification_summary(
            run=handle,
            events=events,
        )
        return {
            "id": str(run.id),
            "run_id": str(run.id),
            "branch_id": str(run.branch_id),
            "source_run_id": run.source_run_id,
            "source_manifest_sha256": run.source_manifest_sha256,
            "package_digest": run.package_digest,
            "authority_digest": run.authority_digest,
            "status": run.status,
            "created_at": run.created_at.isoformat(),
            "completed_at": run.completed_at.isoformat()
            if run.completed_at is not None
            else None,
            "completion_receipt_digest": run.completion_receipt_digest,
            "phase_graph_version": 1,
            "disposition_state": (
                "DISPOSITION_PACKAGE_READY"
                if run.status == "COMPLETED"
                else "RUNNING"
            ),
            "native_verification": native_verification,
            "independent_phase_commits": True,
            "rollback_performed": False,
            "phases": [
                {
                    "phase_name": event.phase_name,
                    "phase_order": event.phase_order,
                    "attempt": event.attempt,
                    "state": event.state,
                    "result_counts": event.result_counts,
                    "result_digest": event.result_digest,
                    "reason_digest": event.reason_digest,
                    "recorded_at": event.recorded_at.isoformat(),
                }
                for event in events
            ],
        }

    async def prepare(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        source_run_id: str,
        authority_digests: Mapping[str, str],
    ) -> AdmissionRunHandle:
        branch = context.active_branch
        if branch is None or branch.id not in context.authorized_branch_ids:
            raise QboAdmissionRunLedgerError("authorized_active_branch_is_required")
        source_manifest = authority_digests.get("source_manifest_sha256")
        if source_manifest is None or len(source_manifest) != 64:
            raise QboAdmissionRunLedgerError("source_manifest_digest_is_required")
        if not authority_digests or any(
            (
                not isinstance(value, str)
                or not value
                or (
                    key != "population_authority_version"
                    and len(value) != 64
                )
                or (key == "population_authority_version" and len(value) > 120)
            )
            for key, value in authority_digests.items()
        ):
            raise QboAdmissionRunLedgerError("authority_digest_set_is_invalid")
        package_digest, authority_digest = package_identity(
            company_id=context.company.id,
            branch_id=branch.id,
            authority_digests=authority_digests,
        )
        async with factory() as session:
            existing = await session.scalar(
                select(QboAdmissionRun)
                .where(
                    QboAdmissionRun.company_id == context.company.id,
                    QboAdmissionRun.source_manifest_sha256 == source_manifest,
                )
                .with_for_update()
            )
            if existing is not None:
                self._validate_existing_run(
                    existing,
                    branch_id=branch.id,
                    package_digest=package_digest,
                    authority_digest=authority_digest,
                    authority_digests=authority_digests,
                    source_run_id=source_run_id,
                )
                return self._handle(existing)
            run = QboAdmissionRun(
                id=uuid4(),
                company_id=context.company.id,
                branch_id=branch.id,
                source_run_id=source_run_id,
                source_manifest_sha256=source_manifest,
                package_digest=package_digest,
                authority_digest=authority_digest,
                authority_digests=dict(authority_digests),
                status="RUNNING",
                created_by_user_id=context.user.id,
            )
            session.add(run)
            try:
                await session.commit()
            except IntegrityError:
                # A concurrent request may have established the same immutable
                # source identity.  Re-read it and accept only an exact package.
                await session.rollback()
                existing = await session.scalar(
                    select(QboAdmissionRun).where(
                        QboAdmissionRun.company_id == context.company.id,
                        QboAdmissionRun.source_manifest_sha256 == source_manifest,
                    )
                )
                if existing is None:
                    raise QboAdmissionRunLedgerError(
                        "admission_run_concurrent_creation_failed"
                    ) from None
                self._validate_existing_run(
                    existing,
                    branch_id=branch.id,
                    package_digest=package_digest,
                    authority_digest=authority_digest,
                    authority_digests=authority_digests,
                    source_run_id=source_run_id,
                )
                return self._handle(existing)
            return self._handle(run)

    async def begin_phase(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        run: AdmissionRunHandle,
        phase_name: str,
    ) -> AdmissionPhaseDecision:
        order = self._validate_scope(context=context, run=run, phase_name=phase_name)
        async with factory() as session:
            stored_run = await self._locked_run(session, context=context, run=run)
            events = list(
                (
                    await session.scalars(
                        select(QboAdmissionRunPhase)
                        .where(
                            QboAdmissionRunPhase.company_id == context.company.id,
                            QboAdmissionRunPhase.run_id == run.id,
                            QboAdmissionRunPhase.phase_name == phase_name,
                        )
                        .order_by(
                            QboAdmissionRunPhase.attempt,
                            QboAdmissionRunPhase.recorded_at,
                        )
                    )
                ).all()
            )
            completed = next(
                (event for event in reversed(events) if event.state == "COMPLETED"),
                None,
            )
            if completed is not None:
                self._verify_completed_event(run=run, event=completed)
                return AdmissionPhaseDecision(
                    phase_name,
                    completed.attempt,
                    False,
                    dict(completed.result_payload),
                    completed.result_digest,
                    dict(completed.result_counts),
                )
            is_subordinate = phase_name in NATIVE_SUBORDINATE_PHASES
            if stored_run.status == "COMPLETED" and not is_subordinate:
                raise QboAdmissionRunLedgerError(
                    "completed_run_is_missing_phase_evidence"
                )
            if is_subordinate and (
                stored_run.status != "COMPLETED"
                or stored_run.completion_receipt_digest is None
            ):
                raise QboAdmissionRunLedgerError(
                    "legacy_disposition_run_is_not_complete"
                )
            if order > 1:
                prior_names = NATIVE_VERIFICATION_PHASES[: order - 1]
                prior_completed = set(
                    (
                        await session.scalars(
                            select(QboAdmissionRunPhase.phase_name).where(
                                QboAdmissionRunPhase.company_id == context.company.id,
                                QboAdmissionRunPhase.run_id == run.id,
                                QboAdmissionRunPhase.phase_name.in_(prior_names),
                                QboAdmissionRunPhase.state == "COMPLETED",
                            )
                        )
                    ).all()
                )
                if prior_completed != set(prior_names):
                    raise QboAdmissionRunLedgerError(
                        "admission_phase_predecessor_is_incomplete"
                    )
            attempt = max((event.attempt for event in events), default=0) + 1
            session.add(
                QboAdmissionRunPhase(
                    company_id=context.company.id,
                    branch_id=run.branch_id,
                    run_id=run.id,
                    phase_name=phase_name,
                    phase_order=order,
                    attempt=attempt,
                    state="STARTED",
                    result_counts={},
                    result_payload={},
                    recorded_by_user_id=context.user.id,
                )
            )
            await session.commit()
            return AdmissionPhaseDecision(phase_name, attempt, True, None, None)

    async def complete_phase(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        run: AdmissionRunHandle,
        decision: AdmissionPhaseDecision,
        result_counts: Mapping[str, int],
        result_payload: Mapping[str, object],
    ) -> str:
        if not decision.execute:
            if decision.result_digest is None:
                raise QboAdmissionRunLedgerError("replayed_phase_digest_is_missing")
            return decision.result_digest
        order = self._validate_scope(
            context=context, run=run, phase_name=decision.phase_name
        )
        digest = phase_result_digest(
            run_id=run.id,
            package_digest=run.package_digest,
            phase_name=decision.phase_name,
            attempt=decision.attempt,
            result_counts=result_counts,
            result_payload=result_payload,
        )
        async with factory() as session:
            await self._locked_run(session, context=context, run=run)
            await self._require_started(session, run=run, decision=decision)
            existing = await session.scalar(
                select(QboAdmissionRunPhase).where(
                    QboAdmissionRunPhase.run_id == run.id,
                    QboAdmissionRunPhase.phase_name == decision.phase_name,
                    QboAdmissionRunPhase.attempt == decision.attempt,
                    QboAdmissionRunPhase.state == "COMPLETED",
                )
            )
            if existing is not None:
                self._verify_completed_event(run=run, event=existing)
                if existing.result_digest != digest:
                    raise QboAdmissionRunLedgerError(
                        "completed_phase_result_changed"
                    )
                return digest
            session.add(
                QboAdmissionRunPhase(
                    company_id=context.company.id,
                    branch_id=run.branch_id,
                    run_id=run.id,
                    phase_name=decision.phase_name,
                    phase_order=order,
                    attempt=decision.attempt,
                    state="COMPLETED",
                    result_counts=dict(result_counts),
                    result_payload=dict(result_payload),
                    result_digest=digest,
                    recorded_by_user_id=context.user.id,
                )
            )
            await session.commit()
        return digest

    async def fail_phase(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        run: AdmissionRunHandle,
        decision: AdmissionPhaseDecision,
        reason_code: str,
    ) -> None:
        if not decision.execute:
            return
        order = self._validate_scope(
            context=context, run=run, phase_name=decision.phase_name
        )
        reason_digest = _canonical_digest(
            {
                "run_id": str(run.id),
                "package_digest": run.package_digest,
                "phase_name": decision.phase_name,
                "attempt": decision.attempt,
                "reason_code": reason_code,
            }
        )
        async with factory() as session:
            await self._locked_run(session, context=context, run=run)
            await self._require_started(session, run=run, decision=decision)
            existing = await session.scalar(
                select(QboAdmissionRunPhase).where(
                    QboAdmissionRunPhase.run_id == run.id,
                    QboAdmissionRunPhase.phase_name == decision.phase_name,
                    QboAdmissionRunPhase.attempt == decision.attempt,
                    QboAdmissionRunPhase.state == "FAILED",
                )
            )
            if existing is None:
                session.add(
                    QboAdmissionRunPhase(
                        company_id=context.company.id,
                        branch_id=run.branch_id,
                        run_id=run.id,
                        phase_name=decision.phase_name,
                        phase_order=order,
                        attempt=decision.attempt,
                        state="FAILED",
                        result_counts={},
                        result_payload={},
                        reason_digest=reason_digest,
                        recorded_by_user_id=context.user.id,
                    )
                )
                await session.commit()

    async def bind_subordinate_receipt(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        run: AdmissionRunHandle,
        phase_name: str,
        receipt_digest: str,
        result_counts: Mapping[str, int],
    ) -> str:
        """Append one exact v2 subordinate receipt without re-executing it."""
        if phase_name not in NATIVE_SUBORDINATE_PHASES:
            raise QboAdmissionRunLedgerError(
                "native_migration_subordinate_phase_is_unknown"
            )
        if not _is_sha256(receipt_digest):
            raise QboAdmissionRunLedgerError("subordinate_receipt_digest_is_invalid")
        counts = dict(result_counts)
        if not counts or any(
            not isinstance(key, str)
            or not key
            or not isinstance(value, int)
            or isinstance(value, bool)
            or value < 0
            for key, value in counts.items()
        ):
            raise QboAdmissionRunLedgerError("subordinate_receipt_counts_are_invalid")
        payload: dict[str, object] = {
            "contract": "twelvehats.qbo-admission-subordinate-receipt.v2",
            "phase_graph_version": 2,
            "receipt_kind": _RECEIPT_KINDS[phase_name],
            "receipt_digest": receipt_digest,
            "receipt_scope": _receipt_scope(run),
            "receipt_status": _RECEIPT_STATES[phase_name],
        }
        decision = await self.begin_phase(
            factory,
            context=context,
            run=run,
            phase_name=phase_name,
        )
        if not decision.execute:
            if (
                decision.result_payload != payload
                or decision.result_counts != counts
                or decision.result_digest is None
            ):
                raise QboAdmissionRunLedgerError(
                    "subordinate_receipt_replay_changed"
                )
            return decision.result_digest
        return await self.complete_phase(
            factory,
            context=context,
            run=run,
            decision=decision,
            result_counts=counts,
            result_payload=payload,
        )

    async def finalize(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        run: AdmissionRunHandle,
    ) -> str:
        async with factory() as session:
            stored = await self._locked_run(session, context=context, run=run)
            completed = list(
                (
                    await session.scalars(
                        select(QboAdmissionRunPhase)
                        .where(
                            QboAdmissionRunPhase.company_id == context.company.id,
                            QboAdmissionRunPhase.run_id == run.id,
                            QboAdmissionRunPhase.state == "COMPLETED",
                        )
                        .order_by(QboAdmissionRunPhase.phase_order)
                    )
                ).all()
            )
            by_name: dict[str, QboAdmissionRunPhase] = {}
            for event in completed:
                self._verify_completed_event(run=run, event=event)
                if event.phase_name not in LEGACY_PHASES:
                    continue
                if event.phase_name in by_name:
                    raise QboAdmissionRunLedgerError(
                        "admission_phase_has_multiple_completions"
                    )
                by_name[event.phase_name] = event
            if set(by_name) != set(LEGACY_PHASES):
                raise QboAdmissionRunLedgerError("admission_run_is_not_phase_complete")
            ordered = {
                name: str(by_name[name].result_digest)
                for name in LEGACY_PHASES
            }
            receipt = completion_receipt_digest(
                run=run, completed_phase_digests=ordered
            )
            if stored.status == "COMPLETED":
                if stored.completion_receipt_digest != receipt:
                    raise QboAdmissionRunLedgerError(
                        "completion_receipt_digest_changed"
                    )
                return receipt
            stored.status = "COMPLETED"
            stored.completed_at = datetime.now(timezone.utc)
            stored.completion_receipt_digest = receipt
            await session.commit()
            return receipt

    async def finalize_native_verification(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        run: AdmissionRunHandle,
    ) -> str:
        """Derive the v2 receipt after every subordinate receipt is bound.

        This method does not mutate the legacy run row.  The v2 receipt is
        reproducibly derived from append-only phase facts on every read.
        """
        async with factory() as session:
            stored = await self._locked_run(session, context=context, run=run)
            if (
                stored.status != "COMPLETED"
                or stored.completion_receipt_digest is None
                or run.completion_receipt_digest
                != stored.completion_receipt_digest
            ):
                raise QboAdmissionRunLedgerError(
                    "legacy_disposition_run_is_not_complete"
                )
            events = list(
                (
                    await session.scalars(
                        select(QboAdmissionRunPhase)
                        .where(
                            QboAdmissionRunPhase.company_id == context.company.id,
                            QboAdmissionRunPhase.run_id == run.id,
                            QboAdmissionRunPhase.state == "COMPLETED",
                        )
                        .order_by(QboAdmissionRunPhase.phase_order)
                    )
                ).all()
            )
        for event in events:
            self._verify_completed_event(run=run, event=event)
        summary = _native_verification_summary(run=run, events=events)
        if summary["state"] != "NATIVE_MIGRATION_VERIFIED":
            raise QboAdmissionRunLedgerError(
                str(summary.get("reason") or "native_migration_run_is_not_phase_complete")
            )
        receipt = summary["receipt_digest"]
        assert isinstance(receipt, str)
        return receipt

    @staticmethod
    def _handle(run: QboAdmissionRun) -> AdmissionRunHandle:
        return AdmissionRunHandle(
            id=run.id,
            company_id=run.company_id,
            branch_id=run.branch_id,
            package_digest=run.package_digest,
            status=run.status,
            completion_receipt_digest=run.completion_receipt_digest,
        )

    @staticmethod
    def _validate_existing_run(
        existing: QboAdmissionRun,
        *,
        branch_id: UUID,
        package_digest: str,
        authority_digest: str,
        authority_digests: Mapping[str, str],
        source_run_id: str,
    ) -> None:
        if (
            existing.branch_id != branch_id
            or existing.package_digest != package_digest
            or existing.authority_digest != authority_digest
            or existing.authority_digests != dict(authority_digests)
            or existing.source_run_id != source_run_id
        ):
            raise QboAdmissionRunLedgerError(
                "source_package_authority_or_branch_changed"
            )

    @staticmethod
    def _validate_scope(
        *, context: AuthorizationContext, run: AdmissionRunHandle, phase_name: str
    ) -> int:
        if phase_name not in _PHASE_ORDER:
            raise QboAdmissionRunLedgerError("admission_phase_is_unknown")
        if (
            run.company_id != context.company.id
            or run.branch_id not in context.authorized_branch_ids
            or context.active_branch is None
            or context.active_branch.id != run.branch_id
        ):
            raise QboAdmissionRunLedgerError("admission_run_scope_changed")
        return _PHASE_ORDER[phase_name]

    @staticmethod
    async def _locked_run(
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        run: AdmissionRunHandle,
    ) -> QboAdmissionRun:
        stored = await session.scalar(
            select(QboAdmissionRun)
            .where(
                QboAdmissionRun.company_id == context.company.id,
                QboAdmissionRun.id == run.id,
                QboAdmissionRun.branch_id == run.branch_id,
                QboAdmissionRun.package_digest == run.package_digest,
            )
            .with_for_update()
        )
        if stored is None:
            raise QboAdmissionRunLedgerError("admission_run_not_found")
        return stored

    @staticmethod
    async def _require_started(
        session: AsyncSession,
        *,
        run: AdmissionRunHandle,
        decision: AdmissionPhaseDecision,
    ) -> None:
        started = await session.scalar(
            select(QboAdmissionRunPhase.id).where(
                QboAdmissionRunPhase.run_id == run.id,
                QboAdmissionRunPhase.phase_name == decision.phase_name,
                QboAdmissionRunPhase.attempt == decision.attempt,
                QboAdmissionRunPhase.state == "STARTED",
            )
        )
        if started is None:
            raise QboAdmissionRunLedgerError("admission_phase_start_is_missing")

    @staticmethod
    def _verify_completed_event(
        *, run: AdmissionRunHandle, event: QboAdmissionRunPhase
    ) -> None:
        if (
            event.phase_name not in _PHASE_ORDER
            or event.phase_order != _PHASE_ORDER[event.phase_name]
        ):
            raise QboAdmissionRunLedgerError(
                "completed_phase_order_or_identity_mismatch"
            )
        expected = phase_result_digest(
            run_id=run.id,
            package_digest=run.package_digest,
            phase_name=event.phase_name,
            attempt=event.attempt,
            result_counts=event.result_counts,
            result_payload=event.result_payload,
        )
        if event.result_digest != expected:
            raise QboAdmissionRunLedgerError(
                "completed_phase_evidence_digest_mismatch"
            )


qbo_admission_run_ledger = QboAdmissionRunLedger()

