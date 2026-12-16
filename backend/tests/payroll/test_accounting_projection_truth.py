from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.payroll.accounting_controls import project_payroll_accrual_evidence
from app.payroll.accounting_finalization import reconcile_payroll_posting_evidence
from app.payroll.contracts import canonical_digest

CUTOFF = datetime(2026, 9, 30, 23, 59, tzinfo=timezone.utc)


def _accrual_evidence():  # type: ignore[no-untyped-def]
    company_id = uuid4()
    run_id = uuid4()
    event_id = uuid4()
    journal_id = uuid4()
    posted_at = datetime(2026, 9, 4, 16, tzinfo=timezone.utc)
    run = SimpleNamespace(
        id=run_id,
        company_id=company_id,
        currency="USD",
        aggregate_gross=Decimal(1000),
        aggregate_employee_taxes=Decimal(200),
        aggregate_employee_deductions=Decimal(100),
        aggregate_employer_contributions=Decimal(75),
        aggregate_net_pay=Decimal(700),
        run_digest="a" * 64,
    )
    consumption = SimpleNamespace(
        company_id=company_id,
        source_type="payroll",
        source_id=run_id,
        source_event_id=event_id,
        journal_id=journal_id,
        posted_at=posted_at,
        currency="USD",
        fact_digest="b" * 64,
        source_digest="",
        journal_version=4,
    )
    components = {
        "gross_wages": ("debit", Decimal(1000)),
        "employee_tax_withholding": ("credit", Decimal(200)),
        "employee_deduction_payable": ("credit", Decimal(100)),
        "employer_contribution_expense": ("debit", Decimal(75)),
        "employer_contribution_liability": ("credit", Decimal(75)),
        "net_pay_payable": ("credit", Decimal(700)),
    }
    mappings = []
    lines = []
    for component, (side, amount) in components.items():
        account_id = uuid4()
        mappings.append(
            SimpleNamespace(
                id=uuid4(),
                component=component,
                account_id=account_id,
                posting_side=side,
                currency="USD",
                effective_start=date(2026, 1, 1),
                effective_end=None,
                mapping_digest=canonical_digest([component, side, str(account_id)]),
            )
        )
        lines.append(
            SimpleNamespace(
                description=component,
                account_id=account_id,
                debit=amount if side == "debit" else Decimal(0),
                credit=amount if side == "credit" else Decimal(0),
            )
        )
    policy = SimpleNamespace(
        id=uuid4(),
        currency="USD",
        effective_start=date(2026, 1, 1),
        effective_end=None,
        policy_digest="c" * 64,
    )
    mapping_set_digest = canonical_digest(
        tuple(
            item.mapping_digest for item in sorted(mappings, key=lambda row: row.component)
        )
    )
    journal = SimpleNamespace(
        id=journal_id,
        company_id=company_id,
        status="posted",
        posted_at=posted_at,
        effective_date=date(2026, 9, 4),
        currency="USD",
        source_system="acp_enterprise",
        source_type="payroll",
        source_identity=f"payroll:{run_id}:{event_id}",
        source_digest=consumption.fact_digest,
        version=4,
        posting_rule_version=(
            f"payroll:{policy.policy_digest[:24]}:{mapping_set_digest[:24]}"
        ),
    )
    consumption.source_digest = canonical_digest(
        {
            "policy_id": str(policy.id),
            "policy_digest": policy.policy_digest,
            "mapping_ids": tuple(
                str(item.id) for item in sorted(mappings, key=lambda row: row.component)
            ),
            "mapping_digests": tuple(
                item.mapping_digest
                for item in sorted(mappings, key=lambda row: row.component)
            ),
            "fact_components": {
                line.description: str(line.debit or line.credit)
                for line in sorted(lines, key=lambda row: row.description)
            },
            "source_id": str(run_id),
            "source_event_id": str(event_id),
            "event_type": "payroll.payroll_accrual",
            "effective_date": journal.effective_date.isoformat(),
            "currency": "USD",
            "adapter_version": "payroll.accounting-posting-adapter.v1",
        }
    )
    return run, consumption, journal, tuple(lines), tuple(mappings), policy


def test_accrual_projection_binds_exact_signed_event_evidence() -> None:
    run, consumption, journal, lines, mappings, policy = _accrual_evidence()
    result = project_payroll_accrual_evidence(
        run=run,
        consumptions=(consumption,),
        journals=(journal,),
        lines=lines,
        mappings=mappings,
        policies=(policy,),
        reversal_ids=set(),
        cutoff_at=CUTOFF,
    )
    assert result.status == "MATCHED"
    assert all(item.difference == 0 for item in result.findings)


def test_accrual_projection_rejects_reversal_and_wrong_line_side() -> None:
    run, consumption, journal, lines, mappings, policy = _accrual_evidence()
    reversed_result = project_payroll_accrual_evidence(
        run=run,
        consumptions=(consumption,),
        journals=(journal,),
        lines=lines,
        mappings=mappings,
        policies=(policy,),
        reversal_ids={journal.id},
        cutoff_at=CUTOFF,
    )
    assert reversed_result.status == "REVIEW_REQUIRED"
    assert all(item.general_ledger_amount is None for item in reversed_result.findings)

    wrong = list(lines)
    gross = wrong[0]
    wrong[0] = SimpleNamespace(
        description=gross.description,
        account_id=gross.account_id,
        debit=Decimal(0),
        credit=gross.debit,
    )
    wrong_side = project_payroll_accrual_evidence(
        run=run,
        consumptions=(consumption,),
        journals=(journal,),
        lines=tuple(wrong),
        mappings=mappings,
        policies=(policy,),
        reversal_ids=set(),
        cutoff_at=CUTOFF,
    )
    gross_finding = next(
        item for item in wrong_side.findings if item.category == "gross_wages"
    )
    assert gross_finding.general_ledger_amount is None


def _posting_evidence():  # type: ignore[no-untyped-def]
    company_id = uuid4()
    run = SimpleNamespace(
        id=uuid4(),
        company_id=company_id,
        currency="USD",
        aggregate_gross=Decimal(1000),
        aggregate_employer_contributions=Decimal(100),
        aggregate_net_pay=Decimal(700),
        run_digest="d" * 64,
    )
    definitions = (
        ("payroll_accrual", Decimal(1100), None),
        ("wage_settlement", Decimal(700), None),
        ("tax_remittance", Decimal(200), "employee_tax_withholding"),
        ("deduction_remittance", Decimal(100), "employee_deduction"),
        (
            "deduction_remittance",
            Decimal(50),
            "employer_benefit_contribution",
        ),
    )
    consumptions = []
    journals = []
    obligations = []
    instructions = []
    for event, amount, classification in definitions:
        journal_id = uuid4()
        source_event_id = uuid4()
        posted_at = datetime(2026, 9, 5, 12, tzinfo=timezone.utc)
        fact_digest = canonical_digest([event, str(source_event_id)])
        consumptions.append(
            SimpleNamespace(
                company_id=company_id,
                lifecycle="posted",
                recognition_event=event,
                source_type="payroll",
                source_id=run.id,
                source_event_id=source_event_id,
                journal_id=journal_id,
                journal_version=3,
                posted_at=posted_at,
                currency="USD",
                fact_digest=fact_digest,
                amount=amount,
            )
        )
        journals.append(
            SimpleNamespace(
                id=journal_id,
                company_id=company_id,
                status="posted",
                posted_at=posted_at,
                version=3,
                currency="USD",
                source_system="acp_enterprise",
                source_type="payroll",
                source_identity=f"payroll:{run.id}:{source_event_id}",
                source_digest=fact_digest,
            )
        )
        if classification:
            obligation_id = uuid4()
            obligations.append(
                SimpleNamespace(
                    id=obligation_id,
                    classification=classification,
                    amount=amount,
                    settled_amount=amount,
                    currency="USD",
                )
            )
            instructions.append(
                SimpleNamespace(
                    id=source_event_id,
                    obligation_id=obligation_id,
                    currency="USD",
                    amount=amount,
                )
            )
    return run, tuple(consumptions), tuple(journals), tuple(obligations), tuple(instructions)


def test_reconciliation_requires_each_accrual_and_obligation_control() -> None:
    run, rows, journals, obligations, instructions = _posting_evidence()
    result = reconcile_payroll_posting_evidence(
        run=run,
        consumptions=rows,
        journals=journals,
        reversal_ids=set(),
        obligations=obligations,
        instructions=instructions,
    )
    assert result.disposition == "reconciled"
    assert result.accrual_disposition == "matched"
    assert result.wage_disposition == "matched"
    assert result.tax_disposition == "matched"
    assert result.deduction_disposition == "matched"
    assert result.benefit_disposition == "matched"

    no_accrual = reconcile_payroll_posting_evidence(
        run=run,
        consumptions=tuple(row for row in rows if row.recognition_event != "payroll_accrual"),
        journals=journals,
        reversal_ids=set(),
        obligations=obligations,
        instructions=instructions,
    )
    assert no_accrual.outstanding_net_pay == 0
    assert no_accrual.accrual_disposition == "review_required"
    assert no_accrual.disposition == "outstanding"


def test_reconciliation_does_not_hide_partial_benefit_with_other_remittances() -> None:
    run, rows, journals, obligations, instructions = _posting_evidence()
    benefit = next(
        item
        for item in obligations
        if item.classification == "employer_benefit_contribution"
    )
    benefit.settled_amount = Decimal(25)
    result = reconcile_payroll_posting_evidence(
        run=run,
        consumptions=rows,
        journals=journals,
        reversal_ids=set(),
        obligations=obligations,
        instructions=instructions,
    )
    assert result.tax_disposition == "matched"
    assert result.deduction_disposition == "matched"
    assert result.benefit_disposition == "outstanding"
    assert result.disposition == "outstanding"
