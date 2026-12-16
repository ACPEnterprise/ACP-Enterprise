"""Governed composition of Payroll PostingFacts with native Accounting Core."""

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.models import Journal
from app.accounting.posting.contracts import PostingOutcome, PostingReceipt, PostingSide
from app.accounting.posting.rules import PostingRuleRegistry
from app.accounting.posting.service import AutomatedPostingService
from app.events.schemas import BusinessEventCreate
from app.events.service import BusinessEventService
from app.events.types import EventType
from app.platform.audit.service import AuditEntry, AuditService, audit_service
from app.platform.permissions.authorization import AuthorizationContext

from .accounting_posting import PayrollPostingFactCandidate
from .contracts import PayrollAuthorizationError, PayrollConflictError, canonical_digest
from .models import (
    PayrollAccountingConsumptionRecord,
    PayrollRemittanceInstructionRecord,
    PayrollRemittanceObligationRecord,
    PayrollRunRecord,
)
from .permissions import PayrollPermission


@dataclass(frozen=True)
class PayrollAccountingReconciliation:
    payroll_run_id: UUID
    currency: str
    approved_net_pay: Decimal
    accrued: Decimal
    wage_settled: Decimal
    remittance_settled: Decimal
    outstanding_net_pay: Decimal
    approved_accrual: Decimal
    accrual_disposition: str
    wage_disposition: str
    tax_obligation: Decimal
    tax_remitted: Decimal
    tax_disposition: str
    deduction_obligation: Decimal
    deduction_remitted: Decimal
    deduction_disposition: str
    benefit_obligation: Decimal
    benefit_remitted: Decimal
    benefit_disposition: str
    disposition: str
    reconciliation_digest: str


class PayrollAccountingFinalizationService:
    """Durably consumes Payroll facts and delegates all journal governance."""

    def __init__(self, *, audit: AuditService = audit_service) -> None:
        self._audit = audit

    async def persist_candidate(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        candidate: PayrollPostingFactCandidate,
    ) -> PayrollAccountingConsumptionRecord:
        self._require(context, PayrollPermission.ACCOUNTING_PREPARE)
        candidate.verify()
        fact = candidate.fact
        if fact.company_id != context.company.id:
            raise PayrollConflictError("Payroll Accounting candidate is cross-Company")
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": candidate.candidate_identity},
        )
        existing = await session.scalar(
            select(PayrollAccountingConsumptionRecord).where(
                PayrollAccountingConsumptionRecord.company_id == fact.company_id,
                PayrollAccountingConsumptionRecord.recognition_event
                == fact.event_type.removeprefix("payroll."),
                PayrollAccountingConsumptionRecord.source_event_id
                == fact.source_event_id,
            )
        )
        fact_digest = fact.canonical_digest()
        if existing:
            if (
                existing.fact_digest != fact_digest
                or existing.candidate_identity != candidate.candidate_identity
            ):
                raise PayrollConflictError(
                    "Payroll Accounting source consumption conflicts"
                )
            return existing
        debits = sum(
            (
                fact.components[leg.component]
                for leg in candidate.posting_rule.legs
                if leg.side is PostingSide.DEBIT
            ),
            Decimal(0),
        )
        record = PayrollAccountingConsumptionRecord(
            company_id=fact.company_id,
            recognition_event=fact.event_type.removeprefix("payroll."),
            source_type=fact.source_type,
            source_id=fact.source_id,
            source_event_id=fact.source_event_id,
            source_digest=fact.evidence_digest,
            fact_digest=fact_digest,
            candidate_identity=candidate.candidate_identity,
            amount=debits,
            currency=fact.currency,
            lifecycle="prepared",
            prepared_by_user_id=context.user.id,
        )
        session.add(record)
        await session.commit()
        return record

    async def post_candidate(
        self,
        session: AsyncSession,
        *,
        candidate: PayrollPostingFactCandidate,
        period_id: UUID,
        preparer: AuthorizationContext,
        approver: AuthorizationContext,
        poster: AuthorizationContext,
    ) -> PostingReceipt:
        consumption = await self.persist_candidate(
            session, context=preparer, candidate=candidate
        )
        if consumption.lifecycle == "posted":
            if consumption.journal_id is None or consumption.posted_at is None:
                raise PayrollConflictError(
                    "posted Payroll Accounting consumption is incomplete"
                )
            return PostingReceipt(
                candidate.fact.company_id,
                candidate.fact.branch_id,
                candidate.fact.source_event_id,
                candidate.fact.source_type,
                candidate.fact.source_id,
                consumption.journal_id,
                consumption.journal_version,
                candidate.posting_rule.version,
                PostingOutcome.POSTED,
                candidate.fact.effective_date,
                consumption.posted_at,
            )
        posting = AutomatedPostingService(
            rules=PostingRuleRegistry((candidate.posting_rule,))
        )
        receipt = await posting.post(
            session,
            fact=candidate.fact,
            period_id=period_id,
            preparer=preparer,
            approver=approver,
            poster=poster,
        )
        value = await session.scalar(
            select(PayrollAccountingConsumptionRecord)
            .where(PayrollAccountingConsumptionRecord.id == consumption.id)
            .with_for_update()
        )
        if value is None:
            raise PayrollConflictError("Payroll Accounting consumption disappeared")
        if value.journal_id not in {None, receipt.journal_id}:
            raise PayrollConflictError("Payroll Accounting journal linkage conflicts")
        value.lifecycle, value.journal_id, value.journal_version, value.posted_at = (
            "posted",
            receipt.journal_id,
            receipt.journal_version,
            receipt.posted_at,
        )
        details: dict[str, object] = {
            "consumption_id": str(value.id),
            "fact_digest": value.fact_digest,
            "journal_id": str(receipt.journal_id),
            "recognition_event": value.recognition_event,
            "lifecycle": value.lifecycle,
        }
        BusinessEventService.stage(
            session,
            BusinessEventCreate(
                event_type=EventType.PAYROLL_ACCOUNTING_FACT_POSTED,
                entity_type="payroll_accounting_consumption",
                entity_id=value.id,
                company_id=value.company_id,
                user_id=poster.user.id,
                payload=details,
            ),
        )
        self._audit.stage(
            session,
            AuditEntry(
                action="payroll.accounting_fact.posted",
                resource_type="payroll_accounting_consumption",
                actor_user_id=poster.user.id,
                company_id=value.company_id,
                resource_id=value.id,
                details=details,
            ),
        )
        await session.commit()
        return receipt

    async def reconciliation(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        payroll_run_id: UUID,
    ) -> PayrollAccountingReconciliation:
        self._require(context, PayrollPermission.ACCOUNTING_READ)
        run = await session.scalar(
            select(PayrollRunRecord).where(
                PayrollRunRecord.company_id == context.company.id,
                PayrollRunRecord.id == payroll_run_id,
                PayrollRunRecord.lifecycle == "approved",
            )
        )
        if run is None:
            raise PayrollConflictError(
                "approved Payroll run is required for reconciliation"
            )
        rows = tuple(
            (
                await session.scalars(
                    select(PayrollAccountingConsumptionRecord).where(
                        PayrollAccountingConsumptionRecord.company_id
                        == context.company.id,
                        PayrollAccountingConsumptionRecord.source_id == run.id,
                        PayrollAccountingConsumptionRecord.lifecycle == "posted",
                    )
                )
            ).all()
        )
        journal_ids = tuple(row.journal_id for row in rows if row.journal_id is not None)
        journals = tuple(
            (
                await session.scalars(
                    select(Journal).where(
                        Journal.company_id == context.company.id,
                        Journal.id.in_(journal_ids or (None,)),
                    )
                )
            ).all()
        )
        reversal_ids: set[UUID] = set()
        if journal_ids:
            reversal_ids = set(
                (
                    await session.scalars(
                        select(Journal.reversal_of_id).where(
                            Journal.company_id == context.company.id,
                            Journal.reversal_of_id.in_(journal_ids),
                            Journal.status == "posted",
                        )
                    )
                ).all()
            )
        obligations = tuple(
            (
                await session.scalars(
                    select(PayrollRemittanceObligationRecord).where(
                        PayrollRemittanceObligationRecord.company_id
                        == context.company.id,
                        PayrollRemittanceObligationRecord.payroll_run_id == run.id,
                        PayrollRemittanceObligationRecord.lifecycle.not_in(
                            ("superseded", "voided", "returned", "reversed")
                        ),
                    )
                )
            ).all()
        )
        obligation_ids = tuple(item.id for item in obligations)
        instructions = tuple(
            (
                await session.scalars(
                    select(PayrollRemittanceInstructionRecord).where(
                        PayrollRemittanceInstructionRecord.company_id
                        == context.company.id,
                        PayrollRemittanceInstructionRecord.obligation_id.in_(
                            obligation_ids or (None,)
                        ),
                    )
                )
            ).all()
        )
        result = reconcile_payroll_posting_evidence(
            run=run,
            consumptions=rows,
            journals=journals,
            reversal_ids=reversal_ids,
            obligations=obligations,
            instructions=instructions,
        )
        return result

    @staticmethod
    def _require(context: AuthorizationContext, permission: str) -> None:
        if not context.has_permission(permission):
            raise PayrollAuthorizationError("Payroll Accounting permission denied")


def reconcile_payroll_posting_evidence(
    *,
    run: PayrollRunRecord,
    consumptions: tuple[PayrollAccountingConsumptionRecord, ...],
    journals: tuple[Journal, ...],
    reversal_ids: set[UUID],
    obligations: tuple[PayrollRemittanceObligationRecord, ...],
    instructions: tuple[PayrollRemittanceInstructionRecord, ...],
) -> PayrollAccountingReconciliation:
    """Reconcile each obligation class without allowing one event to net another."""
    journal_by_id = {item.id: item for item in journals}
    rows: list[PayrollAccountingConsumptionRecord] = []
    for row in consumptions:
        journal = journal_by_id.get(row.journal_id)
        expected_identity = f"{row.source_type}:{row.source_id}:{row.source_event_id}"
        if (
            journal is not None
            and row.lifecycle == "posted"
            and row.posted_at is not None
            and journal.id not in reversal_ids
            and journal.status == "posted"
            and journal.posted_at == row.posted_at
            and journal.version == row.journal_version
            and journal.company_id == run.company_id == row.company_id
            and journal.currency == run.currency == row.currency
            and journal.source_system == "acp_enterprise"
            and journal.source_type == row.source_type
            and journal.source_identity == expected_identity
            and journal.source_digest == row.fact_digest
        ):
            rows.append(row)
    accrued = sum(
        (row.amount for row in rows if row.recognition_event == "payroll_accrual"),
        Decimal(0),
    )
    approved_accrual = run.aggregate_gross + run.aggregate_employer_contributions
    accrual_disposition = (
        "matched" if accrued == approved_accrual else "review_required"
    )
    wage = sum(
        (row.amount for row in rows if row.recognition_event == "wage_settlement"),
        Decimal(0),
    )
    outstanding = run.aggregate_net_pay - wage
    if outstanding < 0:
        raise PayrollConflictError(
            "Payroll Accounting settlement exceeds approved net pay"
        )
    wage_disposition = "matched" if outstanding == 0 else "outstanding"

    instruction_by_obligation = {item.obligation_id: item for item in instructions}
    rows_by_instruction: dict[UUID, list[PayrollAccountingConsumptionRecord]] = {}
    for row in rows:
        if row.recognition_event in {"tax_remittance", "deduction_remittance"}:
            rows_by_instruction.setdefault(row.source_event_id, []).append(row)

    def remittance_control(
        classifications: set[str], expected_event: str
    ) -> tuple[Decimal, Decimal, str]:
        selected = tuple(
            item for item in obligations if item.classification in classifications
        )
        obligation_total = sum((item.amount for item in selected), Decimal(0))
        posted_total = Decimal(0)
        complete = True
        for obligation in selected:
            instruction = instruction_by_obligation.get(obligation.id)
            matching_rows = (
                rows_by_instruction.get(instruction.id, []) if instruction else []
            )
            row = matching_rows[0] if len(matching_rows) == 1 else None
            if (
                obligation.currency != run.currency
                or instruction is None
                or instruction.currency != run.currency
                or instruction.amount != obligation.amount
                or row is None
                or row.recognition_event != expected_event
                or row.amount != obligation.settled_amount
            ):
                complete = False
                continue
            posted_total += row.amount
            if obligation.settled_amount != obligation.amount:
                complete = False
        if not selected:
            return Decimal(0), Decimal(0), "not_applicable"
        return (
            obligation_total,
            posted_total,
            "matched" if complete and posted_total == obligation_total else "outstanding",
        )

    tax_obligation, tax_remitted, tax_disposition = remittance_control(
        {"employee_tax_withholding", "employer_payroll_tax"}, "tax_remittance"
    )
    deduction_obligation, deduction_remitted, deduction_disposition = (
        remittance_control({"employee_deduction"}, "deduction_remittance")
    )
    benefit_obligation, benefit_remitted, benefit_disposition = remittance_control(
        {"employer_benefit_contribution"}, "deduction_remittance"
    )
    remittance = tax_remitted + deduction_remitted + benefit_remitted
    controls = (
        accrual_disposition,
        wage_disposition,
        tax_disposition,
        deduction_disposition,
        benefit_disposition,
    )
    disposition = (
        "reconciled"
        if all(item in {"matched", "not_applicable"} for item in controls)
        else "outstanding"
    )
    digest = canonical_digest(
        {
            "payroll_run_id": str(run.id),
            "run_digest": run.run_digest,
            "approved_accrual": str(approved_accrual),
            "accrued": str(accrued),
            "accrual_disposition": accrual_disposition,
            "wage_settled": str(wage),
            "wage_disposition": wage_disposition,
            "remittance_settled": str(remittance),
            "tax": [str(tax_obligation), str(tax_remitted), tax_disposition],
            "deduction": [
                str(deduction_obligation),
                str(deduction_remitted),
                deduction_disposition,
            ],
            "benefit": [
                str(benefit_obligation),
                str(benefit_remitted),
                benefit_disposition,
            ],
            "outstanding_net_pay": str(outstanding),
            "currency": run.currency,
            "disposition": disposition,
        }
    )
    return PayrollAccountingReconciliation(
        payroll_run_id=run.id,
        currency=run.currency,
        approved_net_pay=run.aggregate_net_pay,
        accrued=accrued,
        wage_settled=wage,
        remittance_settled=remittance,
        outstanding_net_pay=outstanding,
        approved_accrual=approved_accrual,
        accrual_disposition=accrual_disposition,
        wage_disposition=wage_disposition,
        tax_obligation=tax_obligation,
        tax_remitted=tax_remitted,
        tax_disposition=tax_disposition,
        deduction_obligation=deduction_obligation,
        deduction_remitted=deduction_remitted,
        deduction_disposition=deduction_disposition,
        benefit_obligation=benefit_obligation,
        benefit_remitted=benefit_remitted,
        benefit_disposition=benefit_disposition,
        disposition=disposition,
        reconciliation_digest=digest,
    )
