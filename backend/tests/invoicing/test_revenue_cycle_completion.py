from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from app.events.models import BusinessEvent
from app.invoicing.contracts import (
    CreateDirectInvoice,
    DirectInvoiceLine,
    InvoiceMutation,
    RecordManualPayment,
)
from app.invoicing.errors import InvoiceConflict, InvoiceNotFound, InvoiceValidation
from app.invoicing.models import AccountingPostingReceipt, InvoiceLine
from app.invoicing.service import InvoiceService
from app.price_book.models import PriceBookTaxClassification
from app.tax_policy.models import OperationalTaxPolicy
from sqlalchemy import func, select
from tests.estimates.test_estimate_foundation import (
    estimate_fixture as estimate_foundation_fixture,  # noqa: F401
)


def direct_spec(company, branch, actor, customer, location) -> CreateDirectInvoice:
    today = datetime.now(ZoneInfo(company.timezone)).date()
    return CreateDirectInvoice(
        company_id=company.id,
        branch_id=branch.id,
        customer_id=customer.id,
        service_location_id=location.id,
        job_id=None,
        parent_invoice_id=None,
        workflow_type="commercial_service",
        billing_type="standard",
        payment_terms_code="net_30",
        contract_reference="SYNTHETIC-CONTRACT-001",
        billing_sequence=None,
        currency="USD",
        due_date=today + timedelta(days=30),
        terms="Synthetic qualification terms; not an All County policy.",
        discount_type="fixed",
        discount_value=Decimal("25.00"),
        lines=(
            DirectInvoiceLine(
                line_type="service",
                pricing_method="flat_rate",
                title="Synthetic flat-rate service",
                description="Qualification-only service scope.",
                quantity=Decimal(1),
                unit_price=Decimal("300.00"),
                taxable=False,
            ),
            DirectInvoiceLine(
                line_type="material",
                pricing_method="custom",
                title="Synthetic material",
                description="Qualification-only material quantity.",
                quantity=Decimal(2),
                unit_price=Decimal("50.00"),
                taxable=False,
            ),
        ),
        actor_user_id=actor.id,
        idempotency_key="direct-invoice-complete-001",
    )


@pytest.mark.asyncio
async def test_direct_invoice_documents_partial_payment_and_posting_preview(
    estimate_foundation_fixture,  # noqa: F811
) -> None:
    factory, company, branch, actor, customer, location, _ = estimate_foundation_fixture
    service = InvoiceService()
    spec = direct_spec(company, branch, actor, customer, location)
    async with factory() as session:
        invoice = await service.create_direct(session, spec)
    assert invoice.source_type == "direct"
    assert invoice.job_id is None
    assert invoice.subtotal_amount == Decimal("400.00")
    assert invoice.discount_amount == Decimal("25.00")
    assert invoice.total_amount == Decimal("375.00")
    async with factory() as session:
        replay = await service.create_direct(session, spec)
        lines = tuple(
            (
                await session.scalars(
                    select(InvoiceLine)
                    .where(InvoiceLine.invoice_id == invoice.id)
                    .order_by(InvoiceLine.position)
                )
            ).all()
        )
    assert replay.id == invoice.id
    assert [(line.line_type, line.pricing_method) for line in lines] == [
        ("service", "flat_rate"),
        ("material", "custom"),
    ]

    occurred = datetime.now(timezone.utc)
    async with factory() as session:
        issued = await service.issue(
            session,
            InvoiceMutation(
                company_id=company.id,
                branch_id=branch.id,
                invoice_id=invoice.id,
                expected_version=invoice.version,
                actor_user_id=actor.id,
                idempotency_key="direct-invoice-issue-001",
                occurred_at=occurred,
            ),
        )
    async with factory() as session:
        partial, receipt = await service.record_manual_payment(
            session,
            RecordManualPayment(
                company_id=company.id,
                branch_id=branch.id,
                invoice_id=invoice.id,
                expected_version=issued.version,
                actor_user_id=actor.id,
                idempotency_key="direct-invoice-payment-001",
                occurred_at=occurred + timedelta(seconds=1),
                amount=Decimal("75.00"),
                payment_method="check",
                reference="SYNTHETIC-CHECK-001",
            ),
        )
    assert partial.status == "partially_paid"
    assert partial.open_amount == Decimal("300.00")
    assert receipt.settlement_state == "not_asserted"
    assert receipt.accounting_state == "not_posted"

    async with factory() as session:
        payment_event = await session.scalar(
            select(BusinessEvent)
            .where(
                BusinessEvent.company_id == company.id,
                BusinessEvent.entity_type == "invoice",
                BusinessEvent.entity_id == invoice.id,
                BusinessEvent.event_type == "invoice.manual_payment_recorded",
            )
            .order_by(BusinessEvent.occurred_at.desc())
        )
    assert payment_event is not None
    assert payment_event.payload["manual_payment_receipt_id"] == str(receipt.id)
    assert (
        payment_event.payload["manual_payment_evidence_digest"]
        == receipt.evidence_digest
    )

    async with factory() as session:
        document = await service.customer_document(
            session, company.id, frozenset({branch.id}), invoice.id
        )
        preview = await service.posting_preview(
            session, company.id, frozenset({branch.id}), invoice.id
        )
        receipt_document = await service.payment_receipt_document(
            session,
            company.id,
            frozenset({branch.id}),
            invoice.id,
            receipt.id,
        )
        workspace = await service.workspace(
            session,
            company.id,
            frozenset({branch.id}),
            as_of=spec.due_date,
            state="all",
        )
    assert document is not None
    assert document["document_number"] == invoice.invoice_number
    assert len(str(document["document_digest"])) == 64
    document_lines = document["lines"]
    assert isinstance(document_lines, tuple)
    assert len(document_lines) == 2
    assert preview is not None
    assert preview["preview_only"] is True
    assert preview["balanced"] is True
    assert preview["debit_total"] == preview["credit_total"]
    assert tuple(
        (line["account_role"], line["source"]) for line in preview["lines"]
    ) == (
        ("accounts_receivable_control", "invoice_obligation"),
        ("sales_revenue_unmapped", "invoice_lines"),
        ("payment_or_adjustment_clearing_unmapped", "ar_reductions"),
        ("accounts_receivable_control", "ar_reductions"),
    )
    assert preview["debit_total"] == Decimal("450.00")
    assert preview["credit_total"] == Decimal("450.00")
    assert receipt_document is not None
    assert receipt_document["document_digest"] == receipt.evidence_digest
    assert receipt_document["settlement_state"] == "not_asserted"
    assert workspace[0]["job_number"] == "Direct billing"
    async with factory() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(AccountingPostingReceipt)
            )
            == 0
        )


@pytest.mark.asyncio
async def test_change_order_and_terms_authority_fail_closed(
    estimate_foundation_fixture,  # noqa: F811
) -> None:
    factory, company, branch, actor, customer, location, _ = estimate_foundation_fixture
    service = InvoiceService()
    base_spec = direct_spec(company, branch, actor, customer, location)
    async with factory() as session:
        parent = await service.create_direct(session, base_spec)

    change = replace(
        base_spec,
        parent_invoice_id=parent.id,
        billing_type="change_order",
        billing_sequence=2,
        idempotency_key="direct-change-order-002",
    )
    async with factory() as session:
        row = await service.create_direct(session, change)
    assert row.parent_invoice_id == parent.id
    assert row.billing_type == "change_order"

    with pytest.raises(InvoiceConflict):
        async with factory() as session:
            await service.create_direct(
                session,
                replace(
                    base_spec,
                    billing_type="final",
                    billing_sequence=2,
                    idempotency_key="direct-duplicate-billing-stage-002",
                ),
            )


@pytest.mark.parametrize(
    ("workflow_type", "billing_type", "billing_sequence"),
    (
        ("residential_service", "deposit", None),
        ("commercial_service", "progress", 1),
        ("new_construction", "final", 2),
    ),
)
@pytest.mark.asyncio
async def test_direct_invoice_workflow_and_staged_billing_authority(
    estimate_foundation_fixture,  # noqa: F811
    workflow_type: str,
    billing_type: str,
    billing_sequence: int | None,
) -> None:
    factory, company, branch, actor, customer, location, _ = estimate_foundation_fixture
    spec = replace(
        direct_spec(company, branch, actor, customer, location),
        workflow_type=workflow_type,
        billing_type=billing_type,
        billing_sequence=billing_sequence,
        contract_reference=f"SYNTHETIC-{workflow_type}-{billing_type}",
        idempotency_key=f"direct-{workflow_type}-{billing_type}",
    )
    async with factory() as session:
        row = await InvoiceService().create_direct(session, spec)
    assert row.workflow_type == workflow_type
    assert row.billing_type == billing_type
    assert row.billing_sequence == billing_sequence
    assert row.source_type == "direct"
    assert row.estimate_id is None
    assert row.estimate_revision_id is None
    assert row.total_amount == Decimal("375.00")

    occurred = datetime.now(timezone.utc)
    async with factory() as session:
        issued = await InvoiceService().issue(
            session,
            InvoiceMutation(
                company_id=company.id,
                branch_id=branch.id,
                invoice_id=row.id,
                expected_version=row.version,
                actor_user_id=actor.id,
                idempotency_key=(
                    f"issue-{workflow_type}-{billing_type}-{billing_sequence}"
                ),
                occurred_at=occurred,
            ),
        )
    async with factory() as session:
        document = await InvoiceService().customer_document(
            session, company.id, frozenset({branch.id}), row.id
        )
        preview = await InvoiceService().posting_preview(
            session, company.id, frozenset({branch.id}), row.id
        )
    assert document is not None
    assert document["workflow_type"] == workflow_type
    assert document["billing_type"] == billing_type
    assert document["total_amount"] == Decimal("375.00")
    assert preview is not None
    assert preview["preview_only"] is True
    assert preview["debit_total"] == issued.total_amount
    assert preview["credit_total"] == issued.total_amount
    assert tuple(
        (line["account_role"], line["source"]) for line in preview["lines"]
    ) == (
        ("accounts_receivable_control", "invoice_obligation"),
        ("sales_revenue_unmapped", "invoice_lines"),
    )


@pytest.mark.asyncio
async def test_custom_taxable_line_resolves_governed_policy(
    estimate_foundation_fixture,  # noqa: F811
) -> None:
    factory, company, branch, actor, customer, location, _ = estimate_foundation_fixture
    now = datetime.now(timezone.utc)
    async with factory() as session, session.begin():
        classification = await session.scalar(
            select(PriceBookTaxClassification).where(
                PriceBookTaxClassification.company_id == company.id,
                PriceBookTaxClassification.taxable.is_(True),
                PriceBookTaxClassification.status == "active",
            )
        )
        assert classification is not None
        session.add(
            OperationalTaxPolicy(
                company_id=company.id,
                branch_id=branch.id,
                tax_classification_id=classification.id,
                currency="USD",
                rate_basis_points=800,
                version=1,
                effective_at=now - timedelta(days=1),
                created_by_user_id=actor.id,
            )
        )
    base = direct_spec(company, branch, actor, customer, location)
    taxed_line = replace(
        base.lines[0], taxable=True, tax_classification_id=classification.id
    )
    spec = replace(
        base,
        lines=(taxed_line,),
        discount_type=None,
        discount_value=None,
        idempotency_key="direct-tax-policy-001",
    )
    async with factory() as session:
        row = await InvoiceService().create_direct(session, spec)
        line = await session.scalar(
            select(InvoiceLine).where(InvoiceLine.invoice_id == row.id)
        )
    assert row.taxable_basis == Decimal("300.00")
    assert row.tax_amount == Decimal("24.00")
    assert row.total_amount == Decimal("324.00")
    assert line is not None
    assert line.tax_policy_id is not None
    assert line.tax_rate_basis_points == 800


@pytest.mark.asyncio
async def test_change_order_requires_parent(estimate_foundation_fixture) -> None:  # noqa: F811
    factory, company, branch, actor, customer, location, _ = estimate_foundation_fixture
    spec = replace(
        direct_spec(company, branch, actor, customer, location),
        billing_type="change_order",
        billing_sequence=2,
        idempotency_key="direct-change-order-invalid",
    )
    with pytest.raises(InvoiceValidation):
        async with factory() as session:
            await InvoiceService().create_direct(session, spec)


@pytest.mark.asyncio
async def test_selected_terms_require_exact_due_date(
    estimate_foundation_fixture,  # noqa: F811
) -> None:
    factory, company, branch, actor, customer, location, _ = estimate_foundation_fixture
    base_spec = direct_spec(company, branch, actor, customer, location)
    with pytest.raises(InvoiceValidation):
        async with factory() as session:
            await InvoiceService().create_direct(
                session,
                replace(
                    base_spec,
                    due_date=base_spec.due_date + timedelta(days=1),
                    idempotency_key="direct-terms-invalid",
                ),
            )


@pytest.mark.asyncio
async def test_direct_invoice_tenant_scope_and_replay_fail_closed(
    estimate_foundation_fixture,  # noqa: F811
) -> None:
    factory, company, branch, actor, customer, location, _ = estimate_foundation_fixture
    base_spec = direct_spec(company, branch, actor, customer, location)
    service = InvoiceService()
    with pytest.raises(InvoiceNotFound):
        async with factory() as session:
            await service.create_direct(
                session,
                replace(
                    base_spec,
                    customer_id=uuid4(),
                    idempotency_key="direct-scope-invalid",
                ),
            )
    # The failed command rolls the disposable fixture transaction back, so replay
    # conflict receives a fresh fixture in its own test below.


@pytest.mark.asyncio
async def test_direct_invoice_idempotency_conflict(
    estimate_foundation_fixture,  # noqa: F811
) -> None:
    factory, company, branch, actor, customer, location, _ = estimate_foundation_fixture
    base_spec = direct_spec(company, branch, actor, customer, location)
    service = InvoiceService()
    async with factory() as session:
        await service.create_direct(session, base_spec)
    with pytest.raises(InvoiceConflict):
        async with factory() as session:
            await service.create_direct(
                session,
                replace(base_spec, terms="Contradictory replay"),
            )


@pytest.mark.asyncio
async def test_issue_and_reconstruct_on_local_day_across_utc_year_boundary(
    estimate_foundation_fixture,  # noqa: F811
):
    factory, company, branch, actor, customer, location, _ = estimate_foundation_fixture
    service = InvoiceService()
    spec = direct_spec(company, branch, actor, customer, location)
    async with factory() as session:
        draft = await service.create_direct(session, spec)
    # Use an instant after draft creation, in the last evening of the company year.
    year = draft.issue_date.year + 1
    occurred = datetime(year, 1, 1, 3, tzinfo=timezone.utc)
    expected = date(year - 1, 12, 31)
    assert occurred.astimezone(ZoneInfo(company.timezone)).date() == expected
    async with factory() as session:
        issued = await service.issue(
            session,
            InvoiceMutation(
                company_id=company.id,
                branch_id=branch.id,
                invoice_id=draft.id,
                expected_version=draft.version,
                actor_user_id=actor.id,
                idempotency_key="invoice-company-local-year-end",
                occurred_at=occurred,
            ),
        )
    assert issued.issue_date == expected
    assert issued.due_date == expected + timedelta(days=30)
    async with factory() as session:
        summary = await service.receivables_summary(
            session, company.id, frozenset({branch.id}), as_of=expected
        )
    assert summary["reconstruction_hold_count"] == 0
    assert summary["total_open_amount"] == issued.total_amount
