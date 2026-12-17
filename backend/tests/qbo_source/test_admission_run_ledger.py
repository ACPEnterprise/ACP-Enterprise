from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.qbo_source import router
from app.qbo_source.admission_run_ledger import (
    LEGACY_PHASES,
    NATIVE_SUBORDINATE_PHASES,
    NATIVE_VERIFICATION_PHASES,
    PHASES,
    AdmissionPhaseDecision,
    AdmissionRunHandle,
    QboAdmissionRunLedger,
    QboAdmissionRunLedgerError,
    _native_verification_summary,
    completion_receipt_digest,
    native_verification_receipt_digest,
    package_identity,
    phase_result_digest,
)


def _run() -> AdmissionRunHandle:
    return AdmissionRunHandle(
        id=uuid4(),
        company_id=uuid4(),
        branch_id=uuid4(),
        package_digest="a" * 64,
        status="RUNNING",
        completion_receipt_digest=None,
    )


def _completed_run() -> AdmissionRunHandle:
    run = _run()
    return AdmissionRunHandle(
        id=run.id,
        company_id=run.company_id,
        branch_id=run.branch_id,
        package_digest=run.package_digest,
        status="COMPLETED",
        completion_receipt_digest="f" * 64,
    )


def _completed_event(
    run: AdmissionRunHandle, phase_name: str, phase_order: int
) -> SimpleNamespace:
    counts = {"processed": 1}
    if phase_name in NATIVE_SUBORDINATE_PHASES:
        receipt_states = {
            **{name: "EVIDENCE_BOUND" for name in NATIVE_SUBORDINATE_PHASES[:9]},
            "transaction_family_readiness": "COMPLETE",
            "native_application_plan": "REVIEWED",
            "native_application_execution": "COMPLETED",
            "authenticated_native_readback": "PINNED_AUTHENTICATED",
            "post_admission_verification": "NATIVE_MIGRATION_VERIFIED",
        }
        receipt_kinds = {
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
        payload: dict[str, object] = {
            "contract": "twelvehats.qbo-admission-subordinate-receipt.v2",
            "phase_graph_version": 2,
            "receipt_kind": receipt_kinds[phase_name],
            "receipt_digest": f"{phase_order + 30:064x}",
            "receipt_scope": {
                "company_id": str(run.company_id),
                "branch_id": str(run.branch_id),
                "package_digest": run.package_digest,
                "admission_completion_receipt_digest": (
                    run.completion_receipt_digest
                ),
            },
            "receipt_status": receipt_states[phase_name],
        }
    else:
        payload = {"processed": 1}
    digest = phase_result_digest(
        run_id=run.id,
        package_digest=run.package_digest,
        phase_name=phase_name,
        attempt=1,
        result_counts=counts,
        result_payload=payload,
    )
    return SimpleNamespace(
        phase_name=phase_name,
        phase_order=phase_order,
        attempt=1,
        state="COMPLETED",
        result_counts=counts,
        result_payload=payload,
        result_digest=digest,
    )


def test_package_identity_binds_company_branch_and_every_authority_digest() -> None:
    company_id = uuid4()
    branch_id = uuid4()
    authority = {
        "source_manifest_sha256": "1" * 64,
        "package_receipt_sha256": "2" * 64,
    }

    package, authority_digest = package_identity(
        company_id=company_id, branch_id=branch_id, authority_digests=authority
    )
    same, same_authority = package_identity(
        company_id=company_id,
        branch_id=branch_id,
        authority_digests=dict(reversed(tuple(authority.items()))),
    )
    other_branch, _ = package_identity(
        company_id=company_id,
        branch_id=uuid4(),
        authority_digests=authority,
    )
    changed, changed_authority = package_identity(
        company_id=company_id,
        branch_id=branch_id,
        authority_digests={**authority, "package_receipt_sha256": "3" * 64},
    )

    assert package == same
    assert authority_digest == same_authority
    assert package != other_branch
    assert package != changed
    assert authority_digest != changed_authority


def test_existing_source_manifest_rejects_changed_branch_or_authority() -> None:
    branch_id = uuid4()
    authority = {"source_manifest_sha256": "1" * 64}
    existing = SimpleNamespace(
        branch_id=branch_id,
        package_digest="2" * 64,
        authority_digest="3" * 64,
        authority_digests=authority,
        source_run_id="run-1",
    )
    QboAdmissionRunLedger._validate_existing_run(
        existing,  # type: ignore[arg-type]
        branch_id=branch_id,
        package_digest="2" * 64,
        authority_digest="3" * 64,
        authority_digests=authority,
        source_run_id="run-1",
    )
    with pytest.raises(QboAdmissionRunLedgerError, match="authority_or_branch_changed"):
        QboAdmissionRunLedger._validate_existing_run(
            existing,  # type: ignore[arg-type]
            branch_id=uuid4(),
            package_digest="2" * 64,
            authority_digest="3" * 64,
            authority_digests=authority,
            source_run_id="run-1",
        )
    with pytest.raises(QboAdmissionRunLedgerError, match="authority_or_branch_changed"):
        QboAdmissionRunLedger._validate_existing_run(
            existing,  # type: ignore[arg-type]
            branch_id=branch_id,
            package_digest="4" * 64,
            authority_digest="3" * 64,
            authority_digests=authority,
            source_run_id="run-1",
        )


def test_completion_receipt_requires_all_ordered_phases_and_discloses_commits() -> None:
    run = _run()
    digests = {name: f"{index:064x}" for index, name in enumerate(PHASES, start=1)}

    receipt = completion_receipt_digest(
        run=run, completed_phase_digests=digests
    )

    assert len(receipt) == 64
    with pytest.raises(QboAdmissionRunLedgerError, match="not_phase_complete"):
        completion_receipt_digest(
            run=run, completed_phase_digests=dict(tuple(digests.items())[:-1])
        )
    with pytest.raises(QboAdmissionRunLedgerError, match="not_phase_complete"):
        completion_receipt_digest(
            run=run,
            completed_phase_digests=dict(reversed(tuple(digests.items()))),
        )


def test_legacy_completion_can_never_produce_native_verification_receipt() -> None:
    run = _completed_run()
    legacy = {
        name: f"{index:064x}" for index, name in enumerate(LEGACY_PHASES, start=1)
    }
    with pytest.raises(QboAdmissionRunLedgerError, match="not_phase_complete"):
        native_verification_receipt_digest(
            run=run,
            completed_phase_digests=legacy,
            subordinate_receipt_digests={},
        )


def test_native_verification_receipt_binds_every_ordered_subordinate_receipt() -> None:
    run = _completed_run()
    phases = {
        name: f"{index:064x}"
        for index, name in enumerate(NATIVE_VERIFICATION_PHASES, start=1)
    }
    subordinate = {
        name: f"{index + 30:064x}"
        for index, name in enumerate(NATIVE_SUBORDINATE_PHASES, start=1)
    }
    receipt = native_verification_receipt_digest(
        run=run,
        completed_phase_digests=phases,
        subordinate_receipt_digests=subordinate,
    )
    assert len(receipt) == 64
    with pytest.raises(QboAdmissionRunLedgerError, match="subordinate_receipts"):
        native_verification_receipt_digest(
            run=run,
            completed_phase_digests=phases,
            subordinate_receipt_digests=dict(tuple(subordinate.items())[:-1]),
        )
    with pytest.raises(QboAdmissionRunLedgerError, match="subordinate_receipts"):
        native_verification_receipt_digest(
            run=run,
            completed_phase_digests=phases,
            subordinate_receipt_digests=dict(reversed(tuple(subordinate.items()))),
        )


def test_native_summary_requires_every_phase_and_rejects_tampered_evidence() -> None:
    run = _completed_run()
    events = [
        _completed_event(run, name, order)
        for order, name in enumerate(NATIVE_VERIFICATION_PHASES, start=1)
    ]
    verified = _native_verification_summary(run=run, events=events)
    assert verified["state"] == "NATIVE_MIGRATION_VERIFIED"
    assert isinstance(verified["receipt_digest"], str)

    missing = _native_verification_summary(run=run, events=events[:-1])
    assert missing["state"] == "REVIEW_REQUIRED"
    assert missing["missing_phases"] == ["post_admission_verification"]

    events[8].result_digest = "0" * 64
    tampered = _native_verification_summary(run=run, events=events)
    assert tampered == {
        "phase_graph_version": 2,
        "state": "REVIEW_REQUIRED",
        "receipt_digest": None,
        "reason": "completed_phase_evidence_digest_mismatch",
    }

    events = [
        _completed_event(run, name, order)
        for order, name in enumerate(NATIVE_VERIFICATION_PHASES, start=1)
    ]
    events[-1].phase_order = 20
    wrong_order = _native_verification_summary(run=run, events=events)
    assert wrong_order["state"] == "REVIEW_REQUIRED"
    assert wrong_order["reason"] == "admission_phase_order_or_identity_mismatch"


class _SubordinateBindingLedger(QboAdmissionRunLedger):
    def __init__(self, decision: AdmissionPhaseDecision) -> None:
        self.decision = decision
        self.completed: tuple[dict[str, int], dict[str, object]] | None = None

    async def begin_phase(self, *_args, **_kwargs) -> AdmissionPhaseDecision:
        return self.decision

    async def complete_phase(self, *_args, **kwargs) -> str:
        self.completed = (kwargs["result_counts"], kwargs["result_payload"])
        return "e" * 64


@pytest.mark.asyncio
async def test_subordinate_binding_is_exact_scoped_and_replay_safe() -> None:
    run = _completed_run()
    ledger = _SubordinateBindingLedger(
        AdmissionPhaseDecision(
            "historical_invoice_evidence", 1, True, None, None
        )
    )
    result = await ledger.bind_subordinate_receipt(
        object(),  # type: ignore[arg-type]
        context=SimpleNamespace(),  # type: ignore[arg-type]
        run=run,
        phase_name="historical_invoice_evidence",
        receipt_digest="1" * 64,
        result_counts={"admitted": 3, "held": 1},
    )
    assert result == "e" * 64
    assert ledger.completed is not None
    counts, payload = ledger.completed
    assert counts == {"admitted": 3, "held": 1}
    assert payload["receipt_status"] == "EVIDENCE_BOUND"
    assert payload["receipt_scope"] == {
        "company_id": str(run.company_id),
        "branch_id": str(run.branch_id),
        "package_digest": run.package_digest,
        "admission_completion_receipt_digest": run.completion_receipt_digest,
    }

    replay = _SubordinateBindingLedger(
        AdmissionPhaseDecision(
            "historical_invoice_evidence",
            1,
            False,
            payload,
            "e" * 64,
            {"admitted": 2, "held": 2},
        )
    )
    with pytest.raises(QboAdmissionRunLedgerError, match="replay_changed"):
        await replay.bind_subordinate_receipt(
            object(),  # type: ignore[arg-type]
            context=SimpleNamespace(),  # type: ignore[arg-type]
            run=run,
            phase_name="historical_invoice_evidence",
            receipt_digest="1" * 64,
            result_counts={"admitted": 3, "held": 1},
        )


def test_phase_digest_binds_attempt_counts_payload_and_package() -> None:
    run = _run()
    baseline = phase_result_digest(
        run_id=run.id,
        package_digest=run.package_digest,
        phase_name="chart_admission",
        attempt=1,
        result_counts={"processed": 131},
        result_payload={"authorized": True, "processed": 131},
    )
    changed = phase_result_digest(
        run_id=run.id,
        package_digest=run.package_digest,
        phase_name="chart_admission",
        attempt=2,
        result_counts={"processed": 131},
        result_payload={"authorized": True, "processed": 131},
    )
    assert baseline != changed


class _FakeLedger:
    def __init__(self, decision: AdmissionPhaseDecision) -> None:
        self.decision = decision
        self.completed: list[tuple[dict[str, int], dict[str, object]]] = []
        self.failed: list[str] = []

    async def begin_phase(self, *_args, **_kwargs) -> AdmissionPhaseDecision:
        return self.decision

    async def complete_phase(self, *_args, **kwargs) -> str:
        self.completed.append((kwargs["result_counts"], kwargs["result_payload"]))
        return "e" * 64

    async def fail_phase(self, *_args, **kwargs) -> None:
        self.failed.append(kwargs["reason_code"])


@pytest.mark.asyncio
async def test_router_phase_replay_does_not_repeat_independent_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run()
    ledger = _FakeLedger(
        AdmissionPhaseDecision(
            "chart_admission",
            1,
            False,
            {"processed": 131, "replayed": 131},
            "d" * 64,
        )
    )
    monkeypatch.setattr(router, "qbo_admission_run_ledger", ledger)
    called = False

    async def operation() -> object:
        nonlocal called
        called = True
        return object()

    payload = await router._execute_admission_phase(
        factory=object(),  # type: ignore[arg-type]
        authorization=SimpleNamespace(),  # type: ignore[arg-type]
        run=run,
        phase_name="chart_admission",
        operation=operation,
        encode=lambda _value: {"processed": 0},
    )

    assert payload == {"processed": 131, "replayed": 131}
    assert not called
    assert ledger.completed == []


@pytest.mark.asyncio
async def test_router_phase_checkpoints_success_and_records_failure_digest_basis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run()
    decision = AdmissionPhaseDecision("chart_admission", 2, True, None, None)
    ledger = _FakeLedger(decision)
    monkeypatch.setattr(router, "qbo_admission_run_ledger", ledger)

    async def success() -> object:
        return SimpleNamespace(processed=131)

    payload = await router._execute_admission_phase(
        factory=object(),  # type: ignore[arg-type]
        authorization=SimpleNamespace(),  # type: ignore[arg-type]
        run=run,
        phase_name="chart_admission",
        operation=success,
        encode=lambda value: {"processed": value.processed, "authorized": True},
    )
    assert payload == {"processed": 131, "authorized": True}
    assert ledger.completed == [
        ({"processed": 131}, {"processed": 131, "authorized": True})
    ]

    async def failure() -> object:
        raise RuntimeError("protected detail must not be persisted")

    with pytest.raises(RuntimeError):
        await router._execute_admission_phase(
            factory=object(),  # type: ignore[arg-type]
            authorization=SimpleNamespace(),  # type: ignore[arg-type]
            run=run,
            phase_name="chart_admission",
            operation=failure,
            encode=lambda _value: {},
        )
    assert ledger.failed == ["RuntimeError"]

