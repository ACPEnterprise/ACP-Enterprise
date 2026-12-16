from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.qbo_source import router
from app.qbo_source.admission_run_ledger import (
    PHASES,
    AdmissionPhaseDecision,
    AdmissionRunHandle,
    QboAdmissionRunLedger,
    QboAdmissionRunLedgerError,
    completion_receipt_digest,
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

