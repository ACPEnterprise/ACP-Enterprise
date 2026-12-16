from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from app.accounting.ap_reconciliation import (
    ApApplicationFact,
    ApBillFact,
    ApControlLineFact,
    ApEntryFact,
    ApSourceFact,
    reconcile_native_ap,
)


def bill(bill_id: UUID, branch_id: UUID, currency: str = "USD") -> ApBillFact:
    return ApBillFact(
        bill_id=bill_id,
        branch_id=branch_id,
        currency=currency,
        total_amount=Decimal("100.00"),
    )


def entry(
    kind: str,
    source_id: UUID,
    amount: str,
    branch_id: UUID | None,
    currency: str = "USD",
) -> ApEntryFact:
    return ApEntryFact(
        entry_id=uuid4(),
        branch_id=branch_id,
        entry_type=kind,
        amount=Decimal(amount),
        currency=currency,
        source_id=source_id,
    )


def control(branch_id: UUID, balance: str, currency: str = "USD") -> ApControlLineFact:
    value = Decimal(balance)
    return ApControlLineFact(
        line_id=uuid4(),
        branch_id=branch_id,
        currency=currency,
        debit=max(-value, Decimal(0)),
        credit=max(value, Decimal(0)),
    )


def project(
    *,
    branch_id: UUID,
    bills: tuple[ApBillFact, ...],
    entries: tuple[ApEntryFact, ...],
    applications: tuple[ApApplicationFact, ...] = (),
    sources: tuple[ApSourceFact, ...] = (),
    controls: tuple[ApControlLineFact, ...] = (),
    control_count: int = 1,
):
    return reconcile_native_ap(
        company_id=uuid4(),
        branch_id=branch_id,
        included_branch_ids=frozenset({branch_id}),
        as_of=date(2026, 12, 16),
        chart_currency="USD",
        control_account_count=control_count,
        bills=bills,
        entries=entries,
        applications=applications,
        sources=sources,
        control_lines=controls,
    )


def test_reconciles_bill_disbursement_and_reversal_to_credit_normal_control() -> None:
    branch_id, bill_id, application_id, disbursement_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    result = project(
        branch_id=branch_id,
        bills=(bill(bill_id, branch_id),),
        entries=(
            entry("bill", bill_id, "100.00", branch_id),
            entry("disbursement", application_id, "-40.00", branch_id),
            entry("disbursement_reversal", disbursement_id, "40.00", branch_id),
        ),
        applications=(
            ApApplicationFact(
                application_id=application_id,
                bill_id=bill_id,
                source_id=disbursement_id,
                kind="disbursement",
                status="reversed",
                amount=Decimal("40.00"),
            ),
        ),
        sources=(
            ApSourceFact(
                source_id=disbursement_id,
                kind="disbursement",
                currency="USD",
                amount=Decimal("40.00"),
            ),
        ),
        controls=(control(branch_id, "100.00"),),
    )
    assert result.state == "RECONCILED"
    assert result.native_subledger_balance == Decimal("100.00")
    assert result.native_control_balance == Decimal("100.00")
    assert result.external_payment_action is False
    assert result.source_archive.authority == "READ_ONLY_SOURCE_ARCHIVE"


def test_variance_holds_affected_ap_operations() -> None:
    branch_id, bill_id = uuid4(), uuid4()
    result = project(
        branch_id=branch_id,
        bills=(bill(bill_id, branch_id),),
        entries=(entry("bill", bill_id, "100.00", branch_id),),
        controls=(control(branch_id, "75.00"),),
    )
    assert result.state == "VARIANCE"
    assert result.variance == Decimal("-25.00")
    assert result.operational_restriction == "AFFECTED_AP_OPERATIONS_HELD"


def test_matching_control_cannot_hide_bill_obligation_amount_conflict() -> None:
    branch_id, bill_id = uuid4(), uuid4()
    result = project(
        branch_id=branch_id,
        bills=(bill(bill_id, branch_id),),
        entries=(entry("bill", bill_id, "99.00", branch_id),),
        controls=(control(branch_id, "99.00"),),
    )

    assert result.state == "INCOMPLETE_EVIDENCE"
    assert result.evidence_exceptions == ("BILL_OBLIGATION_AMOUNT_CONFLICT",)
    assert result.native_subledger_balance is None


def test_application_entry_amount_and_source_must_match_application_fact() -> None:
    branch_id, bill_id, application_id, disbursement_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    result = project(
        branch_id=branch_id,
        bills=(bill(bill_id, branch_id),),
        entries=(
            entry("bill", bill_id, "100.00", branch_id),
            entry("disbursement", application_id, "-39.00", branch_id),
        ),
        applications=(
            ApApplicationFact(
                application_id=application_id,
                bill_id=bill_id,
                source_id=disbursement_id,
                kind="disbursement",
                status="applied",
                amount=Decimal("40.00"),
            ),
        ),
        sources=(
            ApSourceFact(
                source_id=disbursement_id,
                kind="disbursement",
                currency="USD",
                amount=Decimal("40.00"),
            ),
        ),
        controls=(control(branch_id, "61.00"),),
    )
    assert result.state == "INCOMPLETE_EVIDENCE"
    assert result.evidence_exceptions == ("AP_APPLICATION_AMOUNT_CONFLICT",)

    missing_source = project(
        branch_id=branch_id,
        bills=(bill(bill_id, branch_id),),
        entries=(
            entry("bill", bill_id, "100.00", branch_id),
            entry("disbursement", application_id, "-40.00", branch_id),
        ),
        applications=(
            ApApplicationFact(
                application_id=application_id,
                bill_id=bill_id,
                source_id=disbursement_id,
                kind="disbursement",
                status="applied",
                amount=Decimal("40.00"),
            ),
        ),
        controls=(control(branch_id, "60.00"),),
    )
    assert missing_source.state == "INCOMPLETE_EVIDENCE"
    assert missing_source.evidence_exceptions == (
        "AP_APPLICATION_SOURCE_EVIDENCE_MISSING",
    )


def test_missing_obligation_and_control_fail_closed_without_balances() -> None:
    branch_id, bill_id = uuid4(), uuid4()
    result = project(
        branch_id=branch_id,
        bills=(bill(bill_id, branch_id),),
        entries=(),
        control_count=0,
    )
    assert result.state == "INCOMPLETE_EVIDENCE"
    assert result.native_subledger_balance is None
    assert result.evidence_exceptions == (
        "AP_CONTROL_ASSIGNMENT_MISSING",
        "BILL_OBLIGATION_EVIDENCE_INCOMPLETE",
    )


def test_orphan_application_and_missing_bill_fail_closed() -> None:
    branch_id, bill_id, application_id = uuid4(), uuid4(), uuid4()
    result = project(
        branch_id=branch_id,
        bills=(bill(bill_id, branch_id),),
        entries=(
            entry("bill", bill_id, "100.00", branch_id),
            entry("disbursement", application_id, "-10.00", branch_id),
        ),
    )
    assert result.state == "INCOMPLETE_EVIDENCE"
    assert result.evidence_exceptions == ("ORPHAN_AP_APPLICATION_EVIDENCE",)


def test_application_without_subledger_entry_fails_closed() -> None:
    branch_id, bill_id, application_id, disbursement_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    result = project(
        branch_id=branch_id,
        bills=(bill(bill_id, branch_id),),
        entries=(entry("bill", bill_id, "100.00", branch_id),),
        applications=(
            ApApplicationFact(
                application_id=application_id,
                bill_id=bill_id,
                source_id=disbursement_id,
                kind="disbursement",
                status="applied",
                amount=Decimal("10.00"),
            ),
        ),
        sources=(
            ApSourceFact(
                source_id=disbursement_id,
                kind="disbursement",
                currency="USD",
                amount=Decimal("10.00"),
            ),
        ),
    )
    assert result.state == "INCOMPLETE_EVIDENCE"
    assert result.evidence_exceptions == ("AP_APPLICATION_ENTRY_EVIDENCE_MISSING",)


def test_duplicate_ambiguous_and_multi_currency_evidence_fail_closed() -> None:
    branch_id, bill_id = uuid4(), uuid4()
    obligation = entry("bill", bill_id, "100.00", branch_id, "CAD")
    result = project(
        branch_id=branch_id,
        bills=(bill(bill_id, branch_id, "CAD"),),
        entries=(obligation, obligation),
        control_count=2,
    )
    assert result.state == "INCOMPLETE_EVIDENCE"
    assert result.currency is None
    assert result.evidence_exceptions == (
        "AP_CONTROL_ASSIGNMENT_AMBIGUOUS",
        "BILL_OBLIGATION_EVIDENCE_INCOMPLETE",
        "DUPLICATE_AP_ENTRY_EVIDENCE",
        "MULTI_CURRENCY_OR_CHART_CURRENCY_CONFLICT",
    )


def test_branch_projection_rejects_unallocated_credit_evidence() -> None:
    branch_id, bill_id, credit_id = uuid4(), uuid4(), uuid4()
    result = project(
        branch_id=branch_id,
        bills=(bill(bill_id, branch_id),),
        entries=(
            entry("bill", bill_id, "100.00", branch_id),
            entry("credit", credit_id, "-25.00", None),
        ),
        sources=(
            ApSourceFact(
                source_id=credit_id,
                kind="credit",
                currency="USD",
                amount=Decimal("25.00"),
            ),
        ),
    )
    assert result.state == "INCOMPLETE_EVIDENCE"
    assert result.evidence_exceptions == ("BRANCH_SCOPE_EVIDENCE_CONFLICT",)
