"""Read-only canonical report comparison and period-close control projections."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.banking_operator import (
    BankingOperatorService,
    banking_operator_service,
)
from app.accounting.errors import AccountingConflict, AccountingNotFound
from app.accounting.models import (
    AccountingOperation,
    AccountingOperationalException,
    AccountingPeriod,
    BankAccount,
    BankReconciliation,
    Journal,
    JournalApproval,
    OpeningControlException,
    OpeningControlPackage,
)
from app.accounting.opening_controls import opening_control_service
from app.core.config import settings
from app.financial_reporting.errors import ReportingIntegrityError, ReportingNotFound
from app.financial_reporting.repository import financial_reporting_repository
from app.financial_reporting.service import FinancialReportingService
from app.payroll.models import (
    PayrollAccountingConsumptionRecord,
    PayrollRunCloseRecord,
    PayrollRunRecord,
)
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission
from app.qbo_source.application_models import (
    QboNativeApplicationRecord,
    QboNativeReviewItem,
)
from app.qbo_source.control_report_projection import (
    project_registered_general_ledger_period,
)
from app.qbo_source.evidence import EvidenceStoreError
from app.timekeeping.models import PayPeriod


class ControlModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReportFamily(StrEnum):
    TRIAL_BALANCE = "trial_balance"
    PROFIT_AND_LOSS = "profit_and_loss"
    BALANCE_SHEET = "balance_sheet"
    GENERAL_LEDGER = "general_ledger"
    AR_AGING = "ar_aging"
    AP_AGING = "ap_aging"
    CASH_FLOW = "cash_flow"
    JOB_COSTING = "job_costing"


class ComparisonState(StrEnum):
    COMPARABLE = "COMPARABLE"
    NOT_COMPARABLE = "NOT_COMPARABLE"
    UNAVAILABLE = "UNAVAILABLE"


class ReportLine(ControlModel):
    identity: str = Field(min_length=1, max_length=240)
    label: str = Field(min_length=1, max_length=240)
    amount: Decimal | None = None
    debit: Decimal | None = Field(default=None, ge=0)
    credit: Decimal | None = Field(default=None, ge=0)
    classification: str | None = None
    evidence_reference: str = Field(min_length=1, max_length=500)


class CanonicalReportEvidence(ControlModel):
    authority: str
    available: bool
    family: ReportFamily
    legal_company_identity: str
    company_id: UUID
    branch_id: UUID | None = None
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    accounting_basis: str
    start_date: date | None = None
    end_date: date
    cutoff: datetime
    timezone: str
    parameters_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    report_version: str
    manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    provenance: tuple[str, ...]
    total: Decimal | None = None
    total_debits: Decimal | None = Field(default=None, ge=0)
    total_credits: Decimal | None = Field(default=None, ge=0)
    lines: tuple[ReportLine, ...] = ()
    bucket_semantics_version: str | None = None
    job_cost_semantics_version: str | None = None

    @model_validator(mode="after")
    def validate_evidence(self) -> CanonicalReportEvidence:
        if self.cutoff.tzinfo is None:
            raise ValueError("Report cutoff must be timezone-aware")
        if self.start_date is not None and self.start_date > self.end_date:
            raise ValueError("Report start date must not follow end date")
        if self.available and not self.provenance:
            raise ValueError("Available report evidence requires provenance")
        if (
            self.family is ReportFamily.TRIAL_BALANCE
            and self.available
            and (self.total_debits is None or self.total_credits is None)
        ):
            raise ValueError("Trial Balance evidence requires debit and credit totals")
        return self


class ReportLineDifference(ControlModel):
    identity: str
    label: str
    acp_classification: str | None = None
    qbo_classification: str | None = None
    acp_amount: Decimal | None
    qbo_amount: Decimal | None
    difference: Decimal | None
    acp_debit: Decimal | None = None
    acp_credit: Decimal | None = None
    qbo_debit: Decimal | None = None
    qbo_credit: Decimal | None = None
    disposition: str


class ReportComparison(ControlModel):
    family: ReportFamily
    acp_available: bool
    qbo_available: bool
    state: ComparisonState
    non_comparable_reasons: tuple[str, ...]
    start_date: date | None
    end_date: date | None
    cutoff: datetime | None
    basis: str | None
    currency: str | None
    acp_provenance: tuple[str, ...]
    qbo_provenance: tuple[str, ...]
    acp_total: Decimal | None
    qbo_total: Decimal | None
    difference: Decimal | None
    acp_total_debits: Decimal | None
    acp_total_credits: Decimal | None
    qbo_total_debits: Decimal | None
    qbo_total_credits: Decimal | None
    acp_balanced: bool | None
    qbo_balanced: bool | None
    lines: tuple[ReportLineDifference, ...]
    review_state: str
    evidence_digest: str


class AccountantReviewItem(ControlModel):
    source_domain: str
    source_reference: str
    category: str
    state: str
    review_requirement: str
    display_identity: str
    provenance: tuple[str, ...]
    source_lifecycle: str
    action_path: str | None


class AccountantReviewProjection(ControlModel):
    company_id: UUID
    items: tuple[AccountantReviewItem, ...]
    generated_at: datetime


class CloseBlocker(ControlModel):
    code: str
    family: str
    state: str
    explanation: str
    evidence_reference: str | None = None


class PeriodCloseReadiness(ControlModel):
    period_id: UUID
    start_date: date
    end_date: date
    lifecycle_status: str
    accounting_basis: str
    currency: str
    opening_equity_readiness: str
    trial_balance_readiness: str
    ar_readiness: str
    ap_readiness: str
    payroll_readiness: str
    report_comparison_readiness: str
    accountant_review_blocker_count: int
    accountant_review_blocker_references: tuple[str, ...]
    required_approvals: tuple[str, ...]
    blockers: tuple[CloseBlocker, ...]
    overall_readiness: str
    evidence_digest: str
    generated_at: datetime


class ReportEvidenceProvider(Protocol):
    async def evidence(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        family: ReportFamily,
        period: AccountingPeriod,
    ) -> tuple[CanonicalReportEvidence | None, CanonicalReportEvidence | None]: ...


class UnavailableReportEvidenceProvider:
    async def evidence(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        family: ReportFamily,
        period: AccountingPeriod,
    ) -> tuple[None, None]:
        del session, context, family, period
        return None, None


class PayrollCloseEvidenceProvider(Protocol):
    async def readiness(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        period: AccountingPeriod,
    ) -> tuple[str, str | None]: ...


class UnavailablePayrollCloseEvidenceProvider:
    async def readiness(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        period: AccountingPeriod,
    ) -> tuple[str, None]:
        del session, context, period
        return "UNAVAILABLE", None


CANONICAL_CLOSE_REPORT_VERSION = "accounting-close-canonical/v1"


def _close_cutoff(period: AccountingPeriod, timezone_name: str) -> datetime:
    return datetime.combine(
        period.end_date, datetime.max.time(), tzinfo=ZoneInfo(timezone_name)
    )


def _close_parameters_digest(
    *, company_id: UUID, family: ReportFamily, period: AccountingPeriod
) -> str:
    return _digest(
        {
            "contract": CANONICAL_CLOSE_REPORT_VERSION,
            "company_id": str(company_id),
            "branch_id": None,
            "family": family.value,
            "accounting_basis": "accrual",
            "start_date": period.start_date.isoformat(),
            "end_date": period.end_date.isoformat(),
        }
    )


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("Ambiguous close report fields")
    return result


class CanonicalCloseReportEvidenceProvider:
    """Build native evidence and read digest-verified QBO controls without writes."""

    def __init__(
        self,
        *,
        financial_service: FinancialReportingService | None = None,
        banking_service: BankingOperatorService | None = None,
        qbo_evidence_root: Path | None = None,
        qbo_report_pins: Mapping[str, str] | None = None,
    ) -> None:
        self.financial_service = financial_service or FinancialReportingService()
        self.banking_service = banking_service or banking_operator_service
        self.qbo_evidence_root = qbo_evidence_root
        self.qbo_report_pins = dict(qbo_report_pins or {})

    async def evidence(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        family: ReportFamily,
        period: AccountingPeriod,
    ) -> tuple[CanonicalReportEvidence | None, CanonicalReportEvidence | None]:
        try:
            native = await self._native(
                session, context=context, family=family, period=period
            )
        except (
            ReportingIntegrityError,
            ReportingNotFound,
            AccountingConflict,
            ValueError,
            ZoneInfoNotFoundError,
        ):
            native = None
        try:
            qbo = await asyncio.to_thread(
                self._qbo, context=context, family=family, period=period
            )
        except (EvidenceStoreError, OSError, ValueError, ZoneInfoNotFoundError):
            qbo = None
        return native, qbo

    async def _native(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        family: ReportFamily,
        period: AccountingPeriod,
    ) -> CanonicalReportEvidence | None:
        common = {
            "authority": "twelvehats_native_accounting",
            "available": True,
            "family": family,
            "legal_company_identity": context.company.code,
            "company_id": context.company.id,
            "branch_id": None,
            "accounting_basis": "accrual",
            "start_date": period.start_date,
            "end_date": period.end_date,
            "cutoff": _close_cutoff(period, context.company.timezone),
            "timezone": context.company.timezone,
            "parameters_digest": _close_parameters_digest(
                company_id=context.company.id, family=family, period=period
            ),
            "report_version": CANONICAL_CLOSE_REPORT_VERSION,
        }
        if family is ReportFamily.TRIAL_BALANCE:
            report_tb = await self.financial_service.trial_balance(
                session,
                context=context,
                as_of=period.end_date,
                start_date=period.start_date,
                period_id=period.id,
            )
            if report_tb.quality.control_state not in (None, "matched"):
                return None
            return CanonicalReportEvidence(  # type: ignore[arg-type]
                **common,  # type: ignore[arg-type]
                currency=report_tb.manifest.currency,
                manifest_digest=report_tb.manifest.checksum,
                provenance=(
                    f"native:{report_tb.manifest.report_name}:{report_tb.manifest.checksum}",
                ),
                total=report_tb.total_ending_balance,
                total_debits=report_tb.total_debits,
                total_credits=report_tb.total_credits,
                lines=tuple(
                    ReportLine(
                        identity=str(row.account_id),
                        label=f"{row.code} · {row.name}",
                        amount=row.ending_balance,
                        debit=row.debits,
                        credit=row.credits,
                        classification=row.classification,
                        evidence_reference=f"native-account:{row.account_id}",
                    )
                    for row in report_tb.rows
                ),
            )
        if family is ReportFamily.PROFIT_AND_LOSS:
            report_pl = await self.financial_service.income_statement(
                session,
                context=context,
                start_date=period.start_date,
                end_date=period.end_date,
                period_id=period.id,
            )
            if report_pl.quality.control_state not in (None, "matched"):
                return None
            rows = (*report_pl.revenue, *report_pl.expenses)
            return CanonicalReportEvidence(  # type: ignore[arg-type]
                **common,  # type: ignore[arg-type]
                currency=report_pl.manifest.currency,
                manifest_digest=report_pl.manifest.checksum,
                provenance=(
                    f"native:{report_pl.manifest.report_name}:{report_pl.manifest.checksum}",
                ),
                total=report_pl.net_income,
                lines=tuple(
                    ReportLine(
                        identity=str(row.account_id),
                        label=f"{row.code} · {row.name}",
                        amount=(
                            -row.amount
                            if row.classification == "expense"
                            else row.amount
                        ),
                        classification=row.classification,
                        evidence_reference=f"native-account:{row.account_id}",
                    )
                    for row in rows
                ),
            )
        if family is ReportFamily.BALANCE_SHEET:
            report_bs = await self.financial_service.balance_sheet(
                session,
                context=context,
                as_of=period.end_date,
                period_id=period.id,
            )
            if report_bs.quality.control_state not in (None, "matched"):
                return None
            rows = (*report_bs.assets, *report_bs.liabilities, *report_bs.equity)
            return CanonicalReportEvidence(  # type: ignore[arg-type]
                **{**common, "start_date": None},  # type: ignore[arg-type]
                currency=report_bs.manifest.currency,
                manifest_digest=report_bs.manifest.checksum,
                provenance=(
                    f"native:{report_bs.manifest.report_name}:{report_bs.manifest.checksum}",
                ),
                total=report_bs.total_assets,
                lines=tuple(
                    ReportLine(
                        identity=str(row.account_id),
                        label=f"{row.code} · {row.name}",
                        amount=row.amount,
                        classification=row.classification,
                        evidence_reference=f"native-account:{row.account_id}",
                    )
                    for row in rows
                )
                + (
                    ReportLine(
                        identity="current_earnings",
                        label="Current earnings",
                        amount=report_bs.current_earnings,
                        classification="current_earnings",
                        evidence_reference=f"native-balance-sheet:{report_bs.manifest.checksum}",
                    ),
                ),
            )
        if family is ReportFamily.GENERAL_LEDGER:
            report_gl = await self.financial_service.general_ledger(
                session,
                context=context,
                start_date=period.start_date,
                end_date=period.end_date,
                period_id=period.id,
            )
            if report_gl.quality.control_state not in (None, "matched"):
                return None
            return CanonicalReportEvidence(  # type: ignore[arg-type]
                **common,  # type: ignore[arg-type]
                currency=report_gl.manifest.currency,
                manifest_digest=report_gl.manifest.checksum,
                provenance=(
                    f"native:{report_gl.manifest.report_name}:{report_gl.manifest.checksum}",
                ),
                total=report_gl.ending_balance,
                total_debits=report_gl.total_debits,
                total_credits=report_gl.total_credits,
                lines=tuple(
                    ReportLine(
                        identity=str(row.line_id),
                        label=f"{row.account_code} · {row.account_name}",
                        amount=row.debit - row.credit,
                        debit=row.debit,
                        credit=row.credit,
                        evidence_reference=(
                            f"native-journal:{row.journal_id}:line:{row.line_id}"
                        ),
                    )
                    for row in report_gl.rows
                ),
            )
        if family in {ReportFamily.AR_AGING, ReportFamily.AP_AGING}:
            return await self._native_aging(
                session, context=context, family=family, period=period, common=common
            )
        if family is ReportFamily.JOB_COSTING:
            return await self._native_job_costs(
                session, context=context, period=period, common=common
            )
        if family is ReportFamily.CASH_FLOW:
            return await self._native_cash_flow(
                session, context=context, period=period, common=common
            )
        return None

    async def _native_job_costs(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        period: AccountingPeriod,
        common: dict[str, object],
    ) -> CanonicalReportEvidence | None:
        if (
            not context.membership.has_all_branch_access
            or not context.has_permission(AccountingPermission.REPORT_READ)
            or not context.authorized_branch_ids
        ):
            return None
        ledger = await self.financial_service.general_ledger(
            session,
            context=context,
            start_date=period.start_date,
            end_date=period.end_date,
            period_id=period.id,
        )
        if ledger.quality.control_state not in (None, "matched"):
            return None
        # Include previous periods' original costs when a reversal posts now.
        company_id = context.company.id
        reversed_ids = select(Journal.reversal_of_id).where(
            Journal.company_id == company_id,
            Journal.period_id == period.id,
            Journal.status == "posted",
            Journal.reversal_of_id.is_not(None),
        )
        originals = (
            await session.execute(
                select(Journal, AccountingOperation)
                .outerjoin(
                    AccountingOperation,
                    and_(
                        AccountingOperation.company_id == Journal.company_id,
                        AccountingOperation.journal_id == Journal.id,
                        AccountingOperation.kind == "job_cost",
                    ),
                )
                .where(
                    Journal.company_id == company_id,
                    Journal.source_type == "job_cost",
                    Journal.status == "posted",
                    (Journal.period_id == period.id) | Journal.id.in_(reversed_ids),
                )
            )
        ).all()
        costs: dict[UUID, AccountingOperation] = {}
        for journal, operation in originals:
            if (
                operation is None
                or journal.id in costs
                or operation.reference != journal.source_identity
                or operation.amount != journal.total_debits
                or operation.amount != journal.total_credits
                or operation.currency != journal.currency
                or operation.currency != ledger.manifest.currency
                or operation.effective_date != journal.effective_date
            ):
                return None
            costs[journal.id] = operation

        registered = await session.scalars(
            select(AccountingOperation.id).where(
                AccountingOperation.company_id == company_id,
                AccountingOperation.kind == "job_cost",
                AccountingOperation.effective_date.between(
                    period.start_date, period.end_date
                ),
            )
        )
        if set(registered) != {
            cost.id
            for cost in costs.values()
            if period.start_date <= cost.effective_date <= period.end_date
        }:
            return None

        movements: dict[UUID, tuple[UUID, bool, Decimal, Decimal]] = {}
        for row in ledger.rows:
            original = row.reversal_of_id or row.journal_id
            if original not in costs:
                if row.source_type == "job_cost":
                    return None
                continue
            reverse = row.reversal_of_id is not None
            _, _, debit, credit = movements.get(
                row.journal_id, (original, reverse, Decimal(0), Decimal(0))
            )
            movements[row.journal_id] = (
                original,
                reverse,
                debit + row.debit,
                credit + row.credit,
            )
        if set(costs) != {item[0] for item in movements.values()}:
            return None

        lines: list[ReportLine] = []
        for journal_id, (original, reverse, debit, credit) in sorted(movements.items()):
            cost = costs[original]
            job = cost.payload.get("job_id")
            category = cost.payload.get("cost_category")
            if (
                debit != credit
                or debit != cost.amount
                or debit <= 0
                or not isinstance(job, str)
                or not job.strip()
                or not isinstance(category, str)
                or not category.strip()
            ):
                return None
            lines.append(
                ReportLine(
                    identity=f"{'reversal' if reverse else 'cost'}:{cost.reference}",
                    label=job,
                    classification=category,
                    amount=-debit if reverse else debit,
                    evidence_reference=f"native-operation:{cost.id}:journal:{journal_id}",
                )
            )
        if not lines:
            lines.append(
                ReportLine(
                    identity="empty:job_cost",
                    label="No job costs",
                    amount=Decimal(0),
                    classification="empty",
                    evidence_reference=f"native-ledger:{ledger.manifest.checksum}",
                )
            )
        semantics = "posted-job-cost-operations/v1"
        digest = _digest(
            {
                "ledger": ledger.manifest.checksum,
                "semantics": semantics,
                "lines": [line.model_dump(mode="json") for line in lines],
            }
        )
        return CanonicalReportEvidence(
            **common,
            currency=ledger.manifest.currency,
            manifest_digest=digest,
            provenance=(
                f"native-job-cost:{digest}",
                f"native-ledger:{ledger.manifest.checksum}",
            ),
            total=sum(
                (line.amount for line in lines if line.amount is not None), Decimal(0)
            ),
            lines=tuple(lines),
            job_cost_semantics_version=semantics,
        )

    async def _native_aging(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        family: ReportFamily,
        period: AccountingPeriod,
        common: dict[str, object],
    ) -> CanonicalReportEvidence | None:
        from app.accounts_payable.schemas import AgingItem
        from app.accounts_payable.service import accounts_payable_service
        from app.invoicing.service import aging_bucket, invoice_service

        if (
            not context.membership.has_all_branch_access
            or not context.has_permission(AccountingPermission.REPORT_READ)
            or not context.authorized_branch_ids
        ):
            return None
        company_id = context.company.id
        branches = context.authorized_branch_ids
        chart = await financial_reporting_repository.context(session, company_id)
        if (
            chart is None
            or chart.accounting_basis != "accrual"
            or chart.company_timezone != context.company.timezone
        ):
            return None
        as_of = period.end_date
        zone = ZoneInfo(chart.company_timezone)
        today = datetime.now(zone).date()
        if family is ReportFamily.AR_AGING:
            documents, holds = await invoice_service.receivables_as_of(
                session,
                company_id,
                branches,
                as_of=as_of,
                current_date=today,
                zone=zone,
            )
            if holds:
                return None
        else:
            items, issues = await accounts_payable_service.payables_as_of(
                session, company_id, as_of, branches, current_date=today, zone=zone
            )
            if issues:
                return None
            documents = []
            for item in items:
                bill = AgingItem.model_validate(item)
                if bill.evidence_status != "complete" or bill.open_amount is None:
                    return None
                documents.append(
                    (bill.bill_id, bill.due_date, bill.open_amount, bill.currency)
                )

        lines = []
        seen: set[UUID] = set()
        for identity, due, amount, currency in sorted(documents):
            if identity in seen or currency != chart.currency or amount <= 0:
                return None
            seen.add(identity)
            _, bucket = aging_bucket(due, as_of, amount)
            lines.append(
                ReportLine(
                    identity=str(identity),
                    label=f"{identity} · due {due.isoformat()}",
                    amount=amount,
                    classification=bucket,
                    evidence_reference=f"native:{family.value}:{identity}:{due.isoformat()}",
                )
            )
        # A complete scan with no open items has measured zero in every bucket.
        # Missing evidence, partial scope and mixed currencies returned above.
        if not lines:
            for bucket in ("current", "1_30", "31_60", "61_90", "91_plus"):
                lines.append(
                    ReportLine(
                        identity=f"empty:{bucket}",
                        label=bucket,
                        amount=Decimal(0),
                        classification=bucket,
                        evidence_reference=f"native:{family.value}:empty:{bucket}",
                    )
                )
        semantics = "due-date-current-30-60-90-v1"
        digest = _digest(
            {
                "family": family.value,
                "company_id": company_id,
                "chart_version_id": chart.chart_version_id,
                "currency": chart.currency,
                "as_of": as_of,
                "timezone": chart.company_timezone,
                "branches": sorted(branches),
                "bucket_semantics": semantics,
                "lines": [line.model_dump(mode="json") for line in lines],
            }
        )
        return CanonicalReportEvidence(
            **{**common, "start_date": None},
            currency=chart.currency,
            manifest_digest=digest,
            provenance=(f"native:{family.value}:{digest}",),
            total=sum((amount for _, _, amount, _ in documents), Decimal(0)),
            lines=tuple(lines),
            bucket_semantics_version=semantics,
        )

    async def _native_cash_flow(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        period: AccountingPeriod,
        common: dict[str, object],
    ) -> CanonicalReportEvidence | None:
        """Adapt complete, reconciled cash movement into sealed close evidence."""

        membership = getattr(context, "membership", None)
        authorized_branches = getattr(context, "authorized_branches", None)
        if (
            membership is None
            or not membership.has_all_branch_access
            or authorized_branches is None
        ):
            return None
        branch_ids = tuple(sorted(str(branch.id) for branch in authorized_branches))
        if not branch_ids or len(branch_ids) != len(set(branch_ids)):
            return None

        report = await self.banking_service.cash_flow(
            session,
            company_id=context.company.id,
            period_start=period.start_date,
            period_end=period.end_date,
            basis="posted_cash_movement",
        )
        if (
            report.period_start != period.start_date
            or report.period_end != period.end_date
            or report.cutoff != period.end_date
            or report.basis != "posted_cash_movement"
            or report.currency is None
            or report.completeness != "COMPLETE"
            or report.tie_status != "TIED"
            or report.difference != 0
            or report.canonical_bank_cash is None
            or report.unclassified_amount != 0
            or report.unclassified_journal_ids
        ):
            return None

        accounts = tuple(
            (
                await session.scalars(
                    select(BankAccount).where(
                        BankAccount.company_id == context.company.id,
                        BankAccount.status == "active",
                    )
                )
            ).all()
        )
        reconciliations = tuple(
            (
                await session.scalars(
                    select(BankReconciliation).where(
                        BankReconciliation.company_id == context.company.id,
                        BankReconciliation.bank_account_id.in_(
                            tuple(account.id for account in accounts)
                        ),
                        BankReconciliation.period_start == period.start_date,
                        BankReconciliation.period_end == period.end_date,
                        BankReconciliation.status == "closed",
                    )
                )
            ).all()
        )
        account_ids = {account.id for account in accounts}
        if (
            not accounts
            or len(account_ids) != len(accounts)
            or {row.bank_account_id for row in reconciliations} != account_ids
            or len(reconciliations) != len(accounts)
            or any(account.currency != report.currency for account in accounts)
            or any(not account.source_digest for account in accounts)
            or any(not row.evidence_digest for row in reconciliations)
            or sum((row.ending_balance for row in reconciliations), Decimal(0))
            != report.canonical_bank_cash
        ):
            return None

        reported_journal_ids = (
            *report.operating_activities.journal_ids,
            *report.investing_activities.journal_ids,
            *report.financing_activities.journal_ids,
        )
        if len(reported_journal_ids) != len(set(reported_journal_ids)):
            return None
        journal_ids = tuple(sorted(reported_journal_ids, key=str))
        evidence_document = {
            "contract": CANONICAL_CLOSE_REPORT_VERSION,
            "company_id": str(context.company.id),
            "legal_company_identity": context.company.code,
            "branch_ids": branch_ids,
            "includes_company_unassigned": True,
            "period_start": period.start_date.isoformat(),
            "period_end": period.end_date.isoformat(),
            "basis": report.basis,
            "currency": report.currency,
            "bank_accounts": [
                {
                    "id": str(account.id),
                    "ledger_account_id": str(account.ledger_account_id),
                    "source_digest": account.source_digest,
                }
                for account in sorted(accounts, key=lambda value: str(value.id))
            ],
            "reconciliations": [
                {
                    "id": str(row.id),
                    "bank_account_id": str(row.bank_account_id),
                    "statement_identity": row.statement_identity,
                    "evidence_digest": row.evidence_digest,
                }
                for row in sorted(reconciliations, key=lambda value: str(value.id))
            ],
            "journal_ids": [str(identity) for identity in journal_ids],
            "beginning_cash": report.beginning_cash,
            "net_change": report.net_change,
            "ending_cash": report.ending_cash,
            "canonical_bank_cash": report.canonical_bank_cash,
        }
        manifest_digest = _digest(evidence_document)
        parameters_digest = _digest(
            {
                "contract": CANONICAL_CLOSE_REPORT_VERSION,
                "company_id": str(context.company.id),
                "branch_ids": branch_ids,
                "includes_company_unassigned": True,
                "family": ReportFamily.CASH_FLOW.value,
                "accounting_basis": report.basis,
                "start_date": period.start_date.isoformat(),
                "end_date": period.end_date.isoformat(),
            }
        )
        sections = (
            ("operating", report.operating_activities),
            ("investing", report.investing_activities),
            ("financing", report.financing_activities),
        )
        return CanonicalReportEvidence(
            **{
                **common,
                "accounting_basis": report.basis,
                "parameters_digest": parameters_digest,
            },
            currency=report.currency,
            manifest_digest=manifest_digest,
            provenance=(
                f"native-cash-flow:{manifest_digest}",
                *(
                    f"native-bank-account:{account.id}:{account.source_digest}"
                    for account in accounts
                ),
                *(
                    f"native-bank-reconciliation:{row.id}:{row.evidence_digest}"
                    for row in reconciliations
                ),
                *(f"native-journal:{identity}" for identity in journal_ids),
            ),
            total=report.net_change,
            lines=tuple(
                ReportLine(
                    identity=name,
                    label=f"{name.title()} activities",
                    amount=section.amount,
                    classification=name,
                    evidence_reference=(
                        f"native-cash-flow:{name}:"
                        f"{_digest([str(value) for value in section.journal_ids])}"
                    ),
                )
                for name, section in sections
            ),
        )

    def _qbo(
        self,
        *,
        context: AuthorizationContext,
        family: ReportFamily,
        period: AccountingPeriod,
    ) -> CanonicalReportEvidence | None:
        if self.qbo_evidence_root is None:
            return None
        if self.qbo_report_pins:
            key = f"{context.company.id}/{period.start_date}/{period.end_date}/{family.value}"
            pin = self.qbo_report_pins.get(key, "")
            if not re.fullmatch(r"[a-f0-9]{64}", pin):
                return None
            directory = self.qbo_evidence_root / "close-reports-v1"
            path = directory / f"{pin}.json"
            if directory.is_symlink() or path.is_symlink() or not path.is_file():
                return None
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != pin:
                return None
            report = CanonicalReportEvidence.model_validate(
                json.loads(raw, parse_float=Decimal, object_pairs_hook=_unique_fields)
            )
            as_of = family in {
                ReportFamily.BALANCE_SHEET,
                ReportFamily.AP_AGING,
                ReportFamily.AR_AGING,
            }
            if (
                report.authority != "quickbooks_online_sealed_source"
                or not report.available
                or report.report_version != CANONICAL_CLOSE_REPORT_VERSION
                or report.family != family
                or report.company_id != context.company.id
                or report.legal_company_identity != context.company.code
                or report.branch_id is not None
                or report.timezone != context.company.timezone
                or report.cutoff != _close_cutoff(period, context.company.timezone)
                or report.start_date != (None if as_of else period.start_date)
                or report.end_date != period.end_date
                or not report.lines
                or not all(item.strip() for item in report.provenance)
            ):
                return None
            source = directory / f"{report.manifest_digest}.raw"
            if source.is_symlink() or not source.is_file() or not source.stat().st_size:
                return None
            with source.open("rb") as stream:
                if (
                    hashlib.file_digest(stream, "sha256").hexdigest()
                    != report.manifest_digest
                ):
                    return None
            return report.model_copy(
                update={
                    "provenance": (*report.provenance, f"qbo-close-report-v1:{pin}")
                }
            )
        if family is not ReportFamily.GENERAL_LEDGER:
            return None
        projection = project_registered_general_ledger_period(
            evidence_root=self.qbo_evidence_root,
            start_date=period.start_date,
            end_date=period.end_date,
            basis="accrual",
        )
        # Registration v1 does not currently seal tenant, legal-company, currency,
        # or timezone dimensions.  Never infer those dimensions from the requesting
        # tenant: only a successor projection that carries the sealed scope can be
        # compared with native evidence.
        if (
            projection.get("company_id") != str(context.company.id)
            or projection.get("legal_company_identity") != context.company.code
            or projection.get("timezone") != context.company.timezone
        ):
            return None
        currency = projection.get("currency")
        if (
            not isinstance(currency, str)
            or len(currency) != 3
            or not currency.isascii()
            or not currency.isalpha()
            or currency != currency.upper()
        ):
            return None
        raw_digest = str(projection["raw_sha256"])
        return CanonicalReportEvidence(
            authority="quickbooks_online_sealed_source",
            available=True,
            family=family,
            legal_company_identity=context.company.code,
            company_id=context.company.id,
            branch_id=None,
            currency=currency,
            accounting_basis="accrual",
            start_date=period.start_date,
            end_date=period.end_date,
            cutoff=_close_cutoff(period, context.company.timezone),
            timezone=context.company.timezone,
            parameters_digest=_close_parameters_digest(
                company_id=context.company.id, family=family, period=period
            ),
            report_version=CANONICAL_CLOSE_REPORT_VERSION,
            manifest_digest=raw_digest,
            provenance=(
                f"qbo-control:{projection['control_id']}",
                f"qbo-registration:{projection['registration_sha256']}",
                f"qbo-raw:{raw_digest}",
            ),
            total=Decimal(str(projection["source_reported_row_amount_sum"])),
            lines=(),
        )


class NativePayrollCloseEvidenceProvider:
    """Require terminal run and native payroll-accrual posting for each pay period."""

    async def readiness(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        period: AccountingPeriod,
    ) -> tuple[str, str | None]:
        pay_periods = tuple(
            (
                await session.scalars(
                    select(PayPeriod)
                    .where(
                        PayPeriod.company_id == context.company.id,
                        PayPeriod.period_start <= period.end_date,
                        PayPeriod.period_end >= period.start_date,
                    )
                    .order_by(PayPeriod.period_start, PayPeriod.id)
                )
            ).all()
        )
        if not pay_periods:
            return "READY", f"payroll-not-applicable:{_digest([str(period.id)])}"
        evidence: list[dict[str, str]] = []
        for pay_period in pay_periods:
            runs = tuple(
                (
                    await session.scalars(
                        select(PayrollRunRecord).where(
                            PayrollRunRecord.company_id == context.company.id,
                            PayrollRunRecord.pay_period_id == pay_period.id,
                            PayrollRunRecord.lifecycle == "approved",
                        )
                    )
                ).all()
            )
            if len(runs) != 1:
                return "NOT_READY", f"payroll-period:{pay_period.id}:approved-run"
            run = runs[0]
            close = await session.scalar(
                select(PayrollRunCloseRecord).where(
                    PayrollRunCloseRecord.company_id == context.company.id,
                    PayrollRunCloseRecord.run_id == run.id,
                    PayrollRunCloseRecord.close_state == "closed",
                )
            )
            posting_result = await session.execute(
                select(
                    PayrollAccountingConsumptionRecord,
                    Journal,
                    JournalApproval,
                )
                .outerjoin(
                    Journal,
                    and_(
                        Journal.company_id
                        == PayrollAccountingConsumptionRecord.company_id,
                        Journal.id == PayrollAccountingConsumptionRecord.journal_id,
                    ),
                )
                .outerjoin(
                    JournalApproval,
                    and_(
                        JournalApproval.company_id == Journal.company_id,
                        JournalApproval.journal_id == Journal.id,
                        JournalApproval.approval_type == "journal",
                    ),
                )
                .where(
                    PayrollAccountingConsumptionRecord.company_id == context.company.id,
                    PayrollAccountingConsumptionRecord.source_id == run.id,
                    PayrollAccountingConsumptionRecord.recognition_event
                    == "payroll_accrual",
                )
            )
            posting_evidence = posting_result.one_or_none()
            if close is None or posting_evidence is None:
                return "NOT_READY", f"payroll-run:{run.id}:close-and-posting"
            if close.prior_run_digest != run.run_digest:
                return "CONFLICT", f"payroll-run:{run.id}:digest"
            posting, journal, approval = posting_evidence
            if posting.lifecycle != "posted" or posting.posted_at is None:
                return "NOT_READY", f"payroll-run:{run.id}:posting-not-current"
            if journal is None or approval is None:
                return "CONFLICT", f"payroll-run:{run.id}:journal-evidence-missing"
            if journal.status != "posted" or journal.posted_at is None:
                return "NOT_READY", f"payroll-run:{run.id}:journal-not-posted"
            expected_source_identity = (
                f"{posting.source_type}:{posting.source_id}:{posting.source_event_id}"
            )
            journal_conflicts = (
                journal.company_id != context.company.id,
                journal.id != posting.journal_id,
                journal.period_id != period.id,
                journal.effective_date != pay_period.period_end,
                journal.currency != posting.currency,
                journal.source_system != "acp_enterprise",
                journal.source_type != posting.source_type,
                journal.source_identity != expected_source_identity,
                journal.source_digest != posting.fact_digest,
                journal.version != posting.journal_version,
                journal.posted_at != posting.posted_at,
                approval.company_id != context.company.id,
                approval.journal_id != journal.id,
                approval.approval_type != "journal",
                approval.evidence_digest != posting.source_digest,
            )
            if any(journal_conflicts):
                return "CONFLICT", f"payroll-run:{run.id}:journal-evidence-conflict"
            reversal_id = await session.scalar(
                select(Journal.id).where(
                    Journal.company_id == context.company.id,
                    Journal.reversal_of_id == journal.id,
                    Journal.status == "posted",
                )
            )
            if reversal_id is not None:
                return "NOT_READY", f"payroll-run:{run.id}:journal-reversed"
            evidence.append(
                {
                    "pay_period_id": str(pay_period.id),
                    "run_id": str(run.id),
                    "run_digest": run.run_digest,
                    "close_digest": close.close_digest,
                    "posting_digest": posting.fact_digest,
                    "journal_id": str(posting.journal_id),
                    "journal_version": str(posting.journal_version),
                    "source_digest": posting.source_digest,
                }
            )
        return "READY", f"payroll-close:{_digest(evidence)}"


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _detail_ties(report: CanonicalReportEvidence) -> bool:
    if report.family == ReportFamily.BALANCE_SHEET:
        assets = obligations = Decimal(0)
        for line in report.lines:
            if line.amount is None:
                return False
            if line.classification == "asset":
                assets += line.amount
            elif line.classification in {"liability", "equity", "current_earnings"}:
                obligations += line.amount
            else:
                return False
        return assets == obligations == report.total and any(
            line.identity == line.classification == "current_earnings"
            for line in report.lines
        )
    if report.family in {
        ReportFamily.JOB_COSTING,
        ReportFamily.PROFIT_AND_LOSS,
        ReportFamily.CASH_FLOW,
    }:
        return (
            all(line.amount is not None for line in report.lines)
            and sum(
                (line.amount for line in report.lines if line.amount is not None),
                Decimal(0),
            )
            == report.total
        )
    if report.family in {ReportFamily.AR_AGING, ReportFamily.AP_AGING}:
        total = Decimal(0)
        for line in report.lines:
            if line.amount is None or line.amount < 0 or not line.classification:
                return False
            total += line.amount
        return total == report.total
    if report.family not in {ReportFamily.TRIAL_BALANCE, ReportFamily.GENERAL_LEDGER}:
        return True
    if report.total != 0 or report.total_debits != report.total_credits:
        return False
    debit = credit = net = Decimal(0)
    for line in report.lines:
        if line.debit is None or line.credit is None or line.amount is None:
            return False
        if report.family is ReportFamily.GENERAL_LEDGER and (
            line.amount != line.debit - line.credit or (line.debit and line.credit)
        ):
            return False
        debit += line.debit
        credit += line.credit
        net += line.amount
    return debit == report.total_debits and credit == report.total_credits and net == 0


def compare_reports(
    family: ReportFamily,
    acp: CanonicalReportEvidence | None,
    qbo: CanonicalReportEvidence | None,
) -> ReportComparison:
    reasons: list[str] = []
    if acp is None or not acp.available:
        reasons.append("ACP_REPORT_UNAVAILABLE")
    if qbo is None or not qbo.available:
        reasons.append("QBO_REPORT_UNAVAILABLE")
    if acp and qbo and acp.available and qbo.available:
        if acp.family != family or qbo.family != family:
            reasons.append("REPORT_FAMILY_MISMATCH")
        for side, report in (("ACP", acp), ("QBO", qbo)):
            keys = [line.identity.strip() for line in report.lines]
            if len(keys) != len(set(keys)) or not all(keys):
                reasons.append(f"{side}_AMBIGUOUS_LINE_IDENTITY")
        dimensions = (
            (
                "LEGAL_COMPANY_MISMATCH",
                acp.legal_company_identity,
                qbo.legal_company_identity,
            ),
            ("COMPANY_SCOPE_MISMATCH", acp.company_id, qbo.company_id),
            ("BRANCH_SCOPE_MISMATCH", acp.branch_id, qbo.branch_id),
            ("CURRENCY_MISMATCH", acp.currency, qbo.currency),
            ("ACCOUNTING_BASIS_MISMATCH", acp.accounting_basis, qbo.accounting_basis),
            ("PERIOD_START_MISMATCH", acp.start_date, qbo.start_date),
            ("PERIOD_END_MISMATCH", acp.end_date, qbo.end_date),
            ("CUTOFF_MISMATCH", acp.cutoff, qbo.cutoff),
            ("TIMEZONE_MISMATCH", acp.timezone, qbo.timezone),
            (
                "REPORT_PARAMETERS_MISMATCH",
                acp.parameters_digest,
                qbo.parameters_digest,
            ),
            ("SOURCE_REPORT_VERSION_MISMATCH", acp.report_version, qbo.report_version),
        )
        reasons.extend(code for code, left, right in dimensions if left != right)
        if family in {ReportFamily.AR_AGING, ReportFamily.AP_AGING} and (
            not acp.bucket_semantics_version
            or acp.bucket_semantics_version != qbo.bucket_semantics_version
        ):
            reasons.append("AGING_BUCKET_SEMANTICS_MISMATCH")
        if family is ReportFamily.JOB_COSTING and (
            not acp.job_cost_semantics_version
            or acp.job_cost_semantics_version != qbo.job_cost_semantics_version
        ):
            reasons.append("JOB_COST_SEMANTICS_MISMATCH")
    state = (
        ComparisonState.UNAVAILABLE
        if any(reason.endswith("UNAVAILABLE") for reason in reasons)
        else ComparisonState.NOT_COMPARABLE
        if reasons
        else ComparisonState.COMPARABLE
    )
    lines: tuple[ReportLineDifference, ...] = ()
    difference: Decimal | None = None
    if state is ComparisonState.COMPARABLE and acp is not None and qbo is not None:
        difference = (
            acp.total - qbo.total
            if acp.total is not None and qbo.total is not None
            else None
        )
        left = {line.identity: line for line in acp.lines}
        right = {line.identity: line for line in qbo.lines}
        rows: list[ReportLineDifference] = []
        for identity in sorted(left.keys() | right.keys()):
            a, q = left.get(identity), right.get(identity)
            amount_difference = (
                a.amount - q.amount
                if a and q and a.amount is not None and q.amount is not None
                else None
            )
            rows.append(
                ReportLineDifference(
                    identity=identity,
                    label=(a or q).label,  # type: ignore[union-attr]
                    acp_classification=a.classification if a else None,
                    qbo_classification=q.classification if q else None,
                    acp_amount=a.amount if a else None,
                    qbo_amount=q.amount if q else None,
                    difference=amount_difference,
                    acp_debit=a.debit if a else None,
                    acp_credit=a.credit if a else None,
                    qbo_debit=q.debit if q else None,
                    qbo_credit=q.credit if q else None,
                    disposition=(
                        "ACP_ONLY"
                        if q is None
                        else "QBO_ONLY"
                        if a is None
                        else "MATCHED"
                        if amount_difference == 0
                        and a.debit == q.debit
                        and a.credit == q.credit
                        and a.classification == q.classification
                        and (family != ReportFamily.JOB_COSTING or a.label == q.label)
                        else "DIFFERENCE"
                    ),
                )
            )
        lines = tuple(rows)
    payload = {
        "family": family.value,
        "acp": acp.model_dump(mode="json") if acp else None,
        "qbo": qbo.model_dump(mode="json") if qbo else None,
        "state": state.value,
        "reasons": reasons,
    }
    return ReportComparison(
        family=family,
        acp_available=bool(acp and acp.available),
        qbo_available=bool(qbo and qbo.available),
        state=state,
        non_comparable_reasons=tuple(reasons),
        start_date=acp.start_date if acp else qbo.start_date if qbo else None,
        end_date=acp.end_date if acp else qbo.end_date if qbo else None,
        cutoff=acp.cutoff if acp else qbo.cutoff if qbo else None,
        basis=acp.accounting_basis if acp else qbo.accounting_basis if qbo else None,
        currency=acp.currency if acp else qbo.currency if qbo else None,
        acp_provenance=acp.provenance if acp else (),
        qbo_provenance=qbo.provenance if qbo else (),
        acp_total=acp.total if acp else None,
        qbo_total=qbo.total if qbo else None,
        difference=difference,
        acp_total_debits=acp.total_debits if acp else None,
        acp_total_credits=acp.total_credits if acp else None,
        qbo_total_debits=qbo.total_debits if qbo else None,
        qbo_total_credits=qbo.total_credits if qbo else None,
        acp_balanced=(acp.total_debits == acp.total_credits)
        if acp and acp.total_debits is not None and acp.total_credits is not None
        else None,
        qbo_balanced=(qbo.total_debits == qbo.total_credits)
        if qbo and qbo.total_debits is not None and qbo.total_credits is not None
        else None,
        lines=lines,
        review_state="MATCHED"
        if state is ComparisonState.COMPARABLE
        and difference == 0
        and acp is not None
        and qbo is not None
        and bool(lines)
        and acp.total_debits == qbo.total_debits
        and acp.total_credits == qbo.total_credits
        and _detail_ties(acp)
        and _detail_ties(qbo)
        and all(row.disposition == "MATCHED" for row in lines)
        else "REVIEW_REQUIRED",
        evidence_digest=_digest(payload),
    )


class AccountingCloseControlService:
    def __init__(
        self,
        provider: ReportEvidenceProvider | None = None,
        payroll_provider: PayrollCloseEvidenceProvider | None = None,
    ) -> None:
        self.provider = provider or UnavailableReportEvidenceProvider()
        self.payroll_provider = (
            payroll_provider or UnavailablePayrollCloseEvidenceProvider()
        )

    async def comparisons(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        period: AccountingPeriod,
    ) -> tuple[ReportComparison, ...]:
        results = []
        for family in ReportFamily:
            acp, qbo = await self.provider.evidence(
                session, context=context, family=family, period=period
            )
            results.append(compare_reports(family, acp, qbo))
        return tuple(results)

    async def review_queue(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        period: AccountingPeriod | None = None,
        opening_id: UUID | None = None,
    ) -> AccountantReviewProjection:
        """The investigation queue spans history. Only scoped items gate close."""
        items: list[AccountantReviewItem] = []
        opening_query = select(OpeningControlException).where(
            OpeningControlException.company_id == context.company.id,
            OpeningControlException.disposition != "MATCHED",
        )
        if period is not None:
            opening_query = opening_query.where(
                OpeningControlException.package_id == opening_id
            )
        opening = (await session.scalars(opening_query)).all()
        for opening_row in opening:
            items.append(
                AccountantReviewItem(
                    source_domain="opening_controls",
                    source_reference=str(opening_row.id),
                    category=opening_row.control_family,
                    state=opening_row.disposition,
                    review_requirement=opening_row.explanation,
                    display_identity=opening_row.source_identity
                    or opening_row.native_identity
                    or opening_row.exception_identity,
                    provenance=(opening_row.source_digest,),
                    source_lifecycle=opening_row.disposition,
                    action_path=f"/accounting/close?opening={opening_row.package_id}",
                )
            )
        review_query = select(QboNativeReviewItem).where(
            QboNativeReviewItem.company_id == context.company.id,
            QboNativeReviewItem.state == "OPEN",
        )
        if period is not None:
            # Acquisition date does not establish the affected accounting period.
            # Retain undated cases in Intelligence. Explicit period holds and
            # opening/report ties are checked independently below.
            review_query = review_query.join(
                QboNativeApplicationRecord,
                QboNativeApplicationRecord.id
                == QboNativeReviewItem.application_record_id,
            ).where(
                QboNativeApplicationRecord.company_id == context.company.id,
                QboNativeApplicationRecord.superseded_at.is_(None),
                QboNativeApplicationRecord.disposition == "QUARANTINED",
                QboNativeReviewItem.source_date.between(
                    period.start_date.isoformat(), period.end_date.isoformat()
                ),
            )
        qbo = (await session.scalars(review_query)).all()
        for qbo_row in qbo:
            items.append(
                AccountantReviewItem(
                    source_domain="qbo_application",
                    source_reference=str(qbo_row.id),
                    category=qbo_row.source_family,
                    state=qbo_row.state,
                    review_requirement=qbo_row.exact_conflict,
                    display_identity=qbo_row.reference_number
                    or qbo_row.provider_record_id,
                    provenance=(
                        str(qbo_row.application_record_id),
                        qbo_row.source_date or "undated",
                    ),
                    source_lifecycle=qbo_row.state,
                    action_path="/accounting/qbo-review",
                )
            )
        return AccountantReviewProjection(
            company_id=context.company.id,
            items=tuple(
                sorted(
                    items,
                    key=lambda item: (
                        item.source_domain,
                        item.category,
                        item.source_reference,
                    ),
                )
            ),
            generated_at=datetime.now(timezone.utc),
        )

    async def readiness(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        period: AccountingPeriod,
    ) -> PeriodCloseReadiness:
        comparisons = await self.comparisons(session, context=context, period=period)
        opening = await session.scalar(
            select(OpeningControlPackage)
            .where(
                OpeningControlPackage.company_id == context.company.id,
                OpeningControlPackage.cutoff_at
                <= _close_cutoff(period, context.company.timezone),
            )
            .order_by(
                OpeningControlPackage.cutoff_at.desc(),
                OpeningControlPackage.created_at.desc(),
                OpeningControlPackage.id.desc(),
            )
            .limit(1)
        )
        queue = await self.review_queue(
            session,
            context=context,
            period=period,
            opening_id=opening.id if opening else None,
        )
        blockers: list[CloseBlocker] = []
        governed_close_exceptions = await self._period_close_exceptions(
            session,
            company_id=context.company.id,
            period_id=period.id,
        )
        opening_ready = False
        if (
            opening is not None
            and opening.status == "APPLIED"
            and opening.applied_journal_id is not None
            and opening.applied_at is not None
        ):
            try:
                journal = await opening_control_service.verified_posted_journal(
                    session,
                    opening,
                    opening.applied_journal_id,
                    through=period.end_date,
                )
                opening_ready = journal.effective_date <= period.end_date
            except (AccountingConflict, AccountingNotFound):
                opening_ready = False
        if not opening_ready:
            blockers.append(
                CloseBlocker(
                    code="OPENING_EQUITY_NOT_APPROVED",
                    family="opening_equity",
                    state="UNAVAILABLE" if opening is None else opening.status,
                    explanation="Opening controls must tie to the approved snapshot and a posted, unreversed opening journal through this period.",
                )
            )
        for result in comparisons:
            if (
                result.state is not ComparisonState.COMPARABLE
                or result.review_state != "MATCHED"
            ):
                blockers.append(
                    CloseBlocker(
                        code=f"{result.family.value.upper()}_COMPARISON_NOT_READY",
                        family=result.family.value,
                        state=result.state.value,
                        explanation="Canonical ACP and sealed QBO report evidence is not matched for this period.",
                        evidence_reference=result.evidence_digest,
                    )
                )
        if queue.items:
            blockers.append(
                CloseBlocker(
                    code="ACCOUNTANT_REVIEW_ITEMS_OPEN",
                    family="accountant_review",
                    state="REVIEW_REQUIRED",
                    explanation=f"{len(queue.items)} governed Accounting review item(s) remain open.",
                )
            )
        if governed_close_exceptions:
            blockers.append(
                CloseBlocker(
                    code="GOVERNED_PERIOD_CLOSE_EXCEPTIONS_OPEN",
                    family="operational_exceptions",
                    state="REVIEW_REQUIRED",
                    explanation=(
                        f"{len(governed_close_exceptions)} explicitly close-blocking "
                        "Accounting exception(s) remain open; unrelated exceptions do not block close."
                    ),
                )
            )
        payroll_state, payroll_reference = await self.payroll_provider.readiness(
            session, context=context, period=period
        )
        if payroll_state != "READY":
            blockers.append(
                CloseBlocker(
                    code="PAYROLL_PERIOD_CONTROL_NOT_READY",
                    family="payroll",
                    state=payroll_state,
                    explanation="Approved Payroll runs, mappings, posted journals, GL lines, settlement/remittance, and opening/YTD certification must agree for the period.",
                    evidence_reference=payroll_reference,
                )
            )
        report_context = await financial_reporting_repository.context(
            session, context.company.id
        )
        currency = report_context.currency if report_context else "UNAVAILABLE"
        generated_at = datetime.now(timezone.utc)
        comparison_evidence = sorted(
            (item.model_dump(mode="json") for item in comparisons),
            key=lambda item: str(item["family"]),
        )
        review_evidence = sorted(
            (item.model_dump(mode="json") for item in queue.items),
            key=lambda item: (
                str(item["source_domain"]),
                str(item["category"]),
                str(item["source_reference"]),
            ),
        )
        exception_evidence = sorted(
            (
                {
                    "id": str(item.id),
                    "population_id": str(item.population_id),
                    "period_id": str(item.period_id),
                    "exception_identity": item.exception_identity,
                    "family": item.family,
                    "classification": item.classification,
                    "severity": item.severity,
                    "status": item.status,
                    "operation_restriction": item.operation_restriction,
                    "source_identity": item.source_identity,
                    "native_identity": item.native_identity,
                    "amount": item.amount,
                    "currency": item.currency,
                    "evidence_digest": item.evidence_digest,
                    "recommendation_digest": item.recommendation_digest,
                    "resolution_digest": item.resolution_digest,
                    "version": item.version,
                }
                for item in governed_close_exceptions
            ),
            key=lambda item: str(item["exception_identity"]),
        )
        blocker_evidence = sorted(
            (item.model_dump(mode="json") for item in blockers),
            key=lambda item: (str(item["family"]), str(item["code"])),
        )
        digest = _digest(
            {
                "contract": "accounting-period-close-readiness/v2",
                "period": {
                    "id": str(period.id),
                    "start_date": period.start_date,
                    "end_date": period.end_date,
                    "lifecycle": period.status,
                    "version": period.version,
                },
                "currency": currency,
                "opening": (
                    {
                        "id": str(getattr(opening, "id", "")),
                        "status": opening.status,
                        "evidence_digest": opening.evidence_digest,
                        "cutoff_at": getattr(opening, "cutoff_at", None),
                        "journal_id": getattr(opening, "applied_journal_id", None),
                    }
                    if opening
                    else None
                ),
                "comparisons": comparison_evidence,
                "accountant_review": review_evidence,
                "governed_close_exceptions": exception_evidence,
                "payroll": {
                    "state": payroll_state,
                    "evidence_reference": payroll_reference,
                },
                "blockers": blocker_evidence,
            }
        )
        return PeriodCloseReadiness(
            period_id=period.id,
            start_date=period.start_date,
            end_date=period.end_date,
            lifecycle_status=period.status,
            accounting_basis="accrual",
            currency=currency,
            opening_equity_readiness="READY" if opening_ready else "NOT_READY",
            trial_balance_readiness=next(
                item.review_state
                for item in comparisons
                if item.family is ReportFamily.TRIAL_BALANCE
            ),
            ar_readiness=next(
                item.review_state
                for item in comparisons
                if item.family is ReportFamily.AR_AGING
            ),
            ap_readiness=next(
                item.review_state
                for item in comparisons
                if item.family is ReportFamily.AP_AGING
            ),
            payroll_readiness=payroll_state,
            report_comparison_readiness="READY"
            if all(item.review_state == "MATCHED" for item in comparisons)
            else "NOT_READY",
            accountant_review_blocker_count=len(queue.items),
            accountant_review_blocker_references=tuple(
                f"{item.source_domain}:{item.source_reference}" for item in queue.items
            ),
            required_approvals=("FINANCE_APPROVE",),
            blockers=tuple(blockers),
            overall_readiness="READY" if not blockers else "BLOCKED",
            evidence_digest=digest,
            generated_at=generated_at,
        )

    @staticmethod
    async def _period_close_exceptions(
        session: AsyncSession, *, company_id: UUID, period_id: UUID
    ) -> tuple[AccountingOperationalException, ...]:
        return tuple(
            (
                await session.scalars(
                    select(AccountingOperationalException).where(
                        AccountingOperationalException.company_id == company_id,
                        AccountingOperationalException.period_id == period_id,
                        AccountingOperationalException.status.in_(
                            ("open", "held", "recommended")
                        ),
                        AccountingOperationalException.severity == "blocking",
                        AccountingOperationalException.operation_restriction
                        == "period_close",
                    )
                )
            ).all()
        )


accounting_close_control_service = AccountingCloseControlService(
    provider=CanonicalCloseReportEvidenceProvider(
        qbo_report_pins=settings.qbo_close_report_pins,
        qbo_evidence_root=(
            Path(settings.qbo_production_evidence_root)
            if settings.qbo_production_evidence_root
            else None
        ),
    ),
    payroll_provider=NativePayrollCloseEvidenceProvider(),
)
