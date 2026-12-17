from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounting.close_controls import (
    CanonicalCloseReportEvidenceProvider,
    ReportFamily,
)
from app.accounts_payable.models import AccountingVendor, APSubledgerEntry, VendorBill
from app.customers.models import Customer, ServiceLocation
from app.invoicing.models import ARLedgerEntry, Invoice


@pytest.mark.asyncio
async def test_close_aging_reconstructs_both_subledgers_and_refuses_incomplete_evidence(
    accounting_fixture,
):
    factory, company, branch, contexts, period, _ = accounting_fixture
    actor = contexts[0].user.id
    context = SimpleNamespace(
        company=company,
        authorized_branch_ids=frozenset({branch.id}),
        membership=SimpleNamespace(has_all_branch_access=True),
        has_permission=lambda _: True,
    )
    provider = CanonicalCloseReportEvidenceProvider()

    async def read(family):
        async with factory() as session:
            native, qbo = await provider.evidence(
                session, context=context, family=family, period=period
            )
            assert qbo is None
            return native

    for family in (ReportFamily.AP_AGING, ReportFamily.AR_AGING):
        empty = await read(family)
        assert empty.total == 0
        assert len(empty.lines) == 5

    async with factory() as session, session.begin():
        customer = Customer(
            company_id=company.id,
            customer_number="CUS-000001",
            status="active",
            customer_type="residential",
            display_name="Synthetic",
            normalized_name="synthetic",
            preferred_contact_method="email",
        )
        vendor = AccountingVendor(
            company_id=company.id,
            code="V001",
            legal_name="Synthetic Vendor",
            display_name="Synthetic Vendor",
            provenance="qualification",
            created_by_user_id=actor,
        )
        session.add_all([customer, vendor])
        await session.flush()
        location = ServiceLocation(
            customer_id=customer.id,
            nickname="Home",
            address="1 Test Way",
            city="Test",
            state="NY",
            postal_code="10001",
            country="US",
            normalized_address="1 test way test ny 10001 us",
        )
        session.add(location)
        await session.flush()
        invoice = Invoice(
            company_id=company.id,
            branch_id=branch.id,
            customer_id=customer.id,
            service_location_id=location.id,
            source_type="direct",
            invoice_number="INV-000001",
            status="paid",
            currency="USD",
            issue_date=period.start_date,
            due_date=period.start_date,
            terms="Due on receipt",
            subtotal_amount=25,
            discount_amount=0,
            taxable_basis=0,
            tax_amount=0,
            total_amount=25,
            open_amount=0,
            calculation_digest="a" * 64,
            created_by_user_id=actor,
            updated_by_user_id=actor,
        )
        bills = [
            VendorBill(
                company_id=company.id,
                branch_id=branch.id,
                vendor_id=vendor.id,
                bill_number=f"BILL-{i}",
                vendor_document_number=f"DOC-{i}",
                normalized_document_number=f"DOC{i}",
                bill_date=period.start_date,
                received_date=period.start_date,
                due_date=period.end_date,
                terms_snapshot="Net 30",
                currency="USD",
                status="approved",
                total_amount=Decimal("1.25"),
                open_amount=Decimal("1.25"),
                source_system="qualification",
                source_identity=f"bill-{i}",
                source_digest="b" * 64,
                evidence_reference=f"fixture:{i}",
                prepared_by_user_id=actor,
                approved_by_user_id=contexts[1].user.id,
            )
            for i in range(201)
        ]
        session.add_all([invoice, *bills])
        await session.flush()
        for bill in bills[:-1]:
            session.add(
                APSubledgerEntry(
                    company_id=company.id,
                    branch_id=branch.id,
                    vendor_id=vendor.id,
                    entry_type="bill",
                    currency="USD",
                    source_id=bill.id,
                    effective_date=bill.bill_date,
                    amount=bill.total_amount,
                    idempotency_key=f"bill:{bill.id}",
                    evidence_digest="b" * 64,
                    actor_user_id=actor,
                )
            )

    assert await read(ReportFamily.AR_AGING) is None
    assert await read(ReportFamily.AP_AGING) is None
    async with factory() as session, session.begin():
        invoice = await session.get(Invoice, invoice.id)
        invoice.issued_at = datetime(2026, 8, 1, 12, tzinfo=timezone.utc)
        for version, kind, amount, occurred in (
            (2, "obligation", 25, invoice.issued_at),
            (
                3,
                "payment_application",
                -25,
                datetime(2026, 9, 1, 12, tzinfo=timezone.utc),
            ),
        ):
            session.add(
                ARLedgerEntry(
                    company_id=company.id,
                    branch_id=branch.id,
                    customer_id=customer.id,
                    invoice_id=invoice.id,
                    entry_type=kind,
                    amount=amount,
                    currency="USD",
                    source_id=uuid4(),
                    source_version=version,
                    idempotency_key=kind,
                    actor_user_id=actor,
                    occurred_at=occurred,
                )
            )
        last = bills[-1]
        session.add(
            APSubledgerEntry(
                company_id=company.id,
                branch_id=branch.id,
                vendor_id=vendor.id,
                entry_type="bill",
                currency="USD",
                source_id=last.id,
                effective_date=last.bill_date,
                amount=last.total_amount,
                idempotency_key=f"bill:{last.id}",
                evidence_digest="b" * 64,
                actor_user_id=actor,
            )
        )

    ar = await read(ReportFamily.AR_AGING)
    ap = await read(ReportFamily.AP_AGING)
    assert ar.total == Decimal("25.00")
    assert ar.lines[0].identity == str(invoice.id)
    assert ar.lines[0].classification == "1_30"
    assert ap.total == Decimal("251.25")
    assert len(ap.lines) == 201
    assert {line.classification for line in ap.lines} == {"current"}
    assert (await read(ReportFamily.AP_AGING)).manifest_digest == ap.manifest_digest
    async with factory() as session, session.begin():
        session.add(
            APSubledgerEntry(
                company_id=company.id,
                branch_id=branch.id,
                vendor_id=vendor.id,
                entry_type="correction",
                currency="USD",
                source_id=last.id,
                effective_date=last.bill_date,
                amount=Decimal("-0.25"),
                idempotency_key=f"correction:{last.id}",
                evidence_digest="c" * 64,
                actor_user_id=actor,
            )
        )
    adjusted = await read(ReportFamily.AP_AGING)
    assert adjusted.total == Decimal("251.00")
    assert adjusted.manifest_digest != ap.manifest_digest
    assert [row.identity for row in adjusted.lines if row.amount != Decimal("1.25")] == [
        str(last.id)
    ]
    context.membership.has_all_branch_access = False
    assert await read(ReportFamily.AP_AGING) is None
    assert await read(ReportFamily.AR_AGING) is None
