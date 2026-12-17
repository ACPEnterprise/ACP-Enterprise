import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.financial_reporting.contracts import (
    AccountBalanceRow,
    BalanceSheetResult,
    GeneralLedgerResult,
    GeneralLedgerRow,
    IncomeStatementResult,
    ReportManifest,
    ReportQuality,
    ReportScope,
    StatementRow,
    TrialBalanceResult,
)
from app.financial_reporting.errors import (
    ReportingIntegrityError,
    ReportingNotFound,
    ReportingRequestError,
)
from app.financial_reporting.repository import (
    FinancialReportingRepository,
    LedgerLineFact,
    PeriodFact,
    ReportingContextFact,
    ReportingQualityFact,
    financial_reporting_repository,
)
from app.financial_reporting.source_control import source_quality
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

DEFINITION_VERSION = "acc-rpt-1.2"
ZERO = Decimal(0)


@dataclass(slots=True)
class _Balance:
    account_id: UUID
    code: str
    name: str
    classification: str
    normal_balance: str
    status: str
    beginning: Decimal = ZERO
    debits: Decimal = ZERO
    credits: Decimal = ZERO

    @property
    def ending(self) -> Decimal:
        return self.beginning + self.debits - self.credits


class FinancialReportingService:
    def __init__(self, repository: FinancialReportingRepository | None = None) -> None:
        self.repository = repository or financial_reporting_repository

    async def trial_balance(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        as_of: date,
        start_date: date | None = None,
        branch_id: UUID | None = None,
        period_id: UUID | None = None,
    ) -> TrialBalanceResult:
        report_context, quality_fact, period, lines = await self._facts(
            session,
            context=context,
            as_of=as_of,
            start_date=start_date,
            branch_id=branch_id,
            period_id=period_id,
        )
        balances = self._balances(lines, start_date=start_date)
        rows = tuple(self._account_row(row) for row in balances)
        quality = self._quality(quality_fact, as_of=as_of)
        total_beginning = sum((row.beginning_balance for row in rows), ZERO)
        total_debits = sum((row.debits for row in rows), ZERO)
        total_credits = sum((row.credits for row in rows), ZERO)
        total_ending = sum((row.ending_balance for row in rows), ZERO)
        if total_debits != total_credits or total_ending != ZERO:
            raise ReportingIntegrityError("trial_balance_not_balanced")
        return TrialBalanceResult(
            scope=self._scope(context, branch_id),
            manifest=self._manifest(
                "trial_balance",
                report_context,
                quality,
                lines,
                context,
                start_date,
                as_of,
                branch_id,
                period,
            ),
            quality=quality,
            rows=rows,
            total_beginning_balance=total_beginning,
            total_debits=total_debits,
            total_credits=total_credits,
            total_ending_balance=total_ending,
        )

    async def balance_sheet(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        as_of: date,
        branch_id: UUID | None = None,
        period_id: UUID | None = None,
    ) -> BalanceSheetResult:
        report_context, quality_fact, period, lines = await self._facts(
            session,
            context=context,
            as_of=as_of,
            start_date=None,
            branch_id=branch_id,
            period_id=period_id,
        )
        balances = self._balances(lines, start_date=None)
        assets = self._statement_rows(balances, "asset")
        liabilities = self._statement_rows(balances, "liability")
        equity = self._statement_rows(balances, "equity")
        revenue = self._statement_rows(balances, "revenue")
        expenses = self._statement_rows(balances, "expense")
        total_assets = sum((row.amount for row in assets), ZERO)
        total_liabilities = sum((row.amount for row in liabilities), ZERO)
        total_equity = sum((row.amount for row in equity), ZERO)
        current_earnings = sum((row.amount for row in revenue), ZERO) - sum(
            (row.amount for row in expenses), ZERO
        )
        right_side = total_liabilities + total_equity + current_earnings
        quality = self._quality(quality_fact, as_of=as_of)
        if total_assets != right_side:
            raise ReportingIntegrityError("balance_sheet_equation_failed")
        return BalanceSheetResult(
            scope=self._scope(context, branch_id),
            manifest=self._manifest(
                "balance_sheet",
                report_context,
                quality,
                lines,
                context,
                None,
                as_of,
                branch_id,
                period,
            ),
            quality=quality,
            assets=assets,
            liabilities=liabilities,
            equity=equity,
            total_assets=total_assets,
            total_liabilities=total_liabilities,
            total_equity=total_equity,
            current_earnings=current_earnings,
            liabilities_equity_and_current_earnings=right_side,
        )

    async def income_statement(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        start_date: date,
        end_date: date,
        branch_id: UUID | None = None,
        period_id: UUID | None = None,
    ) -> IncomeStatementResult:
        report_context, quality_fact, period, lines = await self._facts(
            session,
            context=context,
            as_of=end_date,
            start_date=start_date,
            branch_id=branch_id,
            period_id=period_id,
        )
        balances = self._balances(lines, start_date=start_date)
        revenue = self._statement_rows(balances, "revenue", activity_only=True)
        expenses = self._statement_rows(balances, "expense", activity_only=True)
        total_revenue = sum((row.amount for row in revenue), ZERO)
        total_expenses = sum((row.amount for row in expenses), ZERO)
        quality = self._quality(quality_fact, as_of=end_date, activity=True)
        return IncomeStatementResult(
            scope=self._scope(context, branch_id),
            manifest=self._manifest(
                "income_statement",
                report_context,
                quality,
                lines,
                context,
                start_date,
                end_date,
                branch_id,
                period,
            ),
            quality=quality,
            revenue=revenue,
            expenses=expenses,
            total_revenue=total_revenue,
            total_expenses=total_expenses,
            net_income=total_revenue - total_expenses,
        )

    async def general_ledger(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        start_date: date,
        end_date: date,
        branch_id: UUID | None = None,
        period_id: UUID | None = None,
        account_id: UUID | None = None,
    ) -> GeneralLedgerResult:
        report_context, quality_fact, period, all_lines = await self._facts(
            session,
            context=context,
            as_of=end_date,
            start_date=start_date,
            branch_id=branch_id,
            period_id=period_id,
        )
        account_lines = tuple(
            line
            for line in all_lines
            if account_id is None or line.account_id == account_id
        )
        if account_id is not None and not account_lines:
            raise ReportingNotFound("Accounting account was not found in report scope")
        beginning = sum(
            (
                line.debit - line.credit
                for line in account_lines
                if line.effective_date < start_date
            ),
            ZERO,
        )
        running: dict[UUID, Decimal] = defaultdict(lambda: ZERO)
        for line in account_lines:
            if line.effective_date < start_date:
                running[line.account_id] += line.debit - line.credit
        detail: list[GeneralLedgerRow] = []
        for line in account_lines:
            if line.effective_date < start_date:
                continue
            running[line.account_id] += line.debit - line.credit
            detail.append(self._detail_row(line, running[line.account_id]))
        rows = tuple(detail)
        total_debits = sum((row.debit for row in rows), ZERO)
        total_credits = sum((row.credit for row in rows), ZERO)
        quality = self._quality(quality_fact, as_of=end_date, activity=True)
        return GeneralLedgerResult(
            scope=self._scope(context, branch_id),
            manifest=self._manifest(
                "general_ledger",
                report_context,
                quality,
                account_lines,
                context,
                start_date,
                end_date,
                branch_id,
                period,
                account_id=account_id,
            ),
            quality=quality,
            account_id=account_id,
            beginning_balance=beginning,
            total_debits=total_debits,
            total_credits=total_credits,
            ending_balance=beginning + total_debits - total_credits,
            rows=rows,
        )

    async def _facts(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        as_of: date,
        start_date: date | None,
        branch_id: UUID | None,
        period_id: UUID | None,
    ) -> tuple[
        ReportingContextFact,
        ReportingQualityFact,
        PeriodFact | None,
        tuple[LedgerLineFact, ...],
    ]:
        if not context.has_permission(AccountingPermission.REPORT_READ):
            raise ReportingNotFound("Financial report was not found")
        if start_date is not None and start_date > as_of:
            raise ReportingRequestError("Report start date must not follow end date")
        if branch_id is None and not context.membership.has_all_branch_access:
            raise ReportingRequestError(
                "Branch-restricted report access requires an explicit Branch"
            )
        if branch_id is not None and not context.can_access_branch(branch_id):
            raise ReportingNotFound("Financial report Branch was not found")
        report_context = await self.repository.context(session, context.company.id)
        if report_context is None:
            raise ReportingNotFound("Active Accounting reporting context was not found")
        quality = await self.repository.quality(session, context.company.id)
        period = None
        if period_id is not None:
            period = await self.repository.period(
                session, context.company.id, period_id
            )
            if period is None:
                raise ReportingNotFound("Accounting period was not found")
            expected_start = period.start_date if start_date is not None else None
            if period.end_date != as_of or expected_start != start_date:
                raise ReportingRequestError(
                    "Period report dates must equal Accounting period boundaries"
                )
        lines = await self.repository.ledger_lines(
            session,
            company_id=context.company.id,
            as_of=as_of,
            branch_id=None,
        )
        self._validate_integrity(lines, report_context)
        if branch_id is not None:
            lines = tuple(line for line in lines if line.branch_id == branch_id)
        quality = await source_quality(
            session,
            fact=quality,
            chart=report_context,
            branch_id=branch_id,
            as_of=as_of,
            lines=lines,
        )
        return report_context, quality, period, lines

    @staticmethod
    def _quality(
        fact: ReportingQualityFact, *, as_of: date, activity: bool = False
    ) -> ReportQuality:
        # A registered source population proves evidence custody, not population
        # completeness or a source-to-ledger tie.  Do not manufacture those
        # stronger assertions.  Active exceptions make the known incompleteness
        # and required review explicit.
        if fact.source_population_count == 0:
            completeness = "unknown"
            freshness = "unknown"
        else:
            completeness = "partial"
            freshness = (
                "current"
                if fact.latest_source_as_of is not None
                and fact.latest_source_as_of.date() >= as_of
                else "stale"
            )
        reconciliation = "review_required" if fact.active_exception_count else "unknown"
        review = "required" if fact.active_exception_count else "unreviewed"
        verified = fact.control_state == "matched"
        if verified:
            completeness = "complete"
            freshness = "current"
            reconciliation = "not_applicable" if activity else "reconciled"
            # All exceptions applicable to this control have already been checked.
            # Company-wide exception counts remain disclosed independently.
            review = "not_required"
        elif fact.control_state:
            reconciliation = "review_required"
            review = "required"
        return ReportQuality(
            control_state=fact.control_state,
            control_digest=fact.control_digest,
            control_version=fact.control_version,
            completeness=completeness,
            freshness=freshness,
            reconciliation=reconciliation,
            integrity="passed",
            review=review,
            variance=ZERO if verified else None,
            source_population_count=fact.source_population_count,
            active_exception_count=fact.active_exception_count,
            latest_source_as_of=fact.latest_source_as_of,
        )

    @staticmethod
    def _validate_integrity(
        lines: tuple[LedgerLineFact, ...], context: ReportingContextFact
    ) -> None:
        journals: dict[UUID, list[LedgerLineFact]] = defaultdict(list)
        source_journals: dict[tuple[str, str, str, str], UUID] = {}
        source_identities: dict[tuple[str, str, str], str] = {}
        line_ids: set[UUID] = set()
        journal_ordinals: set[tuple[UUID, int]] = set()
        for line in lines:
            if line.line_id in line_ids:
                raise ReportingIntegrityError("duplicate_ledger_line_identity")
            line_ids.add(line.line_id)
            ordinal_key = (line.journal_id, line.ordinal)
            if ordinal_key in journal_ordinals:
                raise ReportingIntegrityError("duplicate_journal_line_ordinal")
            journal_ordinals.add(ordinal_key)
            if line.company_id != context.company_id:
                raise ReportingIntegrityError("cross_company_ledger_evidence")
            if line.journal_status != "posted" or line.posted_at is None:
                raise ReportingIntegrityError("invalid_posted_journal_state")
            if line.approved_by_user_id is None or line.correlation_id is None:
                raise ReportingIntegrityError("missing_posting_provenance")
            if len(line.source_digest) != 64 or any(
                character not in "0123456789abcdef" for character in line.source_digest
            ):
                raise ReportingIntegrityError("invalid_source_evidence_digest")
            if not all(
                value.strip()
                for value in (
                    line.source_system,
                    line.source_type,
                    line.source_identity,
                    line.posting_rule_version,
                )
            ):
                raise ReportingIntegrityError("missing_source_provenance")
            if line.currency != context.currency:
                raise ReportingIntegrityError("contradictory_functional_currency")
            if line.classification not in {
                "asset",
                "liability",
                "equity",
                "revenue",
                "expense",
            } or line.normal_balance not in {"debit", "credit"}:
                raise ReportingIntegrityError("unknown_account_classification")
            if line.effective_date < line.account_effective_from or (
                line.account_effective_to is not None
                and line.effective_date > line.account_effective_to
            ):
                raise ReportingIntegrityError("account_lifecycle_conflict")
            if not (
                line.period_start_date <= line.effective_date <= line.period_end_date
            ):
                raise ReportingIntegrityError("journal_period_conflict")
            if not (
                (line.debit > ZERO and line.credit == ZERO)
                or (line.credit > ZERO and line.debit == ZERO)
            ):
                raise ReportingIntegrityError("invalid_journal_line_state")
            source_key = (
                line.source_system,
                line.source_type,
                line.source_identity,
                line.source_digest,
            )
            prior_journal = source_journals.setdefault(source_key, line.journal_id)
            if prior_journal != line.journal_id:
                raise ReportingIntegrityError("replayed_source_evidence")
            identity_key = (
                line.source_system,
                line.source_type,
                line.source_identity,
            )
            prior_digest = source_identities.setdefault(
                identity_key, line.source_digest
            )
            if prior_digest != line.source_digest:
                raise ReportingIntegrityError("contradictory_source_evidence")
            journals[line.journal_id].append(line)
        reversed_journals: set[UUID] = set()
        for journal_id, journal_lines in journals.items():
            debits = sum((line.debit for line in journal_lines), ZERO)
            credits = sum((line.credit for line in journal_lines), ZERO)
            first = journal_lines[0]
            header = FinancialReportingService._journal_header(first)
            if (
                len(journal_lines) < 2
                or debits != credits
                or debits != first.journal_total_debits
                or credits != first.journal_total_credits
                or any(
                    FinancialReportingService._journal_header(line) != header
                    for line in journal_lines[1:]
                )
            ):
                raise ReportingIntegrityError("journal_balance_evidence_conflict")
            if first.journal_type == "reversal":
                if first.reversal_of_id in reversed_journals:
                    raise ReportingIntegrityError("duplicate_journal_reversal")
                FinancialReportingService._validate_reversal(
                    journal_id, journal_lines, journals
                )
                if first.reversal_of_id is not None:
                    reversed_journals.add(first.reversal_of_id)
            elif first.reversal_of_id is not None:
                raise ReportingIntegrityError("invalid_reversal_provenance")

    @staticmethod
    def _journal_header(line: LedgerLineFact) -> tuple[object, ...]:
        return (
            line.company_id,
            line.period_id,
            line.period_name,
            line.period_start_date,
            line.period_end_date,
            line.period_status,
            line.journal_type,
            line.journal_status,
            line.effective_date,
            line.currency,
            line.journal_description,
            line.journal_total_debits,
            line.journal_total_credits,
            line.prepared_by_user_id,
            line.approved_by_user_id,
            line.posted_at,
            line.source_system,
            line.source_type,
            line.source_identity,
            line.source_digest,
            line.posting_rule_version,
            line.correlation_id,
            line.reversal_of_id,
            line.journal_version,
        )

    @staticmethod
    def _validate_reversal(
        journal_id: UUID,
        reversal_lines: list[LedgerLineFact],
        journals: dict[UUID, list[LedgerLineFact]],
    ) -> None:
        predecessor_id = reversal_lines[0].reversal_of_id
        if predecessor_id is None or predecessor_id == journal_id:
            raise ReportingIntegrityError("invalid_reversal_provenance")
        predecessor = journals.get(predecessor_id)
        if predecessor is None:
            raise ReportingIntegrityError("missing_reversal_predecessor")
        if reversal_lines[0].currency != predecessor[0].currency:
            raise ReportingIntegrityError("reversal_currency_conflict")
        first = reversal_lines[0]
        if (
            predecessor[0].journal_type == "reversal"
            or first.source_system != "accounting"
            or first.source_type != "journal_reversal"
            or first.source_identity != str(predecessor_id)
            or first.posting_rule_version != "core-reversal-v1"
        ):
            raise ReportingIntegrityError("invalid_reversal_provenance")

        def net_by_account(
            rows: list[LedgerLineFact],
        ) -> dict[tuple[UUID, UUID | None], Decimal]:
            result: dict[tuple[UUID, UUID | None], Decimal] = defaultdict(lambda: ZERO)
            for row in rows:
                result[(row.account_id, row.branch_id)] += row.debit - row.credit
            return dict(result)

        original = net_by_account(predecessor)
        inverse = net_by_account(reversal_lines)
        if set(original) != set(inverse) or any(
            inverse[account_id] != -amount for account_id, amount in original.items()
        ):
            raise ReportingIntegrityError("reversal_not_economic_inverse")

    @staticmethod
    def _balances(
        lines: Iterable[LedgerLineFact], *, start_date: date | None
    ) -> tuple[_Balance, ...]:
        balances: dict[UUID, _Balance] = {}
        for line in lines:
            balance = balances.setdefault(
                line.account_id,
                _Balance(
                    account_id=line.account_id,
                    code=line.account_code,
                    name=line.account_name,
                    classification=line.classification,
                    normal_balance=line.normal_balance,
                    status=line.account_status,
                ),
            )
            if start_date is not None and line.effective_date < start_date:
                balance.beginning += line.debit - line.credit
            else:
                balance.debits += line.debit
                balance.credits += line.credit
        return tuple(
            sorted(balances.values(), key=lambda row: (row.code, row.account_id))
        )

    @staticmethod
    def _account_row(balance: _Balance) -> AccountBalanceRow:
        display = (
            balance.ending if balance.normal_balance == "debit" else -balance.ending
        )
        return AccountBalanceRow(
            account_id=balance.account_id,
            code=balance.code,
            name=balance.name,
            classification=balance.classification,
            normal_balance=balance.normal_balance,
            status=balance.status,
            hierarchy_path=(balance.code,),
            beginning_balance=balance.beginning,
            debits=balance.debits,
            credits=balance.credits,
            ending_balance=balance.ending,
            display_balance=display,
        )

    @classmethod
    def _statement_rows(
        cls,
        balances: tuple[_Balance, ...],
        classification: str,
        *,
        activity_only: bool = False,
    ) -> tuple[StatementRow, ...]:
        rows = []
        for balance in balances:
            if balance.classification != classification:
                continue
            canonical = (
                balance.debits - balance.credits if activity_only else balance.ending
            )
            amount = canonical if balance.normal_balance == "debit" else -canonical
            rows.append(
                StatementRow(
                    account_id=balance.account_id,
                    code=balance.code,
                    name=balance.name,
                    classification=classification,
                    amount=amount,
                    hierarchy_path=(balance.code,),
                )
            )
        return tuple(rows)

    @classmethod
    def _detail_row(
        cls, line: LedgerLineFact, running: Decimal
    ) -> GeneralLedgerRow:
        if (
            line.posted_at is None
            or line.approved_by_user_id is None
            or line.correlation_id is None
        ):
            raise ReportingIntegrityError("missing_general_ledger_provenance")
        return GeneralLedgerRow(
            line_id=line.line_id,
            journal_id=line.journal_id,
            journal_version=line.journal_version,
            ordinal=line.ordinal,
            account_id=line.account_id,
            account_code=line.account_code,
            account_name=line.account_name,
            branch_id=line.branch_id,
            period_id=line.period_id,
            period_name=line.period_name,
            effective_date=line.effective_date,
            posted_at=line.posted_at,
            journal_type=line.journal_type,
            journal_description=line.journal_description,
            line_description=line.line_description,
            debit=line.debit,
            credit=line.credit,
            running_balance=running,
            prepared_by_user_id=line.prepared_by_user_id,
            approved_by_user_id=line.approved_by_user_id,
            source_system=line.source_system,
            source_type=line.source_type,
            source_identity=line.source_identity,
            source_digest=line.source_digest,
            posting_rule_version=line.posting_rule_version,
            correlation_id=line.correlation_id,
            reversal_of_id=line.reversal_of_id,
            canonical_evidence=cls._line_evidence(line),
        )

    @staticmethod
    def _scope(context: AuthorizationContext, branch_id: UUID | None) -> ReportScope:
        return ReportScope(
            company_id=context.company.id,
            branch_id=branch_id,
            scope_label="Company" if branch_id is None else "Branch workpaper",
            includes_company_unassigned=branch_id is None,
        )

    @classmethod
    def _manifest(
        cls,
        report_name: str,
        report_context: ReportingContextFact,
        quality: ReportQuality,
        lines: Iterable[LedgerLineFact],
        context: AuthorizationContext,
        start_date: date | None,
        as_of: date,
        branch_id: UUID | None,
        period: PeriodFact | None,
        *,
        account_id: UUID | None = None,
    ) -> ReportManifest:
        ordered = tuple(lines)
        cutoff_document = [cls._line_evidence(line) for line in ordered]
        ledger_cutoff = cls._digest(cutoff_document)
        accounting_policy_versions = tuple(
            sorted({line.posting_rule_version for line in ordered})
        )
        canonical = {
            "accounting_basis": report_context.accounting_basis,
            "as_of_date": as_of.isoformat(),
            "branch_id": str(branch_id) if branch_id else None,
            "company_id": str(report_context.company_id),
            "currency": report_context.currency,
            "chart_version_id": str(report_context.chart_version_id),
            "chart_version": report_context.chart_version,
            "accounting_policy_versions": accounting_policy_versions,
            "definition_version": DEFINITION_VERSION,
            "ledger_cutoff": ledger_cutoff,
            "contributing_lines": cutoff_document,
            "period_id": str(period.id) if period else None,
            "period_status": period.status if period else None,
            "period_version": period.version if period else None,
            "timezone": report_context.company_timezone,
            "account_id": str(account_id) if account_id else None,
            "period_names": sorted(
                {(str(line.period_id), line.period_name) for line in ordered}
            ),
            "quality": quality.model_dump(mode="json"),
            "report_name": report_name,
            "start_date": start_date.isoformat() if start_date else None,
        }
        return ReportManifest(
            report_name=report_name,
            definition_version=DEFINITION_VERSION,
            company_id=report_context.company_id,
            branch_id=branch_id,
            currency=report_context.currency,
            accounting_basis=report_context.accounting_basis,
            chart_version_id=report_context.chart_version_id,
            chart_version=report_context.chart_version,
            accounting_policy_versions=accounting_policy_versions,
            timezone=report_context.company_timezone,
            start_date=start_date,
            as_of_date=as_of,
            period_id=period.id if period else None,
            period_status=period.status if period else None,
            ledger_cutoff=ledger_cutoff,
            contributing_line_count=len(ordered),
            generated_at=datetime.now(timezone.utc),
            requested_by_user_id=context.user.id,
            checksum=cls._digest(canonical),
        )

    @classmethod
    def _line_evidence(cls, line: LedgerLineFact) -> dict[str, object]:
        evidence: dict[str, object] = {
            "account": {
                "classification": line.classification,
                "code": line.account_code,
                "id": str(line.account_id),
                "name": line.account_name,
                "normal_balance": line.normal_balance,
                "status": line.account_status,
            },
            "approved_by_user_id": str(line.approved_by_user_id),
            "branch_id": str(line.branch_id) if line.branch_id else None,
            "company_id": str(line.company_id),
            "correlation_id": str(line.correlation_id),
            "credit": format(line.credit, "f"),
            "currency": line.currency,
            "debit": format(line.debit, "f"),
            "effective_date": line.effective_date.isoformat(),
            "journal_id": str(line.journal_id),
            "journal_description": line.journal_description,
            "journal_total_credits": format(line.journal_total_credits, "f"),
            "journal_total_debits": format(line.journal_total_debits, "f"),
            "journal_type": line.journal_type,
            "journal_version": line.journal_version,
            "line_id": str(line.line_id),
            "line_description": line.line_description,
            "ordinal": line.ordinal,
            "period_id": str(line.period_id),
            "posted_at": line.posted_at.isoformat() if line.posted_at else None,
            "posting_rule_version": line.posting_rule_version,
            "prepared_by_user_id": str(line.prepared_by_user_id),
            "reversal_of_id": (
                str(line.reversal_of_id) if line.reversal_of_id else None
            ),
            "source_digest": line.source_digest,
            "source_identity": line.source_identity,
            "source_system": line.source_system,
            "source_type": line.source_type,
        }
        # JournalLine has no independently mutable version column. Its stable
        # line identity, ordinal, journal version and complete rendered/economic
        # evidence therefore form the immutable line-version representation.
        evidence["line_version"] = {
            "contract": "ledger-line-evidence/v1",
            "proof": cls._digest(evidence),
        }
        return evidence

    @staticmethod
    def _digest(value: object) -> str:
        return sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


financial_reporting_service = FinancialReportingService()
