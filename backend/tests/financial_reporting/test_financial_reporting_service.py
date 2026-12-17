from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from app.financial_reporting.errors import (
    ReportingIntegrityError,
    ReportingNotFound,
    ReportingRequestError,
)
from app.financial_reporting.repository import (
    LedgerLineFact,
    PeriodFact,
    ReportingContextFact,
    ReportingQualityFact,
    posting_source_matches_journal,
)
from app.financial_reporting.service import FinancialReportingService
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission


class FakeRepository:
    def __init__(
        self,
        report_context: ReportingContextFact,
        period: PeriodFact,
        lines: tuple[LedgerLineFact, ...],
    ) -> None:
        self.report_context = report_context
        self.period_fact = period
        self.lines = lines
        self.quality_fact = ReportingQualityFact(0, 0, None)

    async def context(self, _session: object, company_id: UUID):
        return (
            self.report_context
            if company_id == self.report_context.company_id
            else None
        )

    async def period(self, _session: object, company_id: UUID, period_id: UUID):
        if (
            company_id == self.report_context.company_id
            and period_id == self.period_fact.id
        ):
            return self.period_fact
        return None

    async def quality(self, _session: object, company_id: UUID):
        assert company_id == self.report_context.company_id
        return self.quality_fact

    async def ledger_lines(
        self,
        _session: object,
        *,
        company_id: UUID,
        as_of: date,
        branch_id: UUID | None,
    ):
        return tuple(
            line
            for line in self.lines
            if line.company_id == company_id
            and line.effective_date <= as_of
            and (branch_id is None or line.branch_id == branch_id)
        )


def _context(company_id: UUID, branch_id: UUID) -> AuthorizationContext:
    return cast(
        AuthorizationContext,
        SimpleNamespace(
            company=SimpleNamespace(id=company_id),
            user=SimpleNamespace(id=uuid4()),
            membership=SimpleNamespace(has_all_branch_access=True),
            has_permission=lambda code: code == AccountingPermission.REPORT_READ,
            can_access_branch=lambda candidate: candidate == branch_id,
        ),
    )


def _line(
    *,
    company_id: UUID,
    branch_id: UUID,
    journal_id: UUID,
    ordinal: int,
    account_id: UUID,
    code: str,
    classification: str,
    normal_balance: str,
    effective_date: date,
    debit: Decimal = Decimal(0),
    credit: Decimal = Decimal(0),
    journal_total: Decimal,
) -> LedgerLineFact:
    return LedgerLineFact(
        line_id=uuid4(),
        journal_id=journal_id,
        ordinal=ordinal,
        company_id=company_id,
        branch_id=branch_id,
        account_id=account_id,
        account_code=code,
        account_name=f"Account {code}",
        classification=classification,
        normal_balance=normal_balance,
        account_status="active",
        account_effective_from=date(2026, 1, 1),
        account_effective_to=None,
        period_id=PERIOD_ID,
        period_name="2026",
        period_start_date=date(2026, 1, 1),
        period_end_date=date(2026, 12, 31),
        period_status="open",
        journal_type="automated",
        journal_status="posted",
        effective_date=effective_date,
        currency="USD",
        journal_description="Posted source fact",
        line_description=f"Line {ordinal}",
        debit=debit,
        credit=credit,
        journal_total_debits=journal_total,
        journal_total_credits=journal_total,
        prepared_by_user_id=journal_id,
        approved_by_user_id=journal_id,
        posted_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
        source_system="acp_enterprise",
        source_type="test_fact",
        source_identity=str(journal_id),
        source_digest=journal_id.hex * 2,
        posting_rule_version="test-v1",
        correlation_id=journal_id,
        reversal_of_id=None,
        journal_version=4,
    )


PERIOD_ID = uuid4()


def _runtime():
    company_id, branch_id = uuid4(), uuid4()
    accounts = {
        "cash": uuid4(),
        "receivable": uuid4(),
        "revenue": uuid4(),
        "expense": uuid4(),
    }
    sale, receipt, expense = uuid4(), uuid4(), uuid4()
    lines = (
        _line(
            company_id=company_id,
            branch_id=branch_id,
            journal_id=sale,
            ordinal=1,
            account_id=accounts["receivable"],
            code="1100",
            classification="asset",
            normal_balance="debit",
            effective_date=date(2026, 1, 15),
            debit=Decimal(100),
            journal_total=Decimal(100),
        ),
        _line(
            company_id=company_id,
            branch_id=branch_id,
            journal_id=sale,
            ordinal=2,
            account_id=accounts["revenue"],
            code="4000",
            classification="revenue",
            normal_balance="credit",
            effective_date=date(2026, 1, 15),
            credit=Decimal(100),
            journal_total=Decimal(100),
        ),
        _line(
            company_id=company_id,
            branch_id=branch_id,
            journal_id=receipt,
            ordinal=1,
            account_id=accounts["cash"],
            code="1000",
            classification="asset",
            normal_balance="debit",
            effective_date=date(2026, 2, 1),
            debit=Decimal(40),
            journal_total=Decimal(40),
        ),
        _line(
            company_id=company_id,
            branch_id=branch_id,
            journal_id=receipt,
            ordinal=2,
            account_id=accounts["receivable"],
            code="1100",
            classification="asset",
            normal_balance="debit",
            effective_date=date(2026, 2, 1),
            credit=Decimal(40),
            journal_total=Decimal(40),
        ),
        _line(
            company_id=company_id,
            branch_id=branch_id,
            journal_id=expense,
            ordinal=1,
            account_id=accounts["expense"],
            code="5000",
            classification="expense",
            normal_balance="debit",
            effective_date=date(2026, 2, 2),
            debit=Decimal(20),
            journal_total=Decimal(20),
        ),
        _line(
            company_id=company_id,
            branch_id=branch_id,
            journal_id=expense,
            ordinal=2,
            account_id=accounts["cash"],
            code="1000",
            classification="asset",
            normal_balance="debit",
            effective_date=date(2026, 2, 2),
            credit=Decimal(20),
            journal_total=Decimal(20),
        ),
    )
    report_context = ReportingContextFact(
        company_id, "America/New_York", "USD", "accrual", uuid4(), 1
    )
    period = PeriodFact(
        PERIOD_ID, "2026", date(2026, 1, 1), date(2026, 12, 31), "open", 1
    )
    repository = FakeRepository(report_context, period, lines)
    service = FinancialReportingService(cast(Any, repository))
    return service, repository, _context(company_id, branch_id), branch_id, accounts


@pytest.mark.asyncio
async def test_statements_reconcile_exactly_to_posted_ledger() -> None:
    service, _, context, _, _ = _runtime()
    trial = await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    assert trial.total_debits == trial.total_credits == Decimal(160)
    assert trial.total_ending_balance == 0
    balance_sheet = await service.balance_sheet(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    assert balance_sheet.total_assets == Decimal(80)
    assert balance_sheet.current_earnings == Decimal(80)
    assert (
        balance_sheet.total_assets
        == balance_sheet.liabilities_equity_and_current_earnings
    )
    income = await service.income_statement(
        cast(Any, object()),
        context=context,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
    )
    assert income.total_revenue == Decimal(100)
    assert income.total_expenses == Decimal(20)
    assert income.net_income == Decimal(80)


@pytest.mark.asyncio
async def test_general_ledger_is_stable_and_ties_to_account_balance() -> None:
    service, _, context, _, accounts = _runtime()
    result = await service.general_ledger(
        cast(Any, object()),
        context=context,
        start_date=date(2026, 2, 1),
        end_date=date(2026, 12, 31),
        account_id=accounts["receivable"],
    )
    assert result.beginning_balance == Decimal(100)
    assert result.total_credits == Decimal(40)
    assert result.ending_balance == Decimal(60)
    assert result.rows[-1].running_balance == Decimal(60)
    source_line = next(
        line
        for line in service.repository.lines
        if line.line_id == result.rows[-1].line_id
    )
    assert result.rows[-1].journal_version == source_line.journal_version
    assert result.rows[-1].canonical_evidence == service._line_evidence(source_line)


@pytest.mark.asyncio
async def test_manifest_checksum_is_reproducible_for_same_cutoff() -> None:
    service, _, context, _, _ = _runtime()
    first = await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    second = await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    assert first.manifest.ledger_cutoff == second.manifest.ledger_cutoff
    assert first.manifest.checksum == second.manifest.checksum


@pytest.mark.asyncio
async def test_branch_restricted_reader_must_request_an_authorized_branch() -> None:
    service, _, context, branch_id, _ = _runtime()
    context.membership.has_all_branch_access = False

    with pytest.raises(ReportingRequestError, match="explicit Branch"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )

    report = await service.general_ledger(
        cast(Any, object()),
        context=context,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
        branch_id=branch_id,
    )
    assert report.scope.branch_id == branch_id
    assert report.rows
    assert all(row.branch_id == branch_id for row in report.rows)


@pytest.mark.asyncio
async def test_report_quality_never_invents_source_reconciliation_or_variance() -> None:
    service, repository, context, _, _ = _runtime()
    unknown = await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    assert unknown.quality.completeness == "unknown"
    assert unknown.quality.freshness == "unknown"
    assert unknown.quality.reconciliation == "unknown"
    assert unknown.quality.variance is None

    repository.quality_fact = ReportingQualityFact(
        source_population_count=2,
        active_exception_count=3,
        latest_source_as_of=datetime(2026, 12, 31, tzinfo=timezone.utc),
    )
    held = await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    assert held.quality.completeness == "partial"
    assert held.quality.freshness == "current"
    assert held.quality.reconciliation == "review_required"
    assert held.quality.review == "required"
    assert held.quality.variance is None
    assert held.quality.source_population_count == 2
    assert held.quality.active_exception_count == 3


def test_line_version_proof_binds_complete_rendered_evidence() -> None:
    service, repository, _, _, _ = _runtime()
    line = repository.lines[0]
    original = service._line_evidence(line)
    renamed = service._line_evidence(replace(line, account_name="Renamed account"))
    reworded = service._line_evidence(replace(line, line_description="Changed line"))

    assert original["line_version"] == {
        "contract": "ledger-line-evidence/v1",
        "proof": service._digest(
            {key: value for key, value in original.items() if key != "line_version"}
        ),
    }
    assert renamed["line_version"] != original["line_version"]
    assert reworded["line_version"] != original["line_version"]


@pytest.mark.asyncio
async def test_manifest_binds_economic_values_and_reporting_provenance() -> None:
    service, repository, context, _, _ = _runtime()
    original = await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    assert original.manifest.chart_version_id == repository.report_context.chart_version_id
    assert original.manifest.chart_version == 1
    assert original.manifest.accounting_policy_versions == ("test-v1",)

    repository.report_context = replace(
        repository.report_context, chart_version_id=uuid4(), chart_version=2
    )
    chart_changed = await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    assert chart_changed.manifest.checksum != original.manifest.checksum
    original = chart_changed
    first_journal = repository.lines[0].journal_id
    repository.lines = tuple(
        replace(
            line,
            debit=Decimal("19752.00") if line.debit else Decimal(0),
            credit=Decimal("19752.00") if line.credit else Decimal(0),
            journal_total_debits=Decimal("19752.00"),
            journal_total_credits=Decimal("19752.00"),
        )
        if line.journal_id == first_journal
        else line
        for line in repository.lines
    )
    changed = await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    assert changed.manifest.ledger_cutoff != original.manifest.ledger_cutoff
    assert changed.manifest.checksum != original.manifest.checksum

    repository.lines = tuple(
        replace(line, posting_rule_version="test-v2")
        if line.journal_id == first_journal
        else line
        for line in repository.lines
    )
    provenance_changed = await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    assert provenance_changed.manifest.checksum != changed.manifest.checksum

    repository.lines = tuple(
        replace(line, line_description="Changed audit description")
        if line.journal_id == first_journal
        else line
        for line in repository.lines
    )
    description_changed = await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    assert description_changed.manifest.checksum != provenance_changed.manifest.checksum

    repository.lines = tuple(
        replace(line, account_name="Renamed rendered account")
        if line.account_id == repository.lines[0].account_id
        else line
        for line in repository.lines
    )
    account_name_changed = await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )
    renamed = next(
        row
        for row in account_name_changed.rows
        if row.account_id == repository.lines[0].account_id
    )
    assert renamed.name == "Renamed rendered account"
    assert (
        account_name_changed.manifest.checksum != description_changed.manifest.checksum
    )


@pytest.mark.asyncio
async def test_empty_digest_header_drift_and_source_replay_fail_closed() -> None:
    service, repository, context, _, _ = _runtime()
    repository.lines = (
        replace(repository.lines[0], source_digest=""),
        *repository.lines[1:],
    )
    with pytest.raises(ReportingIntegrityError, match="source_evidence_digest"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )

    service, repository, context, _, _ = _runtime()
    repository.lines = (
        repository.lines[0],
        replace(repository.lines[1], approved_by_user_id=uuid4()),
        *repository.lines[2:],
    )
    with pytest.raises(ReportingIntegrityError, match="journal_balance_evidence"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )

    service, repository, context, _, _ = _runtime()
    original_id = repository.lines[0].journal_id
    replay_id = uuid4()
    replay = tuple(
        replace(
            line,
            line_id=uuid4(),
            journal_id=replay_id,
            prepared_by_user_id=replay_id,
            approved_by_user_id=replay_id,
            correlation_id=replay_id,
        )
        for line in repository.lines
        if line.journal_id == original_id
    )
    repository.lines = (*repository.lines, *replay)
    with pytest.raises(ReportingIntegrityError, match="replayed_source_evidence"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )

    service, repository, context, _, _ = _runtime()
    original_id = repository.lines[0].journal_id
    replay_id = uuid4()
    changed_evidence = tuple(
        replace(
            line,
            line_id=uuid4(),
            journal_id=replay_id,
            source_digest=replay_id.hex * 2,
            prepared_by_user_id=replay_id,
            approved_by_user_id=replay_id,
            correlation_id=replay_id,
        )
        for line in repository.lines
        if line.journal_id == original_id
    )
    repository.lines = (*repository.lines, *changed_evidence)
    with pytest.raises(ReportingIntegrityError, match="contradictory_source_evidence"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )

    service, repository, context, _, _ = _runtime()
    repository.lines = (
        replace(repository.lines[0], posting_rule_version=""),
        *repository.lines[1:],
    )
    with pytest.raises(ReportingIntegrityError, match="missing_source_provenance"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )

    service, repository, context, _, _ = _runtime()
    repository.lines = (
        repository.lines[0],
        replace(repository.lines[1], line_id=repository.lines[0].line_id),
        *repository.lines[2:],
    )
    with pytest.raises(ReportingIntegrityError, match="duplicate_ledger_line_identity"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )

    service, repository, context, _, _ = _runtime()
    repository.lines = (
        repository.lines[0],
        replace(repository.lines[1], ordinal=repository.lines[0].ordinal),
        *repository.lines[2:],
    )
    with pytest.raises(ReportingIntegrityError, match="duplicate_journal_line_ordinal"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )


def test_posting_source_must_exactly_match_journal_provenance() -> None:
    journal_id, company_id = uuid4(), uuid4()
    journal = SimpleNamespace(
        id=journal_id,
        company_id=company_id,
        source_system="acp_enterprise",
        source_type="invoice",
        source_identity="invoice-1",
        source_digest="a" * 64,
        posting_rule_version="invoice-v1",
    )
    posting_source = SimpleNamespace(**journal.__dict__)
    posting_source.journal_id = posting_source.id
    assert posting_source_matches_journal(cast(Any, posting_source), cast(Any, journal))
    posting_source.source_digest = "b" * 64
    assert not posting_source_matches_journal(
        cast(Any, posting_source), cast(Any, journal)
    )


@pytest.mark.asyncio
async def test_reversal_must_be_economic_inverse_by_account() -> None:
    service, repository, context, _, _ = _runtime()
    original_id = repository.lines[0].journal_id
    reversal_id = uuid4()
    reversal = tuple(
        replace(
            line,
            line_id=uuid4(),
            journal_id=reversal_id,
            journal_type="reversal",
            effective_date=date(2026, 3, 1),
            debit=line.credit,
            credit=line.debit,
            prepared_by_user_id=reversal_id,
            approved_by_user_id=reversal_id,
            posted_at=datetime(2026, 3, 1, tzinfo=timezone.utc),
            source_system="accounting",
            source_type="journal_reversal",
            source_identity=str(original_id),
            source_digest=reversal_id.hex * 2,
            posting_rule_version="core-reversal-v1",
            correlation_id=reversal_id,
            reversal_of_id=original_id,
        )
        for line in repository.lines
        if line.journal_id == original_id
    )
    repository.lines = (*repository.lines, *reversal)
    await service.trial_balance(
        cast(Any, object()), context=context, as_of=date(2026, 12, 31)
    )

    same_direction = tuple(
        replace(row, debit=original.debit, credit=original.credit)
        for row, original in zip(
            reversal,
            (line for line in repository.lines if line.journal_id == original_id),
            strict=True,
        )
    )
    repository.lines = (*repository.lines[:-2], *same_direction)
    with pytest.raises(ReportingIntegrityError, match="reversal_not_economic_inverse"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )

    repository.lines = (
        *repository.lines[:-2],
        replace(reversal[0], branch_id=uuid4()),
        reversal[1],
    )
    with pytest.raises(ReportingIntegrityError, match="reversal_not_economic_inverse"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )

    repository.lines = (
        *repository.lines[:-2],
        replace(reversal[0], source_identity="wrong-predecessor"),
        replace(reversal[1], source_identity="wrong-predecessor"),
    )
    with pytest.raises(ReportingIntegrityError, match="invalid_reversal_provenance"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )


@pytest.mark.asyncio
async def test_company_branch_period_and_permission_scope_fail_closed() -> None:
    service, _, context, _, _ = _runtime()
    with pytest.raises(ReportingNotFound, match="Branch"):
        await service.trial_balance(
            cast(Any, object()),
            context=context,
            as_of=date(2026, 12, 31),
            branch_id=uuid4(),
        )
    with pytest.raises(ReportingRequestError, match="boundaries"):
        await service.income_statement(
            cast(Any, object()),
            context=context,
            start_date=date(2026, 2, 1),
            end_date=date(2026, 12, 31),
            period_id=PERIOD_ID,
        )
    denied = cast(Any, context)
    denied.has_permission = lambda _code: False
    with pytest.raises(ReportingNotFound):
        await service.trial_balance(
            cast(Any, object()), context=denied, as_of=date(2026, 12, 31)
        )


@pytest.mark.asyncio
async def test_invalid_posting_and_contradictory_evidence_fail_closed() -> None:
    service, repository, context, _, _ = _runtime()
    repository.lines = (
        replace(repository.lines[0], journal_total_credits=Decimal(99)),
        *repository.lines[1:],
    )
    with pytest.raises(ReportingIntegrityError, match="journal_balance"):
        await service.trial_balance(
            cast(Any, object()), context=context, as_of=date(2026, 12, 31)
        )


@pytest.mark.asyncio
async def test_manifest_distinguishes_scope_from_unchanged_ledger_economics() -> None:
    service, repository, context, _, accounts = _runtime()
    # The same posting population can be visible in a single-account branch.
    selected = accounts["receivable"]
    repository.lines = tuple(
        replace(
            row,
            account_id=selected,
            account_code="1100",
            account_name="Receivables",
            classification="asset",
            normal_balance="debit",
        )
        for row in repository.lines
    )

    async def report(account_id: UUID | None = None):
        return await service.general_ledger(
            cast(Any, object()),
            context=context,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            period_id=PERIOD_ID,
            account_id=account_id,
        )

    original = await report()
    filtered = await report(selected)
    repository.report_context = replace(
        repository.report_context, company_timezone="UTC"
    )
    utc = await report(selected)
    repository.period_fact = replace(repository.period_fact, status="closed", version=2)
    closed = await report(selected)
    repository.lines = tuple(
        replace(row, period_name="Updated") for row in repository.lines
    )
    relabeled = await report(selected)
    reports = (original, filtered, utc, closed, relabeled)
    assert len({row.manifest.ledger_cutoff for row in reports}) == 1
    assert len({row.manifest.checksum for row in reports}) == len(reports)
