import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.accounting.opening_source_adapter import SealedOpeningPackageAdapter
from app.qbo_source.accountant_decision_application import (
    ApprovedDecisionInput,
    DecisionApplicationRequest,
    DecisionPopulationScope,
    preview_accountant_decision_application,
)
from app.qbo_source.opening_control_package import (
    OpeningAccountMapping,
    OpeningActorAuthority,
    OpeningControlPackageBuildRequest,
    OpeningPackageError,
    SealedSubledgerEvidence,
    SealedTrialBalanceEvidence,
    SealedTrialBalanceLine,
    build_opening_control_authority,
    canonical_digest,
    verify_opening_control_authority,
)
from scripts.prepare_qbo_opening_control_package import build_package

DIGEST = "a" * 64
CUTOFF = datetime(2026, 11, 30, 23, 59, tzinfo=timezone.utc)


def _receipt(*, held: bool = False):
    scope = DecisionPopulationScope(
        company_id="all-county",
        realm_id="qbo-realm",
        source_run_id="qbo-source-run",
        package_identity="qbo-package-1",
        source_population_version="qbo-population/v8",
        source_record_count=101,
        accounting_date_cutoff="2026-11-30",
        source_manifest_digest="1" * 64,
        population_digest="2" * 64,
        accountant_register_digest="3" * 64,
    )
    values = {
        "decision_id": "AR-OPENING-1",
        "family": "accounts_receivable_control",
        "decision_version": 1,
        "register_decision_digest": "4" * 64,
        "source_evidence_digest": "5" * 64,
        "source_identities": ("ar:control",),
        "amount": Decimal("5.00"),
        "currency": "USD",
        "selected_treatment": (
            "HOLD_PENDING_ACCOUNTANT"
            if held
            else "APPROVED_OPENING_CONTROL_ADJUSTMENT"
        ),
        "treatment_evidence": (
            {}
            if held
            else {
                "debit_account_id": "native-cash",
                "credit_account_id": "native-equity",
                "opening_control_amount": "5.00",
                "accountant_offset_rationale_digest": "6" * 64,
            }
        ),
        "financial_consequence": "Approved opening control evidence only.",
        "accountant_actor_reference": None if held else "accountant:1",
        "accountant_approval_reference": None if held else "attestation:1",
        "accountant_approved_at": None if held else CUTOFF,
        "independent_approver_reference": None if held else "owner:1",
        "independent_approval_reference": None if held else "approval:1",
        "independently_approved_at": None if held else CUTOFF,
    }
    decision = ApprovedDecisionInput(**values)
    return preview_accountant_decision_application(
        DecisionApplicationRequest(scope=scope, decisions=(decision,))
    )


def _trial_balance(**updates: object) -> SealedTrialBalanceEvidence:
    value: dict[str, object] = {
        "company_id": "all-county",
        "branch_id": "all-county-main",
        "realm_id": "qbo-realm",
        "package_identity": "qbo-package-1",
        "source_version": "qbo-population/v8",
        "currency": "USD",
        "cutoff_at": CUTOFF,
        "cutoff_timezone": "America/New_York",
        "acquired_at": CUTOFF,
        "source_as_of": CUTOFF,
        "source_manifest_digest": "1" * 64,
        "population_digest": "2" * 64,
        "lines": (
            {
                "source_identity": "qbo-account:cash",
                "account_type": "Bank",
                "debit": "10.00",
                "credit": "0",
                "source_digest": "7" * 64,
            },
            {
                "source_identity": "qbo-account:equity",
                "account_type": "Equity",
                "equity_category": "retained_earnings",
                "debit": "0",
                "credit": "10.00",
                "source_digest": "8" * 64,
            },
        ),
    }
    value.update(updates)
    value["contract"] = "qbo-sealed-trial-balance/v1"
    value["lines"] = tuple(
        SealedTrialBalanceLine.model_validate(line).model_dump(mode="json")
        for line in value["lines"]
    )
    for field in ("cutoff_at", "acquired_at", "source_as_of"):
        timestamp = value[field]
        if isinstance(timestamp, datetime):
            value[field] = timestamp.isoformat().replace("+00:00", "Z")
    value["evidence_digest"] = canonical_digest(value)
    return SealedTrialBalanceEvidence.model_validate(value)


def _subledger(family: str, **updates: object) -> SealedSubledgerEvidence:
    value: dict[str, object] = {
        "family": family,
        "company_id": "all-county",
        "branch_id": "all-county-main",
        "realm_id": "qbo-realm",
        "package_identity": "qbo-package-1",
        "currency": "USD",
        "cutoff_at": CUTOFF,
        "source_manifest_digest": "1" * 64,
        "population_digest": "2" * 64,
        "control_source_identity": f"qbo-account:{family.lower()}",
        "native_control_account_id": f"native-{family.lower()}",
        "control_balance": "0",
        "control_mapping_digest": "9" * 64,
        "source_items": (),
        "native_items": (),
    }
    value.update(updates)
    value["contract"] = "qbo-sealed-opening-subledger/v1"
    timestamp = value["cutoff_at"]
    if isinstance(timestamp, datetime):
        value["cutoff_at"] = timestamp.isoformat().replace("+00:00", "Z")
    value["source_items"] = tuple(
        item.model_dump(mode="json") if hasattr(item, "model_dump") else item
        for item in value["source_items"]
    )
    value["native_items"] = tuple(
        item.model_dump(mode="json") if hasattr(item, "model_dump") else item
        for item in value["native_items"]
    )
    value["evidence_digest"] = canonical_digest(value)
    return SealedSubledgerEvidence.model_validate(value)


def _request(*, held: bool = False) -> OpeningControlPackageBuildRequest:
    return OpeningControlPackageBuildRequest(
        decision_receipt=_receipt(held=held),
        trial_balance=_trial_balance(),
        ar=_subledger("AR"),
        ap=_subledger("AP"),
        account_mappings=(
            OpeningAccountMapping(
                source_identity="qbo-account:cash",
                native_account_id="native-cash",
                account_type="Bank",
                mapping_evidence_digest="b" * 64,
            ),
            OpeningAccountMapping(
                source_identity="qbo-account:equity",
                native_account_id="native-equity",
                account_type="Equity",
                mapping_evidence_digest="c" * 64,
            ),
        ),
        actors=OpeningActorAuthority(
            preparer_reference="operator:preparer",
            approver_reference="operator:approver",
            poster_reference="operator:poster",
            authority_evidence_digest="d" * 64,
        ),
    )


def test_builds_exact_non_posting_adapter_contract_with_separate_authority() -> None:
    first = build_opening_control_authority(_request())
    second = build_opening_control_authority(_request())

    assert first == second
    verify_opening_control_authority(first)
    assert first["journal_created"] is False
    assert first["accounting_posted"] is False
    assert first["external_mutation"] is False
    assert first["authority_state"] == (
        "SEPARATE_RUNTIME_APPROVAL_AND_POSTING_REQUIRED"
    )
    assert len(first["account_mappings"]) == 2
    payload = first["opening_control_request"]
    assert payload["trial_balance"][0]["source_identity"] == "native-cash"
    assert Decimal(payload["trial_balance"][0]["debit"]) == Decimal("10.00")
    assert len(payload["trial_balance"]) == 4
    assert sum(
        Decimal(line["debit"]) for line in payload["trial_balance"]
    ) == Decimal("15.00")
    assert sum(
        Decimal(line["credit"]) for line in payload["trial_balance"]
    ) == Decimal("15.00")


def test_held_decision_is_disclosed_and_never_becomes_a_proposal() -> None:
    document = build_opening_control_authority(_request(held=True))

    assert document["approved_decision_proposals"] == []
    assert document["unresolved_holds"][0]["decision_id"] == "AR-OPENING-1"
    assert "ACCOUNTANT_TREATMENT_NOT_SELECTED" in (
        document["unresolved_holds"][0]["blockers"]
    )


def test_conflicting_mapping_or_tampered_authority_fails_closed() -> None:
    request = _request()
    bad = request.model_copy(
        update={"account_mappings": request.account_mappings[:1]}
    )
    with pytest.raises(OpeningPackageError, match="one exact mapping"):
        build_opening_control_authority(bad)

    document = build_opening_control_authority(request)
    document["currency"] = "EUR"
    with pytest.raises(OpeningPackageError, match="digest mismatch"):
        verify_opening_control_authority(document)


def test_unbalanced_or_incomplete_sealed_evidence_is_rejected() -> None:
    lines = list(_trial_balance().model_dump(mode="json")["lines"])
    lines[0]["debit"] = "11.00"
    with pytest.raises(ValueError, match="must balance"):
        _trial_balance(lines=tuple(lines))

    with pytest.raises(ValueError, match="does not tie"):
        _subledger("AR", control_balance="1.00")


def test_protected_host_write_is_owner_only_idempotent_and_adapter_compatible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _request()
    input_path = tmp_path / "opening-request.json"
    input_path.write_text(
        json.dumps(request.model_dump(mode="json")), encoding="utf-8"
    )
    packet = SimpleNamespace(
        manifest={"run_id": "qbo-package-1"},
        bounded_manifest={"realm_id": "qbo-realm"},
        manifest_sha256="1" * 64,
    )
    monkeypatch.setattr(
        "scripts.prepare_qbo_opening_control_package.latest_bounded_evidence",
        lambda root: packet,
    )
    first = build_package(input_path, tmp_path)
    second = build_package(input_path, tmp_path)
    assert first == second
    output = tmp_path / "controls" / "opening-qbo-package-1.json"
    assert output.stat().st_mode & 0o777 == 0o600

    monkeypatch.setattr(
        "app.accounting.opening_source_adapter.latest_bounded_evidence",
        lambda root: packet,
    )
    resolved = SealedOpeningPackageAdapter(tmp_path).resolve("qbo-package-1")
    assert resolved.package_identity == "qbo-package-1"
    assert resolved.trial_balance[0].source_identity == "native-cash"


def test_protected_host_refuses_conflicting_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _request()
    input_path = tmp_path / "opening-request.json"
    input_path.write_text(json.dumps(request.model_dump(mode="json")))
    packet = SimpleNamespace(
        manifest={"run_id": "qbo-package-1"},
        bounded_manifest={"realm_id": "qbo-realm"},
        manifest_sha256="1" * 64,
    )
    monkeypatch.setattr(
        "scripts.prepare_qbo_opening_control_package.latest_bounded_evidence",
        lambda root: packet,
    )
    controls = tmp_path / "controls"
    controls.mkdir(mode=0o700)
    (controls / "opening-qbo-package-1.json").write_text("{}\n")
    with pytest.raises(ValueError, match="conflicts"):
        build_package(input_path, tmp_path)


def test_authenticated_opening_requires_exact_company_and_branch(tmp_path, monkeypatch):
    from uuid import uuid4

    from app.accounting.errors import AccountingNotFound, AccountingValidation

    company, branch = uuid4(), uuid4()
    document = build_opening_control_authority(_request())
    document.update(company_id=str(company), branch_id=str(branch))
    document.pop("authority_digest")
    document["authority_digest"] = canonical_digest(document)
    packet = SimpleNamespace(
        manifest={"run_id": "qbo-package-1"},
        bounded_manifest={"realm_id": "qbo-realm"},
        manifest_sha256="1" * 64,
    )
    monkeypatch.setattr(
        "app.accounting.opening_source_adapter.latest_bounded_evidence",
        lambda root: packet,
    )
    (tmp_path / "controls").mkdir()
    path = tmp_path / "controls" / "opening-qbo-package-1.json"
    path.write_text(json.dumps(document))
    adapter = SealedOpeningPackageAdapter(tmp_path)
    context = SimpleNamespace(
        company=SimpleNamespace(id=company),
        authorized_branches=(SimpleNamespace(id=branch, company_id=company),),
        membership=SimpleNamespace(has_all_branch_access=False),
    )
    resolved = adapter.resolve("qbo-package-1", context=context)
    assert resolved.custody.authority_digest == document["authority_digest"]
    assert resolved.custody.company_id == company
    assert resolved.custody.branch_id == branch
    context.company.id = uuid4()
    with pytest.raises(AccountingNotFound):
        adapter.resolve("qbo-package-1", context=context)
    context.company.id = company
    context.authorized_branches = ()
    with pytest.raises(AccountingNotFound):
        adapter.resolve("qbo-package-1", context=context)
    document.pop("contract")
    path.write_text(json.dumps(document))
    with pytest.raises(AccountingValidation, match="versioned"):
        adapter.resolve("qbo-package-1", context=context)
