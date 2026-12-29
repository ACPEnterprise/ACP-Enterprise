import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from app.core.config import settings
from app.database.session import get_database_session
from app.events.models import BusinessEvent
from app.platform.branch.models import Branch
from app.platform.company.membership_models import Membership
from app.platform.company.models import Company
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import EstimatePermission, PriceBookPermission
from app.platform.permissions.dependencies import get_authorization_context
from app.platform.permissions.models import Permission
from app.platform.users.models import User
from app.price_book.errors import (
    PriceBookConflict,
    PriceBookNotFound,
    PriceBookValidation,
)
from app.price_book.models import (
    PriceBookAuditEntry,
    PriceBookCommercialSnapshot,
    PriceBookServiceItem,
    PriceBookSpreadsheetImport,
)
from app.price_book.router import router as price_book_router
from app.price_book.schemas import (
    AdjustmentProposalCreate,
    AdjustmentProposalDecision,
    BulkMaterializeRequest,
    CategoryCreate,
    CategoryUpdate,
    ComponentCreate,
    CustomEstimateSnapshotRequest,
    OptionCreate,
    OptionGroupCreate,
    PriceVersionCreate,
    PriceVersionUpdate,
    ReviewBatchCreate,
    ReviewBatchDecision,
    ServiceItemCreate,
    SnapshotRequest,
    TaxClassificationCreate,
)
from app.price_book.service import PriceBookService
from app.price_book.spreadsheet import export_spreadsheet, import_spreadsheet
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest_asyncio.fixture
async def price_book_fixture() -> AsyncIterator[
    tuple[async_sessionmaker[AsyncSession], AuthorizationContext, Branch]
]:
    engine = create_async_engine(settings.database_url)
    connection = await engine.connect()
    transaction = await connection.begin()
    factory = async_sessionmaker(connection, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    async with factory() as session, session.begin():
        company = Company(
            name="Price Book Test",
            code=f"PB{uuid4().hex[:8].upper()}",
            status="active",
            timezone="America/New_York",
        )
        branch = Branch(
            company=company,
            name="Main",
            code=f"B{uuid4().hex[:8].upper()}",
            status="active",
            timezone="America/New_York",
            is_primary=True,
        )
        actor = User(
            normalized_email=f"price-{uuid4().hex}@example.test",
            first_name="Price",
            last_name="Owner",
            display_name="Price Owner",
            status="active",
        )
        session.add_all([company, branch, actor])
        await session.flush()
    membership = Membership(
        id=uuid4(),
        user_id=actor.id,
        company_id=company.id,
        status="active",
        has_all_branch_access=True,
        created_at=now,
        updated_at=now,
    )
    context = AuthorizationContext(
        user=actor,
        company=company,
        membership=membership,
        authorized_branches=(branch,),
        active_branch=branch,
        effective_roles=(),
        effective_permissions=(),
        credential_version=1,
        authorization_version=actor.authorization_version,
    )
    try:
        yield factory, context, branch
    finally:
        await transaction.rollback()
        await connection.close()
        await engine.dispose()


@pytest_asyncio.fixture
async def concurrent_price_book_fixture():
    engine = create_async_engine(settings.database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    async with factory() as session, session.begin():
        company = Company(
            name="Concurrent Price Book",
            code=f"PBC{uuid4().hex[:8].upper()}",
            status="active",
            timezone="America/New_York",
        )
        branch = Branch(
            company=company,
            name="Main",
            code=f"BC{uuid4().hex[:8].upper()}",
            status="active",
            timezone="America/New_York",
            is_primary=True,
        )
        actor = User(
            normalized_email=f"price-concurrent-{uuid4().hex}@example.test",
            first_name="Concurrent",
            last_name="Owner",
            display_name="Concurrent Owner",
            status="active",
        )
        session.add_all([company, branch, actor])
        await session.flush()
    membership = Membership(
        id=uuid4(),
        user_id=actor.id,
        company_id=company.id,
        status="active",
        has_all_branch_access=True,
        created_at=now,
        updated_at=now,
    )
    context = AuthorizationContext(
        user=actor,
        company=company,
        membership=membership,
        authorized_branches=(branch,),
        active_branch=branch,
        effective_roles=(),
        effective_permissions=(),
        credential_version=1,
        authorization_version=actor.authorization_version,
    )
    try:
        yield factory, context, branch
    finally:
        await engine.dispose()


async def seed_draft(factory, context, branch, *, pricing_method="flat_rate"):
    service = PriceBookService()
    async with factory() as session:
        category = await service.create_category(
            session,
            context=context,
            payload=CategoryCreate(code="DRAIN", name="Drain Services"),
        )
    async with factory() as session:
        tax = await service.create_tax(
            session,
            context=context,
            payload=TaxClassificationCreate(
                code="TAXABLE", name="Taxable", taxable=True
            ),
        )
    async with factory() as session:
        item = await service.create_item(
            session,
            context=context,
            payload=ServiceItemCreate(
                category_id=category.id,
                code="DRAIN-CLEAR",
                name="Drain clearing",
                customer_description="Clear one standard drain.",
                internal_description="Use approved cable and inspect trap.",
                branch_id=None,
                pricing_method=pricing_method,
            ),
        )
    effective = datetime.now(timezone.utc) + timedelta(hours=1)
    async with factory() as session:
        version = await service.create_version(
            session,
            context=context,
            item_id=item.id,
            payload=PriceVersionCreate(
                branch_id=None,
                tax_classification_id=tax.id,
                currency="USD",
                unit_price=Decimal("149.9500"),
                effective_at=effective,
                components=(
                    ComponentCreate(
                        component_type="labor",
                        code="LABOR",
                        label="Technician labor",
                        quantity=Decimal("1.5"),
                        unit_cost=Decimal(45),
                    ),
                    ComponentCreate(
                        component_type="material",
                        code="SUPPLY",
                        label="Drain supplies",
                        quantity=Decimal(1),
                        unit_cost=Decimal("8.25"),
                    ),
                ),
            ),
        )
    return service, item, version, effective


@pytest.mark.asyncio
async def test_activation_snapshot_idempotency_and_immutable_history(
    price_book_fixture,
):
    factory, context, branch = price_book_fixture
    service, item, version, effective = await seed_draft(factory, context, branch)
    async with factory() as session:
        active = await service.activate(
            session,
            context=context,
            version_id=version.id,
            expected_version=1,
            reason="Approved launch price",
        )
    assert active.status == "active" and active.version == 2
    request = SnapshotRequest(
        branch_id=branch.id,
        quantity=Decimal(2),
        currency="USD",
        effective_at=effective + timedelta(minutes=1),
        idempotency_key="price-snapshot-001",
    )
    async with factory() as session:
        first = await service.snapshot(
            session, context=context, item_id=item.id, payload=request
        )
    async with factory() as session:
        duplicate = await service.snapshot(
            session, context=context, item_id=item.id, payload=request
        )
    assert first.id == duplicate.id
    assert first.extended_amount == Decimal("299.90")
    assert first.snapshot_data["components"][0]["type"] == "labor"
    async with factory() as session:
        public_catalog = await service.catalog(session, context=context)
    serialized_catalog = public_catalog.model_dump(mode="json")
    assert "unit_cost" not in str(serialized_catalog)
    manager_context = context_with_permissions(
        context, frozenset({PriceBookPermission.MANAGE})
    )
    async with factory() as session:
        manager_catalog = await service.catalog(
            session,
            context=manager_context,
            search="DRAIN-CLEAR",
            category_id=item.category_id,
            item_status="active",
            limit=1,
            offset=0,
        )
    assert manager_catalog.total_service_items == 1
    assert manager_catalog.costs_visible is True
    assert manager_catalog.versions[0].cost_readiness == "COST_COMPLETE"
    assert manager_catalog.versions[0].expected_direct_cost == Decimal("75.75")
    assert manager_catalog.versions[0].expected_direct_contribution == Decimal("74.20")
    assert manager_catalog.versions[0].gross_margin_percent == Decimal("49.48")
    async with factory() as session:
        category_search = await service.catalog(
            session,
            context=manager_context,
            search="drain services",
            limit=25,
            offset=0,
        )
    assert category_search.total_service_items == 1
    assert category_search.service_items[0].id == item.id
    assert (
        category_search.service_items[0].internal_description
        == "Use approved cable and inspect trap."
    )

    async with factory() as session:
        child_category = await service.create_category(
            session,
            context=context,
            payload=CategoryCreate(
                code="DRAIN-CHILD",
                name="Main Line",
                parent_id=item.category_id,
            ),
        )
    async with factory() as session:
        child_item = await service.create_item(
            session,
            context=context,
            payload=ServiceItemCreate(
                category_id=child_category.id,
                code="DRAIN-MAIN",
                name="Main drain clearing",
                customer_description="Clear the main drain line.",
                internal_description="Use approved main-line equipment.",
                branch_id=None,
            ),
        )
    async with factory() as session:
        parent_category = await service.catalog(
            session,
            context=manager_context,
            category_id=item.category_id,
        )
    assert {record.id for record in parent_category.service_items} == {
        item.id,
        child_item.id,
    }
    async with factory() as session:
        parent_category_search = await service.catalog(
            session,
            context=manager_context,
            search="drain services",
        )
    assert {record.id for record in parent_category_search.service_items} == {
        item.id,
        child_item.id,
    }
    assert "internal_description" not in str(serialized_catalog)
    async with factory() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(PriceBookCommercialSnapshot)
                .where(PriceBookCommercialSnapshot.company_id == context.company.id)
            )
            == 1
        )
        assert (
            await session.scalar(select(func.count()).select_from(PriceBookAuditEntry))
            >= 6
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(BusinessEvent)
                .where(
                    BusinessEvent.event_type == "price_book.price_version_activated",
                    BusinessEvent.company_id == context.company.id,
                )
            )
            == 1
        )


@pytest.mark.asyncio
async def test_custom_estimate_price_is_authorized_and_snapshot_bound(
    price_book_fixture,
):
    factory, base_context, branch = price_book_fixture
    service, item, version, effective = await seed_draft(
        factory, base_context, branch, pricing_method="custom"
    )
    async with factory() as session:
        await service.activate(
            session,
            context=base_context,
            version_id=version.id,
            expected_version=1,
            reason="Synthetic custom-price qualification item",
        )
    request = SnapshotRequest(
        branch_id=branch.id,
        quantity=Decimal(2),
        currency="USD",
        effective_at=effective + timedelta(minutes=1),
        idempotency_key="custom-estimate-line-001",
        custom_unit_price=Decimal("225.00"),
        custom_price_reason="Job-specific access conditions",
    )
    estimate_manager = context_with_permissions(
        base_context, frozenset({EstimatePermission.MANAGE})
    )
    async with factory() as session:
        snapshot = await service.snapshot(
            session, context=estimate_manager, item_id=item.id, payload=request
        )
    assert snapshot.unit_price == Decimal("225.00")
    assert snapshot.extended_amount == Decimal("450.00")
    assert snapshot.snapshot_data["source_unit_price"] == "149.9500"
    assert snapshot.snapshot_data["custom_unit_price"] == "225.00"
    assert (
        snapshot.snapshot_data["custom_price_reason"]
        == "Job-specific access conditions"
    )
    unauthorized_request = request.model_copy(
        update={"idempotency_key": "custom-estimate-line-denied-001"}
    )
    with pytest.raises(PriceBookValidation, match="management authority"):
        async with factory() as session:
            await service.snapshot(
                session,
                context=base_context,
                item_id=item.id,
                payload=unauthorized_request,
            )


@pytest.mark.asyncio
async def test_flat_rate_item_rejects_custom_estimate_price(price_book_fixture):
    factory, context, branch = price_book_fixture
    service, item, version, effective = await seed_draft(factory, context, branch)
    async with factory() as session:
        await service.activate(
            session,
            context=context,
            version_id=version.id,
            expected_version=1,
            reason="Synthetic flat-rate qualification item",
        )
    estimate_manager = context_with_permissions(
        context, frozenset({EstimatePermission.MANAGE})
    )
    with pytest.raises(PriceBookValidation, match="only for a custom-priced item"):
        async with factory() as session:
            await service.snapshot(
                session,
                context=estimate_manager,
                item_id=item.id,
                payload=SnapshotRequest(
                    branch_id=branch.id,
                    quantity=Decimal(1),
                    currency="USD",
                    effective_at=effective + timedelta(minutes=1),
                    idempotency_key="flat-rate-custom-denied-001",
                    custom_unit_price=Decimal("225.00"),
                    custom_price_reason="Attempted override",
                ),
            )


@pytest.mark.asyncio
async def test_custom_estimate_snapshot_replay_is_bound_to_branch_and_payload(
    price_book_fixture,
):
    factory, context, branch_a = price_book_fixture
    service = PriceBookService()
    async with factory() as session:
        await service.create_category(
            session,
            context=context,
            payload=CategoryCreate(code="CUSTOM", name="Custom Estimates"),
        )
        await service.create_tax(
            session,
            context=context,
            payload=TaxClassificationCreate(
                code="NON-TAXABLE", name="Non-taxable", taxable=False
            ),
        )
        branch_b = Branch(
            company_id=context.company.id,
            name="Secondary",
            code=f"B{uuid4().hex[:8].upper()}",
            status="active",
            timezone="America/New_York",
            is_primary=False,
        )
        session.add(branch_b)
        await session.flush()

    scoped_context = replace(
        context, authorized_branches=(branch_a, branch_b)
    )
    payload = CustomEstimateSnapshotRequest(
        branch_id=branch_a.id,
        title="Utility sink replacement",
        description="Supply and replace one utility sink.",
        quantity=Decimal(1),
        unit_price=Decimal("425.00"),
        currency="USD",
        effective_at=datetime.now(timezone.utc),
        idempotency_key="custom-snapshot-replay-001",
    )
    async with factory() as session:
        first = await service.custom_estimate_snapshot(
            session, context=scoped_context, payload=payload
        )
    async with factory() as session:
        replay = await service.custom_estimate_snapshot(
            session, context=scoped_context, payload=payload
        )
    assert replay.id == first.id

    with pytest.raises(PriceBookConflict, match="different custom estimate request"):
        async with factory() as session:
            await service.custom_estimate_snapshot(
                session,
                context=scoped_context,
                payload=payload.model_copy(
                    update={"description": "Different scope."}
                ),
            )


@pytest.mark.asyncio
async def test_custom_estimate_snapshot_replay_is_bound_to_branch(price_book_fixture):
    factory, context, branch_a = price_book_fixture
    service = PriceBookService()
    async with factory() as session:
        await service.create_category(
            session,
            context=context,
            payload=CategoryCreate(code="CUSTOM", name="Custom Estimates"),
        )
        await service.create_tax(
            session,
            context=context,
            payload=TaxClassificationCreate(
                code="NON-TAXABLE", name="Non-taxable", taxable=False
            ),
        )
        branch_b = Branch(
            company_id=context.company.id,
            name="Secondary",
            code=f"B{uuid4().hex[:8].upper()}",
            status="active",
            timezone="America/New_York",
            is_primary=False,
        )
        session.add(branch_b)
        await session.flush()

    scoped_context = replace(context, authorized_branches=(branch_a, branch_b))
    payload = CustomEstimateSnapshotRequest(
        branch_id=branch_a.id,
        title="Utility sink replacement",
        description="Supply and replace one utility sink.",
        quantity=Decimal(1),
        unit_price=Decimal("425.00"),
        currency="USD",
        effective_at=datetime.now(timezone.utc),
        idempotency_key="custom-snapshot-branch-001",
    )
    async with factory() as session:
        await service.custom_estimate_snapshot(
            session, context=scoped_context, payload=payload
        )

    with pytest.raises(PriceBookConflict, match="different custom estimate request"):
        async with factory() as session:
            await service.custom_estimate_snapshot(
                session,
                context=scoped_context,
                payload=payload.model_copy(update={"branch_id": branch_b.id}),
            )


@pytest.mark.asyncio
async def test_activation_supersedes_transactionally_and_rejects_stale_version(
    price_book_fixture,
):
    factory, context, branch = price_book_fixture
    service, item, first, effective = await seed_draft(factory, context, branch)
    async with factory() as session:
        await service.activate(
            session,
            context=context,
            version_id=first.id,
            expected_version=1,
            reason="Initial",
        )
    async with factory() as session:
        catalog = await service.catalog(session, context=context)
        tax_id = catalog.tax_classifications[0].id
    async with factory() as session:
        second = await service.create_version(
            session,
            context=context,
            item_id=item.id,
            payload=PriceVersionCreate(
                tax_classification_id=tax_id,
                currency="USD",
                unit_price=Decimal(159),
                effective_at=effective + timedelta(days=1),
            ),
        )
    async with factory() as session:
        await service.activate(
            session,
            context=context,
            version_id=second.id,
            expected_version=1,
            reason="Annual update",
        )
    async with factory() as session:
        catalog = await service.catalog(session, context=context)
    versions = {record.id: record for record in catalog.versions}
    assert versions[first.id].status == "superseded"
    assert versions[first.id].expires_at == second.effective_at
    assert versions[second.id].status == "active"
    async with factory() as session:
        with pytest.raises((PriceBookConflict, PriceBookNotFound)):
            await service.activate(
                session,
                context=context,
                version_id=second.id,
                expected_version=1,
                reason="Duplicate",
            )


@pytest.mark.asyncio
async def test_branch_and_company_scope_fail_closed(price_book_fixture):
    factory, context, branch = price_book_fixture
    service, item, version, effective = await seed_draft(factory, context, branch)
    async with factory() as session:
        await service.activate(
            session,
            context=context,
            version_id=version.id,
            expected_version=1,
            reason="Launch",
        )
    with pytest.raises(PriceBookNotFound):
        async with factory() as session:
            await service.snapshot(
                session,
                context=context,
                item_id=item.id,
                payload=SnapshotRequest(
                    branch_id=uuid4(),
                    quantity=Decimal(1),
                    currency="USD",
                    effective_at=effective + timedelta(minutes=1),
                    idempotency_key="wrong-branch-001",
                ),
            )
    with pytest.raises(PriceBookConflict):
        async with factory() as session:
            await service.snapshot(
                session,
                context=context,
                item_id=item.id,
                payload=SnapshotRequest(
                    branch_id=branch.id,
                    quantity=Decimal(1),
                    currency="EUR",
                    effective_at=effective + timedelta(minutes=1),
                    idempotency_key="wrong-currency-01",
                ),
            )
    wrong_company_id = uuid4()
    wrong_context = AuthorizationContext(
        user=context.user,
        company=replace(context.company, id=wrong_company_id, code="WRONGCOMPANY"),
        membership=replace(context.membership, company_id=wrong_company_id),
        authorized_branches=(),
        active_branch=None,
        effective_roles=(),
        effective_permissions=(),
        credential_version=context.credential_version,
        authorization_version=context.authorization_version,
    )
    with pytest.raises(PriceBookNotFound):
        async with factory() as session:
            await service.snapshot(
                session,
                context=wrong_context,
                item_id=item.id,
                payload=SnapshotRequest(
                    branch_id=branch.id,
                    quantity=Decimal(1),
                    currency="USD",
                    effective_at=effective + timedelta(minutes=1),
                    idempotency_key="wrong-company-01",
                ),
            )


@pytest.mark.asyncio
async def test_customer_options_and_snapshot_idempotency_collision_fail_closed(
    price_book_fixture,
):
    factory, context, branch = price_book_fixture
    service, item, version, effective = await seed_draft(factory, context, branch)
    async with factory() as session:
        group = await service.create_option_group(
            session,
            context=context,
            payload=OptionGroupCreate(code="SERVICE-LEVEL", name="Service level"),
        )
    async with factory() as session:
        option = await service.add_option(
            session,
            context=context,
            group_id=group.id,
            payload=OptionCreate(service_item_id=item.id, label="Standard", position=1),
        )
    async with factory() as session:
        await service.create_category(
            session,
            context=context,
            payload=CategoryCreate(code="UNUSED", name="Unused draft category"),
        )
    async with factory() as session:
        root = await service.create_category(
            session,
            context=context,
            payload=CategoryCreate(code="PLUMBING", name="Plumbing"),
        )
    async with factory() as session:
        middle = await service.create_category(
            session,
            context=context,
            payload=CategoryCreate(
                code="DRAINAGE",
                name="Drainage",
                parent_id=root.id,
            ),
        )
    async with factory() as session:
        await service.update_category(
            session,
            context=context,
            category_id=item.category_id,
            payload=CategoryUpdate(
                code="DRAIN",
                name="Drain Services",
                parent_id=middle.id,
                status="draft",
                expected_version=1,
            ),
        )
    async with factory() as session:
        catalog = await service.catalog(session, context=context)
    assert catalog.option_groups[0].id == group.id
    assert catalog.options[0].id == option.id
    async with factory() as session:
        sellable = await service.catalog(
            session,
            context=context,
            branch_id=branch.id,
            sellable_only=True,
            sellable_at=effective + timedelta(minutes=1),
        )
    assert sellable.service_items == ()
    assert sellable.categories == ()
    assert sellable.option_groups == ()
    assert sellable.options == ()
    async with factory() as session:
        await service.activate(
            session,
            context=context,
            version_id=version.id,
            expected_version=1,
            reason="Launch",
        )
    async with factory() as session:
        sellable = await service.catalog(
            session,
            context=context,
            branch_id=branch.id,
            sellable_only=True,
            sellable_at=effective + timedelta(minutes=1),
        )
    assert [value.id for value in sellable.service_items] == [item.id]
    assert {value.code for value in sellable.categories} == {
        "PLUMBING",
        "DRAINAGE",
        "DRAIN",
    }
    assert [value.id for value in sellable.option_groups] == [group.id]
    assert [value.id for value in sellable.options] == [option.id]
    first_request = SnapshotRequest(
        branch_id=branch.id,
        quantity=Decimal(1),
        currency="USD",
        effective_at=effective + timedelta(minutes=1),
        idempotency_key="collision-check-001",
    )
    async with factory() as session:
        await service.snapshot(
            session, context=context, item_id=item.id, payload=first_request
        )
    with pytest.raises(PriceBookConflict):
        async with factory() as session:
            await service.snapshot(
                session,
                context=context,
                item_id=item.id,
                payload=first_request.model_copy(update={"quantity": Decimal(2)}),
            )


@pytest.mark.asyncio
async def test_draft_edit_lifecycle_replay_and_archived_selection_fail_closed(
    price_book_fixture,
):
    factory, context, branch = price_book_fixture
    service, item, version, effective = await seed_draft(factory, context, branch)
    async with factory() as session:
        catalog = await service.catalog(session, context=context)
    tax_id = catalog.tax_classifications[0].id
    async with factory() as session:
        edited = await service.update_draft(
            session,
            context=context,
            version_id=version.id,
            payload=PriceVersionUpdate(
                expected_version=1,
                tax_classification_id=tax_id,
                currency="USD",
                unit_price=Decimal("154.25"),
                effective_at=effective,
                components=(
                    ComponentCreate(
                        component_type="labor",
                        label="Corrected labor",
                        quantity=Decimal(2),
                        unit_cost=Decimal(40),
                    ),
                ),
            ),
        )
    assert edited.version == 2
    async with factory() as session:
        active = await service.activate(
            session,
            context=context,
            version_id=version.id,
            expected_version=2,
            reason="Approved",
        )
    async with factory() as session:
        replay = await service.activate(
            session,
            context=context,
            version_id=version.id,
            expected_version=2,
            reason="Approved",
        )
    assert replay.id == active.id and replay.version == active.version
    async with factory() as session:
        inactive = await service.transition_lifecycle(
            session,
            context=context,
            version_id=version.id,
            target_status="inactive",
            expected_version=active.version,
            reason="Seasonal pause",
        )
    async with factory() as session:
        archived = await service.transition_lifecycle(
            session,
            context=context,
            version_id=version.id,
            target_status="archived",
            expected_version=inactive.version,
            reason="Retired",
        )
    assert archived.status == "archived"
    async with factory() as session:
        with pytest.raises((PriceBookConflict, PriceBookNotFound)):
            await service.snapshot(
                session,
                context=context,
                item_id=item.id,
                payload=SnapshotRequest(
                    branch_id=branch.id,
                    quantity=Decimal(1),
                    currency="USD",
                    effective_at=effective + timedelta(minutes=1),
                    idempotency_key="archived-price-001",
                ),
            )


@pytest.mark.asyncio
async def test_historical_superseded_resolution_and_option_snapshot_evidence(
    price_book_fixture,
):
    factory, context, branch = price_book_fixture
    service, item, first, effective = await seed_draft(factory, context, branch)
    async with factory() as session:
        group = await service.create_option_group(
            session,
            context=context,
            payload=OptionGroupCreate(code="LEVEL", name="Service level"),
        )
    async with factory() as session:
        option = await service.add_option(
            session,
            context=context,
            group_id=group.id,
            payload=OptionCreate(service_item_id=item.id, label="Standard", position=1),
        )
    async with factory() as session:
        await service.activate(
            session,
            context=context,
            version_id=first.id,
            expected_version=1,
            reason="Initial",
        )
    async with factory() as session:
        tax_id = (
            (await service.catalog(session, context=context)).tax_classifications[0].id
        )
    successor_at = effective + timedelta(days=1)
    async with factory() as session:
        successor = await service.create_version(
            session,
            context=context,
            item_id=item.id,
            payload=PriceVersionCreate(
                tax_classification_id=tax_id,
                currency="USD",
                unit_price=Decimal(175),
                effective_at=successor_at,
            ),
        )
    async with factory() as session:
        await service.activate(
            session,
            context=context,
            version_id=successor.id,
            expected_version=1,
            reason="Successor",
        )
    async with factory() as session:
        historical = await service.snapshot(
            session,
            context=context,
            item_id=item.id,
            payload=SnapshotRequest(
                branch_id=branch.id,
                quantity=Decimal(1),
                currency="USD",
                effective_at=effective + timedelta(hours=1),
                idempotency_key="historical-option-001",
                option_group_id=group.id,
                option_id=option.id,
                historical=True,
            ),
        )
    assert historical.price_version_id == first.id
    assert historical.snapshot_data["option_group_id"] == str(group.id)
    assert historical.snapshot_data["option_id"] == str(option.id)
    async with factory() as session:
        current = await service.snapshot(
            session,
            context=context,
            item_id=item.id,
            payload=SnapshotRequest(
                branch_id=branch.id,
                quantity=Decimal(1),
                currency="USD",
                effective_at=successor_at + timedelta(minutes=1),
                idempotency_key="current-successor-001",
            ),
        )
    assert current.price_version_id == successor.id


def context_with_permissions(
    context: AuthorizationContext, codes: frozenset[str]
) -> AuthorizationContext:
    now = datetime.now(timezone.utc)
    permissions = tuple(
        Permission(
            code=code,
            name=code,
            resource="price_book",
            action=code.rsplit("_", 1)[-1].lower(),
            status="active",
            created_at=now,
            updated_at=now,
        )
        for code in sorted(codes)
    )
    return AuthorizationContext(
        user=context.user,
        company=context.company,
        membership=context.membership,
        authorized_branches=context.authorized_branches,
        active_branch=context.active_branch,
        effective_roles=(),
        effective_permissions=permissions,
        credential_version=context.credential_version,
        authorization_version=context.authorization_version,
    )


@pytest.mark.asyncio
async def test_spreadsheet_preview_apply_replay_and_cost_redaction(
    price_book_fixture,
) -> None:
    factory, base_context, _branch = price_book_fixture
    context = context_with_permissions(
        base_context, frozenset({PriceBookPermission.READ, PriceBookPermission.MANAGE})
    )
    service = PriceBookService()
    async with factory() as session:
        await service.create_tax(
            session,
            context=context,
            payload=TaxClassificationCreate(
                code="OWNER-REVIEW", name="Owner review", taxable=False
            ),
        )
    csv_text = """category_code,category_name,parent_category_code,item_type,item_code,item_name,customer_description,internal_description,pricing_method,unit_of_measure,image_reference,tax_code,currency,unit_price,effective_at,labor_hours,labor_hourly_cost,material_cost,equipment_cost,item_status,price_status
EQUIP,Equipment,,equipment,EQ-001,Drain camera,Camera inspection equipment,Internal evidence,custom,each,/media/price-book/eq-001.jpg,OWNER-REVIEW,USD,275.00,2026-11-28T12:00:00-05:00,1.5,40.00,15.00,20.00,draft,draft
"""
    async with factory() as session:
        preview = await import_spreadsheet(
            session,
            context=context,
            csv_text=csv_text,
            mode="preview",
            idempotency_key="spreadsheet-equipment-001",
        )
    assert preview.valid is True
    assert preview.create_categories == 1
    assert preview.create_items == 1
    assert preview.create_price_versions == 1

    async with factory() as session:
        applied = await import_spreadsheet(
            session,
            context=context,
            csv_text=csv_text,
            mode="apply",
            idempotency_key="spreadsheet-equipment-001",
        )
    assert applied.valid is True
    assert applied.replayed is False

    async with factory() as session:
        replay = await import_spreadsheet(
            session,
            context=context,
            csv_text=csv_text,
            mode="apply",
            idempotency_key="spreadsheet-equipment-001",
        )
        item = await session.scalar(
            select(PriceBookServiceItem).where(
                PriceBookServiceItem.company_id == context.company.id,
                PriceBookServiceItem.code == "EQ-001",
            )
        )
        receipt_count = await session.scalar(
            select(func.count())
            .select_from(PriceBookSpreadsheetImport)
            .where(PriceBookSpreadsheetImport.company_id == context.company.id)
        )
    assert replay.replayed is True
    assert receipt_count == 1
    assert item is not None
    assert item.item_type == "equipment"
    assert item.pricing_method == "custom"
    assert item.status == "draft"

    async with factory() as session:
        manager_export = await export_spreadsheet(session, context=context)
        public_export = await export_spreadsheet(session, context=base_context)
    assert "Internal evidence" in manager_export
    assert "40.0000" in manager_export
    assert "Internal evidence" not in public_export
    assert "40.0000" not in public_export


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("codes", "read_allowed", "manage_allowed", "activate_allowed"),
    [
        (frozenset(), False, False, False),
        (frozenset({PriceBookPermission.READ}), True, False, False),
        (frozenset({PriceBookPermission.MANAGE}), False, True, False),
        (frozenset({PriceBookPermission.ACTIVATE}), False, False, True),
        (
            frozenset({PriceBookPermission.READ, PriceBookPermission.MANAGE}),
            True,
            True,
            False,
        ),
        (
            frozenset({PriceBookPermission.READ, PriceBookPermission.ACTIVATE}),
            True,
            False,
            True,
        ),
        (frozenset(PriceBookPermission.ALL), True, True, True),
    ],
)
async def test_complete_authorization_matrix(
    price_book_fixture,
    codes,
    read_allowed,
    manage_allowed,
    activate_allowed,
):
    factory, base_context, _ = price_book_fixture
    assert base_context.active_branch is not None
    context = context_with_permissions(base_context, codes)
    application = FastAPI()
    application.include_router(price_book_router)

    async def session_override():
        async with factory() as session:
            yield session

    async def context_override():
        return context

    application.dependency_overrides[get_database_session] = session_override
    application.dependency_overrides[get_authorization_context] = context_override
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://test"
    ) as client:
        read = await client.get("/api/v1/price-book")
        manage = await client.post(
            "/api/v1/price-book/categories",
            json={"code": f"AUTH-{uuid4().hex[:8]}", "name": "Authorized"},
        )
        activate = await client.post(
            f"/api/v1/price-book/versions/{uuid4()}/activate",
            json={"expected_version": 1, "reason": "Authorization matrix"},
        )
        snapshot = await client.post(
            f"/api/v1/price-book/service-items/{uuid4()}/snapshots",
            json={
                "branch_id": str(base_context.active_branch.id),
                "quantity": "1",
                "currency": "USD",
                "effective_at": datetime.now(timezone.utc).isoformat(),
                "idempotency_key": f"matrix-{uuid4().hex}",
            },
        )
    assert (read.status_code == 200) is read_allowed
    assert (manage.status_code == 201) is manage_allowed
    assert (activate.status_code != 403) is activate_allowed
    assert (snapshot.status_code != 403) is read_allowed


@pytest.mark.asyncio
async def test_competing_activation_and_snapshot_during_successor_activation(
    concurrent_price_book_fixture,
):
    factory, context, branch = concurrent_price_book_fixture
    service, item, first, effective = await seed_draft(factory, context, branch)
    async with factory() as session:
        with pytest.raises(PriceBookConflict):
            await service.create_category(
                session,
                context=context,
                payload=CategoryCreate(code="DRAIN", name="Duplicate Drain"),
            )
    async with factory() as session:
        with pytest.raises(PriceBookConflict):
            await service.create_item(
                session,
                context=context,
                payload=ServiceItemCreate(
                    category_id=item.category_id,
                    code=item.code,
                    name="Duplicate item",
                    customer_description="Must be rejected.",
                ),
            )
    async with factory() as session:
        tax_id = (
            (await service.catalog(session, context=context)).tax_classifications[0].id
        )
    async with factory() as session:
        competing = await service.create_version(
            session,
            context=context,
            item_id=item.id,
            payload=PriceVersionCreate(
                tax_classification_id=tax_id,
                currency="USD",
                unit_price=Decimal(160),
                effective_at=effective,
            ),
        )

    async def activate(version_id):
        async with factory() as session:
            return await service.activate(
                session,
                context=context,
                version_id=version_id,
                expected_version=1,
                reason=f"Competing {version_id}",
            )

    results = await asyncio.gather(
        activate(first.id), activate(competing.id), return_exceptions=True
    )
    assert sum(not isinstance(result, Exception) for result in results) == 1
    assert sum(isinstance(result, PriceBookConflict) for result in results) == 1

    loser_id = competing.id if isinstance(results[1], Exception) else first.id
    async with factory() as session:
        with pytest.raises(PriceBookConflict):
            await service.update_draft(
                session,
                context=context,
                version_id=loser_id,
                payload=PriceVersionUpdate(
                    expected_version=99,
                    tax_classification_id=tax_id,
                    currency="USD",
                    unit_price=Decimal(170),
                    effective_at=effective,
                ),
            )

    active = next(result for result in results if not isinstance(result, Exception))
    successor_at = effective + timedelta(days=1)
    async with factory() as session:
        successor = await service.create_version(
            session,
            context=context,
            item_id=item.id,
            payload=PriceVersionCreate(
                tax_classification_id=tax_id,
                currency="USD",
                unit_price=Decimal(180),
                effective_at=successor_at,
            ),
        )

    async def activate_successor():
        async with factory() as session:
            return await service.activate(
                session,
                context=context,
                version_id=successor.id,
                expected_version=1,
                reason="Successor",
            )

    async def resolve_historical():
        async with factory() as session:
            return await service.snapshot(
                session,
                context=context,
                item_id=item.id,
                payload=SnapshotRequest(
                    branch_id=branch.id,
                    quantity=Decimal(1),
                    currency="USD",
                    effective_at=effective + timedelta(hours=1),
                    idempotency_key="concurrent-history-001",
                    historical=True,
                ),
            )

    _, snapshot = await asyncio.gather(activate_successor(), resolve_historical())
    assert snapshot.price_version_id == active.id


@pytest.mark.asyncio
async def test_activation_readiness_review_and_proposal_are_non_activating(
    price_book_fixture,
) -> None:
    factory, context, _branch = price_book_fixture
    service = PriceBookService()
    async with factory() as session:
        snapshots_before = await session.scalar(
            select(func.count()).select_from(PriceBookCommercialSnapshot)
        )
    digest = "a" * 64
    review_payload = ReviewBatchCreate(
        configuration_version="all-county-build-1",
        review_type="candidate_prices",
        selector={"category": "Water Heaters"},
        service_codes=("WH-001", "WH-002"),
        exclusions=("WH-002",),
        candidate_set_digest=digest,
        idempotency_key="review-water-heaters-1",
    )
    async with factory() as session:
        batch = await service.create_review_batch(
            session, context=context, payload=review_payload
        )
    async with factory() as session:
        replay = await service.create_review_batch(
            session, context=context, payload=review_payload
        )
        assert replay.id == batch.id
    async with factory() as session:
        approved = await service.decide_review_batch(
            session,
            context=context,
            batch_id=batch.id,
            payload=ReviewBatchDecision(
                expected_version=1,
                expected_digest=digest,
                decision="approved",
                reason="Workbook prices reviewed as a coherent family.",
            ),
        )
        assert approved.status == "approved"
        assert approved.version == 2

    proposal_digest = "b" * 64
    async with factory() as session:
        proposal = await service.create_adjustment_proposal(
            session,
            context=context,
            payload=AdjustmentProposalCreate(
                source_price_book_version="all-county-build-1",
                recommendation_identity="synthetic-economics-proposal-1",
                economics_evidence_version="synthetic-economics-v1",
                model_version="model-contract-v1",
                affected_service_codes=("WH-001", "WH-002"),
                owner_exclusions=("WH-002",),
                transformation_kind="percentage",
                transformation={"percentage": "5.00"},
                impacts=(
                    {
                        "service_code": "WH-001",
                        "current_price": "100.00",
                        "proposed_price": "105.00",
                    },
                ),
                limitations=("Cost evidence incomplete; no profit claim.",),
                effective_at=datetime.now(timezone.utc) + timedelta(days=30),
                proposal_digest=proposal_digest,
            ),
        )
    async with factory() as session:
        approved_proposal = await service.decide_adjustment_proposal(
            session,
            context=context,
            proposal_id=proposal.id,
            payload=AdjustmentProposalDecision(
                expected_version=1,
                expected_digest=proposal_digest,
                decision="approved",
                reason="Synthetic successor proposal approved for rehearsal only.",
            ),
        )
        snapshots = await session.scalar(
            select(func.count()).select_from(PriceBookCommercialSnapshot)
        )
        assert approved_proposal.status == "approved"
        assert snapshots == snapshots_before


@pytest.mark.asyncio
async def test_approved_bulk_adjustment_creates_idempotent_drafts_only(
    price_book_fixture,
) -> None:
    factory, context, branch = price_book_fixture
    service, item, version, _effective = await seed_draft(factory, context, branch)
    async with factory() as session:
        await service.activate(
            session,
            context=context,
            version_id=version.id,
            expected_version=1,
            reason="Synthetic baseline",
        )
    digest = "e" * 64
    async with factory() as session:
        proposal = await service.create_adjustment_proposal(
            session,
            context=context,
            payload=AdjustmentProposalCreate(
                source_price_book_version="synthetic-v1",
                recommendation_identity="synthetic-adjustment-materialization-1",
                affected_service_codes=(item.code,),
                transformation_kind="percentage",
                transformation={"percentage": "5.00"},
                impacts=(
                    {
                        "service_code": item.code,
                        "current_price": "149.95",
                        "proposed_price": "157.45",
                    },
                ),
                effective_at=datetime.now(timezone.utc) + timedelta(days=30),
                proposal_digest=digest,
            ),
        )
    async with factory() as session:
        approved = await service.decide_adjustment_proposal(
            session,
            context=context,
            proposal_id=proposal.id,
            payload=AdjustmentProposalDecision(
                expected_version=1,
                expected_digest=digest,
                decision="approved",
                reason="Synthetic owner approval",
            ),
        )
    request = BulkMaterializeRequest(
        expected_version=approved.version,
        expected_digest=digest,
        idempotency_key="bulk-adjustment-synthetic-1",
    )
    async with factory() as session:
        result = await service.materialize_adjustment_proposal(
            session,
            context=context,
            proposal_id=proposal.id,
            payload=request,
        )
    async with factory() as session:
        replay = await service.materialize_adjustment_proposal(
            session,
            context=context,
            proposal_id=proposal.id,
            payload=request,
        )
        catalog = await service.catalog(
            session, context=context, version_status="draft"
        )
    assert result.created_count == 1
    assert replay.replayed is True
    assert replay.created_version_ids == result.created_version_ids
    assert len(catalog.versions) == 1
    assert catalog.versions[0].unit_price == Decimal("157.45")
    assert catalog.service_items[0].current_version_id == version.id


@pytest.mark.asyncio
async def test_activation_readiness_decisions_reject_stale_authority(
    price_book_fixture,
) -> None:
    factory, context, _branch = price_book_fixture
    service = PriceBookService()
    digest = "c" * 64
    async with factory() as session:
        batch = await service.create_review_batch(
            session,
            context=context,
            payload=ReviewBatchCreate(
                configuration_version="all-county-build-1",
                review_type="commercial_content",
                selector={"category": "Drain"},
                service_codes=("DRAIN-001",),
                candidate_set_digest=digest,
                idempotency_key="review-drain-content-1",
            ),
        )
    with pytest.raises(PriceBookConflict):
        async with factory() as session:
            await service.decide_review_batch(
                session,
                context=context,
                batch_id=batch.id,
                payload=ReviewBatchDecision(
                    expected_version=2,
                    expected_digest=digest,
                    decision="approved",
                    reason="Stale request must fail.",
                ),
            )
