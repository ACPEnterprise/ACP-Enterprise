from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from app.operational_migration import product_router

COMPANY_ID = UUID("00000000-0000-0000-0000-000000000001")
SOURCE_BRANCH_ID = UUID("00000000-0000-0000-0000-000000000002")
OTHER_BRANCH_ID = UUID("00000000-0000-0000-0000-000000000003")


def _history_context(
    *,
    authorized: tuple[UUID, ...],
    active: UUID | None,
) -> SimpleNamespace:
    return SimpleNamespace(
        company=SimpleNamespace(id=COMPANY_ID),
        authorized_branch_ids=frozenset(authorized),
        active_branch=SimpleNamespace(id=active) if active is not None else None,
    )


def _history_root(path: Path) -> Path:
    path.mkdir()
    (path / "current-source-manifest.json").write_text(
        json.dumps(
            {
                "company_id": str(COMPANY_ID),
                "branch_id": str(SOURCE_BRANCH_ID),
            }
        )
    )
    return path


class ConnectedRuntime:
    def connection_state(self) -> str:
        return "connected"


@pytest.mark.asyncio
async def test_authorized_company_wide_review_succeeds_without_active_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        product_router,
        "get_sandbox_oauth_runtime",
        lambda: ConnectedRuntime(),
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=UUID("00000000-0000-0000-0000-000000000001")),
        active_branch=None,
    )
    response = await product_router.migration_readiness_review(context)  # type: ignore[arg-type]
    payload = json.loads(response.body)
    assert response.status_code == 200
    assert payload["scope"] == "company"
    assert payload["branch_id"] is None
    assert payload["sources"][1]["connection_state"] == "active_verified"
    assert all(item["delta"] == 0 for item in payload["counts"])
    assert response.headers["cache-control"] == "private, no-store"


@pytest.mark.asyncio
async def test_explicit_authorized_branch_remains_scoped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        product_router,
        "get_sandbox_oauth_runtime",
        lambda: ConnectedRuntime(),
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=UUID("00000000-0000-0000-0000-000000000001")),
        active_branch=SimpleNamespace(id=UUID("00000000-0000-0000-0000-000000000002")),
    )
    response = await product_router.migration_readiness_review(context)  # type: ignore[arg-type]
    payload = json.loads(response.body)
    assert response.status_code == 200
    assert payload["scope"] == "branch"
    assert payload["branch_id"] == "00000000-0000-0000-0000-000000000002"


def test_historical_source_scope_selects_only_exact_authorized_branch(
    tmp_path: Path,
) -> None:
    root = _history_root(tmp_path / "source")
    context = _history_context(
        authorized=(SOURCE_BRANCH_ID, OTHER_BRANCH_ID),
        active=SOURCE_BRANCH_ID,
    )
    assert product_router._history_source_branch(root, context) == SOURCE_BRANCH_ID

    for denied in (
        _history_context(authorized=(), active=None),
        _history_context(authorized=(OTHER_BRANCH_ID,), active=OTHER_BRANCH_ID),
        _history_context(
            authorized=(SOURCE_BRANCH_ID, OTHER_BRANCH_ID),
            active=OTHER_BRANCH_ID,
        ),
    ):
        with pytest.raises(PermissionError):
            product_router._history_source_branch(root, denied)


@pytest.mark.asyncio
async def test_all_historical_source_endpoints_deny_wrong_active_branch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _history_root(tmp_path / "source")
    custody = tmp_path / "custody"
    custody.mkdir()
    monkeypatch.setattr(product_router.settings, "hcp_source4_evidence_root", str(root))
    monkeypatch.setattr(
        product_router.settings,
        "hcp_historical_attachment_root",
        str(custody),
    )
    denied = _history_context(
        authorized=(SOURCE_BRANCH_ID, OTHER_BRANCH_ID),
        active=OTHER_BRANCH_ID,
    )
    customer_id = UUID("00000000-0000-0000-0000-000000000004")

    responses = (
        await product_router.hcp_estimate_history(denied, denied, SimpleNamespace(), customer_id=customer_id),
        await product_router.hcp_estimate_search(
            denied, denied, product_router.ImportedEstimateLookup(term="permit"), SimpleNamespace()
        ),
        await product_router.hcp_service_history(denied, denied, SimpleNamespace(), customer_id=customer_id),
        await product_router.hcp_file_search(denied, denied, SimpleNamespace(), filename="permit"),
        await product_router.hcp_customer_source_history(
            customer_id,
            denied,  # type: ignore[arg-type]
            denied,  # type: ignore[arg-type]
            denied,  # type: ignore[arg-type]
            denied,  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
        ),
        await product_router.hcp_historical_customer_search(
            denied,  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
        ),
        await product_router.hcp_customer_history_by_source(
            "source-customer",
            denied,  # type: ignore[arg-type]
            denied,  # type: ignore[arg-type]
            denied,  # type: ignore[arg-type]
            denied,  # type: ignore[arg-type]
        ),
        await product_router.hcp_source_history_attachment(
            "attachment-1",
            denied,  # type: ignore[arg-type]
        ),
    )
    assert [response.status_code for response in responses] == [403] * 8


@pytest.mark.asyncio
async def test_native_history_binding_outcomes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy import create_engine

    from backend.tests.operational_migration.test_hcp_customer_source_history import (
        _seal_collection_pages,
        _source,
    )

    root = _source(tmp_path / "source")
    page = root / "raw/customers/page-0001.json"
    rows = json.loads(page.read_bytes())
    rows["customers"][0]["addresses"] = [{"street": "New address"}]
    page.write_text(json.dumps(rows))
    _seal_collection_pages(root)
    manifest = root / "acquisition-package-manifest.json"
    package = json.loads(manifest.read_bytes())
    package.update(company_id=str(COMPANY_ID), branch_id=str(SOURCE_BRANCH_ID))
    manifest.write_text(json.dumps(package))
    monkeypatch.setattr(product_router.settings, "hcp_source4_evidence_root", str(root))
    monkeypatch.setattr(product_router.settings, "hcp_historical_attachment_root", None)
    context = _history_context(authorized=(SOURCE_BRANCH_ID,), active=SOURCE_BRANCH_ID)
    engine = create_engine("sqlite://")
    with engine.begin() as db:
        db.exec_driver_sql("CREATE TABLE customers (id TEXT, company_id TEXT, archived_at TEXT)")
        db.exec_driver_sql(
            "CREATE TABLE customer_source_identities (customer_id TEXT, company_id TEXT, "
            "branch_id TEXT, source_system TEXT, source_customer_id TEXT)"
        )
        fresh, prior, active, archived, foreign = (UUID(int=i) for i in range(11, 16))
        for customer in (fresh, prior, active, archived, foreign):
            db.exec_driver_sql(
                "INSERT INTO customers VALUES (?, ?, ?)",
                (customer.hex, (OTHER_BRANCH_ID if customer == foreign else COMPANY_ID).hex,
                 "2026-01-01" if customer == archived else None),
            )
        for customer, system in [(prior, "housecall_pro"), (active, "housecall_pro_source4")]:
            db.exec_driver_sql(
                "INSERT INTO customer_source_identities VALUES (?, ?, ?, ?, ?)",
                (customer.hex, COMPANY_ID.hex, SOURCE_BRANCH_ID.hex, system, "customer-1"),
            )

        class Session:
            async def execute(self, statement):
                return db.execute(statement)

            async def scalar(self, statement):
                return db.scalar(statement)

            async def scalars(self, statement):
                return db.scalars(statement)

        async def read(customer):
            return await product_router.hcp_customer_source_history(
                customer, context, context, context, context, Session()
            )

        response = await read(fresh)
        assert response.status_code == 200
        assert json.loads(response.body) == {
            "contract": "hcp-customer-history-unlinked/v1",
            "native_customer_id": str(fresh),
            "mutation_authority": "none",
        }
        assert response.headers["Cache-Control"] == "private, no-store"
        for customer in (prior, archived, foreign, UUID(int=100)):
            assert (await read(customer)).status_code == 409

        for customer in (prior, archived, foreign, UUID(int=100)):
            denied = await product_router.hcp_service_history(context, context, Session(), customer_id=customer)
            assert denied.status_code == 409
        unlinked = await product_router.hcp_service_history(context, context, Session(), customer_id=fresh)
        assert unlinked.body == response.body

        for can_read_jobs in (False, True):
            context.has_permission = lambda code, allowed=can_read_jobs: (
                allowed and code == "COMPANY_JOB_READ"
            )
            search = await product_router.hcp_historical_customer_search(
                context, Session(), query="123 Main",
            )
            assert search.status_code == 200
            directory = json.loads(search.body)
            filtered = await product_router.hcp_historical_customer_search(
                context, Session(), query="customer-1", location_query="123 Main",
            )
            narrowed = json.loads(filtered.body)
            assert narrowed["items"] == directory["items"]
            assert narrowed["match_count"] == int(can_read_jobs)
            assert not narrowed["limited"]
            if not can_read_jobs:
                assert directory["items"] == [] and directory["match_count"] == 0
                assert not directory["limited"]
                public = await product_router.hcp_historical_customer_search(
                    context, Session(), query="New address",
                )
                (visible,) = json.loads(public.body)["items"]
                assert visible["native_customer_id"] == str(active)
                assert "123 Main" not in public.body.decode()
                continue
            item, = directory["items"]
            assert item["native_customer_id"] == str(active)
            assert item["source_customer_id"] == "customer-1"
            assert ("matching_locations" in item) == can_read_jobs

        response = await read(active)
        assert response.status_code == 200
        linked = json.loads(response.body)
        assert linked.pop("native_customer_id") == str(active)
        assert linked["source_customer_id"] == "customer-1"
        assert linked["source_manifest_sha256"] == directory["source_manifest_sha256"]
        assert linked["jobs"][0]["source_id"] == "job-1"
        direct = await product_router.hcp_customer_history_by_source(
            "customer-1", context, context, context, context,
        )
        assert json.loads(direct.body) == linked
        assert item["native_link_status"] == "linked"
        db.exec_driver_sql(
            "INSERT INTO customer_source_identities VALUES (?, ?, ?, ?, ?)",
            (fresh.hex, COMPANY_ID.hex, SOURCE_BRANCH_ID.hex, "housecall_pro_source4", "customer-1"),
        )
        search = await product_router.hcp_historical_customer_search(context, Session(), query="123 Main")
        (conflict,) = json.loads(search.body)["items"]
        assert conflict["native_customer_id"] is None and conflict["native_link_status"] == "ambiguous"
        assert (await read(active)).status_code == 409
        assert (await read(fresh)).status_code == 409
        db.exec_driver_sql("DELETE FROM customer_source_identities WHERE customer_id=?", (fresh.hex,))
        db.exec_driver_sql(
            "INSERT INTO customer_source_identities VALUES (?, ?, ?, ?, ?)",
            (active.hex, COMPANY_ID.hex, SOURCE_BRANCH_ID.hex, "housecall_pro_source4", "off-page"),
        )
        result = await product_router.hcp_historical_customer_search(context, Session(), query="123 Main")
        (conflict,) = json.loads(result.body)["items"]
        assert conflict["native_customer_id"] is None and conflict["native_link_status"] == "ambiguous"
        assert (await read(active)).status_code == 409
        db.exec_driver_sql("DELETE FROM customer_source_identities WHERE source_customer_id='off-page'")
        monkeypatch.setattr(
            product_router, "project_customer_source_history",
            lambda root, **kwargs: {"source_customer_id": "wrong"},
        )
        response = await read(active)
        assert response.status_code == 503
        assert b"wrong" not in response.body
    engine.dispose()
