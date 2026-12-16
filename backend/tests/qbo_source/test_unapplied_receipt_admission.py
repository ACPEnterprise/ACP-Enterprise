from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.qbo_source.accounting_admission_package import build_family_admission_plan
from app.qbo_source.admission_authority import QboAdmissionAuthority, QboFamilyAuthority
from app.qbo_source.application_models import QboUnappliedReceiptDecision
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity
from app.qbo_source.unapplied_receipt_admission import (
    QboUnappliedReceiptAdmissionError,
    decision_binding_digest,
    qbo_unapplied_receipt_admission_service,
    receipt_evidence_digest,
    unapplied_receipt_draft,
)
from app.scheduling import models as scheduling_models  # noqa: F401


def test_unapplied_receipt_tables_are_created_with_forced_tenant_rls() -> None:
    migration = (
        Path(__file__).parents[2]
        / "alembic"
        / "versions"
        / "q7c9e1g3i5k7_govern_qbo_unapplied_receipts.py"
    ).read_text(encoding="utf-8")
    assert 'ENABLE ROW LEVEL SECURITY' in migration
    assert 'FORCE ROW LEVEL SECURITY' in migration
    assert 'CREATE POLICY "acp_tenant_isolation"' in migration
    assert "company_id = acp_rls_company_id()" in migration
    assert "acp_rls_branch_allowed(branch_id)" in migration

SNAPSHOT = SnapshotIdentity(
    snapshot_id="all-county-payments-2026-11-19",
    realm_id="all-county-realm",
    environment="production",
    accounting_date_cutoff=date(2026, 11, 19),
    cutoff_timezone="America/New_York",
    started_at=datetime(2026, 11, 19, 20, tzinfo=timezone.utc),
    api_minor_version=75,
)


def payment(**overrides: object) -> QboSourceEnvelope:
    payload: dict[str, object] = {
        "Id": "provider-payment-1",
        "SyncToken": "3",
        "TxnDate": "2026-11-01",
        "CustomerRef": {"value": "provider-customer-1"},
        "DepositToAccountRef": {"value": "provider-bank-2"},
        "CurrencyRef": {"value": "USD"},
        "TotalAmt": "125.50",
        "UnappliedAmt": "125.50",
        "Line": [],
    }
    payload.update(overrides)
    return QboSourceEnvelope.from_native(
        snapshot=SNAPSHOT,
        native_entity_type="payment",
        native_id="provider-payment-1",
        payload=payload,
        sync_token="3",
        currency="USD",
        acquired_at=datetime(2026, 11, 19, 21, tzinfo=timezone.utc),
    )


def authority() -> QboAdmissionAuthority:
    return QboAdmissionAuthority(
        source_manifest_sha256="a" * 64,
        bounded_snapshot_sha256="b" * 64,
        admission_plan_sha256="c" * 64,
        admission_plan_digest="d" * 64,
        family_plan_digest="e" * 64,
        accountant_register_sha256="f" * 64,
        accountant_register_digest="1" * 64,
        reconciliation_register_sha256="2" * 64,
        archive_controls_sha256="3" * 64,
        population_reconciliation_sha256="4" * 64,
        archive_custody_manifest_sha256="5" * 64,
        package_receipt_sha256="6" * 64,
        source_record_count=1,
        family_authorities=(),
        chart_currency="USD",
        accounting_basis="accrual",
    )


def test_family_plan_authorizes_only_governed_unapplied_receipt_evidence() -> None:
    plan = build_family_admission_plan((("a" * 64, payment()),))
    family = plan["families"][0]
    assert family["disposition"] == "ADMIT_GOVERNED_UNAPPLIED_RECEIPT_EVIDENCE"
    assert "duplicate-exclusion" in family["integrity_rule"]
    assert "no invoice, AR, GL, cash, bank" in family["integrity_rule"]


@pytest.mark.asyncio
async def test_old_payment_plan_remains_no_create() -> None:
    old = replace(
        authority(),
        family_authorities=(
            QboFamilyAuthority(
                family="payment",
                source_count=1,
                disposition="HOLD_PENDING_NATIVE_TRANSACTION_CONTRACT",
                integrity_rule="legacy plans never authorize receipt creation",
            ),
        ),
    )
    result = await qbo_unapplied_receipt_admission_service.admit(
        None,  # type: ignore[arg-type]
        context=SimpleNamespace(),  # type: ignore[arg-type]
        authority=old,
        envelopes=(("a" * 64, payment()),),
    )
    assert result.authorized is False
    assert (result.created, result.replayed, result.held) == (0, 0, 1)


def test_complete_unapplied_payment_preserves_source_economics_only() -> None:
    draft = unapplied_receipt_draft(
        payment(), cutoff=date(2026, 11, 19), currency="USD"
    )
    assert draft.provider_id == "provider-payment-1"
    assert draft.provider_version == "3"
    assert draft.source_customer_id == "provider-customer-1"
    assert draft.amount == Decimal("125.50")
    assert draft.deposit_account_reference == "provider-bank-2"
    assert not hasattr(draft, "invoice_id")
    assert not hasattr(draft, "journal_id")
    assert not hasattr(draft, "bank_transaction_id")


@pytest.mark.parametrize(
    ("overrides", "reason"),
    (
        ({"UnappliedAmt": "100.00"}, "not_fully_unapplied"),
        ({"TotalAmt": "0.00", "UnappliedAmt": "0.00"}, "not_fully_unapplied"),
        ({"CustomerRef": {}}, "not_fully_unapplied"),
        ({"TxnDate": "2026-12-01"}, "not_fully_unapplied"),
        ({"Id": "conflict"}, "provider_identity_conflicts"),
        (
            {"TotalAmt": "125.501", "UnappliedAmt": "125.501"},
            "payment_total_is_invalid",
        ),
        (
            {
                "TotalAmt": "10000000000000000.00",
                "UnappliedAmt": "10000000000000000.00",
            },
            "payment_total_is_invalid",
        ),
        ({"LinkedTxn": [{"TxnId": "invoice-1"}]}, "invoice_applications"),
        ({"Line": [{"LinkedTxn": [{"TxnId": "invoice-1"}]}]}, "invoice_applications"),
    ),
)
def test_partial_linked_or_incomplete_payment_holds(
    overrides: dict[str, object], reason: str
) -> None:
    with pytest.raises(QboUnappliedReceiptAdmissionError, match=reason):
        unapplied_receipt_draft(
            payment(**overrides), cutoff=date(2026, 11, 19), currency="USD"
        )


def test_decision_and_receipt_digests_bind_duplicate_evidence_and_source_revision() -> (
    None
):
    now = datetime(2026, 11, 20, tzinfo=timezone.utc)
    decision = QboUnappliedReceiptDecision(
        id=uuid4(),
        company_id=uuid4(),
        branch_id=uuid4(),
        realm_id="all-county-realm",
        provider_record_id="provider-payment-1",
        provider_version="3",
        source_digest=payment().raw_sha256,
        customer_source_identity_id=uuid4(),
        customer_id=uuid4(),
        transaction_date=datetime(2026, 11, 1, tzinfo=timezone.utc),
        currency="USD",
        amount=Decimal("125.50"),
        treatment="RETAIN_AS_UNAPPLIED_CUSTOMER_RECEIPT",
        duplicate_disposition="PROVEN_UNIQUE",
        accountant_register_digest="1" * 64,
        duplicate_register_digest="1" * 64,
        hcp_evidence_digest="2" * 64,
        manual_evidence_digest="3" * 64,
        processor_evidence_digest="4" * 64,
        unapplied_control_digest="5" * 64,
        decision_digest="0" * 64,
        approved_by_user_id=uuid4(),
        approved_at=now,
        independently_approved_by_user_id=uuid4(),
        independently_approved_at=now,
    )
    decision.decision_digest = decision_binding_digest(decision)
    draft = unapplied_receipt_draft(
        payment(), cutoff=date(2026, 11, 19), currency="USD"
    )
    first = receipt_evidence_digest(
        draft=draft,
        realm_id=decision.realm_id,
        company_id=decision.company_id,
        branch_id=decision.branch_id,
        customer_id=decision.customer_id,
        decision=decision,
    )
    decision.duplicate_register_digest = "9" * 64
    decision.decision_digest = decision_binding_digest(decision)
    second = receipt_evidence_digest(
        draft=draft,
        realm_id=decision.realm_id,
        company_id=decision.company_id,
        branch_id=decision.branch_id,
        customer_id=decision.customer_id,
        decision=decision,
    )
    assert first != second
