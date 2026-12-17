import asyncio
from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from app.accounting.ap_reconciliation import ApReconciliationService
from app.accounting.errors import AccountingConflict
from app.accounting.models import AccountingPeriod
from app.accounting.posting.source_facts import derive_disbursement_application_fact
from app.accounts_payable.contracts import DisbursementSpec, PostingReceiptSpec
from app.accounts_payable.errors import APConflict, APNotFound, APValidation
from app.accounts_payable.models import (
    AccountingVendor,
    APPostingReceipt,
    APSubledgerEntry,
    Disbursement,
    DisbursementApplication,
    VendorBill,
)
from app.accounts_payable.service import AccountsPayableService
from app.core.config import settings
from app.customers import models as customer_models  # noqa: F401
from app.database.session import apply_database_tenant_context
from app.database.tenant_context import (
    clear_database_tenant_context,
    set_database_tenant_context,
)
from app.events.models import BusinessEvent
from app.platform.audit import models as audit_models  # noqa: F401
from app.platform.branch.models import Branch
from app.platform.company import membership_models  # noqa: F401
from app.platform.company.models import Company
from app.platform.permissions import models as permission_models  # noqa: F401
from app.platform.users.models import User
from app.scheduling import models as scheduling_models  # noqa: F401
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest_asyncio.fixture
async def ap_application_fixture():
    clear_database_tenant_context()
    engine = create_async_engine(settings.database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session, session.begin():
        company = Company(
            name="AP concurrency",
            code=f"AP{uuid4().hex[:8].upper()}",
            status="active",
            timezone="America/New_York",
        )
        user = User(
            normalized_email=f"ap-{uuid4().hex}@example.test",
            first_name="AP",
            last_name="Actor",
            display_name="AP Actor",
            status="active",
        )
        session.add_all([company, user])
        await session.flush()
        set_database_tenant_context(company.id)
        await apply_database_tenant_context(session)
        branch = Branch(
            company=company,
            name="Main",
            code=f"B{uuid4().hex[:7].upper()}",
            status="active",
            timezone="America/New_York",
            is_primary=True,
        )
        session.add(branch)
        await session.flush()
        set_database_tenant_context(company.id, (branch.id,))
        await apply_database_tenant_context(session)
        vendor = AccountingVendor(
            company_id=company.id,
            code=f"V{uuid4().hex[:8]}",
            legal_name="Synthetic Vendor",
            display_name="Synthetic Vendor",
            provenance="qualification",
            created_by_user_id=user.id,
        )
        session.add(vendor)
        await session.flush()
        bill = VendorBill(
            company_id=company.id,
            branch_id=branch.id,
            vendor_id=vendor.id,
            bill_number=f"BILL-{uuid4().hex[:8]}",
            vendor_document_number=f"DOC-{uuid4().hex[:8]}",
            normalized_document_number=uuid4().hex.upper(),
            bill_date=date(2026, 8, 30),
            received_date=date(2026, 8, 30),
            due_date=date(2026, 9, 30),
            terms_snapshot="Net 30",
            currency="USD",
            status="approved",
            total_amount=Decimal("100.00"),
            open_amount=Decimal("100.00"),
            source_system="qualification",
            source_identity=f"bill-{uuid4()}",
            source_digest="a" * 64,
            evidence_reference="restricted://qualification/bill",
            prepared_by_user_id=user.id,
            approved_by_user_id=uuid4(),
        )
        disbursement = Disbursement(
            company_id=company.id,
            branch_id=branch.id,
            vendor_id=vendor.id,
            amount=Decimal("100.00"),
            available_amount=Decimal("100.00"),
            currency="USD",
            effective_date=date(2026, 8, 30),
            method_category="synthetic",
            external_reference=f"EXT-{uuid4()}",
            source_system="qualification",
            source_identity=f"payment-{uuid4()}",
            evidence_digest="b" * 64,
            recorder_user_id=user.id,
            approver_user_id=uuid4(),
        )
        period = AccountingPeriod(
            company_id=company.id,
            name="Synthetic application period",
            start_date=date(2026, 8, 1),
            end_date=date(2026, 8, 31),
            status="open",
            version=1,
            created_by_user_id=user.id,
        )
        session.add_all([bill, disbursement, period])
        await session.flush()
        ids = company.id, branch.id, bill.id, disbursement.id, user.id
    try:
        yield factory, ids
    finally:
        clear_database_tenant_context()
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_disbursement_replay_has_one_application_and_conserves_amounts(
    ap_application_fixture,
) -> None:
    factory, (company_id, branch_id, bill_id, disbursement_id, actor_id) = (
        ap_application_fixture
    )
    service = AccountsPayableService()
    key = f"apply-{uuid4()}"

    async def apply():
        async with factory() as session:
            return await service.apply_disbursement(
                session,
                company_id,
                disbursement_id,
                bill_id,
                actor_id,
                Decimal("60.00"),
                key,
                frozenset({branch_id}),
            )

    first, replay = await asyncio.gather(apply(), apply())
    assert first.id == replay.id
    async with factory() as session:
        bill = await session.get(VendorBill, bill_id)
        disbursement = await session.get(Disbursement, disbursement_id)
        assert bill is not None and bill.open_amount == Decimal("40.00")
        assert disbursement is not None and disbursement.available_amount == Decimal(
            "40.00"
        )
        assert (
            await session.scalar(
                select(func.count(DisbursementApplication.id)).where(
                    DisbursementApplication.company_id == company_id,
                    DisbursementApplication.idempotency_key == key,
                )
            )
            == 1
        )
        assert (
            await session.scalar(
                select(func.count(APSubledgerEntry.id)).where(
                    APSubledgerEntry.company_id == company_id,
                    APSubledgerEntry.source_id == first.id,
                )
            )
            == 1
        )

    async with factory() as session:
        with pytest.raises(APConflict):
            await service.apply_disbursement(
                session,
                company_id,
                disbursement_id,
                bill_id,
                actor_id,
                Decimal("40.00"),
                key,
                frozenset({branch_id}),
            )

    async with factory() as session:
        with pytest.raises(APNotFound):
            await service.apply_disbursement(
                session,
                company_id,
                disbursement_id,
                bill_id,
                actor_id,
                Decimal("60.00"),
                key,
                frozenset({uuid4()}),
            )


@pytest.mark.asyncio
async def test_posting_receipt_replay_binds_complete_source_authority(
    ap_application_fixture,
) -> None:
    factory, (company_id, _branch_id, bill_id, _disbursement_id, _actor_id) = (
        ap_application_fixture
    )
    service = AccountsPayableService()
    spec = PostingReceiptSpec(
        company_id=company_id,
        source_event_id=uuid4(),
        source_type="bill",
        source_id=bill_id,
        journal_id=uuid4(),
        journal_version=1,
        mapping_version="ap-v1",
        status="posted",
        effective_date=date(2026, 8, 30),
    )

    async def record(command: PostingReceiptSpec):
        async with factory() as session:
            return await service.record_posting_receipt(session, command)

    first, replay = await asyncio.gather(record(spec), record(spec))
    assert first.id == replay.id
    async with factory() as session:
        assert (
            await session.scalar(
                select(func.count(APPostingReceipt.id)).where(
                    APPostingReceipt.company_id == company_id,
                    APPostingReceipt.source_event_id == spec.source_event_id,
                )
            )
            == 1
        )

    contradictory = PostingReceiptSpec(
        company_id=company_id,
        source_event_id=spec.source_event_id,
        source_type="bill",
        source_id=uuid4(),
        journal_id=spec.journal_id,
        journal_version=spec.journal_version,
        mapping_version=spec.mapping_version,
        status=spec.status,
        effective_date=spec.effective_date,
    )
    with pytest.raises(APConflict):
        await record(contradictory)


@pytest.mark.asyncio
async def test_closed_period_blocks_new_applications_but_preserves_replay(
    ap_application_fixture,
):
    factory, (company, branch, bill, payment, actor) = ap_application_fixture
    service = AccountsPayableService()

    async def apply(key, value="10.00", actor_id=actor):
        async with factory() as session:
            return await service.apply_disbursement(
                session,
                company,
                payment,
                bill,
                actor_id,
                Decimal(value),
                key,
                frozenset({branch}),
            )

    async def set_status(value):
        async with factory() as session, session.begin():
            period = await session.scalar(
                select(AccountingPeriod).where(AccountingPeriod.company_id == company)
            )
            period.status = value

    original = await apply("initial")
    with pytest.raises(APValidation, match="exact cent"):
        await apply("rounded", "0.001")
    with pytest.raises(APConflict, match="Idempotency"):
        await apply("initial", actor_id=uuid4())
    for status in ("closing", "closed"):
        await set_status(status)
        assert (await apply("initial")).id == original.id
        with pytest.raises(APValidation, match="open period"):
            await apply("late")
    async with factory() as session:
        assert (await session.get(VendorBill, bill)).open_amount == Decimal(90)
        assert (await session.get(Disbursement, payment)).available_amount == Decimal(
            90
        )
    await set_status("reopened")
    assert (await apply("late")).id != original.id


@pytest.mark.asyncio
async def test_disbursement_replay_binds_branch_date_method_reference_and_actors(
    ap_application_fixture,
):
    factory, (company, branch, _, payment, actor) = ap_application_fixture
    service = AccountsPayableService()
    async with factory() as session:
        row = await session.get(Disbursement, payment)
        spec = DisbursementSpec(
            company_id=company,
            branch_id=branch,
            recorder_user_id=actor,
            approver_user_id=row.approver_user_id,
            vendor_id=row.vendor_id,
            amount=row.amount,
            currency=row.currency,
            effective_date=row.effective_date,
            method_category=row.method_category,
            external_reference=row.external_reference,
            source_system=row.source_system,
            source_identity=row.source_identity,
            evidence_digest=row.evidence_digest,
        )
    async with factory() as session:
        assert (await service.record_disbursement(session, spec)).id == payment
    for mismatch in (
        {"branch_id": uuid4()},
        {"effective_date": date(2026, 8, 31)},
        {"method_category": "changed"},
        {"external_reference": "other"},
        {"recorder_user_id": uuid4()},
        {"approver_user_id": uuid4()},
    ):
        async with factory() as session:
            with pytest.raises(APConflict, match="prior disbursement"):
                await service.record_disbursement(session, replace(spec, **mismatch))


@pytest.mark.asyncio
async def test_aging_uses_payment_business_date_and_flags_duplicate_evidence(
    ap_application_fixture,
):
    factory, (company, branch, bill_id, payment, actor) = ap_application_fixture
    service = AccountsPayableService()
    scope = frozenset({branch})

    async def evidence(kind, source, value):
        async with factory() as session, session.begin():
            bill = await session.get(VendorBill, bill_id)
            session.add(
                APSubledgerEntry(
                    company_id=company,
                    branch_id=branch,
                    vendor_id=bill.vendor_id,
                    currency=bill.currency,
                    entry_type=kind,
                    source_id=source,
                    effective_date=bill.bill_date,
                    amount=Decimal(value),
                    idempotency_key=f"extra:{source}",
                    evidence_digest="a" * 64,
                    actor_user_id=actor,
                )
            )

    async def report():
        async with factory() as session:
            return await service.aging(session, company, date(2026, 8, 31), scope)

    await evidence("bill", bill_id, "100")
    async with factory() as session:
        application = await service.apply_disbursement(
            session, company, payment, bill_id, actor, Decimal(60), "aging", scope
        )
    result = await report()
    assert result["completeness"] == "complete"
    assert result["items"][0]["open_amount"] == Decimal(40)

    async with factory() as session:
        reconciliation = await ApReconciliationService().project(
            session,
            company_id=company,
            authorized_branch_ids=scope,
            as_of=date(2026, 8, 31),
            chart_currency="USD",
            company_timezone="America/New_York",
            branch_id=branch,
        )
        # This fixture deliberately has no GL assignment. The backdated
        # application still has to tie to its source and balance evidence.
        assert reconciliation.application_count == 1
        assert reconciliation.evidence_exceptions == ("AP_CONTROL_ASSIGNMENT_MISSING",)

    async def posting_fact():
        async with factory() as session:
            event_id = await session.scalar(
                select(BusinessEvent.id).where(
                    BusinessEvent.company_id == company,
                    BusinessEvent.entity_id == application.id,
                )
            )
            return await derive_disbursement_application_fact(
                session,
                company_id=company,
                application_id=application.id,
                source_event_id=event_id,
            )

    assert (await posting_fact()).source_id == application.id
    await evidence("disbursement", application.id, "-59.99")
    with pytest.raises(AccountingConflict, match="Multiple AP subledger"):
        await posting_fact()
    held = await report()
    assert held["completeness"] == "partial"
    assert "disbursement_application_evidence_conflict" in held["issues"]
    assert held["items"][0]["evidence_status"] == "review_required"
