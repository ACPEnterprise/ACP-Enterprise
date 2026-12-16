from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.accounting.errors import (
    AccountingConflict,
    AccountingPermissionDenied,
    AccountingValidation,
)
from app.accounting.posting.contracts import (
    PostingFact,
    PostingLeg,
    PostingOutcome,
    PostingReceipt,
    PostingRule,
    PostingSide,
)
from app.accounting.posting.source_facts import COMMISSION_SOURCE_TYPE
from app.accounting.posting.source_posting import (
    SourcePostingAuthority,
    SourcePostingRuleDraft,
    SourcePostingRuleLegDraft,
    _posting_rule,
)
from app.invoicing.errors import InvoiceConflict
from app.platform.permissions.codes import AccountingPermission
from app.scheduling import models as scheduling_models  # noqa: F401


def _fact() -> PostingFact:
    return PostingFact(
        schema_version="1.0",
        company_id=uuid4(),
        branch_id=uuid4(),
        source_event_id=uuid4(),
        source_type="invoice",
        source_id=uuid4(),
        event_type="invoice.issued",
        effective_date=date(2026, 12, 14),
        occurred_at=datetime(2026, 12, 14, tzinfo=timezone.utc),
        currency="USD",
        components={
            "accounts_receivable_control": Decimal("99.00"),
            "sales_revenue": Decimal("90.00"),
            "sales_tax_payable": Decimal("9.00"),
        },
        evidence_digest="a" * 64,
    )


def _rule_and_legs(fact: PostingFact):
    rule = SimpleNamespace(
        company_id=fact.company_id,
        source_type=fact.source_type,
        event_type=fact.event_type,
        currency=fact.currency,
        effective_start=date(2026, 1, 1),
        effective_end=None,
        lifecycle="approved",
        approved_by_user_id=uuid4(),
        approved_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        rule_version="golden-invoice-v1",
    )
    legs = tuple(
        SimpleNamespace(
            component=component,
            account_id=uuid4(),
            posting_side=side,
            description=component,
        )
        for component, side in (
            ("accounts_receivable_control", "debit"),
            ("sales_revenue", "credit"),
            ("sales_tax_payable", "credit"),
        )
    )
    return rule, legs


def test_resolved_rule_must_map_every_fact_component() -> None:
    fact = _fact()
    rule, legs = _rule_and_legs(fact)

    resolved = _posting_rule(rule, legs, fact)

    assert {leg.component for leg in resolved.legs} == set(fact.components)
    assert resolved.version == "golden-invoice-v1"


def test_resolved_rule_rejects_missing_component() -> None:
    fact = _fact()
    rule, legs = _rule_and_legs(fact)

    with pytest.raises(AccountingValidation, match="map the fact exactly"):
        _posting_rule(rule, legs[:2], fact)


def test_resolved_rule_rejects_wrong_company() -> None:
    fact = _fact()
    rule, legs = _rule_and_legs(fact)
    rule.company_id = uuid4()

    with pytest.raises(AccountingConflict, match="outside the fact company"):
        _posting_rule(rule, legs, fact)


def test_account_bound_fact_selects_only_matching_governed_rule_legs() -> None:
    fact = _fact()
    selected = {
        "accounts_receivable_control": uuid4(),
        "sales_revenue": uuid4(),
    }
    fact = replace(
        fact,
        schema_version="1.1",
        components={key: fact.components[key] for key in selected},
        account_bindings=selected,
    )
    rule, legs = _rule_and_legs(fact)
    legs = tuple(
        SimpleNamespace(
            component=leg.component,
            account_id=selected.get(leg.component, leg.account_id),
            posting_side=leg.posting_side,
            description=leg.description,
        )
        for leg in legs
    )

    resolved = _posting_rule(rule, legs, fact)

    assert {leg.component for leg in resolved.legs} == set(selected)
    assert len(resolved.legs) == 2


def test_account_bound_fact_rejects_rule_account_substitution() -> None:
    fact = _fact()
    bindings = {
        component: leg.account_id
        for component, leg in zip(fact.components, _rule_and_legs(fact)[1])
    }
    fact = replace(
        fact,
        schema_version="1.1",
        account_bindings=bindings,
    )
    rule, legs = _rule_and_legs(fact)

    with pytest.raises(AccountingConflict, match="account binding"):
        _posting_rule(rule, legs, fact)


@pytest.mark.asyncio
async def test_post_source_rejects_reused_actor_contexts(monkeypatch) -> None:
    from app.accounting.posting import source_posting

    fact = _fact()

    async def derive(*args, **kwargs):
        return fact

    monkeypatch.setattr(source_posting, "derive_invoice_issued_fact", derive)

    class EmptySession:
        async def scalar(self, statement):
            return None

    context = SimpleNamespace(
        company=SimpleNamespace(id=fact.company_id),
        user=SimpleNamespace(id=uuid4()),
        has_permission=lambda permission: (
            permission in {AccountingPermission.JOURNAL_PREPARE}
        ),
    )
    with pytest.raises(AccountingConflict, match="three distinct actors"):
        await SourcePostingAuthority().post_source(
            EmptySession(),
            source_type="invoice",
            source_id=fact.source_id,
            source_event_id=fact.source_event_id,
            period_id=uuid4(),
            preparer=context,
            approver=context,
            poster=context,
        )


def test_rule_draft_has_no_amount_or_journal_line_inputs() -> None:
    draft = SourcePostingRuleDraft(
        rule_version="golden-invoice-v1",
        source_type="invoice",
        event_type="invoice.issued",
        currency="USD",
        effective_start=date(2026, 1, 1),
        effective_end=None,
        decision_evidence_digest="b" * 64,
        legs=(
            SourcePostingRuleLegDraft(
                component="accounts_receivable_control",
                account_id=uuid4(),
                posting_side=PostingSide.DEBIT,
                description="Accounts receivable",
            ),
        ),
    )

    assert not hasattr(draft, "amount")
    assert not hasattr(draft.legs[0], "debit")


class TransactionSession:
    def __init__(self, scalar_values=()):
        self.added = []
        self.scalar_values = list(scalar_values)

    def begin(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def scalar(self, statement):
        return self.scalar_values.pop(0) if self.scalar_values else None

    async def flush(self):
        for value in self.added:
            if hasattr(value, "id") and value.id is None:
                value.id = uuid4()

    def add(self, value):
        self.added.append(value)

    def add_all(self, values):
        self.added.extend(values)


def _rule_draft(company_id, account_ids):
    return SourcePostingRuleDraft(
        rule_version="golden-invoice-v1",
        source_type="invoice",
        event_type="invoice.issued",
        currency="USD",
        effective_start=date(2026, 1, 1),
        effective_end=None,
        decision_evidence_digest="b" * 64,
        legs=tuple(
            SourcePostingRuleLegDraft(component, account_id, side, component)
            for component, account_id, side in (
                (
                    "accounts_receivable_control",
                    account_ids[0],
                    PostingSide.DEBIT,
                ),
                ("sales_revenue", account_ids[1], PostingSide.CREDIT),
                ("sales_tax_payable", account_ids[2], PostingSide.CREDIT),
            )
        ),
    )


@pytest.mark.asyncio
async def test_create_rule_persists_draft_against_active_company_accounts(
    monkeypatch,
) -> None:
    from app.accounting.posting import source_posting

    company_id = uuid4()
    account_ids = (uuid4(), uuid4(), uuid4())
    monkeypatch.setattr(
        source_posting.accounting_repository,
        "active_chart",
        AsyncMock(return_value=SimpleNamespace(currency="USD")),
    )
    monkeypatch.setattr(
        source_posting.accounting_repository,
        "account",
        AsyncMock(return_value=SimpleNamespace(status="active")),
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=company_id),
        user=SimpleNamespace(id=uuid4()),
        has_permission=lambda permission: (
            permission == AccountingPermission.PERIOD_MANAGE
        ),
    )
    session = TransactionSession()

    rule = await SourcePostingAuthority().create_rule(
        session, context=context, draft=_rule_draft(company_id, account_ids)
    )

    assert rule.lifecycle == "draft"
    assert len(session.added) == 4


@pytest.mark.asyncio
async def test_approve_rule_requires_different_finance_actor() -> None:
    company_id = uuid4()
    creator_id, approver_id = uuid4(), uuid4()
    rule = SimpleNamespace(
        company_id=company_id,
        id=uuid4(),
        lifecycle="draft",
        created_by_user_id=creator_id,
        source_type="invoice",
        event_type="invoice.issued",
        currency="USD",
        effective_start=date(2026, 1, 1),
        effective_end=None,
        approved_by_user_id=None,
        approved_at=None,
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=company_id),
        user=SimpleNamespace(id=approver_id),
        has_permission=lambda permission: (
            permission == AccountingPermission.FINANCE_APPROVE
        ),
    )

    approved = await SourcePostingAuthority().approve_rule(
        TransactionSession((rule, None)), context=context, rule_id=rule.id
    )

    assert approved.lifecycle == "approved"
    assert approved.approved_by_user_id == approver_id


@pytest.mark.asyncio
async def test_post_source_invokes_core_and_records_receipt_with_same_fact(
    monkeypatch,
) -> None:
    from app.accounting.posting import source_posting

    fact = _fact()
    actors = tuple(
        SimpleNamespace(
            company=SimpleNamespace(id=fact.company_id),
            user=SimpleNamespace(id=uuid4()),
            has_permission=lambda permission: True,
        )
        for _ in range(3)
    )
    posted = PostingReceipt(
        company_id=fact.company_id,
        branch_id=fact.branch_id,
        source_event_id=fact.source_event_id,
        source_type=fact.source_type,
        source_id=fact.source_id,
        journal_id=uuid4(),
        journal_version=4,
        policy_version="golden-invoice-v1",
        status=PostingOutcome.POSTED,
        effective_date=fact.effective_date,
        posted_at=datetime(2026, 12, 14, 13, tzinfo=timezone.utc),
    )
    core = SimpleNamespace(post=AsyncMock(return_value=posted))
    recorded = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(
        source_posting, "derive_invoice_issued_fact", AsyncMock(return_value=fact)
    )
    monkeypatch.setattr(
        source_posting, "record_posted_source_receipt", AsyncMock(return_value=recorded)
    )
    monkeypatch.setattr(source_posting, "AutomatedPostingService", lambda rules: core)
    authority = SourcePostingAuthority()
    authority.resolve_rule = AsyncMock(
        return_value=PostingRule(
            company_id=fact.company_id,
            event_type=fact.event_type,
            version="golden-invoice-v1",
            effective_from=date(2026, 1, 1),
            effective_to=None,
            approved_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            approved_by_user_id=uuid4(),
            legs=(
                PostingLeg(
                    "accounts_receivable_control",
                    uuid4(),
                    PostingSide.DEBIT,
                    "Accounts receivable",
                ),
                PostingLeg(
                    "sales_revenue", uuid4(), PostingSide.CREDIT, "Sales revenue"
                ),
                PostingLeg(
                    "sales_tax_payable",
                    uuid4(),
                    PostingSide.CREDIT,
                    "Sales tax payable",
                ),
            ),
        )
    )

    result = await authority.post_source(
        TransactionSession((None,)),
        source_type="invoice",
        source_id=fact.source_id,
        source_event_id=fact.source_event_id,
        period_id=uuid4(),
        preparer=actors[0],
        approver=actors[1],
        poster=actors[2],
    )

    assert result is recorded
    core.post.assert_awaited_once()
    assert core.post.call_args.kwargs["fact"] is fact
    assert core.post.call_args.kwargs["preparer"] is actors[0]
    assert core.post.call_args.kwargs["approver"] is actors[1]
    assert core.post.call_args.kwargs["poster"] is actors[2]


@pytest.mark.asyncio
async def test_finalize_source_delivers_the_exact_posted_receipt_to_domain_sink(
    monkeypatch,
) -> None:
    from app.accounting.posting import source_posting

    fact = _fact()
    posted_at = datetime(2026, 12, 14, 13, tzinfo=timezone.utc)
    journal = SimpleNamespace(
        id=uuid4(),
        version=4,
        status="posted",
        posted_at=posted_at,
        source_type=fact.source_type,
        source_identity=fact.source_identity,
        source_digest=fact.canonical_digest(),
        posting_rule_version="golden-invoice-v1",
    )
    rule, _ = _rule_and_legs(fact)
    rule.id = uuid4()
    recorded = SimpleNamespace(id=uuid4())
    sink = SimpleNamespace(deliver=AsyncMock())
    session = TransactionSession((rule,))
    session.rollback = AsyncMock()
    session.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: ()))
    monkeypatch.setattr(
        source_posting.accounting_repository,
        "journal",
        AsyncMock(return_value=journal),
    )
    monkeypatch.setattr(source_posting, "_posting_rule", lambda *args: None)
    monkeypatch.setattr(
        source_posting,
        "record_posted_source_receipt",
        AsyncMock(return_value=recorded),
    )
    authority = SourcePostingAuthority()
    authority._fact = AsyncMock(return_value=fact)
    context = SimpleNamespace(
        company=SimpleNamespace(id=fact.company_id),
        user=SimpleNamespace(id=uuid4()),
        can_access_branch=lambda branch_id: branch_id == fact.branch_id,
    )

    result = await authority.finalize_source(
        session,
        source_type=fact.source_type,
        source_id=fact.source_id,
        source_event_id=fact.source_event_id,
        journal_id=journal.id,
        context=context,
        receipt_sink=sink,
    )

    assert result is recorded
    delivered = sink.deliver.await_args.args[0]
    assert delivered.source_event_id == fact.source_event_id
    assert delivered.source_type == fact.source_type
    assert delivered.source_id == fact.source_id
    assert delivered.journal_id == journal.id
    assert delivered.journal_version == journal.version


@pytest.mark.asyncio
async def test_finalize_source_translates_domain_receipt_conflict(
    monkeypatch,
) -> None:
    from app.accounting.posting import source_posting

    fact = _fact()
    journal = SimpleNamespace(
        id=uuid4(),
        version=4,
        status="posted",
        posted_at=datetime(2026, 12, 14, 13, tzinfo=timezone.utc),
        source_type=fact.source_type,
        source_identity=fact.source_identity,
        source_digest=fact.canonical_digest(),
        posting_rule_version="golden-invoice-v1",
    )
    rule, _ = _rule_and_legs(fact)
    rule.id = uuid4()
    session = TransactionSession((rule,))
    session.rollback = AsyncMock()
    session.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: ()))
    monkeypatch.setattr(
        source_posting.accounting_repository,
        "journal",
        AsyncMock(return_value=journal),
    )
    monkeypatch.setattr(source_posting, "_posting_rule", lambda *args: None)
    monkeypatch.setattr(
        source_posting,
        "record_posted_source_receipt",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    authority = SourcePostingAuthority()
    authority._fact = AsyncMock(return_value=fact)
    context = SimpleNamespace(
        company=SimpleNamespace(id=fact.company_id),
        user=SimpleNamespace(id=uuid4()),
        can_access_branch=lambda branch_id: branch_id == fact.branch_id,
    )
    sink = SimpleNamespace(
        deliver=AsyncMock(side_effect=InvoiceConflict("protected source detail"))
    )

    with pytest.raises(AccountingConflict, match="Source domain rejected"):
        await authority.finalize_source(
            session,
            source_type=fact.source_type,
            source_id=fact.source_id,
            source_event_id=fact.source_event_id,
            journal_id=journal.id,
            context=context,
            receipt_sink=sink,
        )


@pytest.mark.asyncio
async def test_create_rule_requires_accounting_management_authority() -> None:
    context = SimpleNamespace(
        company=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        has_permission=lambda permission: False,
    )
    draft = SourcePostingRuleDraft(
        rule_version="golden-invoice-v1",
        source_type="invoice",
        event_type="invoice.issued",
        currency="USD",
        effective_start=date(2026, 1, 1),
        effective_end=None,
        decision_evidence_digest="b" * 64,
        legs=(),
    )

    with pytest.raises(AccountingPermissionDenied):
        await SourcePostingAuthority().create_rule(
            SimpleNamespace(), context=context, draft=draft
        )


@pytest.mark.asyncio
async def test_create_rule_rejects_unsupported_source_event_pair() -> None:
    context = SimpleNamespace(
        company=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        has_permission=lambda permission: True,
    )
    draft = SourcePostingRuleDraft(
        rule_version="invalid-v1",
        source_type="invoice",
        event_type="invoice.manual_payment_recorded",
        currency="USD",
        effective_start=date(2026, 1, 1),
        effective_end=None,
        decision_evidence_digest="b" * 64,
        legs=(),
    )

    with pytest.raises(AccountingValidation, match="unsupported"):
        await SourcePostingAuthority().create_rule(
            SimpleNamespace(), context=context, draft=draft
        )


@pytest.mark.asyncio
async def test_approve_rule_requires_separate_finance_authority() -> None:
    context = SimpleNamespace(
        company=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        has_permission=lambda permission: False,
    )

    with pytest.raises(AccountingPermissionDenied):
        await SourcePostingAuthority().approve_rule(
            SimpleNamespace(), context=context, rule_id=uuid4()
        )


@pytest.mark.asyncio
async def test_resolve_rule_fails_closed_without_exactly_one_approved_rule() -> None:
    class EmptyResult:
        def all(self):
            return []

    class EmptySession:
        async def scalars(self, statement):
            return EmptyResult()

    with pytest.raises(AccountingConflict, match="Exactly one approved"):
        await SourcePostingAuthority().resolve_rule(EmptySession(), fact=_fact())


@pytest.mark.asyncio
async def test_post_source_requires_three_distinct_authenticated_contexts(
    monkeypatch,
) -> None:
    from app.accounting.posting import source_posting

    fact = _fact()

    async def derive(*args, **kwargs):
        return fact

    monkeypatch.setattr(source_posting, "derive_invoice_issued_fact", derive)

    class EmptySession:
        async def scalar(self, statement):
            return None

    actor = SimpleNamespace(
        company=SimpleNamespace(id=fact.company_id),
        user=SimpleNamespace(id=uuid4()),
        has_permission=lambda permission: True,
    )
    with pytest.raises(AccountingConflict, match="three distinct actors"):
        await SourcePostingAuthority().post_source(
            EmptySession(),
            source_type="invoice",
            source_id=fact.source_id,
            source_event_id=fact.source_event_id,
            period_id=uuid4(),
            preparer=actor,
            approver=actor,
            poster=actor,
        )


@pytest.mark.asyncio
async def test_fact_dispatch_supports_commission_source_type(monkeypatch) -> None:
    from app.accounting.posting import source_posting

    expected = _fact()
    expected = PostingFact(
        schema_version=expected.schema_version,
        company_id=expected.company_id,
        branch_id=expected.branch_id,
        source_event_id=expected.source_event_id,
        source_type=COMMISSION_SOURCE_TYPE,
        source_id=expected.source_id,
        event_type="payroll.commission_earning_approved",
        effective_date=expected.effective_date,
        occurred_at=expected.occurred_at,
        currency=expected.currency,
        components={
            "commission": Decimal("10.00"),
            "payroll_liability": Decimal("10.00"),
        },
        evidence_digest=expected.evidence_digest,
    )
    derive = AsyncMock(return_value=expected)
    monkeypatch.setattr(source_posting, "derive_commission_fact", derive)
    session = object()

    fact = await SourcePostingAuthority()._fact(
        session,
        company_id=expected.company_id,
        source_type=COMMISSION_SOURCE_TYPE,
        source_id=expected.source_id,
        source_event_id=expected.source_event_id,
    )

    assert fact is expected
    derive.assert_awaited_once_with(
        session,
        company_id=expected.company_id,
        commission_id=expected.source_id,
        source_event_id=expected.source_event_id,
    )
