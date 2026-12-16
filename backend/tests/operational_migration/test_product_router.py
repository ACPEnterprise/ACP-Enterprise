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
    assert [response.status_code for response in responses] == [403, 403, 403, 403]
