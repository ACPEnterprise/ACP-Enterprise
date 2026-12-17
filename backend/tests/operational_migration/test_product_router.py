from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import UUID

import pytest
from app.operational_migration import product_router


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


@pytest.mark.asyncio
async def test_financial_reconciliation_returns_read_only_cross_source_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        product_router.settings,
        "hcp_source4_evidence_root",
        "/protected/hcp",
    )
    monkeypatch.setattr(
        product_router.settings,
        "qbo_manual_archive_root",
        "/protected/qbo",
    )
    monkeypatch.setattr(
        product_router.settings,
        "hcp_source4_provider_company_id",
        UUID("f8b460b4-e08c-4437-abc0-f8fd17ad8966"),
    )
    monkeypatch.setattr(
        product_router.settings,
        "qbo_production_acp_company_id",
        UUID("3ddf07ce-0f44-4b67-a40f-fb0ec41bb7cd"),
    )

    def fake_build_reconciliation(**kwargs: object) -> dict[str, object]:
        assert kwargs["expected_company_id"] == "f8b460b4-e08c-4437-abc0-f8fd17ad8966"
        return {
            "contract": "all-county-hcp-qbo-financial-reconciliation/v1",
            "state": "PASS_WITH_DISCLOSED_EXCEPTIONS",
            "external_mutations": 0,
            "mutation_authority": "none",
        }

    monkeypatch.setattr(
        product_router,
        "build_reconciliation",
        fake_build_reconciliation,
    )
    context = SimpleNamespace(
        company=SimpleNamespace(id=UUID("3ddf07ce-0f44-4b67-a40f-fb0ec41bb7cd"))
    )

    response = await product_router.hcp_qbo_financial_reconciliation(context)  # type: ignore[arg-type]
    payload = json.loads(response.body)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert payload["state"] == "PASS_WITH_DISCLOSED_EXCEPTIONS"
    assert payload["external_mutations"] == 0


@pytest.mark.asyncio
async def test_financial_reconciliation_requires_explicit_provider_identity_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        product_router.settings,
        "hcp_source4_evidence_root",
        "/protected/hcp",
    )
    monkeypatch.setattr(
        product_router.settings,
        "qbo_manual_archive_root",
        "/protected/qbo",
    )
    monkeypatch.setattr(
        product_router.settings, "hcp_source4_provider_company_id", None
    )
    build_called = False

    def fail_if_called(**_: object) -> dict[str, object]:
        nonlocal build_called
        build_called = True
        return {}

    monkeypatch.setattr(product_router, "build_reconciliation", fail_if_called)
    context = SimpleNamespace(
        company=SimpleNamespace(
            id=UUID("3ddf07ce-0f44-4b67-a40f-fb0ec41bb7cd")
        )
    )

    response = await product_router.hcp_qbo_financial_reconciliation(context)  # type: ignore[arg-type]

    assert response.status_code == 404
    assert not build_called
