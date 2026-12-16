from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from app.core.config import settings
from app.qbo_source import router


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("requested_manifest", "requested_snapshot"),
    [("1" * 64, "b" * 64), ("a" * 64, "2" * 64)],
)
async def test_native_application_rejects_later_or_different_packet_before_writes(
    monkeypatch: pytest.MonkeyPatch,
    requested_manifest: str,
    requested_snapshot: str,
) -> None:
    company_id = UUID("00000000-0000-0000-0000-000000000001")
    packet = SimpleNamespace(
        manifest_sha256="a" * 64,
        manifest={
            "bounded_snapshot_sha256": "b" * 64,
            "ended_at": "2026-11-19T00:00:00+00:00",
            "catalog_dispositions": [],
        },
        bounded_manifest={"realm_id": "realm-1"},
    )
    record_unavailable = AsyncMock()
    apply = AsyncMock()
    monkeypatch.setattr(settings, "qbo_production_acp_company_id", company_id)
    monkeypatch.setattr(settings, "qbo_production_evidence_root", "/sealed")
    monkeypatch.setattr(router, "latest_bounded_evidence", lambda _root: packet)
    monkeypatch.setattr(
        router.qbo_native_application_service,
        "record_provider_unavailable",
        record_unavailable,
    )
    monkeypatch.setattr(
        router.qbo_native_application_service, "apply_clean_majority", apply
    )

    response = await router.apply_qbo_native_clean_majority(
        request=router.QboNativeApplicationRequest(
            expected_source_manifest_sha256=requested_manifest,
            expected_bounded_snapshot_sha256=requested_snapshot,
        ),
        authorization=SimpleNamespace(company=SimpleNamespace(id=company_id)),
        factory=object(),
    )

    assert response.status_code == 409
    record_unavailable.assert_not_awaited()
    apply.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_application_rejects_wrong_company_before_source_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configured = UUID("00000000-0000-0000-0000-000000000001")
    caller = UUID("00000000-0000-0000-0000-000000000002")
    select_packet = AsyncMock()
    monkeypatch.setattr(settings, "qbo_production_acp_company_id", configured)
    monkeypatch.setattr(settings, "qbo_production_evidence_root", "/sealed")
    monkeypatch.setattr(router, "latest_bounded_evidence", select_packet)

    response = await router.apply_qbo_native_clean_majority(
        request=router.QboNativeApplicationRequest(
            expected_source_manifest_sha256="a" * 64,
            expected_bounded_snapshot_sha256="b" * 64,
        ),
        authorization=SimpleNamespace(company=SimpleNamespace(id=caller)),
        factory=object(),
    )

    assert response.status_code == 409
    select_packet.assert_not_called()
