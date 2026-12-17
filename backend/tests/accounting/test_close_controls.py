from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock
from uuid import UUID

import pytest
from app.accounting.banking_schemas import CashFlowResponse, CashFlowSection
from app.accounting.close_controls import (
    AccountingCloseControlService,
    CanonicalCloseReportEvidenceProvider,
    CanonicalReportEvidence,
    ComparisonState,
    NativePayrollCloseEvidenceProvider,
    ReportFamily,
    ReportLine,
    accounting_close_control_service,
    compare_reports,
)
from app.accounting.router import router

COMPANY_ID = UUID("11111111-1111-4111-8111-111111111111")
DIGEST = "a" * 64


def evidence(
    family: ReportFamily,
    *,
    authority: str,
    total: Decimal = Decimal(100),
    **changes: object,
) -> CanonicalReportEvidence:
    values: dict[str, object] = {
        "authority": authority,
        "available": True,
        "family": family,
        "legal_company_identity": "ALL_COUNTY_PLUMBING_AND_LEAK",
        "company_id": COMPANY_ID,
        "currency": "USD",
        "accounting_basis": "accrual",
        "start_date": date(2026, 5, 1),
        "end_date": date(2026, 5, 31),
        "cutoff": datetime(2026, 5, 31, 23, 59, tzinfo=timezone.utc),
        "timezone": "America/New_York",
        "parameters_digest": DIGEST,
        "report_version": "v1",
        "manifest_digest": DIGEST,
        "provenance": (f"{authority}:report",),
        "total": total,
        "total_debits": total if family is ReportFamily.TRIAL_BALANCE else None,
        "total_credits": total if family is ReportFamily.TRIAL_BALANCE else None,
        "lines": (
            ReportLine(
                identity="4000",
                label="Service revenue",
                amount=total,
                debit=Decimal(0),
                credit=total,
                classification="revenue",
                evidence_reference=f"{authority}:4000",
            ),
        ),
        "bucket_semantics_version": "aging-v1",
        "job_cost_semantics_version": "job-cost-v1",
    }
    values.update(changes)
    return CanonicalReportEvidence.model_validate(values)


@pytest.mark.parametrize("family", list(ReportFamily))
def test_all_report_families_compare_only_canonical_equivalent_evidence(
    family: ReportFamily,
) -> None:
    result = compare_reports(
        family,
        evidence(family, authority="ACP", total=Decimal("103.25")),
        evidence(family, authority="QBO", total=Decimal("100.00")),
    )

    assert result.state is ComparisonState.COMPARABLE
    assert result.difference == Decimal("3.25")
    assert result.lines[0].difference == Decimal("3.25")
    assert result.review_state == "REVIEW_REQUIRED"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"cutoff": datetime(2026, 6, 1, tzinfo=timezone.utc)}, "CUTOFF_MISMATCH"),
        ({"accounting_basis": "cash"}, "ACCOUNTING_BASIS_MISMATCH"),
        ({"currency": "CAD"}, "CURRENCY_MISMATCH"),
        ({"report_version": "v2"}, "SOURCE_REPORT_VERSION_MISMATCH"),
        ({"parameters_digest": "b" * 64}, "REPORT_PARAMETERS_MISMATCH"),
        (
            {"branch_id": UUID("22222222-2222-4222-8222-222222222222")},
            "BRANCH_SCOPE_MISMATCH",
        ),
    ],
)
def test_non_comparable_dimensions_never_produce_difference(
    change: dict[str, object], reason: str
) -> None:
    family = ReportFamily.PROFIT_AND_LOSS
    result = compare_reports(
        family,
        evidence(family, authority="ACP"),
        evidence(family, authority="QBO", **change),
    )

    assert result.state is ComparisonState.NOT_COMPARABLE
    assert reason in result.non_comparable_reasons
    assert result.difference is None
    assert result.lines == ()


def test_unavailable_evidence_is_not_coerced_to_zero() -> None:
    result = compare_reports(
        ReportFamily.CASH_FLOW,
        evidence(ReportFamily.CASH_FLOW, authority="ACP"),
        None,
    )

    assert result.state is ComparisonState.UNAVAILABLE
    assert result.qbo_total is None
    assert result.difference is None
    assert result.non_comparable_reasons == ("QBO_REPORT_UNAVAILABLE",)


def test_trial_balance_preserves_debit_credit_orientation() -> None:
    acp = evidence(ReportFamily.TRIAL_BALANCE, authority="ACP")
    qbo = evidence(ReportFamily.TRIAL_BALANCE, authority="QBO")

    result = compare_reports(ReportFamily.TRIAL_BALANCE, acp, qbo)

    line = result.lines[0]
    assert line.acp_debit == Decimal(0)
    assert line.acp_credit == Decimal(100)
    assert line.qbo_debit == Decimal(0)
    assert line.qbo_credit == Decimal(100)
    assert line.disposition == "MATCHED"
    assert result.acp_balanced is True
    assert result.qbo_balanced is True


def test_aging_and_job_cost_semantics_must_match() -> None:
    aging = compare_reports(
        ReportFamily.AR_AGING,
        evidence(ReportFamily.AR_AGING, authority="ACP"),
        evidence(
            ReportFamily.AR_AGING,
            authority="QBO",
            bucket_semantics_version="aging-v2",
        ),
    )
    costing = compare_reports(
        ReportFamily.JOB_COSTING,
        evidence(ReportFamily.JOB_COSTING, authority="ACP"),
        evidence(
            ReportFamily.JOB_COSTING,
            authority="QBO",
            job_cost_semantics_version="foreign-definition",
        ),
    )

    assert "AGING_BUCKET_SEMANTICS_MISMATCH" in aging.non_comparable_reasons
    assert "JOB_COST_SEMANTICS_MISMATCH" in costing.non_comparable_reasons


def test_operator_routes_are_read_only_server_owned_projections() -> None:
    methods = {
        route.path: route.methods
        for route in router.routes
        if getattr(route, "path", "").startswith("/api/v1/accounting")
    }

    assert methods["/api/v1/accounting/periods/{period_id}/report-comparisons"] == {
        "GET"
    }
    assert methods["/api/v1/accounting/accountant-review"] == {"GET"}
    assert methods["/api/v1/accounting/periods/{period_id}/close-readiness"] == {"GET"}


def balanced_ledger(family: ReportFamily, authority: str) -> CanonicalReportEvidence:
    amount = Decimal("100.00")
    return evidence(
        family,
        authority=authority,
        total=Decimal(0),
        total_debits=amount,
        total_credits=amount,
        lines=(
            ReportLine(
                identity="1000",
                label="Cash",
                amount=amount,
                debit=amount,
                credit=0,
                evidence_reference=f"{authority}:1000",
            ),
            ReportLine(
                identity="4000",
                label="Revenue",
                amount=-amount,
                debit=0,
                credit=amount,
                evidence_reference=f"{authority}:4000",
            ),
        ),
    )


def balanced_sheet(authority: str) -> CanonicalReportEvidence:
    return evidence(
        ReportFamily.BALANCE_SHEET,
        authority=authority,
        lines=(
            ReportLine(
                identity="1000",
                label="Cash",
                classification="asset",
                amount=Decimal(100),
                evidence_reference=f"{authority}:1000",
            ),
            ReportLine(
                identity="current_earnings",
                label="Current earnings",
                classification="current_earnings",
                amount=Decimal(100),
                evidence_reference=f"{authority}:earnings",
            ),
        ),
    )


def test_matching_but_incomplete_balance_sheets_do_not_prove_close():
    sheet = balanced_sheet("ACP")
    family = ReportFamily.BALANCE_SHEET
    assert (
        compare_reports(family, sheet, balanced_sheet("QBO")).review_state == "MATCHED"
    )
    asset, earnings = sheet.lines
    for lines in (
        (asset,),
        (asset, earnings.model_copy(update={"amount": Decimal(99)})),
    ):
        broken = sheet.model_copy(update={"lines": lines})
        assert compare_reports(family, broken, broken).review_state == "REVIEW_REQUIRED"


class MatchingReportProvider:
    async def evidence(self, session, *, context, family, period):
        del session, context, period
        if family in {ReportFamily.GENERAL_LEDGER, ReportFamily.TRIAL_BALANCE}:
            return balanced_ledger(family, "ACP"), balanced_ledger(family, "QBO")
        if family == ReportFamily.BALANCE_SHEET:
            return balanced_sheet("ACP"), balanced_sheet("QBO")
        return evidence(family, authority="ACP"), evidence(family, authority="QBO")


class ReadyPayrollProvider:
    async def readiness(self, session, *, context, period):
        del session, context, period
        return "READY", "payroll-control:digest"


class PayrollProvider:
    def __init__(self, state: str, evidence_reference: str | None) -> None:
        self.state = state
        self.evidence_reference = evidence_reference

    async def readiness(self, session, *, context, period):
        del session, context, period
        return self.state, self.evidence_reference


@pytest.mark.asyncio
async def test_period_is_ready_only_from_complete_server_owned_controls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.accounting.close_controls.opening_control_service.verified_posted_journal",
        AsyncMock(return_value=SimpleNamespace(effective_date=date(2026, 5, 1))),
    )
    period = SimpleNamespace(
        id=UUID("33333333-3333-4333-8333-333333333333"),
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
        status="closing",
        version=4,
    )
    session = AsyncMock()
    empty = SimpleNamespace(all=list)
    session.scalars.side_effect = [empty, empty, empty]
    session.scalar.return_value = SimpleNamespace(
        id=UUID("44444444-4444-4444-8444-444444444444"),
        status="APPLIED",
        applied_journal_id=UUID("55555555-5555-4555-8555-555555555555"),
        applied_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
        evidence_digest="c" * 64,
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=COMPANY_ID, timezone="America/New_York")
    )
    monkeypatch.setattr(
        "app.accounting.close_controls.financial_reporting_repository.context",
        AsyncMock(return_value=SimpleNamespace(currency="USD")),
    )
    service = AccountingCloseControlService(
        MatchingReportProvider(), ReadyPayrollProvider()
    )

    result = await service.readiness(session, context=context, period=period)

    assert result.overall_readiness == "READY"
    assert result.blockers == ()
    assert result.report_comparison_readiness == "READY"
    assert result.payroll_readiness == "READY"


@pytest.mark.asyncio
async def test_period_close_digest_binds_payroll_currency_and_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.accounting.close_controls.opening_control_service.verified_posted_journal",
        AsyncMock(return_value=SimpleNamespace(effective_date=date(2026, 5, 1))),
    )
    period = SimpleNamespace(
        id=UUID("33333333-3333-4333-8333-333333333333"),
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
        status="closing",
        version=4,
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=COMPANY_ID, timezone="America/New_York")
    )

    async def readiness(
        *,
        payroll_state: str = "READY",
        payroll_reference: str = "payroll-control:first",
        currency: str = "USD",
        lifecycle: str = "closing",
    ):
        session = AsyncMock()
        empty = SimpleNamespace(all=list)
        session.scalars.side_effect = [empty, empty, empty]
        session.scalar.return_value = SimpleNamespace(
            id=UUID("44444444-4444-4444-8444-444444444444"),
            status="APPLIED",
            applied_journal_id=UUID("55555555-5555-4555-8555-555555555555"),
            applied_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
            evidence_digest="c" * 64,
            cutoff_at=datetime(2026, 5, 31, 23, 59, tzinfo=timezone.utc),
        )
        monkeypatch.setattr(
            "app.accounting.close_controls.financial_reporting_repository.context",
            AsyncMock(return_value=SimpleNamespace(currency=currency)),
        )
        return await AccountingCloseControlService(
            MatchingReportProvider(),
            PayrollProvider(payroll_state, payroll_reference),
        ).readiness(
            session,
            context=context,
            period=SimpleNamespace(**{**period.__dict__, "status": lifecycle}),
        )

    baseline = await readiness()
    changed_payroll = await readiness(payroll_reference="payroll-control:second")
    changed_currency = await readiness(currency="CAD")
    changed_lifecycle = await readiness(lifecycle="reopened")
    changed_blocker_evidence = await readiness(
        payroll_state="HELD",
        payroll_reference="payroll-control:held",
    )

    assert baseline.overall_readiness == "READY"
    assert changed_blocker_evidence.overall_readiness == "BLOCKED"
    assert (
        len(
            {
                baseline.evidence_digest,
                changed_payroll.evidence_digest,
                changed_currency.evidence_digest,
                changed_lifecycle.evidence_digest,
                changed_blocker_evidence.evidence_digest,
            }
        )
        == 5
    )


@pytest.mark.asyncio
async def test_period_close_exception_query_is_bound_to_exact_company_and_period() -> (
    None
):
    company_id = UUID("77777777-7777-4777-8777-777777777777")
    period_id = UUID("88888888-8888-4888-8888-888888888888")
    captured: list[object] = []
    criteria: list[object] = []

    class Query:
        def where(self, *values):
            criteria.extend(values)
            return self

    class Session:
        async def scalars(self, statement):
            captured.append(statement)
            return SimpleNamespace(all=list)

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(
            "app.accounting.close_controls.select", lambda _model: Query()
        )
        rows = await AccountingCloseControlService._period_close_exceptions(
            Session(),  # type: ignore[arg-type]
            company_id=company_id,
            period_id=period_id,
        )

    assert rows == ()
    assert isinstance(captured[0], Query)
    bindings = {
        getattr(getattr(item, "left", None), "key", None): getattr(
            getattr(item, "right", None), "value", None
        )
        for item in criteria
    }
    assert bindings["company_id"] == company_id
    assert bindings["period_id"] == period_id


@pytest.mark.asyncio
async def test_period_close_exception_does_not_block_a_different_period() -> None:
    company_id = UUID("77777777-7777-4777-8777-777777777777")
    blocked_period = UUID("88888888-8888-4888-8888-888888888888")
    other_period = UUID("99999999-9999-4999-8999-999999999999")
    blocker = SimpleNamespace(exception_identity="period:blocked")

    class Query:
        def __init__(self) -> None:
            self.criteria: tuple[object, ...] = ()

        def where(self, *values):
            self.criteria = values
            return self

    class Session:
        async def scalars(self, statement):
            values = {
                getattr(getattr(item, "left", None), "key", None): getattr(
                    getattr(item, "right", None), "value", None
                )
                for item in statement.criteria
            }
            rows = [blocker] if values.get("period_id") == blocked_period else []
            return SimpleNamespace(all=lambda: rows)

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(
            "app.accounting.close_controls.select", lambda _model: Query()
        )
        blocked = await AccountingCloseControlService._period_close_exceptions(
            Session(),  # type: ignore[arg-type]
            company_id=company_id,
            period_id=blocked_period,
        )
        unrelated = await AccountingCloseControlService._period_close_exceptions(
            Session(),  # type: ignore[arg-type]
            company_id=company_id,
            period_id=other_period,
        )

    assert blocked == (blocker,)
    assert unrelated == ()


@pytest.mark.asyncio
async def test_missing_server_evidence_remains_blocking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    period = SimpleNamespace(
        id=UUID("44444444-4444-4444-8444-444444444444"),
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 30),
        status="closing",
        version=2,
    )
    session = AsyncMock()
    empty = SimpleNamespace(all=list)
    session.scalars.side_effect = [empty, empty, empty]
    session.scalar.return_value = None
    context = SimpleNamespace(
        company=SimpleNamespace(id=COMPANY_ID, timezone="America/New_York")
    )
    monkeypatch.setattr(
        "app.accounting.close_controls.financial_reporting_repository.context",
        AsyncMock(return_value=None),
    )

    result = await AccountingCloseControlService().readiness(
        session, context=context, period=period
    )

    assert result.overall_readiness == "BLOCKED"
    assert result.currency == "UNAVAILABLE"
    assert result.payroll_readiness == "UNAVAILABLE"
    assert {item.family for item in result.blockers} >= {
        "opening_equity",
        "payroll",
        "trial_balance",
        "profit_and_loss",
        "balance_sheet",
        "general_ledger",
        "ar_aging",
        "ap_aging",
        "cash_flow",
        "job_costing",
    }


@pytest.mark.asyncio
async def test_native_trial_balance_is_adapted_to_canonical_close_evidence() -> None:
    account_id = UUID("55555555-5555-4555-8555-555555555555")
    report = SimpleNamespace(
        quality=SimpleNamespace(control_state=None),
        manifest=SimpleNamespace(
            currency="USD",
            checksum="b" * 64,
            report_name="trial_balance",
        ),
        total_ending_balance=Decimal(0),
        total_debits=Decimal("250.00"),
        total_credits=Decimal("250.00"),
        rows=(
            SimpleNamespace(
                account_id=account_id,
                code="1000",
                name="Cash",
                ending_balance=Decimal("250.00"),
                debits=Decimal("250.00"),
                credits=Decimal(0),
                classification="asset",
            ),
        ),
    )
    financial_service = SimpleNamespace(trial_balance=AsyncMock(return_value=report))
    provider = CanonicalCloseReportEvidenceProvider(
        financial_service=financial_service  # type: ignore[arg-type]
    )
    period = SimpleNamespace(
        id=UUID("66666666-6666-4666-8666-666666666666"),
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )
    context = SimpleNamespace(
        company=SimpleNamespace(
            id=COMPANY_ID,
            code="ALL_COUNTY",
            timezone="America/New_York",
        )
    )

    native, qbo = await provider.evidence(
        AsyncMock(),
        context=context,  # type: ignore[arg-type]
        family=ReportFamily.TRIAL_BALANCE,
        period=period,  # type: ignore[arg-type]
    )

    assert qbo is None
    assert native is not None
    assert native.authority == "twelvehats_native_accounting"
    assert native.total_debits == native.total_credits == Decimal("250.00")
    assert native.lines[0].identity == str(account_id)
    financial_service.trial_balance.assert_awaited_once_with(
        ANY,
        context=context,
        as_of=period.end_date,
        start_date=period.start_date,
        period_id=period.id,
    )
    report.quality.control_state = "difference"
    rejected, _ = await provider.evidence(
        AsyncMock(),
        context=context,  # type: ignore[arg-type]
        family=ReportFamily.TRIAL_BALANCE,
        period=period,  # type: ignore[arg-type]
    )
    assert rejected is None


@pytest.mark.asyncio
async def test_complete_cash_flow_is_sealed_as_canonical_close_evidence() -> None:
    branch_id = UUID("22222222-2222-4222-8222-222222222222")
    account_id = UUID("33333333-3333-4333-8333-333333333333")
    ledger_id = UUID("44444444-4444-4444-8444-444444444444")
    reconciliation_id = UUID("55555555-5555-4555-8555-555555555555")
    journal_id = UUID("66666666-6666-4666-8666-666666666666")
    report = CashFlowResponse(
        period_start=date(2026, 5, 1),
        period_end=date(2026, 5, 31),
        basis="posted_cash_movement",
        cutoff=date(2026, 5, 31),
        currency="USD",
        completeness="COMPLETE",
        beginning_cash=Decimal("100.00"),
        operating_activities=CashFlowSection(
            amount=Decimal("25.00"), journal_ids=(journal_id,)
        ),
        investing_activities=CashFlowSection(amount=Decimal(0), journal_ids=()),
        financing_activities=CashFlowSection(amount=Decimal(0), journal_ids=()),
        unclassified_amount=Decimal(0),
        unclassified_journal_ids=(),
        net_change=Decimal("25.00"),
        ending_cash=Decimal("125.00"),
        canonical_bank_cash=Decimal("125.00"),
        difference=Decimal(0),
        tie_status="TIED",
    )
    banking_service = SimpleNamespace(cash_flow=AsyncMock(return_value=report))
    account = SimpleNamespace(
        id=account_id,
        ledger_account_id=ledger_id,
        currency="USD",
        source_digest="a" * 64,
    )
    reconciliation = SimpleNamespace(
        id=reconciliation_id,
        bank_account_id=account_id,
        statement_identity="chase-statement-2026-05",
        evidence_digest="b" * 64,
        ending_balance=Decimal("125.00"),
    )
    session = AsyncMock()
    session.scalars.side_effect = [
        SimpleNamespace(all=lambda: [account]),
        SimpleNamespace(all=lambda: [reconciliation]),
    ]
    provider = CanonicalCloseReportEvidenceProvider(
        banking_service=banking_service  # type: ignore[arg-type]
    )
    period = SimpleNamespace(
        id=UUID("77777777-7777-4777-8777-777777777777"),
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )
    context = SimpleNamespace(
        company=SimpleNamespace(
            id=COMPANY_ID, code="ALL_COUNTY", timezone="America/New_York"
        ),
        membership=SimpleNamespace(has_all_branch_access=True),
        authorized_branches=(SimpleNamespace(id=branch_id),),
    )

    native, _ = await provider.evidence(
        session,
        context=context,  # type: ignore[arg-type]
        family=ReportFamily.CASH_FLOW,
        period=period,  # type: ignore[arg-type]
    )

    assert native is not None
    assert native.accounting_basis == "posted_cash_movement"
    assert native.total == Decimal("25.00")
    assert native.lines[0].evidence_reference.startswith("native-cash-flow:operating:")
    assert f"native-bank-account:{account_id}:{'a' * 64}" in native.provenance
    assert (
        f"native-bank-reconciliation:{reconciliation_id}:{'b' * 64}"
        in native.provenance
    )
    assert f"native-journal:{journal_id}" in native.provenance
    banking_service.cash_flow.assert_awaited_once_with(
        session,
        company_id=COMPANY_ID,
        period_start=period.start_date,
        period_end=period.end_date,
        basis="posted_cash_movement",
    )


@pytest.mark.asyncio
async def test_cash_flow_close_evidence_fails_closed_without_complete_tie() -> None:
    report = CashFlowResponse(
        period_start=date(2026, 5, 1),
        period_end=date(2026, 5, 31),
        basis="posted_cash_movement",
        cutoff=date(2026, 5, 31),
        currency="USD",
        completeness="PARTIAL",
        beginning_cash=Decimal(0),
        operating_activities=CashFlowSection(amount=Decimal(0), journal_ids=()),
        investing_activities=CashFlowSection(amount=Decimal(0), journal_ids=()),
        financing_activities=CashFlowSection(amount=Decimal(0), journal_ids=()),
        unclassified_amount=Decimal(0),
        unclassified_journal_ids=(),
        net_change=Decimal(0),
        ending_cash=Decimal(0),
        canonical_bank_cash=None,
        difference=None,
        tie_status="UNAVAILABLE",
    )
    provider = CanonicalCloseReportEvidenceProvider(
        banking_service=SimpleNamespace(  # type: ignore[arg-type]
            cash_flow=AsyncMock(return_value=report)
        )
    )
    context = SimpleNamespace(
        company=SimpleNamespace(
            id=COMPANY_ID, code="ALL_COUNTY", timezone="America/New_York"
        ),
        membership=SimpleNamespace(has_all_branch_access=True),
        authorized_branches=(
            SimpleNamespace(id=UUID("22222222-2222-4222-8222-222222222222")),
        ),
    )
    period = SimpleNamespace(
        id=UUID("77777777-7777-4777-8777-777777777777"),
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )

    native, _ = await provider.evidence(
        AsyncMock(),
        context=context,  # type: ignore[arg-type]
        family=ReportFamily.CASH_FLOW,
        period=period,  # type: ignore[arg-type]
    )

    assert native is None


def test_registered_qbo_general_ledger_is_digest_bound(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setattr(
        "app.accounting.close_controls.project_registered_general_ledger_period",
        lambda **kwargs: {
            "control_id": "qbo-gl-2026-05",
            "registration_sha256": "c" * 64,
            "raw_sha256": "d" * 64,
            "source_reported_row_amount_sum": "125.50",
            "company_id": str(COMPANY_ID),
            "legal_company_identity": "ALL_COUNTY",
            "timezone": "America/New_York",
            "currency": "USD",
        },
    )
    provider = CanonicalCloseReportEvidenceProvider(qbo_evidence_root=tmp_path)
    period = SimpleNamespace(
        id=UUID("77777777-7777-4777-8777-777777777777"),
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )
    context = SimpleNamespace(
        company=SimpleNamespace(
            id=COMPANY_ID,
            code="ALL_COUNTY",
            timezone="America/New_York",
        )
    )

    evidence_row = provider._qbo(
        context=context,  # type: ignore[arg-type]
        family=ReportFamily.GENERAL_LEDGER,
        period=period,  # type: ignore[arg-type]
    )

    assert evidence_row is not None
    assert evidence_row.total == Decimal("125.50")
    assert evidence_row.manifest_digest == "d" * 64
    assert evidence_row.provenance == (
        "qbo-control:qbo-gl-2026-05",
        f"qbo-registration:{'c' * 64}",
        f"qbo-raw:{'d' * 64}",
    )


def test_registered_qbo_general_ledger_without_sealed_tenant_scope_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setattr(
        "app.accounting.close_controls.project_registered_general_ledger_period",
        lambda **kwargs: {
            "control_id": "qbo-gl-2026-05",
            "registration_sha256": "c" * 64,
            "raw_sha256": "d" * 64,
            "source_reported_row_amount_sum": "125.50",
        },
    )
    provider = CanonicalCloseReportEvidenceProvider(qbo_evidence_root=tmp_path)
    period = SimpleNamespace(
        id=UUID("77777777-7777-4777-8777-777777777777"),
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )
    context = SimpleNamespace(
        company=SimpleNamespace(
            id=COMPANY_ID,
            code="ALL_COUNTY",
            timezone="America/New_York",
        )
    )

    evidence_row = provider._qbo(
        context=context,  # type: ignore[arg-type]
        family=ReportFamily.GENERAL_LEDGER,
        period=period,  # type: ignore[arg-type]
    )

    assert evidence_row is None


@pytest.mark.asyncio
async def test_payroll_close_requires_terminal_run_and_posted_accrual() -> None:
    pay_period_id = UUID("88888888-8888-4888-8888-888888888888")
    run_id = UUID("99999999-9999-4999-8999-999999999999")
    period_id = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    journal_id = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    source_event_id = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
    posted_at = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    pay_period = SimpleNamespace(id=pay_period_id, period_end=date(2026, 5, 31))
    run = SimpleNamespace(id=run_id, run_digest="e" * 64)
    close = SimpleNamespace(prior_run_digest="e" * 64, close_digest="f" * 64)
    posting = SimpleNamespace(
        lifecycle="posted",
        posted_at=posted_at,
        fact_digest="1" * 64,
        source_digest="2" * 64,
        source_type="payroll_run",
        source_id=run_id,
        source_event_id=source_event_id,
        currency="USD",
        journal_id=journal_id,
        journal_version=4,
    )
    journal = SimpleNamespace(
        id=journal_id,
        company_id=COMPANY_ID,
        period_id=period_id,
        status="posted",
        effective_date=date(2026, 5, 31),
        currency="USD",
        source_system="acp_enterprise",
        source_type="payroll_run",
        source_identity=f"payroll_run:{run_id}:{source_event_id}",
        source_digest="1" * 64,
        version=4,
        posted_at=posted_at,
    )
    approval = SimpleNamespace(
        company_id=COMPANY_ID,
        journal_id=journal_id,
        approval_type="journal",
        evidence_digest="2" * 64,
    )
    rows = [
        SimpleNamespace(all=lambda: [pay_period]),
        SimpleNamespace(all=lambda: [run]),
    ]
    session = AsyncMock()
    session.scalars.side_effect = rows
    session.scalar.side_effect = [close, None]
    session.execute.return_value = SimpleNamespace(
        one_or_none=lambda: (posting, journal, approval)
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=COMPANY_ID, timezone="America/New_York")
    )
    period = SimpleNamespace(
        id=period_id,
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )

    state, reference = await NativePayrollCloseEvidenceProvider().readiness(
        session,
        context=context,  # type: ignore[arg-type]
        period=period,  # type: ignore[arg-type]
    )

    assert state == "READY"
    assert reference is not None and reference.startswith("payroll-close:")

    posting.lifecycle = "superseded"
    session.scalars.side_effect = [
        SimpleNamespace(all=lambda: [pay_period]),
        SimpleNamespace(all=lambda: [run]),
    ]
    session.scalar.side_effect = [close]

    state, reference = await NativePayrollCloseEvidenceProvider().readiness(
        session,
        context=context,  # type: ignore[arg-type]
        period=period,  # type: ignore[arg-type]
    )

    assert state == "NOT_READY"
    assert reference == f"payroll-run:{run_id}:posting-not-current"


@pytest.mark.asyncio
async def test_payroll_close_rejects_posted_journal_reversal() -> None:
    pay_period_id = UUID("88888888-8888-4888-8888-888888888888")
    run_id = UUID("99999999-9999-4999-8999-999999999999")
    period_id = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    journal_id = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    reversal_id = UUID("dddddddd-dddd-4ddd-8ddd-dddddddddddd")
    source_event_id = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
    posted_at = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    pay_period = SimpleNamespace(id=pay_period_id, period_end=date(2026, 5, 31))
    run = SimpleNamespace(id=run_id, run_digest="e" * 64)
    close = SimpleNamespace(prior_run_digest="e" * 64, close_digest="f" * 64)
    posting = SimpleNamespace(
        lifecycle="posted",
        posted_at=posted_at,
        fact_digest="1" * 64,
        source_digest="2" * 64,
        source_type="payroll_run",
        source_id=run_id,
        source_event_id=source_event_id,
        currency="USD",
        journal_id=journal_id,
        journal_version=4,
    )
    journal = SimpleNamespace(
        id=journal_id,
        company_id=COMPANY_ID,
        period_id=period_id,
        status="posted",
        effective_date=date(2026, 5, 31),
        currency="USD",
        source_system="acp_enterprise",
        source_type="payroll_run",
        source_identity=f"payroll_run:{run_id}:{source_event_id}",
        source_digest="1" * 64,
        version=4,
        posted_at=posted_at,
    )
    approval = SimpleNamespace(
        company_id=COMPANY_ID,
        journal_id=journal_id,
        approval_type="journal",
        evidence_digest="2" * 64,
    )
    session = AsyncMock()
    session.scalars.side_effect = [
        SimpleNamespace(all=lambda: [pay_period]),
        SimpleNamespace(all=lambda: [run]),
    ]
    session.scalar.side_effect = [close, reversal_id]
    session.execute.return_value = SimpleNamespace(
        one_or_none=lambda: (posting, journal, approval)
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=COMPANY_ID, timezone="America/New_York")
    )
    period = SimpleNamespace(
        id=period_id,
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )

    state, reference = await NativePayrollCloseEvidenceProvider().readiness(
        session,
        context=context,  # type: ignore[arg-type]
        period=period,  # type: ignore[arg-type]
    )

    assert state == "NOT_READY"
    assert reference == f"payroll-run:{run_id}:journal-reversed"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("journal_change", "approval_change"),
    [
        ({"source_digest": "3" * 64}, {}),
        ({"period_id": UUID("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")}, {}),
        ({}, {"evidence_digest": "4" * 64}),
    ],
)
async def test_payroll_close_rejects_mismatched_journal_evidence(
    journal_change: dict[str, object], approval_change: dict[str, object]
) -> None:
    pay_period_id = UUID("88888888-8888-4888-8888-888888888888")
    run_id = UUID("99999999-9999-4999-8999-999999999999")
    period_id = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    journal_id = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    source_event_id = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
    posted_at = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    posting = SimpleNamespace(
        lifecycle="posted",
        posted_at=posted_at,
        fact_digest="1" * 64,
        source_digest="2" * 64,
        source_type="payroll_run",
        source_id=run_id,
        source_event_id=source_event_id,
        currency="USD",
        journal_id=journal_id,
        journal_version=4,
    )
    journal_values: dict[str, object] = {
        "id": journal_id,
        "company_id": COMPANY_ID,
        "period_id": period_id,
        "status": "posted",
        "effective_date": date(2026, 5, 31),
        "currency": "USD",
        "source_system": "acp_enterprise",
        "source_type": "payroll_run",
        "source_identity": f"payroll_run:{run_id}:{source_event_id}",
        "source_digest": "1" * 64,
        "version": 4,
        "posted_at": posted_at,
    }
    journal_values.update(journal_change)
    approval_values: dict[str, object] = {
        "company_id": COMPANY_ID,
        "journal_id": journal_id,
        "approval_type": "journal",
        "evidence_digest": "2" * 64,
    }
    approval_values.update(approval_change)
    session = AsyncMock()
    session.scalars.side_effect = [
        SimpleNamespace(
            all=lambda: [
                SimpleNamespace(id=pay_period_id, period_end=date(2026, 5, 31))
            ]
        ),
        SimpleNamespace(all=lambda: [SimpleNamespace(id=run_id, run_digest="e" * 64)]),
    ]
    session.scalar.return_value = SimpleNamespace(
        prior_run_digest="e" * 64, close_digest="f" * 64
    )
    session.execute.return_value = SimpleNamespace(
        one_or_none=lambda: (
            posting,
            SimpleNamespace(**journal_values),
            SimpleNamespace(**approval_values),
        )
    )
    period = SimpleNamespace(
        id=period_id,
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )

    state, reference = await NativePayrollCloseEvidenceProvider().readiness(
        session,
        context=SimpleNamespace(  # type: ignore[arg-type]
            company=SimpleNamespace(id=COMPANY_ID, timezone="America/New_York")
        ),
        period=period,  # type: ignore[arg-type]
    )

    assert state == "CONFLICT"
    assert reference == f"payroll-run:{run_id}:journal-evidence-conflict"


def test_production_close_service_uses_native_fail_closed_adapters() -> None:
    assert isinstance(
        accounting_close_control_service.provider,
        CanonicalCloseReportEvidenceProvider,
    )
    assert isinstance(
        accounting_close_control_service.payroll_provider,
        NativePayrollCloseEvidenceProvider,
    )


@pytest.mark.parametrize(
    "family", [ReportFamily.TRIAL_BALANCE, ReportFamily.GENERAL_LEDGER]
)
def test_net_zero_cannot_hide_ledger_variance(family):
    native = balanced_ledger(family, "ACP")
    source = balanced_ledger(family, "QBO")
    baseline = compare_reports(family, native, source)
    assert baseline.review_state == "MATCHED"
    for update in (
        {"total_credits": Decimal("100.01")},
        {"total_debits": Decimal(101), "total_credits": Decimal(101)},
        {"lines": ()},
        {"lines": (source.lines[0], source.lines[0], source.lines[1])},
        {
            "lines": (
                source.lines[0].model_copy(update={"classification": "expense"}),
                source.lines[1],
            )
        },
    ):
        changed = source.model_copy(update=update)
        result = compare_reports(family, native, changed)
        assert result.review_state == "REVIEW_REQUIRED"
        assert result.evidence_digest != baseline.evidence_digest
        if "lines" not in update:
            # The same corrupted rollup on both sides must still fail the detail tie.
            assert (
                compare_reports(
                    family, native.model_copy(update=update), changed
                ).review_state
                == "REVIEW_REQUIRED"
            )


def test_duplicate_identifiers_and_wrong_family_do_not_collapse_into_a_match():
    family = ReportFamily.PROFIT_AND_LOSS
    native = evidence(family, authority="ACP")
    source = evidence(family, authority="QBO")
    duplicate = source.lines[0].model_copy(update={"amount": Decimal("12.34")})
    result = compare_reports(
        family, native, source.model_copy(update={"lines": (duplicate, *source.lines)})
    )
    assert result.non_comparable_reasons == ("QBO_AMBIGUOUS_LINE_IDENTITY",)
    assert result.difference is None
    assert (
        compare_reports(ReportFamily.CASH_FLOW, native, source).state
        == ComparisonState.NOT_COMPARABLE
    )


@pytest.mark.parametrize("family", list(ReportFamily))
def test_pinned_report_requires_exact_source_and_scope(tmp_path, family):
    from hashlib import sha256

    from app.accounting.close_controls import (
        CANONICAL_CLOSE_REPORT_VERSION,
        _close_cutoff,
    )

    directory = tmp_path / "close-reports-v1"
    directory.mkdir()
    period = SimpleNamespace(start_date=date(2026, 5, 1), end_date=date(2026, 5, 31))
    company = SimpleNamespace(
        id=COMPANY_ID, code="ALL_COUNTY_PLUMBING_AND_LEAK", timezone="America/New_York"
    )
    context = SimpleNamespace(company=company)
    raw = b"synthetic source report"
    digest = sha256(raw).hexdigest()
    source = directory / f"{digest}.raw"
    source.write_bytes(raw)
    as_of = family in {
        ReportFamily.BALANCE_SHEET,
        ReportFamily.AP_AGING,
        ReportFamily.AR_AGING,
    }
    report = evidence(
        family,
        authority="quickbooks_online_sealed_source",
        manifest_digest=digest,
        report_version=CANONICAL_CLOSE_REPORT_VERSION,
        start_date=None if as_of else period.start_date,
        cutoff=_close_cutoff(period, company.timezone),
    )
    key = f"{company.id}/{period.start_date}/{period.end_date}/{family.value}"

    def read(payload):
        pin = sha256(payload).hexdigest()
        path = directory / f"{pin}.json"
        path.write_bytes(payload)
        provider = CanonicalCloseReportEvidenceProvider(
            qbo_evidence_root=tmp_path, qbo_report_pins={key: pin}
        )
        return provider, path

    def lookup(provider):
        return provider._qbo(context=context, family=family, period=period)

    payload = report.model_dump_json().encode()
    provider, path = read(payload)
    admitted = lookup(provider)
    assert admitted is not None
    assert admitted.lines == report.lines
    assert admitted.provenance[-1] == f"qbo-close-report-v1:{path.stem}"
    source.write_bytes(b"changed")
    assert lookup(provider) is None
    source.write_bytes(raw)
    path.write_bytes(payload + b" ")
    assert lookup(provider) is None
    for change in (
        {"company_id": UUID(int=1)},
        {"branch_id": UUID(int=2)},
        {"authority": "twelvehats_native_accounting"},
        {"report_version": "obsolete"},
        {"end_date": date(2026, 6, 1)},
        {"lines": ()},
    ):
        invalid, _ = read(report.model_copy(update=change).model_dump_json().encode())
        assert lookup(invalid) is None
    duplicate, _ = read(b'{"company_id": "other",' + payload[1:])
    with pytest.raises(ValueError, match="Ambiguous"):
        lookup(duplicate)
