"""Governed source-fact rule resolution and multi-actor Accounting posting."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.errors import (
    AccountingConflict,
    AccountingNotFound,
    AccountingPermissionDenied,
    AccountingValidation,
)
from app.accounting.models import (
    AccountingOperationalException,
    AccountingSourcePostingReceipt,
    AccountingSourcePostingRuleLeg,
    AccountingSourcePostingRuleVersion,
    Journal,
)
from app.accounting.posting.contracts import (
    PostingFact,
    PostingLeg,
    PostingOutcome,
    PostingReceipt,
    PostingReceiptSink,
    PostingRule,
    PostingSide,
)
from app.accounting.posting.rules import PostingRuleRegistry
from app.accounting.posting.service import AutomatedPostingService
from app.accounting.posting.source_facts import (
    AP_BILL_EVENT_TYPE,
    AP_BILL_REVERSAL_EVENT_TYPE,
    AP_BILL_REVERSAL_SOURCE_TYPE,
    AP_BILL_SOURCE_TYPE,
    AP_DISBURSEMENT_EVENT_TYPE,
    AP_DISBURSEMENT_REVERSAL_EVENT_TYPE,
    AP_DISBURSEMENT_REVERSAL_SOURCE_TYPE,
    AP_DISBURSEMENT_SOURCE_TYPE,
    AP_VENDOR_CREDIT_EVENT_TYPE,
    AP_VENDOR_CREDIT_SOURCE_TYPE,
    COMMISSION_EVENT_TYPE,
    COMMISSION_SOURCE_TYPE,
    INVENTORY_MATERIAL_ISSUE_SOURCE_TYPE,
    INVOICE_SOURCE_TYPE,
    JOB_LABOR_EVENT_TYPE,
    JOB_LABOR_SOURCE_TYPE,
    MANUAL_PAYMENT_SOURCE_TYPE,
    PAYMENT_CAPTURE_EVENT_TYPE,
    PAYMENT_CAPTURE_SOURCE_TYPE,
    PAYMENT_REFUND_EVENT_TYPE,
    PAYMENT_REFUND_SOURCE_TYPE,
    PAYMENT_SETTLEMENT_EVENT_TYPE,
    PAYMENT_SETTLEMENT_SOURCE_TYPE,
    derive_approved_bill_fact,
    derive_bill_reversal_fact,
    derive_commission_fact,
    derive_disbursement_application_fact,
    derive_disbursement_reversal_fact,
    derive_invoice_issued_fact,
    derive_job_labor_fact,
    derive_manual_payment_fact,
    derive_material_issue_fact,
    derive_payment_capture_fact,
    derive_payment_refund_fact,
    derive_payment_settlement_fact,
    derive_vendor_credit_fact,
    record_posted_source_receipt,
)
from app.accounting.repository import accounting_repository
from app.accounting.service import accounting_service
from app.accounts_payable.errors import AccountsPayableError
from app.invoicing.errors import InvoiceError
from app.payments.errors import PaymentError
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

SOURCE_RULE_PAIRS = {
    (AP_BILL_SOURCE_TYPE, AP_BILL_EVENT_TYPE),
    (AP_BILL_REVERSAL_SOURCE_TYPE, AP_BILL_REVERSAL_EVENT_TYPE),
    (AP_VENDOR_CREDIT_SOURCE_TYPE, AP_VENDOR_CREDIT_EVENT_TYPE),
    (AP_DISBURSEMENT_SOURCE_TYPE, AP_DISBURSEMENT_EVENT_TYPE),
    (AP_DISBURSEMENT_REVERSAL_SOURCE_TYPE, AP_DISBURSEMENT_REVERSAL_EVENT_TYPE),
    (INVOICE_SOURCE_TYPE, "invoice.issued"),
    (MANUAL_PAYMENT_SOURCE_TYPE, "invoice.manual_payment_recorded"),
    (INVENTORY_MATERIAL_ISSUE_SOURCE_TYPE, "inventory.material_issued"),
    (COMMISSION_SOURCE_TYPE, COMMISSION_EVENT_TYPE),
    (JOB_LABOR_SOURCE_TYPE, JOB_LABOR_EVENT_TYPE),
    (PAYMENT_CAPTURE_SOURCE_TYPE, PAYMENT_CAPTURE_EVENT_TYPE),
    (PAYMENT_REFUND_SOURCE_TYPE, PAYMENT_REFUND_EVENT_TYPE),
    (PAYMENT_SETTLEMENT_SOURCE_TYPE, PAYMENT_SETTLEMENT_EVENT_TYPE),
}


def _digest(document: object) -> str:
    return sha256(
        json.dumps(document, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class SourcePostingRuleLegDraft:
    component: str
    account_id: UUID
    posting_side: PostingSide
    description: str


@dataclass(frozen=True, slots=True)
class SourcePostingRuleDraft:
    rule_version: str
    source_type: str
    event_type: str
    currency: str
    effective_start: date
    effective_end: date | None
    decision_evidence_digest: str
    legs: tuple[SourcePostingRuleLegDraft, ...]


def _validate_pair(source_type: str, event_type: str) -> None:
    if (source_type, event_type) not in SOURCE_RULE_PAIRS:
        raise AccountingValidation("Source posting rule pair is unsupported")


def _validate_interval(start: date, end: date | None) -> None:
    if end is not None and end <= start:
        raise AccountingValidation("Source posting rule interval is invalid")


def _validate_digest(value: str, field: str) -> None:
    if len(value) != 64 or any(
        character not in "0123456789abcdef" for character in value
    ):
        raise AccountingValidation(f"{field} must be a lowercase SHA-256 digest")


def _posting_rule(
    rule: AccountingSourcePostingRuleVersion,
    legs: tuple[AccountingSourcePostingRuleLeg, ...],
    fact: PostingFact,
) -> PostingRule:
    if rule.lifecycle != "approved":
        raise AccountingValidation("An approved source posting rule is required")
    if rule.company_id != fact.company_id:
        raise AccountingConflict("Source posting rule is outside the fact company")
    if rule.source_type != fact.source_type or rule.event_type != fact.event_type:
        raise AccountingConflict("Source posting rule does not match the fact")
    if rule.currency != fact.currency or not (
        rule.effective_start <= fact.effective_date
        and (rule.effective_end is None or fact.effective_date < rule.effective_end)
    ):
        raise AccountingValidation("No effective source posting rule covers the fact")
    if rule.approved_by_user_id is None or rule.approved_at is None:
        raise AccountingValidation(
            "Source posting rule approval evidence is incomplete"
        )
    components = {leg.component for leg in legs}
    if components != set(fact.components) or len(legs) != len(components):
        raise AccountingValidation(
            "Approved source posting rule does not map the fact exactly"
        )
    return PostingRule(
        company_id=rule.company_id,
        event_type=rule.event_type,
        version=rule.rule_version,
        effective_from=rule.effective_start,
        effective_to=rule.effective_end,
        approved_at=rule.approved_at,
        approved_by_user_id=rule.approved_by_user_id,
        legs=tuple(
            PostingLeg(
                component=leg.component,
                account_id=leg.account_id,
                side=PostingSide(leg.posting_side),
                description=leg.description,
            )
            for leg in legs
        ),
    )


async def _assert_source_operation_allowed(
    session: AsyncSession, fact: PostingFact
) -> None:
    await _assert_posting_identity_allowed(
        session,
        company_id=fact.company_id,
        source_type=fact.source_type,
        source_id=fact.source_id,
        event_type=fact.event_type,
        identity=fact.source_identity,
    )


async def assert_journal_source_allowed(session: AsyncSession, journal: Journal) -> None:
    """Check late holds inside the locked journal transition, including generic routes."""
    if journal.journal_type != "automated" or journal.source_system != "acp_enterprise":
        return
    try:
        source_type, raw_id, raw_event_id = journal.source_identity.split(":")
        source_id, event_id = UUID(raw_id), UUID(raw_event_id)
    except ValueError as error:
        raise AccountingConflict("Invalid automated journal identity") from error
    event_type = dict(SOURCE_RULE_PAIRS).get(source_type)
    if (
        event_type is None
        or source_type != journal.source_type
        or journal.source_identity != f"{source_type}:{source_id}:{event_id}"
    ):
        raise AccountingConflict("Invalid automated journal source")
    await _assert_posting_identity_allowed(
        session,
        company_id=journal.company_id,
        source_type=source_type,
        source_id=source_id,
        event_type=event_type,
        identity=journal.source_identity,
    )


async def _assert_posting_identity_allowed(
    session: AsyncSession,
    *,
    company_id: UUID,
    source_type: str,
    source_id: UUID,
    event_type: str,
    identity: str,
) -> None:
    # Fully qualified event keys and linked native primary keys are unambiguous.
    # An unqualified source key must also match its document family.
    exception = AccountingOperationalException
    family = exception.family.in_((source_type, event_type))
    restriction = await session.scalar(
        select(exception.id).where(
            exception.company_id == company_id,
            exception.status.in_(("open", "held", "recommended")),
            (
                (exception.operation_restriction == "source_identity")
                & (
                    (exception.source_identity == identity)
                    | (exception.native_identity == str(source_id))
                    | (family & (exception.source_identity == str(source_id)))
                )
            )
            | ((exception.operation_restriction == "family") & family),
        )
    )
    if restriction is not None:
        raise AccountingConflict(
            "Source posting is held by an active governed accounting exception"
        )


class SourcePostingAuthority:
    """Persists approved source rules and executes source-derived posting only."""

    async def create_rule(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        draft: SourcePostingRuleDraft,
    ) -> AccountingSourcePostingRuleVersion:
        if not context.has_permission(AccountingPermission.PERIOD_MANAGE):
            raise AccountingPermissionDenied(
                "Source posting rule management is not authorized"
            )
        _validate_pair(draft.source_type, draft.event_type)
        _validate_interval(draft.effective_start, draft.effective_end)
        _validate_digest(draft.decision_evidence_digest, "decision_evidence_digest")
        if (
            not draft.rule_version.strip()
            or len(draft.currency) != 3
            or draft.currency != draft.currency.upper()
        ):
            raise AccountingValidation(
                "Source posting rule version and currency are required"
            )
        if len(draft.legs) < 2 or len({leg.component for leg in draft.legs}) != len(
            draft.legs
        ):
            raise AccountingValidation(
                "Source posting rule requires unique balanced components"
            )
        for leg in draft.legs:
            if not leg.component.strip() or not leg.description.strip():
                raise AccountingValidation(
                    "Source posting rule legs require component and description"
                )
        content = {
            "company_id": str(context.company.id),
            "source_type": draft.source_type,
            "event_type": draft.event_type,
            "rule_version": draft.rule_version,
            "currency": draft.currency,
            "effective_start": draft.effective_start.isoformat(),
            "effective_end": draft.effective_end.isoformat()
            if draft.effective_end
            else None,
            "decision_evidence_digest": draft.decision_evidence_digest,
            "legs": [
                {
                    "component": leg.component,
                    "account_id": str(leg.account_id),
                    "posting_side": leg.posting_side.value,
                    "description": leg.description,
                }
                for leg in sorted(draft.legs, key=lambda item: item.component)
            ],
        }
        async with session.begin():
            chart = await accounting_repository.active_chart(
                session, context.company.id
            )
            if chart is None or chart.currency != draft.currency:
                raise AccountingValidation(
                    "An active company chart with matching currency is required"
                )
            for leg in draft.legs:
                account = await accounting_repository.account(
                    session, context.company.id, leg.account_id
                )
                if account is None or account.status != "active":
                    raise AccountingValidation(
                        "Every source rule leg requires an active company account"
                    )
            rule = AccountingSourcePostingRuleVersion(
                company_id=context.company.id,
                source_type=draft.source_type,
                event_type=draft.event_type,
                rule_version=draft.rule_version.strip(),
                currency=draft.currency,
                effective_start=draft.effective_start,
                effective_end=draft.effective_end,
                lifecycle="draft",
                decision_evidence_digest=draft.decision_evidence_digest,
                rule_digest=_digest(content),
                created_by_user_id=context.user.id,
            )
            session.add(rule)
            await session.flush()
            session.add_all(
                AccountingSourcePostingRuleLeg(
                    company_id=context.company.id,
                    rule_id=rule.id,
                    component=leg.component,
                    posting_side=leg.posting_side.value,
                    account_id=leg.account_id,
                    description=leg.description.strip(),
                )
                for leg in draft.legs
            )
            await session.flush()
        return rule

    async def approve_rule(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        rule_id: UUID,
    ) -> AccountingSourcePostingRuleVersion:
        if not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise AccountingPermissionDenied(
                "Source posting rule approval is not authorized"
            )
        async with session.begin():
            rule = await session.scalar(
                select(AccountingSourcePostingRuleVersion)
                .where(
                    AccountingSourcePostingRuleVersion.company_id == context.company.id,
                    AccountingSourcePostingRuleVersion.id == rule_id,
                )
                .with_for_update()
            )
            if rule is None or rule.lifecycle != "draft":
                raise AccountingConflict("Draft source posting rule is unavailable")
            if rule.created_by_user_id == context.user.id:
                raise AccountingConflict(
                    "Source posting rule drafter cannot self-approve"
                )
            overlap = await session.scalar(
                select(AccountingSourcePostingRuleVersion.id).where(
                    AccountingSourcePostingRuleVersion.company_id == rule.company_id,
                    AccountingSourcePostingRuleVersion.source_type == rule.source_type,
                    AccountingSourcePostingRuleVersion.event_type == rule.event_type,
                    AccountingSourcePostingRuleVersion.currency == rule.currency,
                    AccountingSourcePostingRuleVersion.lifecycle == "approved",
                    AccountingSourcePostingRuleVersion.effective_start
                    < (rule.effective_end or date.max),
                    (
                        AccountingSourcePostingRuleVersion.effective_end.is_(None)
                        | (
                            AccountingSourcePostingRuleVersion.effective_end
                            > rule.effective_start
                        )
                    ),
                )
            )
            if overlap is not None:
                raise AccountingConflict("Approved source posting rules overlap")
            rule.lifecycle = "approved"
            rule.approved_by_user_id = context.user.id
            rule.approved_at = datetime.now(timezone.utc)
        return rule

    async def resolve_rule(
        self, session: AsyncSession, *, fact: PostingFact
    ) -> PostingRule:
        rows = (
            await session.scalars(
                select(AccountingSourcePostingRuleVersion).where(
                    AccountingSourcePostingRuleVersion.company_id == fact.company_id,
                    AccountingSourcePostingRuleVersion.source_type == fact.source_type,
                    AccountingSourcePostingRuleVersion.event_type == fact.event_type,
                    AccountingSourcePostingRuleVersion.currency == fact.currency,
                    AccountingSourcePostingRuleVersion.lifecycle == "approved",
                    AccountingSourcePostingRuleVersion.effective_start
                    <= fact.effective_date,
                    (
                        AccountingSourcePostingRuleVersion.effective_end.is_(None)
                        | (
                            AccountingSourcePostingRuleVersion.effective_end
                            > fact.effective_date
                        )
                    ),
                )
            )
        ).all()
        if len(rows) != 1:
            raise AccountingConflict(
                "Exactly one approved effective source posting rule is required"
            )
        legs = tuple(
            (
                await session.scalars(
                    select(AccountingSourcePostingRuleLeg).where(
                        AccountingSourcePostingRuleLeg.company_id == fact.company_id,
                        AccountingSourcePostingRuleLeg.rule_id == rows[0].id,
                    )
                )
            ).all()
        )
        for leg in legs:
            account = await accounting_repository.account(
                session, fact.company_id, leg.account_id
            )
            if account is None or account.status != "active":
                raise AccountingValidation(
                    "Resolved source posting rule uses an inactive account"
                )
        return _posting_rule(rows[0], legs, fact)

    async def post_source(
        self,
        session: AsyncSession,
        *,
        source_type: str,
        source_id: UUID,
        source_event_id: UUID,
        period_id: UUID,
        preparer: AuthorizationContext,
        approver: AuthorizationContext,
        poster: AuthorizationContext,
    ) -> object:
        if source_type == AP_BILL_SOURCE_TYPE:
            fact = await derive_approved_bill_fact(
                session,
                company_id=preparer.company.id,
                bill_id=source_id,
                source_event_id=source_event_id,
            )
        elif source_type == AP_VENDOR_CREDIT_SOURCE_TYPE:
            fact = await derive_vendor_credit_fact(
                session,
                company_id=preparer.company.id,
                credit_id=source_id,
                source_event_id=source_event_id,
            )
        elif source_type == AP_DISBURSEMENT_SOURCE_TYPE:
            fact = await derive_disbursement_application_fact(
                session,
                company_id=preparer.company.id,
                application_id=source_id,
                source_event_id=source_event_id,
            )
        elif source_type == AP_BILL_REVERSAL_SOURCE_TYPE:
            fact = await derive_bill_reversal_fact(
                session,
                company_id=preparer.company.id,
                bill_id=source_id,
                source_event_id=source_event_id,
            )
        elif source_type == AP_DISBURSEMENT_REVERSAL_SOURCE_TYPE:
            fact = await derive_disbursement_reversal_fact(
                session,
                company_id=preparer.company.id,
                disbursement_id=source_id,
                source_event_id=source_event_id,
            )
        elif source_type == INVOICE_SOURCE_TYPE:
            fact = await derive_invoice_issued_fact(
                session,
                company_id=preparer.company.id,
                invoice_id=source_id,
                source_event_id=source_event_id,
            )
        elif source_type == MANUAL_PAYMENT_SOURCE_TYPE:
            fact = await derive_manual_payment_fact(
                session,
                company_id=preparer.company.id,
                payment_id=source_id,
            )
            if fact.source_event_id != source_event_id:
                raise AccountingConflict(
                    "Manual payment source event does not match the request"
                )
        elif source_type == INVENTORY_MATERIAL_ISSUE_SOURCE_TYPE:
            fact = await derive_material_issue_fact(
                session,
                company_id=preparer.company.id,
                issue_id=source_id,
                source_event_id=source_event_id,
            )
        elif source_type == COMMISSION_SOURCE_TYPE:
            fact = await derive_commission_fact(
                session,
                company_id=preparer.company.id,
                commission_id=source_id,
                source_event_id=source_event_id,
            )
        elif source_type == JOB_LABOR_SOURCE_TYPE:
            fact = await derive_job_labor_fact(
                session,
                company_id=preparer.company.id,
                interval_id=source_id,
                source_event_id=source_event_id,
            )
        elif source_type == PAYMENT_CAPTURE_SOURCE_TYPE:
            fact = await derive_payment_capture_fact(
                session,
                company_id=preparer.company.id,
                receipt_id=source_id,
                source_event_id=source_event_id,
            )
        elif source_type == PAYMENT_REFUND_SOURCE_TYPE:
            fact = await derive_payment_refund_fact(
                session,
                company_id=preparer.company.id,
                refund_id=source_id,
                source_event_id=source_event_id,
            )
        elif source_type == PAYMENT_SETTLEMENT_SOURCE_TYPE:
            fact = await derive_payment_settlement_fact(
                session,
                company_id=preparer.company.id,
                settlement_id=source_id,
                source_event_id=source_event_id,
            )
        else:
            raise AccountingValidation("Source posting type is unsupported")
        if any(
            context.company.id != fact.company_id
            for context in (preparer, approver, poster)
        ):
            raise AccountingConflict(
                "All posting actors must belong to the fact company"
            )
        if len({preparer.user.id, approver.user.id, poster.user.id}) != 3:
            raise AccountingConflict("Source posting requires three distinct actors")
        existing = await session.scalar(
            select(AccountingSourcePostingReceipt).where(
                AccountingSourcePostingReceipt.company_id == fact.company_id,
                AccountingSourcePostingReceipt.source_identity == fact.source_identity,
            )
        )
        if existing is not None:
            if existing.fact_digest != fact.canonical_digest():
                raise AccountingConflict(
                    "Existing source receipt conflicts with the source fact"
                )
            return existing
        await _assert_source_operation_allowed(session, fact)
        rule = await self.resolve_rule(session, fact=fact)
        # Fact/rule derivation is read-only, but SQLAlchemy starts an implicit
        # transaction for those reads.  Automated posting owns the next
        # transaction, so close the read boundary before entering it.
        rollback = getattr(session, "rollback", None)
        if rollback is not None:
            await rollback()
        receipt = await AutomatedPostingService(
            rules=PostingRuleRegistry((rule,))
        ).post(
            session,
            fact=fact,
            period_id=period_id,
            preparer=preparer,
            approver=approver,
            poster=poster,
        )
        return await record_posted_source_receipt(
            session,
            fact=fact,
            receipt=receipt,
            recorded_by_user_id=poster.user.id,
        )

    async def prepare_source(
        self,
        session: AsyncSession,
        *,
        source_type: str,
        source_id: UUID,
        source_event_id: UUID,
        period_id: UUID,
        context: AuthorizationContext,
    ) -> Journal:
        """Derive and prepare a source journal for the separate approval step.

        The request contains identities only. Amounts, components, evidence
        digests and account legs are derived from the owning source record and
        the approved company rule. Approval and posting remain separate
        authenticated transitions on the existing Journal endpoints.
        """
        fact = await self._fact(
            session,
            company_id=context.company.id,
            source_type=source_type,
            source_id=source_id,
            source_event_id=source_event_id,
        )
        if fact.branch_id is not None and not context.can_access_branch(fact.branch_id):
            raise AccountingConflict("Source branch is outside the authenticated scope")
        existing = await session.scalar(
            select(Journal).where(
                Journal.company_id == fact.company_id,
                Journal.source_identity == fact.source_identity,
            )
        )
        if existing is not None:
            if (
                existing.period_id != period_id
                or existing.journal_type != "automated"
                or existing.source_system != "acp_enterprise"
                or existing.source_type != fact.source_type
            ):
                raise AccountingConflict("Existing journal conflicts with the requested source or period")
            lines = await accounting_repository.lines(session, fact.company_id, existing.id)
            if not accounting_service.journal_lines_visible(context, lines):
                raise AccountingNotFound("Source posting journal was not found")
            if existing.source_digest != fact.canonical_digest():
                raise AccountingConflict(
                    "Existing source journal conflicts with the source fact"
                )
            if existing.status == "draft":
                existing_journal_id = existing.id
                existing_version = existing.version
                await session.rollback()
                existing = await accounting_service.prepare_journal(
                    session,
                    context=context,
                    journal_id=existing_journal_id,
                    expected_version=existing_version,
                )
            return existing
        await _assert_source_operation_allowed(session, fact)
        rule = await self.resolve_rule(session, fact=fact)
        posting = AutomatedPostingService(rules=PostingRuleRegistry((rule,)))
        data = posting._journal_create(fact, rule, period_id)
        # The source fact and rule queries implicitly opened a read
        # transaction.  Journal creation starts its own governed transaction.
        await session.rollback()
        journal = await accounting_service.create_journal(
            session, context=context, data=data
        )
        if journal.status == "draft":
            journal = await accounting_service.prepare_journal(
                session,
                context=context,
                journal_id=journal.id,
                expected_version=journal.version,
            )
        return journal

    async def finalize_source(
        self,
        session: AsyncSession,
        *,
        source_type: str,
        source_id: UUID,
        source_event_id: UUID,
        journal_id: UUID,
        context: AuthorizationContext,
        receipt_sink: PostingReceiptSink | None = None,
    ) -> AccountingSourcePostingReceipt:
        """Bind a posted existing journal to its source fact exactly once."""
        fact = await self._fact(
            session,
            company_id=context.company.id,
            source_type=source_type,
            source_id=source_id,
            source_event_id=source_event_id,
        )
        if fact.branch_id is not None and not context.can_access_branch(fact.branch_id):
            raise AccountingConflict("Source branch is outside the authenticated scope")
        journal = await accounting_repository.journal(
            session, context.company.id, journal_id
        )
        if journal is None or journal.status != "posted" or journal.posted_at is None:
            raise AccountingConflict(
                "Source journal must be posted before finalization"
            )
        if (
            journal.source_type != fact.source_type
            or journal.source_identity != fact.source_identity
            or journal.source_digest != fact.canonical_digest()
        ):
            raise AccountingConflict("Posted journal is not bound to the source fact")
        # Finalization must validate the exact approved rule that created the
        # posted journal.  Resolving only the currently effective rule would
        # allow a later rule revision to be silently bound to an older journal;
        # accepting any matching journal version would allow an unapproved or
        # mismatched rule to receive a source receipt.
        rule = await session.scalar(
            select(AccountingSourcePostingRuleVersion).where(
                AccountingSourcePostingRuleVersion.company_id == fact.company_id,
                AccountingSourcePostingRuleVersion.source_type == fact.source_type,
                AccountingSourcePostingRuleVersion.event_type == fact.event_type,
                AccountingSourcePostingRuleVersion.rule_version
                == journal.posting_rule_version,
            )
        )
        if rule is None:
            raise AccountingConflict("Posted journal rule version was not found")
        legs = tuple(
            (
                await session.scalars(
                    select(AccountingSourcePostingRuleLeg).where(
                        AccountingSourcePostingRuleLeg.company_id == fact.company_id,
                        AccountingSourcePostingRuleLeg.rule_id == rule.id,
                    )
                )
            ).all()
        )
        _posting_rule(rule, legs, fact)
        await _assert_source_operation_allowed(session, fact)
        journal_id = journal.id
        journal_version = journal.version
        posted_at = journal.posted_at
        posting_rule_version = journal.posting_rule_version
        # Validation above is read-only.  Receipt persistence owns its
        # transaction and must not inherit SQLAlchemy's implicit read one.
        await session.rollback()
        receipt = PostingReceipt(
            company_id=fact.company_id,
            branch_id=fact.branch_id,
            source_event_id=fact.source_event_id,
            source_type=fact.source_type,
            source_id=fact.source_id,
            journal_id=journal_id,
            journal_version=journal_version,
            policy_version=posting_rule_version,
            status=PostingOutcome.POSTED,
            effective_date=fact.effective_date,
            posted_at=posted_at,
        )
        recorded = await record_posted_source_receipt(
            session,
            fact=fact,
            receipt=receipt,
            recorded_by_user_id=context.user.id,
        )
        if receipt_sink is not None:
            try:
                await receipt_sink.deliver(receipt)
            except (InvoiceError, PaymentError, AccountsPayableError) as error:
                raise AccountingConflict(
                    "Source domain rejected the Accounting posting receipt"
                ) from error
        return recorded

    async def approve_source(
        self,
        session: AsyncSession,
        *,
        source_type: str,
        source_id: UUID,
        source_event_id: UUID,
        journal_id: UUID,
        expected_version: int,
        context: AuthorizationContext,
        reason: str,
    ) -> Journal:
        """Approve a prepared journal only after re-deriving its source fact.

        The ordinary journal approval endpoint accepts an evidence digest from
        its caller because it supports several accounting workflows.  Source
        postings have stronger evidence available, so this seam derives the
        digest from the owning record and event and refuses caller-supplied
        substitutions.
        """
        if not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise AccountingPermissionDenied(
                "Source posting approval is not authorized"
            )
        fact = await self._fact(
            session,
            company_id=context.company.id,
            source_type=source_type,
            source_id=source_id,
            source_event_id=source_event_id,
        )
        if fact.branch_id is not None and not context.can_access_branch(fact.branch_id):
            raise AccountingConflict("Source branch is outside the authenticated scope")
        journal = await accounting_repository.journal(
            session, context.company.id, journal_id
        )
        if journal is None or journal.status != "prepared":
            raise AccountingConflict("Source journal must be prepared before approval")
        if (
            journal.source_type != fact.source_type
            or journal.source_identity != fact.source_identity
            or journal.source_digest != fact.canonical_digest()
            or journal.posting_rule_version == ""
        ):
            raise AccountingConflict("Prepared journal is not bound to the source fact")
        rule = await session.scalar(
            select(AccountingSourcePostingRuleVersion).where(
                AccountingSourcePostingRuleVersion.company_id == fact.company_id,
                AccountingSourcePostingRuleVersion.source_type == fact.source_type,
                AccountingSourcePostingRuleVersion.event_type == fact.event_type,
                AccountingSourcePostingRuleVersion.rule_version
                == journal.posting_rule_version,
            )
        )
        if rule is None:
            raise AccountingConflict("Prepared journal rule version was not found")
        legs = tuple(
            (
                await session.scalars(
                    select(AccountingSourcePostingRuleLeg).where(
                        AccountingSourcePostingRuleLeg.company_id == fact.company_id,
                        AccountingSourcePostingRuleLeg.rule_id == rule.id,
                    )
                )
            ).all()
        )
        _posting_rule(rule, legs, fact)
        await _assert_source_operation_allowed(session, fact)
        journal_id = journal.id
        await session.rollback()
        return await accounting_service.approve_journal(
            session,
            context=context,
            journal_id=journal_id,
            expected_version=expected_version,
            evidence_digest=fact.canonical_digest(),
            reason=reason,
        )

    @staticmethod
    async def _prepare_existing(
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        journal: Journal,
    ) -> Journal:
        return await accounting_service.prepare_journal(
            session,
            context=context,
            journal_id=journal.id,
            expected_version=journal.version,
        )

    @staticmethod
    async def _fact(
        session: AsyncSession,
        *,
        company_id: UUID,
        source_type: str,
        source_id: UUID,
        source_event_id: UUID,
    ) -> PostingFact:
        if source_type == AP_BILL_SOURCE_TYPE:
            return await derive_approved_bill_fact(
                session,
                company_id=company_id,
                bill_id=source_id,
                source_event_id=source_event_id,
            )
        if source_type == AP_VENDOR_CREDIT_SOURCE_TYPE:
            return await derive_vendor_credit_fact(
                session,
                company_id=company_id,
                credit_id=source_id,
                source_event_id=source_event_id,
            )
        if source_type == AP_DISBURSEMENT_SOURCE_TYPE:
            return await derive_disbursement_application_fact(
                session,
                company_id=company_id,
                application_id=source_id,
                source_event_id=source_event_id,
            )
        if source_type == AP_BILL_REVERSAL_SOURCE_TYPE:
            return await derive_bill_reversal_fact(
                session,
                company_id=company_id,
                bill_id=source_id,
                source_event_id=source_event_id,
            )
        if source_type == AP_DISBURSEMENT_REVERSAL_SOURCE_TYPE:
            return await derive_disbursement_reversal_fact(
                session,
                company_id=company_id,
                disbursement_id=source_id,
                source_event_id=source_event_id,
            )
        if source_type == INVOICE_SOURCE_TYPE:
            return await derive_invoice_issued_fact(
                session,
                company_id=company_id,
                invoice_id=source_id,
                source_event_id=source_event_id,
            )
        if source_type == MANUAL_PAYMENT_SOURCE_TYPE:
            fact = await derive_manual_payment_fact(
                session, company_id=company_id, payment_id=source_id
            )
            if fact.source_event_id != source_event_id:
                raise AccountingConflict(
                    "Manual payment source event does not match the request"
                )
            return fact
        if source_type == INVENTORY_MATERIAL_ISSUE_SOURCE_TYPE:
            return await derive_material_issue_fact(
                session,
                company_id=company_id,
                issue_id=source_id,
                source_event_id=source_event_id,
            )
        if source_type == COMMISSION_SOURCE_TYPE:
            return await derive_commission_fact(
                session,
                company_id=company_id,
                commission_id=source_id,
                source_event_id=source_event_id,
            )
        if source_type == JOB_LABOR_SOURCE_TYPE:
            return await derive_job_labor_fact(
                session,
                company_id=company_id,
                interval_id=source_id,
                source_event_id=source_event_id,
            )
        if source_type == PAYMENT_CAPTURE_SOURCE_TYPE:
            return await derive_payment_capture_fact(
                session,
                company_id=company_id,
                receipt_id=source_id,
                source_event_id=source_event_id,
            )
        if source_type == PAYMENT_REFUND_SOURCE_TYPE:
            return await derive_payment_refund_fact(
                session,
                company_id=company_id,
                refund_id=source_id,
                source_event_id=source_event_id,
            )
        if source_type == PAYMENT_SETTLEMENT_SOURCE_TYPE:
            return await derive_payment_settlement_fact(
                session,
                company_id=company_id,
                settlement_id=source_id,
                source_event_id=source_event_id,
            )
        raise AccountingValidation("Source posting type is unsupported")


source_posting_authority = SourcePostingAuthority()
