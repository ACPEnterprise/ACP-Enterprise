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


def test_matching_gl_cannot_hide_split_payment_exceeding_source_by_one_cent():
    branch_id, payment_id = uuid4(), uuid4()
    bills = (bill(uuid4(), branch_id), bill(uuid4(), branch_id))
    applications = tuple(
        ApApplicationFact(
            application_id=uuid4(),
            bill_id=row.bill_id,
            source_id=payment_id,
            kind="disbursement",
            status="applied",
            amount=Decimal(30),
        )
        for row in bills
    )
    entries = tuple(
        entry("bill", row.bill_id, "100", branch_id) for row in bills
    ) + tuple(
        entry("disbursement", row.application_id, "-30", branch_id)
        for row in applications
    )
    source = ApSourceFact(
        source_id=payment_id, kind="disbursement", currency="USD", amount=Decimal(60)
    )

    def report(row):
        return project(
            branch_id=branch_id,
            bills=bills,
            entries=entries,
            applications=applications,
            sources=(row,),
            controls=(control(branch_id, "140"),),
        )

    assert report(source).state == "RECONCILED"
    short = report(source.model_copy(update={"amount": Decimal("59.99")}))
    assert short.variance is None
    assert short.evidence_exceptions == ("AP_APPLICATION_EXCEEDS_SOURCE",)
    for mismatch in (
        {"branch_id": uuid4()},
        {"vendor_id": uuid4()},
        {"effective_date": date(2026, 12, 1)},
    ):
        held = report(source.model_copy(update=mismatch))
        assert held.evidence_exceptions == ("AP_APPLICATION_SCOPE_OR_DATE_CONFLICT",)


def test_unapplication_requires_a_matching_credit_application_at_cutoff():
    branch_id, bill_id, credit_id, application_id = uuid4(), uuid4(), uuid4(), uuid4()
    source = ApSourceFact(
        source_id=credit_id, kind="credit", currency="USD", amount=Decimal(30)
    )
    application = ApApplicationFact(
        application_id=application_id,
        bill_id=bill_id,
        source_id=credit_id,
        kind="credit",
        status="unapplied",
        amount=Decimal(30),
    )
    result = project(
        branch_id=branch_id,
        bills=(bill(bill_id, branch_id),),
        entries=(
            entry("bill", bill_id, "100", branch_id),
            entry("credit", credit_id, "-30", branch_id),
            entry("credit_unapplication", application_id, "0", branch_id),
        ),
        applications=(application,),
        sources=(source,),
        controls=(control(branch_id, "70"),),
    )
    assert result.evidence_exceptions == ("AP_CREDIT_APPLICATION_SEQUENCE_CONFLICT",)


def test_bill_and_reversal_must_match_vendor_and_issue_chronology():
    branch_id, bill_id, vendor_id = uuid4(), uuid4(), uuid4()
    issued = date(2026, 12, 10)
    obligation = bill(bill_id, branch_id).model_copy(
        update={"vendor_id": vendor_id, "bill_date": issued}
    )
    original = entry("bill", bill_id, "100", branch_id).model_copy(
        update={"vendor_id": vendor_id, "effective_date": issued}
    )
    reversal = entry("bill_reversal", bill_id, "-100", branch_id).model_copy(
        update={"vendor_id": vendor_id, "effective_date": date(2026, 12, 11)}
    )
    for changes in ({"vendor_id": uuid4()}, {"effective_date": date(2026, 12, 9)}):
        result = project(
            branch_id=branch_id,
            bills=(obligation,),
            entries=(original, reversal.model_copy(update=changes)),
        )
        assert result.evidence_exceptions == ("AP_OBLIGATION_SCOPE_OR_DATE_CONFLICT",)
        assert result.variance is None
