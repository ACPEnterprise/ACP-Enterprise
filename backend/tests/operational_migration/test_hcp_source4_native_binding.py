from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from app.core.config import settings
from app.customer_migration.models import CustomerSourceIdentity
from app.customers.models import Customer
from app.operational_migration.hcp_current_overlay import (
    OverlayAssertion,
    OverlayKey,
    OverlayRecord,
)
from app.operational_migration.hcp_current_overlay_lineage import (
    CurrentOverlayLineageBootstrap,
)
from app.operational_migration.hcp_source4_native_binding import (
    BindingDisposition,
    HcpSource4NativeBindingBootstrap,
    NativeBindingCandidate,
)
from app.operational_migration.models import HcpSource4NativeBindingEvidence
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.tests.operational_migration.test_hcp_current_overlay_lineage import (
    _bootstrap,
    _manifest,
    _scope,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("domain", "native_field"),
    [
        ("service_location", "service_location_id"),
        ("job", "job_id"),
        ("appointment", "appointment_id"),
    ],
)
async def test_existing_source4_binding_requires_matching_parent_graph(
    domain: str, native_field: str
) -> None:
    native_id = uuid4()
    source4 = SimpleNamespace(id=uuid4(), **{native_field: native_id})
    service = HcpSource4NativeBindingBootstrap(
        company_id=uuid4(),
        branch_id=uuid4(),
        master_run_id=uuid4(),
        customer_run_id=uuid4(),
        operational_run_id=uuid4(),
        package_digest="a" * 64,
    )
    service._identity = AsyncMock(side_effect=(source4, None))  # type: ignore[method-assign]
    service._native_exists = AsyncMock(return_value=True)  # type: ignore[method-assign]
    service._graph_matches = AsyncMock(return_value=False)  # type: ignore[method-assign]
    record = OverlayRecord(
        domain,
        f"source-{domain}",
        OverlayAssertion.UPDATE,
        "d" * 64,
        "2026-09-12T17:00:00+00:00",
        {},
        prior_source_digest="c" * 64,
    )

    candidate = await service._classify(SimpleNamespace(), record)  # type: ignore[arg-type]

    assert candidate.disposition is BindingDisposition.PARENT_GRAPH_MISMATCH
    assert candidate.native_id == native_id
    service._graph_matches.assert_awaited_once_with(  # type: ignore[attr-defined]
        ANY, domain, source4
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("domain", "native_field", "parent_fields"),
    [
        ("service_location", "service_location_id", ("customer_id",)),
        ("job", "job_id", ("customer_id", "service_location_id")),
        (
            "appointment",
            "appointment_id",
            ("job_id", "customer_id", "service_location_id"),
        ),
    ],
)
async def test_source4_parent_graph_compares_every_native_parent(
    domain: str, native_field: str, parent_fields: tuple[str, ...]
) -> None:
    native_id = uuid4()
    expected_parents = {field: uuid4() for field in parent_fields}
    native = SimpleNamespace(**expected_parents)
    identity = SimpleNamespace(**{native_field: native_id}, **expected_parents)
    service = HcpSource4NativeBindingBootstrap(
        company_id=uuid4(),
        branch_id=uuid4(),
        master_run_id=uuid4(),
        customer_run_id=uuid4(),
        operational_run_id=uuid4(),
        package_digest="a" * 64,
    )
    session = SimpleNamespace(get=AsyncMock(return_value=native))

    assert await service._graph_matches(session, domain, identity)  # type: ignore[arg-type]
    setattr(identity, parent_fields[0], uuid4())
    assert not await service._graph_matches(session, domain, identity)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_packet_parent_mapping_overrides_consistently_wrong_stored_graph() -> (
    None
):
    native_customer_a = uuid4()
    native_customer_b = uuid4()
    location_id = uuid4()
    parent_identity = SimpleNamespace(customer_id=native_customer_a)
    wrong_location = SimpleNamespace(customer_id=native_customer_b)
    service = HcpSource4NativeBindingBootstrap(
        company_id=uuid4(),
        branch_id=uuid4(),
        master_run_id=uuid4(),
        customer_run_id=uuid4(),
        operational_run_id=uuid4(),
        package_digest="a" * 64,
    )
    service._identity = AsyncMock(side_effect=(parent_identity, None))  # type: ignore[method-assign]
    service._native_exists = AsyncMock(return_value=True)  # type: ignore[method-assign]
    session = SimpleNamespace(get=AsyncMock(return_value=wrong_location))
    record = OverlayRecord(
        "service_location",
        "location-1",
        OverlayAssertion.UPDATE,
        "d" * 64,
        "2026-09-12T17:00:00+00:00",
        {},
        prior_source_digest="c" * 64,
        parent_keys=(OverlayKey("customer", "customer-a"),),
    )

    assert (
        await service._packet_parent_native_ids(  # type: ignore[arg-type]
            session, record, location_id
        )
        is None
    )


@pytest.mark.asyncio
async def test_appointment_packet_job_parent_binds_transitive_native_graph() -> None:
    job_id, appointment_id = uuid4(), uuid4()
    customer_id, location_id = uuid4(), uuid4()
    job_identity = SimpleNamespace(job_id=job_id)
    job = SimpleNamespace(
        id=job_id,
        customer_id=customer_id,
        service_location_id=location_id,
    )
    appointment = SimpleNamespace(
        job_id=job_id,
        customer_id=customer_id,
        service_location_id=location_id,
    )
    service = HcpSource4NativeBindingBootstrap(
        company_id=uuid4(),
        branch_id=uuid4(),
        master_run_id=uuid4(),
        customer_run_id=uuid4(),
        operational_run_id=uuid4(),
        package_digest="a" * 64,
    )
    service._identity = AsyncMock(side_effect=(job_identity, None))  # type: ignore[method-assign]
    service._native_exists = AsyncMock(return_value=True)  # type: ignore[method-assign]
    session = SimpleNamespace(get=AsyncMock(side_effect=(appointment, job)))
    record = OverlayRecord(
        "appointment",
        "appointment-1",
        OverlayAssertion.UPDATE,
        "d" * 64,
        "2026-09-12T17:00:00+00:00",
        {},
        prior_source_digest="c" * 64,
        parent_keys=(OverlayKey("job", "job-1"),),
    )

    assert await service._packet_parent_native_ids(  # type: ignore[arg-type]
        session, record, appointment_id
    ) == (("job", job_id),)

    service._identity = AsyncMock(side_effect=(job_identity, None))  # type: ignore[method-assign]
    conflicting = SimpleNamespace(
        job_id=job_id,
        customer_id=uuid4(),
        service_location_id=location_id,
    )
    session.get = AsyncMock(side_effect=(conflicting, job))
    assert (
        await service._packet_parent_native_ids(  # type: ignore[arg-type]
            session, record, appointment_id
        )
        is None
    )


@pytest_asyncio.fixture
async def binding_database() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine: AsyncEngine = create_async_engine(settings.database_url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def _lineage_and_legacy(factory: async_sessionmaker[AsyncSession]):
    company, branch, user = await _scope(factory)
    lineage: CurrentOverlayLineageBootstrap = _bootstrap(
        company, branch, user, _manifest(company, branch)
    )
    source_id = f"cus_{uuid4().hex}"
    record = OverlayRecord(
        "customer",
        source_id,
        OverlayAssertion.UPDATE,
        "d" * 64,
        "2026-09-12T17:00:00+00:00",
        {},
        prior_source_digest="c" * 64,
    )
    async with factory() as session, session.begin():
        await lineage.establish(session)
        assert lineage.customer_run is not None
        customer = Customer(
            company_id=company.id,
            customer_number=f"CUS-{uuid4().int % 900000 + 100000}",
            status="active",
            customer_type="residential",
            display_name="Exact Legacy Successor",
            normalized_name="exact legacy successor",
            preferred_contact_method="phone",
        )
        session.add(customer)
        await session.flush()
        legacy = CustomerSourceIdentity(
            company_id=company.id,
            branch_id=branch.id,
            customer_id=customer.id,
            source_system="housecall_pro",
            source_customer_id=source_id,
            first_run_id=lineage.customer_run.id,
        )
        session.add(legacy)
        await session.flush()
    assert lineage.customer_run is not None and lineage.operational_run is not None
    service = HcpSource4NativeBindingBootstrap(
        company_id=company.id,
        branch_id=branch.id,
        master_run_id=lineage.binding.master_run_id,
        customer_run_id=lineage.customer_run.id,
        operational_run_id=lineage.operational_run.id,
        package_digest=lineage.binding.base_source4_digest,
    )
    return company, branch, lineage, customer, legacy, record, service


@pytest.mark.asyncio
async def test_provable_binding_and_exact_replay(
    binding_database: async_sessionmaker[AsyncSession],
) -> None:
    company, _, _, customer, legacy, record, service = await _lineage_and_legacy(
        binding_database
    )
    async with binding_database() as session, session.begin():
        inventory = await service.inventory(session, (record,))
        assert inventory == {
            "customer": {BindingDisposition.PROVABLE_NATIVE_SUCCESSOR_BINDING: 1}
        }
        await service.bind_for_update(session, record)
    async with binding_database() as session:
        identity = await session.scalar(
            select(CustomerSourceIdentity).where(
                CustomerSourceIdentity.company_id == company.id,
                CustomerSourceIdentity.source_system == "housecall_pro_source4",
                CustomerSourceIdentity.source_customer_id == record.source_id,
            )
        )
        assert identity is not None and identity.customer_id == customer.id
        evidence = await session.scalar(
            select(HcpSource4NativeBindingEvidence).where(
                HcpSource4NativeBindingEvidence.source4_source_id == record.source_id
            )
        )
        assert evidence is not None and evidence.legacy_source_identity_id == legacy.id
        identities = (
            await session.scalars(
                select(CustomerSourceIdentity).where(
                    CustomerSourceIdentity.company_id == company.id,
                    CustomerSourceIdentity.customer_id == customer.id,
                    CustomerSourceIdentity.source_customer_id == record.source_id,
                )
            )
        ).all()
        assert {item.source_system for item in identities} == {
            "housecall_pro",
            "housecall_pro_source4",
        }
        assert len({item.id for item in identities}) == 2
    replay = HcpSource4NativeBindingBootstrap(
        company_id=service.company_id,
        branch_id=service.branch_id,
        master_run_id=service.master_run_id,
        customer_run_id=service.customer_run_id,
        operational_run_id=service.operational_run_id,
        package_digest=service.package_digest,
    )
    async with binding_database() as session, session.begin():
        assert await replay.inventory(session, (record,)) == {
            "customer": {BindingDisposition.BINDING_ALREADY_PRESENT: 1}
        }
    async with binding_database() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(CustomerSourceIdentity)
                .where(
                    CustomerSourceIdentity.company_id == company.id,
                    CustomerSourceIdentity.source_system == "housecall_pro_source4",
                    CustomerSourceIdentity.source_customer_id == record.source_id,
                )
            )
            == 1
        )


@pytest.mark.asyncio
async def test_missing_and_conflicting_successors_fail_closed(
    binding_database: async_sessionmaker[AsyncSession],
) -> None:
    company, branch, lineage, _, _, record, service = await _lineage_and_legacy(
        binding_database
    )
    missing = OverlayRecord(
        "customer",
        f"cus_{uuid4().hex}",
        OverlayAssertion.UPDATE,
        "d" * 64,
        record.acquired_at,
        {},
        prior_source_digest="c" * 64,
    )
    async with binding_database() as session:
        with pytest.raises(ValueError, match="NATIVE_SUCCESSOR_MISSING"):
            await service.inventory(session, (missing,))
    assert lineage.customer_run is not None
    async with binding_database() as session, session.begin():
        other = Customer(
            company_id=company.id,
            customer_number=f"CUS-{uuid4().int % 900000 + 100000}",
            status="active",
            customer_type="residential",
            display_name="Conflict",
            normalized_name="conflict",
            preferred_contact_method="phone",
        )
        session.add(other)
        await session.flush()
        session.add(
            CustomerSourceIdentity(
                company_id=company.id,
                branch_id=branch.id,
                customer_id=other.id,
                source_system="housecall_pro_source4",
                source_customer_id=record.source_id,
                first_run_id=lineage.customer_run.id,
            )
        )
    conflict = HcpSource4NativeBindingBootstrap(
        company_id=service.company_id,
        branch_id=service.branch_id,
        master_run_id=service.master_run_id,
        customer_run_id=service.customer_run_id,
        operational_run_id=service.operational_run_id,
        package_digest=service.package_digest,
    )
    async with binding_database() as session:
        with pytest.raises(ValueError, match="CONFLICTING_SOURCE4_BINDING"):
            await conflict.inventory(session, (record,))


@pytest.mark.asyncio
async def test_binding_rolls_back_with_downstream_failure(
    binding_database: async_sessionmaker[AsyncSession],
) -> None:
    company, _, _, _, _, record, service = await _lineage_and_legacy(binding_database)
    with pytest.raises(RuntimeError, match="downstream"):
        async with binding_database() as session, session.begin():
            await service.inventory(session, (record,))
            await service.bind_for_update(session, record)
            raise RuntimeError("downstream overlay failure")
    async with binding_database() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(CustomerSourceIdentity)
                .where(
                    CustomerSourceIdentity.company_id == company.id,
                    CustomerSourceIdentity.source_system == "housecall_pro_source4",
                    CustomerSourceIdentity.source_customer_id == record.source_id,
                )
            )
            == 0
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(HcpSource4NativeBindingEvidence)
                .where(
                    HcpSource4NativeBindingEvidence.source4_source_id
                    == record.source_id
                )
            )
            == 0
        )


@pytest.mark.asyncio
async def test_read_only_inventory_classifies_all_updates_without_short_circuit() -> (
    None
):
    service = HcpSource4NativeBindingBootstrap(
        company_id=uuid4(),
        branch_id=uuid4(),
        master_run_id=uuid4(),
        customer_run_id=uuid4(),
        operational_run_id=uuid4(),
        package_digest="a" * 64,
    )
    first = OverlayRecord(
        "customer",
        "cus_missing",
        OverlayAssertion.UPDATE,
        "b" * 64,
        "2026-09-12T17:00:00+00:00",
        {},
        prior_source_digest="c" * 64,
    )
    second = OverlayRecord(
        "job",
        "job_conflict",
        OverlayAssertion.UPDATE,
        "d" * 64,
        first.acquired_at,
        {},
        prior_source_digest="e" * 64,
    )

    async def classify(_session, record):  # type: ignore[no-untyped-def]
        disposition = (
            BindingDisposition.NATIVE_SUCCESSOR_MISSING
            if record is first
            else BindingDisposition.CONFLICTING_SOURCE4_BINDING
        )
        return NativeBindingCandidate(
            record.key,
            disposition,
            None,
            None,
            record.prior_source_digest,
            "fixture",
        )

    service._classify = classify  # type: ignore[method-assign]
    result = await service.classify_inventory(object(), (first, second))  # type: ignore[arg-type]

    assert [item.disposition for item in result] == [
        BindingDisposition.NATIVE_SUCCESSOR_MISSING,
        BindingDisposition.CONFLICTING_SOURCE4_BINDING,
    ]


@pytest.mark.asyncio
async def test_location_inventory_inherits_company_and_checks_exact_customer_parent() -> None:
    from app.customers.models import ServiceLocation

    company, branch, customer, location = (uuid4() for _ in range(4))
    service = HcpSource4NativeBindingBootstrap(
        company_id=company, branch_id=branch, master_run_id=uuid4(),
        customer_run_id=uuid4(), operational_run_id=uuid4(), package_digest="a" * 64,
    )
    parent = SimpleNamespace(id=uuid4(), customer_id=customer, branch_id=branch)
    identity = SimpleNamespace(
        id=uuid4(), service_location_id=location, customer_id=customer, branch_id=branch,
    )
    owner = SimpleNamespace(company_id=company, id=customer)
    rows = {
        (Customer, customer): owner,
        (ServiceLocation, location): SimpleNamespace(id=location, customer_id=customer),
    }
    session = SimpleNamespace(get=AsyncMock(side_effect=lambda model, key: rows.get((model, key))))
    service._identity = AsyncMock(side_effect=lambda _, key, source: (  # type: ignore[method-assign]
        (parent if key.domain == "customer" else identity)
        if source == "housecall_pro_source4" else None
    ))
    record = OverlayRecord(
        "service_location", "location", OverlayAssertion.UPDATE, "a" * 64,
        "2026-09-12T17:00:00+00:00", {}, prior_source_digest="b" * 64,
        parent_keys=(OverlayKey("customer", "parent"),),
    )
    assert not hasattr(ServiceLocation, "company_id") and not hasattr(ServiceLocation, "branch_id")
    candidate, = await service.classify_inventory(session, (record,))  # type: ignore[arg-type]
    assert candidate.disposition is BindingDisposition.BINDING_ALREADY_PRESENT
    assert candidate.parent_native_ids == (("customer", customer),)
    await service.inventory(session, (record,))  # type: ignore[arg-type]
    owner.company_id = uuid4()
    with pytest.raises(ValueError, match="changed after inventory"):
        await service.bind_for_update(session, record)  # type: ignore[arg-type]
    del rows[Customer, customer]
    assert not await service._native_exists(session, "service_location", location)  # type: ignore[arg-type]


@pytest.mark.asyncio
@pytest.mark.parametrize("domain", ["customer", "service_location", "job"])
async def test_supporting_parent_never_reuses_foreign_branch(domain: str) -> None:
    service = HcpSource4NativeBindingBootstrap(
        company_id=uuid4(), branch_id=uuid4(), master_run_id=uuid4(),
        customer_run_id=uuid4(), operational_run_id=uuid4(), package_digest="a" * 64,
    )
    service._target_identity = AsyncMock(  # type: ignore[method-assign]
        return_value=SimpleNamespace(branch_id=uuid4())
    )
    with pytest.raises(ValueError, match="scope or parent graph"):
        await service._supporting_identity(
            SimpleNamespace(), domain, "housecall_pro", uuid4(),  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_duplicate_inventory_revokes_previous_eligibility_before_binding() -> None:
    service = HcpSource4NativeBindingBootstrap(
        company_id=uuid4(), branch_id=uuid4(), master_run_id=uuid4(),
        customer_run_id=uuid4(), operational_run_id=uuid4(), package_digest="a" * 64,
    )
    target = uuid4()
    records = tuple(
        OverlayRecord("customer", key, OverlayAssertion.UPDATE, "a" * 64, "2026-09-12T17:00:00+00:00", {})
        for key in ("cust-1", "cust-2")
    )
    session = AsyncMock(spec=AsyncSession)
    service._classify = AsyncMock(side_effect=lambda _, record: NativeBindingCandidate(  # type: ignore[method-assign]
        record.key, BindingDisposition.BINDING_ALREADY_PRESENT, target, None, "a" * 64, "fixture"
    ))
    await service.inventory(session, records[:1])
    for collision in (records, (records[0], records[0])):
        with pytest.raises(ValueError, match="native target|duplicate overlay"):
            await service.inventory(session, collision)
        with pytest.raises(ValueError, match="not included"):
            await service.bind_for_update(session, records[0])
    session.add.assert_not_called()
