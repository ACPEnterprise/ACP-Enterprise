from datetime import date
from decimal import Decimal
from uuid import uuid4

from app.accounts_payable.aging import (
    AgingApplicationFact,
    AgingBillFact,
    AgingEntryFact,
    entries_for_bill_scope,
    reconstruct_bill_open_amount,
)


def _bill(*, current: str = "0.00") -> AgingBillFact:
    return AgingBillFact(
        id=uuid4(),
        total_amount=Decimal("100.00"),
        current_open_amount=Decimal(current),
    )


def _entry(kind: str, source_id, when: str, amount: str) -> AgingEntryFact:
    return AgingEntryFact(
        entry_type=kind,
        source_id=source_id,
        effective_date=date.fromisoformat(when),
        amount=Decimal(amount),
    )


def test_later_disbursement_does_not_rewrite_prior_aging() -> None:
    bill = _bill(current="0.00")
    application_id = uuid4()
    disbursement_id = uuid4()
    result = reconstruct_bill_open_amount(
        bill=bill,
        entries=(
            _entry("bill", bill.id, "2026-01-01", "100.00"),
            _entry("disbursement", application_id, "2026-02-01", "-100.00"),
        ),
        credit_applications=(),
        disbursement_applications=(
            AgingApplicationFact(
                id=application_id,
                bill_id=bill.id,
                amount=Decimal("100.00"),
                occurred_date=date(2026, 2, 1),
                disbursement_id=disbursement_id,
            ),
        ),
        as_of=date(2026, 1, 31),
        current_date=date(2026, 12, 16),
    )
    assert result.open_amount == Decimal("100.00")
    assert result.evidence_status == "complete"


def test_credit_application_and_unapplication_follow_effective_dates() -> None:
    bill = _bill(current="100.00")
    application_id = uuid4()
    application = AgingApplicationFact(
        id=application_id,
        bill_id=bill.id,
        amount=Decimal("25.00"),
        occurred_date=date(2026, 1, 10),
    )
    entries = (
        _entry("bill", bill.id, "2026-01-01", "100.00"),
        _entry("credit_application", application_id, "2026-01-10", "0.00"),
        _entry("credit_unapplication", application_id, "2026-01-20", "0.00"),
    )
    applied = reconstruct_bill_open_amount(
        bill=bill,
        entries=entries,
        credit_applications=(application,),
        disbursement_applications=(),
        as_of=date(2026, 1, 15),
        current_date=date(2026, 12, 16),
    )
    unapplied = reconstruct_bill_open_amount(
        bill=bill,
        entries=entries,
        credit_applications=(application,),
        disbursement_applications=(),
        as_of=date(2026, 1, 31),
        current_date=date(2026, 12, 16),
    )
    assert applied.open_amount == Decimal("75.00")
    assert unapplied.open_amount == Decimal("100.00")


def test_disbursement_reversal_restores_only_the_bound_application() -> None:
    bill = _bill(current="100.00")
    application_id = uuid4()
    disbursement_id = uuid4()
    result = reconstruct_bill_open_amount(
        bill=bill,
        entries=(
            _entry("bill", bill.id, "2026-01-01", "100.00"),
            _entry("disbursement", application_id, "2026-01-10", "-40.00"),
            _entry("disbursement_reversal", disbursement_id, "2026-01-20", "40.00"),
        ),
        credit_applications=(),
        disbursement_applications=(
            AgingApplicationFact(
                id=application_id,
                bill_id=bill.id,
                amount=Decimal("40.00"),
                occurred_date=date(2026, 1, 10),
                disbursement_id=disbursement_id,
            ),
        ),
        as_of=date(2026, 1, 31),
        current_date=date(2026, 12, 16),
    )
    assert result.open_amount == Decimal("100.00")
    assert result.evidence_status == "complete"


def test_missing_obligation_is_unavailable_not_zero() -> None:
    bill = _bill(current="0.00")
    result = reconstruct_bill_open_amount(
        bill=bill,
        entries=(),
        credit_applications=(),
        disbursement_applications=(),
        as_of=date(2026, 1, 31),
        current_date=date(2026, 12, 16),
    )
    assert result.open_amount is None
    assert result.evidence_status == "unavailable"


def test_present_state_must_tie_to_reconstructed_evidence() -> None:
    bill = _bill(current="99.00")
    result = reconstruct_bill_open_amount(
        bill=bill,
        entries=(_entry("bill", bill.id, "2026-01-01", "100.00"),),
        credit_applications=(),
        disbursement_applications=(),
        as_of=date(2026, 12, 16),
        current_date=date(2026, 12, 16),
    )
    assert result.open_amount == Decimal("100.00")
    assert result.evidence_status == "review_required"
    assert "current_open_amount_tie_failed" in result.evidence_issues


def test_bill_scope_never_combines_vendors_branches_or_currencies() -> None:
    vendor_id, branch_id = uuid4(), uuid4()
    other_vendor, other_branch = uuid4(), uuid4()
    source_id = uuid4()
    entries = tuple(
        AgingEntryFact(
            entry_type="correction",
            source_id=source_id,
            effective_date=date(2026, 1, 1),
            amount=Decimal("1.00"),
            vendor_id=vendor,
            branch_id=branch,
            currency=currency,
        )
        for vendor, branch, currency in (
            (vendor_id, branch_id, "USD"),
            (other_vendor, branch_id, "USD"),
            (vendor_id, other_branch, "USD"),
            (vendor_id, branch_id, "CAD"),
        )
    )
    scoped = entries_for_bill_scope(
        entries, vendor_id=vendor_id, branch_id=branch_id, currency="USD"
    )
    assert scoped == (entries[0],)


def test_historical_payment_and_split_reversal_require_exact_evidence() -> None:
    bill = _bill()
    payment = uuid4()
    application = AgingApplicationFact(
        id=uuid4(),
        bill_id=bill.id,
        amount=Decimal(25),
        occurred_date=date(2026, 1, 10),
        disbursement_id=payment,
        disbursement_total_applied=Decimal(75),
    )

    def reconstruct(*entries):
        return reconstruct_bill_open_amount(
            bill=bill,
            entries=(_entry("bill", bill.id, "2026-01-01", "100"), *entries),
            credit_applications=(),
            disbursement_applications=(application,),
            as_of=date(2026, 1, 31),
            current_date=date(2026, 2, 1),
        )

    exact = _entry("disbursement", application.id, "2026-01-10", "-25")
    reversal = _entry("disbursement_reversal", payment, "2026-01-15", "75")
    restored = reconstruct(exact, reversal)
    assert restored.evidence_status == "complete"
    assert restored.open_amount == Decimal(100)
    for wrong in (
        _entry("disbursement", application.id, "2026-01-10", "-24.99"),
        _entry("disbursement", application.id, "2026-01-11", "-25"),
    ):
        assert (
            "disbursement_application_evidence_conflict"
            in reconstruct(wrong).evidence_issues
        )
    for wrong in (
        (reversal, reversal),
        (_entry("disbursement_reversal", payment, "2026-01-15", "25"),),
        (_entry("disbursement_reversal", payment, "2026-01-09", "75"),),
    ):
        assert (
            "disbursement_reversal_evidence_conflict"
            in reconstruct(exact, *wrong).evidence_issues
        )
