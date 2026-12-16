import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from app.qbo_source.accountant_decision_application import (
    ApprovedDecisionInput,
    DecisionApplicationRequest,
    DecisionPopulationScope,
    preview_accountant_decision_application,
    verify_decision_application_receipt,
)
from scripts.prepare_qbo_accountant_decision_application import build_receipt

DIGEST = "a" * 64


def scope() -> DecisionPopulationScope:
    return DecisionPopulationScope(
        company_id="all-county",
        realm_id="qbo-realm",
        source_run_id="qbo-acquisition-2026-12-01",
        package_identity="qbo-accounting-admission-20-748",
        source_population_version="qbo-population/v7",
        source_record_count=20_748,
        accounting_date_cutoff="2026-11-30",
        source_manifest_digest="1" * 64,
        population_digest="2" * 64,
        accountant_register_digest="3" * 64,
    )


def payment_decision(
    decision_id: str = "QBO-PAYMENT-101",
    source_identity: str = "payment:101",
    **updates: object,
) -> ApprovedDecisionInput:
    values: dict[str, object] = {
        "decision_id": decision_id,
        "family": "payment",
        "decision_version": 2,
        "register_decision_digest": "4" * 64,
        "source_evidence_digest": "5" * 64,
        "source_identities": (source_identity,),
        "amount": Decimal("125.40"),
        "currency": "USD",
        "selected_treatment": "APPLY_TO_VERIFIED_EXISTING_INVOICE",
        "treatment_evidence": {
            "native_invoice_id": "native-invoice-8",
            "provider_invoice_id": "qbo-invoice-8",
            "application_evidence_digest": "6" * 64,
            "application_amount": "125.40",
        },
        "financial_consequence": (
            "Reduces the exact invoice open balance and unapplied receipts; cash is unchanged."
        ),
        "accountant_actor_reference": "accountant:external-1",
        "accountant_approval_reference": "attestation:accountant:2026-12-16",
        "accountant_approved_at": datetime(2026, 12, 16, 14, tzinfo=timezone.utc),
        "independent_approver_reference": "finance:owner-1",
        "independent_approval_reference": "approval:finance:2026-12-16",
        "independently_approved_at": datetime(2026, 12, 16, 15, tzinfo=timezone.utc),
    }
    values.update(updates)
    return ApprovedDecisionInput(**values)


def test_approved_payment_decision_produces_non_posting_proposal() -> None:
    receipt = preview_accountant_decision_application(
        DecisionApplicationRequest(scope=scope(), decisions=(payment_decision(),))
    )

    assert receipt.state == "READY_FOR_ISOLATED_ADMISSION"
    assert receipt.ready_count == 1
    item = receipt.items[0]
    assert item.disposition == "READY_FOR_ISOLATED_ADMISSION"
    assert item.proposal is not None
    assert item.proposal["accounting_posted"] is False
    assert item.proposal["journal_created"] is False
    assert item.proposal["migration_complete"] is False
    assert receipt.external_mutation is False
    verify_decision_application_receipt(receipt)


def test_opening_control_adjustment_binds_exact_accounts_and_amount() -> None:
    decision = ApprovedDecisionInput(
        **{
            **payment_decision().model_dump(),
            "decision_id": "QBO-AR-BRIDGE-2026-11-19",
            "family": "accounts_receivable_control",
            "source_identities": ("ar-control:2026-11-30",),
            "amount": Decimal("100801.91"),
            "selected_treatment": "APPROVED_OPENING_CONTROL_ADJUSTMENT",
            "treatment_evidence": {
                "debit_account_id": "native-ar-control",
                "credit_account_id": "accountant-approved-offset",
                "opening_control_amount": "100801.91",
                "accountant_offset_rationale_digest": "7" * 64,
            },
        }
    )

    receipt = preview_accountant_decision_application(
        DecisionApplicationRequest(scope=scope(), decisions=(decision,))
    )

    assert receipt.ready_count == 1
    assert receipt.items[0].proposal is not None
    assert receipt.items[0].proposal["next_authority"] == (
        "SEPARATE_ISOLATED_OPENING_CONTROL_ADMISSION"
    )


def test_missing_approval_or_evidence_is_held_without_blocking_valid_record() -> None:
    held = payment_decision(
        decision_id="QBO-PAYMENT-HELD",
        source_identity="payment:held",
        accountant_approval_reference=None,
        treatment_evidence={},
    )
    ready = payment_decision(
        decision_id="QBO-PAYMENT-READY", source_identity="payment:ready"
    )

    receipt = preview_accountant_decision_application(
        DecisionApplicationRequest(scope=scope(), decisions=(held, ready))
    )

    assert receipt.state == "READY_WITH_INDEPENDENT_HOLDS"
    assert (receipt.ready_count, receipt.held_count) == (1, 1)
    by_id = {item.decision_id: item for item in receipt.items}
    assert by_id["QBO-PAYMENT-READY"].disposition == "READY_FOR_ISOLATED_ADMISSION"
    assert by_id["QBO-PAYMENT-HELD"].disposition == "HELD"
    assert "APPROVAL_EVIDENCE_INCOMPLETE" in by_id["QBO-PAYMENT-HELD"].blockers
    assert by_id["QBO-PAYMENT-HELD"].proposal is None


def test_duplicate_decisions_and_source_ownership_conflicts_are_held() -> None:
    first = payment_decision(decision_id="DUPLICATE", source_identity="payment:shared")
    second = payment_decision(decision_id="DUPLICATE", source_identity="payment:other")
    third = payment_decision(decision_id="UNIQUE", source_identity="payment:shared")

    receipt = preview_accountant_decision_application(
        DecisionApplicationRequest(scope=scope(), decisions=(first, second, third))
    )

    assert receipt.ready_count == 0
    assert receipt.held_count == 3
    assert any(
        "CONFLICTING_DECISION_IDENTITY" in item.blockers for item in receipt.items
    )
    assert any(
        "SOURCE_IDENTITY_ASSIGNED_TO_MULTIPLE_DECISIONS" in item.blockers
        for item in receipt.items
    )


def test_unsupported_treatment_and_receipt_tampering_fail_closed() -> None:
    unsupported = payment_decision(
        selected_treatment="WRITE_OFF_TO_REVENUE",
        treatment_evidence={"offset_account": "revenue"},
    )
    receipt = preview_accountant_decision_application(
        DecisionApplicationRequest(scope=scope(), decisions=(unsupported,))
    )

    assert receipt.items[0].disposition == "HELD"
    assert "UNSUPPORTED_TREATMENT" in receipt.items[0].blockers
    with pytest.raises(
        ValueError, match="accountant_decision_application_receipt_digest_mismatch"
    ):
        verify_decision_application_receipt(
            receipt.model_copy(update={"receipt_digest": DIGEST})
        )


def test_protected_host_receipt_is_owner_only_and_idempotent(tmp_path) -> None:
    input_path = tmp_path / "approved-decisions.json"
    output_dir = tmp_path / "receipt"
    output_dir.mkdir(mode=0o700)
    output_path = output_dir / "decision-application-receipt.json"
    request = DecisionApplicationRequest(
        scope=scope(), decisions=(payment_decision(),)
    )
    input_path.write_text(
        json.dumps(request.model_dump(mode="json")), encoding="utf-8"
    )

    first = build_receipt(input_path, output_path)
    second = build_receipt(input_path, output_path)

    assert first == second
    assert output_path.stat().st_mode & 0o777 == 0o600
    assert first["journal_creation_authority"] == "none"


def test_protected_host_receipt_refuses_conflicting_output(tmp_path) -> None:
    input_path = tmp_path / "approved-decisions.json"
    output_dir = tmp_path / "receipt"
    output_dir.mkdir(mode=0o700)
    output_path = output_dir / "decision-application-receipt.json"
    request = DecisionApplicationRequest(
        scope=scope(), decisions=(payment_decision(),)
    )
    input_path.write_text(
        json.dumps(request.model_dump(mode="json")), encoding="utf-8"
    )
    output_path.write_text("{}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="receipt conflicts"):
        build_receipt(input_path, output_path)
