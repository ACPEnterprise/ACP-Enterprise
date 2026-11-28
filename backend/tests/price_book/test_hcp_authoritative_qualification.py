from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from app.core.config import settings
from app.customers.models import Customer, ServiceLocation
from app.estimates.contracts import CreateEstimateSpec, EstimateLineSpec
from app.estimates.service import EstimateService
from app.platform.branch.models import Branch
from app.platform.company.membership_models import Membership
from app.platform.company.models import Company
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.users.models import User
from app.price_book.hcp_export import build_hcp_import_bundle
from app.price_book.models import (
    PriceBookCategory,
    PriceBookComponent,
    PriceBookPriceVersion,
    PriceBookServiceItem,
)
from app.price_book.schemas import SnapshotRequest, TaxClassificationCreate
from app.price_book.service import PriceBookService
from app.price_book.spreadsheet import import_spreadsheet
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


def _source_path(name: str) -> Path:
    source_dir = os.environ.get("HCP_PRICEBOOK_SOURCE_DIR")
    if source_dir is None:
        pytest.skip("authoritative HCP export custody is not mounted")
    path = Path(source_dir) / name
    if not path.is_file():
        pytest.fail(f"authoritative HCP source file is unavailable: {name}")
    return path


@pytest_asyncio.fixture
async def authoritative_company() -> AsyncIterator[
    tuple[async_sessionmaker[AsyncSession], AuthorizationContext, Branch]
]:
    engine = create_async_engine(settings.database_url)
    connection = await engine.connect()
    transaction = await connection.begin()
    factory = async_sessionmaker(connection, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    async with factory() as session, session.begin():
        company = Company(
            name="HCP Price Book Qualification",
            code=f"HCPQ{uuid4().hex[:6].upper()}",
            status="active",
            timezone="America/New_York",
        )
        branch = Branch(
            company=company,
            name="Qualification Branch",
            code=f"HQ{uuid4().hex[:6].upper()}",
            status="active",
            timezone="America/New_York",
            is_primary=True,
        )
        actor = User(
            normalized_email=f"hcp-pricebook-{uuid4().hex}@example.test",
            first_name="HCP",
            last_name="Qualification",
            display_name="HCP Qualification",
            status="active",
        )
        session.add_all((company, branch, actor))
        await session.flush()
    context = AuthorizationContext(
        user=actor,
        company=company,
        membership=Membership(
            id=uuid4(),
            user_id=actor.id,
            company_id=company.id,
            status="active",
            has_all_branch_access=True,
            created_at=now,
            updated_at=now,
        ),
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


@pytest.mark.asyncio
async def test_authoritative_hcp_pricebook_import_and_estimate_lineage(
    authoritative_company,
) -> None:
    factory, context, branch = authoritative_company
    bundle = build_hcp_import_bundle(
        services=_source_path(
            "AllCountyPlumbingandLeak_pricebook_export-1.csv"
        ).read_bytes(),
        corroborating_services=_source_path(
            "AllCountyPlumbingandLeak_pricebook_export.csv"
        ).read_bytes(),
        materials=_source_path(
            "AllCountyPlumbingandLeak_pricebook_materials_export.csv"
        ).read_bytes(),
        draft_effective_at=datetime(2026, 11, 28, 20, 53, 21, tzinfo=timezone.utc),
    )
    assert bundle.receipt["counts"] == {
        "categories": 50,
        "services": 317,
        "materials": 476,
        "equipment": 0,
        "total_items": 793,
        "duplicate_source_uuids": 0,
        "normalized_item_code_duplicates": 0,
    }
    assert bundle.receipt["financial_reconciliation"] == {
        "currency": "USD",
        "service_price_total": "266810.93",
        "service_cost_total": "106368.81",
        "material_price_total": "84343.14",
        "material_cost_total": "37160.86",
        "service_zero_price_records": 39,
        "service_zero_cost_records": 49,
        "material_zero_price_records": 1,
        "material_zero_cost_records": 4,
    }
    sources = bundle.receipt["sources"]
    assert isinstance(sources, dict)
    assert sources["services"]["sha256"] == (  # type: ignore[index]
        "8489e81c84684f49441159cbd65c191ed510cb8eb036340a07bff49027858a2c"
    )
    assert sources["services_corroboration"]["commercial_fields_match"] is True  # type: ignore[index]
    assert sources["materials"]["sha256"] == (  # type: ignore[index]
        "56631fdaaefc0ec6fda17f98f8aa761dfcaeb11faf20c855d2be1e7900bd7823"
    )
    service = PriceBookService()
    async with factory() as session:
        await service.create_tax(
            session,
            context=context,
            payload=TaxClassificationCreate(
                code="HCP-TAXABLE", name="HCP taxable source flag", taxable=True
            ),
        )
    async with factory() as session:
        await service.create_tax(
            session,
            context=context,
            payload=TaxClassificationCreate(
                code="HCP-NONTAXABLE",
                name="HCP non-taxable source flag",
                taxable=False,
            ),
        )
    async with factory() as session:
        preview = await import_spreadsheet(
            session,
            context=context,
            csv_text=bundle.normalized_csv,
            mode="preview",
            idempotency_key="hcp-authoritative-20261128",
        )
    assert preview.valid and preview.row_count == 793
    assert preview.create_categories == 50
    assert preview.create_items == 793
    assert preview.create_price_versions == 793

    async with factory() as session:
        applied = await import_spreadsheet(
            session,
            context=context,
            csv_text=bundle.normalized_csv,
            mode="apply",
            idempotency_key="hcp-authoritative-20261128",
        )
    assert applied.valid and not applied.replayed
    async with factory() as session:
        replay = await import_spreadsheet(
            session,
            context=context,
            csv_text=bundle.normalized_csv,
            mode="apply",
            idempotency_key="hcp-authoritative-20261128",
        )
    assert replay.replayed

    async with factory() as session:
        counts = {
            "categories": await session.scalar(
                select(func.count())
                .select_from(PriceBookCategory)
                .where(PriceBookCategory.company_id == context.company.id)
            ),
            "items": await session.scalar(
                select(func.count())
                .select_from(PriceBookServiceItem)
                .where(PriceBookServiceItem.company_id == context.company.id)
            ),
            "prices": await session.scalar(
                select(func.count())
                .select_from(PriceBookPriceVersion)
                .where(PriceBookPriceVersion.company_id == context.company.id)
            ),
            "cost_components": await session.scalar(
                select(func.count())
                .select_from(PriceBookComponent)
                .where(PriceBookComponent.company_id == context.company.id)
            ),
        }
        item = await session.scalar(
            select(PriceBookServiceItem)
            .join(
                PriceBookPriceVersion,
                PriceBookPriceVersion.service_item_id == PriceBookServiceItem.id,
            )
            .where(
                PriceBookServiceItem.company_id == context.company.id,
                PriceBookServiceItem.item_type == "service",
                PriceBookPriceVersion.unit_price > 0,
            )
            .order_by(PriceBookServiceItem.code)
            .limit(1)
        )
        assert item is not None
        version = await session.scalar(
            select(PriceBookPriceVersion).where(
                PriceBookPriceVersion.company_id == context.company.id,
                PriceBookPriceVersion.service_item_id == item.id,
            )
        )
    assert counts == {
        "categories": 50,
        "items": 793,
        "prices": 793,
        "cost_components": 793,
    }
    assert version is not None
    async with factory() as session:
        activated = await service.activate(
            session,
            context=context,
            version_id=version.id,
            expected_version=version.version,
            reason="Disposable isolated Estimate integration qualification only",
        )
    snapshot_at = activated.effective_at + timedelta(seconds=1)
    async with factory() as session:
        snapshot = await service.snapshot(
            session,
            context=context,
            item_id=item.id,
            payload=SnapshotRequest(
                branch_id=branch.id,
                quantity=Decimal(1),
                currency="USD",
                effective_at=snapshot_at,
                idempotency_key="hcp-estimate-snapshot-20261128",
            ),
        )
    assert snapshot.unit_price == version.unit_price
    assert snapshot.snapshot_data["item_code"] == item.code

    async with factory() as session, session.begin():
        customer = Customer(
            company_id=context.company.id,
            customer_number=f"CUS-{uuid4().int % 1000000:06d}",
            status="active",
            customer_type="residential",
            display_name="Synthetic Price Book Customer",
            preferred_contact_method="email",
            normalized_name="synthetic price book customer",
        )
        session.add(customer)
        await session.flush()
        location = ServiceLocation(
            customer_id=customer.id,
            nickname="Qualification",
            address="1 Synthetic Way",
            city="Qualification",
            state="FL",
            postal_code="33701",
            country="US",
            normalized_address="1 synthetic way qualification fl 33701 us",
        )
        session.add(location)
        await session.flush()
    async with factory() as session:
        estimate = await EstimateService().create(
            session,
            spec=CreateEstimateSpec(
                company_id=context.company.id,
                branch_id=branch.id,
                customer_id=customer.id,
                service_location_id=location.id,
                actor_user_id=context.user.id,
                proposal_title="HCP Price Book integration qualification",
                customer_message="Synthetic qualification only",
                terms="Synthetic qualification only",
                expires_at=snapshot_at + timedelta(days=30),
                lines=(
                    EstimateLineSpec(
                        snapshot_id=snapshot.id,
                        title=item.customer_description,
                    ),
                ),
            ),
        )
    assert estimate.current_revision.total_amount == version.unit_price
    assert estimate.current_revision.lines[0].snapshot_id == snapshot.id
    assert estimate.current_revision.lines[0].snapshot_digest == snapshot.digest
