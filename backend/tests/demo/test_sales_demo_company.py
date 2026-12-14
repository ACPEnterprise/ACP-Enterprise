import asyncio
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounting.models import AccountingOperation
from app.beacon.service import beacon_query_service
from app.business_economics.models import EconomicsProfitabilityResultRecord
from app.core.config import settings
from app.demo.enrichment import demo_enrichment_service
from app.demo.estimating import build_water_heater_estimate
from app.demo.models import DemoEnvironment, DemoScenario
from app.demo.service import (
    DEMO_PERMISSION_CODES,
    PRESERVED_DEMO_COMPANY_ID,
    SalesDemoService,
)
from app.inventory.models import MaterialIssue, StockMovement
from app.jobs.models import Job
from app.lia.contracts import LiaRequest
from app.lia.service import lia_service
from app.luminary.service import LuminaryService
from app.platform.branch.models import Branch
from app.platform.company.membership_models import Membership
from app.platform.company.models import Company
from app.platform.onboarding.service import OnboardingConflictError
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.catalog_sync import permission_catalog_sync_service
from app.platform.permissions.codes import (
    AccountsPayablePermission,
    AdministrationPermission,
    PaymentPermission,
)
from app.platform.permissions.models import Permission, Role, RolePermission
from app.platform.users.models import User, UserCredential


def configuration(**changes: object):
    values = {
        "environment": "test",
        "sales_demo_enabled": True,
        "qbo_production_enabled": False,
        "communications_delivery_enabled": False,
        "identity_outbox_worker_enabled": False,
        "google_ads_live_access_enabled": False,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def context(user_id):
    return SimpleNamespace(user=SimpleNamespace(id=user_id))


@pytest.mark.parametrize(
    "change",
    [
        {"environment": "production"},
        {"sales_demo_enabled": False},
        {"qbo_production_enabled": True},
        {"communications_delivery_enabled": True},
        {"identity_outbox_worker_enabled": True},
        {"google_ads_live_access_enabled": True},
    ],
)
def test_demo_provisioning_fails_closed_for_unsafe_runtime(change):
    with pytest.raises(Exception, match="Sales Demo"):
        SalesDemoService(configuration=configuration(**change))._guard()


def test_sales_demo_profile_excludes_real_money_payroll_tax_and_administration():
    forbidden = {
        AdministrationPermission.COMPANY_ADMINISTER,
        PaymentPermission.REFUND,
        PaymentPermission.DEPOSIT_MANAGE,
        PaymentPermission.RECONCILE,
        PaymentPermission.FINANCE_APPROVE,
        AccountsPayablePermission.DISBURSEMENT_RECORD,
    }
    assert DEMO_PERMISSION_CODES.isdisjoint(forbidden)
    assert not any("PAYROLL" in code or "TAX" in code for code in DEMO_PERMISSION_CODES)


@pytest.mark.asyncio
async def test_per_rep_tenant_seed_reset_isolation_and_scenarios():
    engine = create_async_engine(settings.database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    service = SalesDemoService(configuration=configuration())
    async with factory() as session:
        await permission_catalog_sync_service.synchronize(session)

    user_ids = (uuid4(), uuid4())
    async with factory() as session:
        session.add_all(
            [
                User(
                    id=user_id,
                    normalized_email=f"demo-rep-{user_id}@example.invalid",
                    first_name="Demo",
                    last_name="Representative",
                    display_name="Demo Representative",
                    status="active",
                    authorization_version=1,
                )
                for user_id in user_ids
            ]
        )
        await session.commit()

    async with factory() as session:
        first = await service.provision(session, context=context(user_ids[0]))
        await session.commit()
    assert first.counts == {
        "customers": 18,
        "locations": 21,
        "employees": 8,
        "jobs": 12,
        "estimates": 6,
        "invoices": 5,
        "price_book_items": 14,
        "inventory_items": 8,
        "accounting_periods": 3,
    }

    async with factory() as session:
        reused = await service.provision(session, context=context(user_ids[0]))
        second_rep = await service.provision(session, context=context(user_ids[1]))
        await session.commit()
    assert reused.action == "reused" and reused.company_id == first.company_id
    assert second_rep.company_id != first.company_id

    async with factory() as session:
        reset = await service.provision(
            session, context=context(user_ids[0]), reset=True
        )
        await session.commit()
    assert reset.generation == 2 and reset.company_id != first.company_id
    assert reset.counts == first.counts

    async with factory() as session:
        environment = await session.scalar(
            select(DemoEnvironment).where(DemoEnvironment.owner_user_id == user_ids[0])
        )
        old_company = await session.get(Company, first.company_id)
        scenarios = (
            await session.scalars(
                select(DemoScenario)
                .where(DemoScenario.company_id == reset.company_id)
                .order_by(DemoScenario.position)
            )
        ).all()
        role = await session.scalar(
            select(Role).where(
                Role.company_id == reset.company_id, Role.code == "SALES_DEMO"
            )
        )
        granted = set(
            (
                await session.scalars(
                    select(Permission.code)
                    .join(RolePermission, RolePermission.permission_id == Permission.id)
                    .where(RolePermission.role_id == role.id)
                )
            ).all()
        )
    assert environment.active_company_id == reset.company_id
    assert old_company.status == "inactive"
    assert [item.position for item in scenarios] == list(range(1, 9))
    assert all(item.condition and item.record_refs is not None for item in scenarios)
    scenarios_by_code = {item.code: item for item in scenarios}
    assert scenarios_by_code["water_heater_estimate"].record_refs["estimate_id"]
    assert scenarios_by_code["overdue_ar"].record_refs["invoice_id"]
    assert scenarios_by_code["margin_problem"].record_refs["job_id"]
    assert granted == DEMO_PERMISSION_CODES

    async with factory() as session:
        enriched = await demo_enrichment_service.enrich(
            session,
            company_id=reset.company_id,
            actor_id=user_ids[0],
        )
        await session.commit()
    assert enriched.company_id == reset.company_id

    async with factory() as session:
        demo_company = await session.get(Company, reset.company_id)
        demo_branch = await session.scalar(
            select(Branch).where(
                Branch.company_id == reset.company_id,
                Branch.is_primary.is_(True),
            )
        )
        estimate = await build_water_heater_estimate(
            session,
            context=SimpleNamespace(
                company=demo_company,
                active_branch=demo_branch,
                user=SimpleNamespace(id=user_ids[0]),
            ),
        )
    assert estimate is not None
    assert estimate.packages and all(
        item[1] is not None for item in estimate.packages
    )

    burst_user_id = uuid4()
    async with factory() as session:
        session.add(
            User(
                id=burst_user_id,
                normalized_email=f"demo-rep-{burst_user_id}@example.invalid",
                first_name="Burst",
                last_name="Representative",
                display_name="Burst Representative",
                status="active",
                authorization_version=1,
            )
        )
        await session.commit()

    async def concurrent_provision():
        async with factory() as session:
            result = await service.provision(session, context=context(burst_user_id))
            await session.commit()
            return result

    left, right = await asyncio.gather(concurrent_provision(), concurrent_provision())
    assert left.company_id == right.company_id
    assert {left.action, right.action} == {"created", "reused"}
    await engine.dispose()


@pytest.mark.asyncio
async def test_ten_representative_demo_tenants_are_isolated_and_seeded():
    engine = create_async_engine(settings.database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    service = SalesDemoService(configuration=configuration())
    user_ids = tuple(uuid4() for _ in range(10))
    async with factory() as session:
        await permission_catalog_sync_service.synchronize(session)
        session.add_all(
            [
                User(
                    id=user_id,
                    normalized_email=f"demo-cohort-{user_id}@example.invalid",
                    first_name="Synthetic",
                    last_name="Representative",
                    display_name="Synthetic Representative",
                    status="active",
                    authorization_version=1,
                )
                for user_id in user_ids
            ]
        )
        await session.commit()

    results = []
    for user_id in user_ids:
        async with factory() as session:
            result = await service.provision(session, context=context(user_id))
            await session.commit()
            results.append(result)

    assert len({result.company_id for result in results}) == 10
    assert all(result.counts["customers"] == 18 for result in results)
    assert all(result.counts["jobs"] == 12 for result in results)
    assert all(result.counts["invoices"] == 5 for result in results)
    await engine.dispose()


@pytest.mark.asyncio
async def test_intelligence_reads_shared_enriched_golden_workflow_records():
    engine = create_async_engine(settings.database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    service = SalesDemoService(configuration=configuration())
    actor_id = uuid4()
    async with factory() as session:
        await permission_catalog_sync_service.synchronize(session)
        session.add(
            User(
                id=actor_id,
                normalized_email="golden-intelligence@example.invalid",
                first_name="Golden",
                last_name="Reviewer",
                display_name="Golden Reviewer",
                status="active",
                authorization_version=1,
            )
        )
        await session.commit()

    async with factory() as session:
        provisioned = await service.provision(
            session, context=context(actor_id)
        )
        await session.commit()

    async with factory() as session:
        enriched = await demo_enrichment_service.enrich(
            session,
            company_id=provisioned.company_id,
            actor_id=actor_id,
        )
        await session.commit()
        assert enriched.company_id == provisioned.company_id

    async with factory() as session:
        company = await session.get(Company, provisioned.company_id)
        branch = await session.get(Branch, provisioned.branch_id)
        user = await session.get(User, actor_id)
        membership = await session.scalar(
            select(Membership).where(
                Membership.company_id == provisioned.company_id,
                Membership.user_id == actor_id,
            )
        )
        role = await session.scalar(
            select(Role).where(
                Role.company_id == provisioned.company_id,
                Role.code == "SALES_DEMO",
            )
        )
        permissions = tuple(
            (
                await session.scalars(
                    select(Permission)
                    .join(
                        RolePermission,
                        RolePermission.permission_id == Permission.id,
                    )
                    .where(RolePermission.role_id == role.id)
                )
            ).all()
        )
        context_value = AuthorizationContext(
            user,
            company,
            membership,
            (branch,),
            branch,
            (role,),
            permissions,
            1,
            1,
        )
        scenarios = (
            await session.scalars(
                select(DemoScenario)
                .where(DemoScenario.company_id == provisioned.company_id)
                .order_by(DemoScenario.position)
            )
        ).all()
        completed = None
        for candidate in scenarios:
            candidate_job_id = candidate.record_refs.get("job_id")
            if candidate_job_id is None:
                continue
            candidate_job = await session.get(Job, candidate_job_id)
            if candidate_job is not None and candidate_job.status == "completed":
                completed = (candidate, candidate_job)
                break
        assert completed is not None
        scenario, job = completed
        economics = await session.scalar(
            select(EconomicsProfitabilityResultRecord).where(
                EconomicsProfitabilityResultRecord.company_id
                == provisioned.company_id,
                EconomicsProfitabilityResultRecord.subject_id == job.id,
                EconomicsProfitabilityResultRecord.lifecycle == "admitted",
            )
        )
        assert economics is not None
        assert scenario.record_refs["job_id"] == str(job.id)
        assert all(
            any(item.get("record_id") == str(job.id) for item in component["evidence"])
            for name, component in economics.components.items()
            if name in {"revenue", "labor", "materials", "gross_profit"}
        )
        margin_operation = None
        for operation in (
            await session.scalars(
                select(AccountingOperation).where(
                    AccountingOperation.company_id == provisioned.company_id,
                    AccountingOperation.kind == "job_cost",
                )
            )
        ).all():
            if operation.payload.get("job_id") == str(job.id):
                margin_operation = operation
                break
        assert margin_operation is not None
        inventory_operation = None
        for operation in (
            await session.scalars(
                select(AccountingOperation).where(
                    AccountingOperation.company_id == provisioned.company_id,
                    AccountingOperation.kind == "inventory_usage",
                )
            )
        ).all():
            if operation.payload.get("job_id") == str(job.id):
                inventory_operation = operation
                break
        assert inventory_operation is not None
        assert (
            inventory_operation.payload["golden_workflow_id"]
            == scenario.record_refs["golden_workflow_id"]
        )
        material_issue = await session.scalar(
            select(MaterialIssue).where(
                MaterialIssue.company_id == provisioned.company_id,
                MaterialIssue.external_reference_id == job.id,
                MaterialIssue.issue_type == "issue",
            )
        )
        assert material_issue is not None
        issue_movement = await session.get(StockMovement, material_issue.movement_id)
        assert issue_movement is not None
        assert issue_movement.unit_cost == Decimal("120.00")
        assert issue_movement.currency == "USD"
        assert issue_movement.valuation_method == "synthetic_standard_cost"
        assert inventory_operation.payload["material_issue_id"] == str(material_issue.id)
        assert inventory_operation.payload["stock_movement_id"] == str(issue_movement.id)

        beacon = await beacon_query_service.get_operational_attention_queue(
            session, context=context_value
        )
        luminary = await LuminaryService().owner_economics_readonly(
            session,
            context=context_value,
            period_start=economics.period_start,
            period_end=economics.period_end,
        )
        estimate = await lia_service.ask(
            session,
            context=context_value,
            request=LiaRequest(
                question="Build a Good / Better / Best estimate for a water heater."
            ),
        )

    assert beacon.company_id == provisioned.company_id
    assert luminary["company_id"] == str(provisioned.company_id)
    assert any(
        item.get("job_id") == str(job.id)
        for item in luminary["job_economics"]
    )
    golden_luminary_job = next(
        item for item in luminary["job_economics"] if item.get("job_id") == str(job.id)
    )
    assert golden_luminary_job["material_usage_count"] == 1
    assert golden_luminary_job["actual_material_cost_minor"] == 12000
    assert estimate.company_id == provisioned.company_id
    assert estimate.classification == "DERIVED"
    assert {item.domain for item in estimate.evidence} >= {
        "price_book",
        "business-economics",
    }
    await engine.dispose()


@pytest.mark.asyncio
async def test_preserved_demo_restoration_keeps_credential_and_refuses_real_access():
    engine = create_async_engine(settings.database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    service = SalesDemoService(configuration=configuration())
    owner_id = uuid4()
    password_hash = "$argon2id$synthetic-preserved-hash"
    async with factory() as session:
        await permission_catalog_sync_service.synchronize(session)
        session.add(
            User(
                id=owner_id,
                normalized_email=f"preserved-demo-{owner_id}@example.invalid",
                first_name="Demo",
                last_name="Representative",
                display_name="Demo Representative",
                status="active",
                authorization_version=1,
            )
        )
        session.add(
            UserCredential(
                user_id=owner_id,
                password_hash=password_hash,
                credential_version=7,
            )
        )
        await session.commit()

    async with factory() as session:
        restored = await service.restore_preserved_company(
            session, context=context(owner_id)
        )
        await session.commit()
    assert restored.action == "restored"
    assert restored.company_id == PRESERVED_DEMO_COMPANY_ID

    async with factory() as session:
        credential = await session.scalar(
            select(UserCredential).where(UserCredential.user_id == owner_id)
        )
        memberships = (
            await session.scalars(
                select(Membership).where(Membership.user_id == owner_id)
            )
        ).all()
        replay = await service.restore_preserved_company(
            session, context=context(owner_id)
        )
        await session.commit()
    assert credential.password_hash == password_hash
    assert credential.credential_version == 7
    assert replay.action == "reused"
    assert [(row.company_id, row.status) for row in memberships] == [
        (PRESERVED_DEMO_COMPANY_ID, "active")
    ]

    real_company_id, real_branch_id = uuid4(), uuid4()
    async with factory() as session:
        session.add(
            Company(
                id=real_company_id,
                name="Real Company Boundary",
                code=f"REAL_{real_company_id.hex[:8].upper()}",
                status="active",
                timezone="America/New_York",
            )
        )
        session.add(
            Branch(
                id=real_branch_id,
                company_id=real_company_id,
                name="Real Branch",
                code="REAL",
                status="active",
                timezone="America/New_York",
                is_primary=True,
            )
        )
        await session.flush()
        session.add(
            Membership(
                user_id=owner_id,
                company_id=real_company_id,
                status="active",
                default_branch_id=real_branch_id,
                has_all_branch_access=True,
            )
        )
        await session.commit()

    async with factory() as session:
        with pytest.raises(OnboardingConflictError, match="non-Demo company access"):
            await service.restore_preserved_company(session, context=context(owner_id))
        await session.rollback()
    await engine.dispose()
