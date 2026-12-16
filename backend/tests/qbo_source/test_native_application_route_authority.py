from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from app.core.config import settings
from app.qbo_source import router


def _command(manifest: str, snapshot: str) -> router.QboNativeApplicationRequest:
    return router.QboNativeApplicationRequest(
        expected_source_manifest_sha256=manifest,
        expected_bounded_snapshot_sha256=snapshot,
        admission_plan_sha256="c" * 64,
        admission_plan_digest="d" * 64,
        family_plan_digest="e" * 64,
        accountant_register_sha256="f" * 64,
        accountant_register_digest="1" * 64,
        reconciliation_register_sha256="2" * 64,
        archive_controls_sha256="3" * 64,
        package_receipt_sha256="4" * 64,
    )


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
        request=_command(requested_manifest, requested_snapshot),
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
        request=_command("a" * 64, "b" * 64),
        authorization=SimpleNamespace(company=SimpleNamespace(id=caller)),
        factory=object(),
    )

    assert response.status_code == 409
    select_packet.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field",
    [
        "admission_plan_sha256",
        "admission_plan_digest",
        "family_plan_digest",
        "accountant_register_sha256",
        "accountant_register_digest",
        "reconciliation_register_sha256",
        "archive_controls_sha256",
        "package_receipt_sha256",
    ],
)
async def test_native_application_rejects_any_changed_package_pin_before_writes(
    monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    company_id = UUID("00000000-0000-0000-0000-000000000001")
    packet = SimpleNamespace(
        manifest_sha256="a" * 64,
        manifest={"bounded_snapshot_sha256": "b" * 64},
    )
    authority = SimpleNamespace(
        source_manifest_sha256="a" * 64,
        bounded_snapshot_sha256="b" * 64,
        admission_plan_sha256="c" * 64,
        admission_plan_digest="d" * 64,
        family_plan_digest="e" * 64,
        accountant_register_sha256="f" * 64,
        accountant_register_digest="1" * 64,
        reconciliation_register_sha256="2" * 64,
        archive_controls_sha256="3" * 64,
        package_receipt_sha256="4" * 64,
        source_record_count=1,
    )
    command = _command("a" * 64, "b" * 64)
    command = command.model_copy(update={field: "9" * 64})
    load = AsyncMock()
    record_unavailable = AsyncMock()
    apply = AsyncMock()
    monkeypatch.setattr(settings, "qbo_production_acp_company_id", company_id)
    monkeypatch.setattr(settings, "qbo_production_evidence_root", "/sealed")
    monkeypatch.setattr(router, "latest_bounded_evidence", lambda _root: packet)
    monkeypatch.setattr(router, "_admission_authority", lambda *_args: authority)
    monkeypatch.setattr(router, "load_bounded_envelopes", load)
    monkeypatch.setattr(
        router.qbo_native_application_service,
        "record_provider_unavailable",
        record_unavailable,
    )
    monkeypatch.setattr(
        router.qbo_native_application_service, "apply_clean_majority", apply
    )

    response = await router.apply_qbo_native_clean_majority(
        request=command,
        authorization=SimpleNamespace(company=SimpleNamespace(id=company_id)),
        factory=object(),
    )

    assert response.status_code == 409
    load.assert_not_awaited()
    record_unavailable.assert_not_awaited()
    apply.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_application_accepts_only_the_complete_exact_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id = UUID("00000000-0000-0000-0000-000000000001")
    packet = SimpleNamespace(
        manifest_sha256="a" * 64,
        manifest={
            "run_id": "run-1",
            "bounded_snapshot_sha256": "b" * 64,
            "ended_at": "2026-11-19T00:00:00+00:00",
            "catalog_dispositions": [],
        },
        bounded_manifest={"realm_id": "realm-1"},
    )
    command = _command("a" * 64, "b" * 64)
    authority = SimpleNamespace(
        source_manifest_sha256=command.expected_source_manifest_sha256,
        bounded_snapshot_sha256=command.expected_bounded_snapshot_sha256,
        admission_plan_sha256=command.admission_plan_sha256,
        admission_plan_digest=command.admission_plan_digest,
        family_plan_digest=command.family_plan_digest,
        accountant_register_sha256=command.accountant_register_sha256,
        accountant_register_digest=command.accountant_register_digest,
        reconciliation_register_sha256=command.reconciliation_register_sha256,
        archive_controls_sha256=command.archive_controls_sha256,
        package_receipt_sha256=command.package_receipt_sha256,
        source_record_count=1,
    )
    apply = AsyncMock(
        return_value=SimpleNamespace(
            processed=1, created=1, replayed=0, family_counts=[]
        )
    )
    monkeypatch.setattr(settings, "qbo_production_acp_company_id", company_id)
    monkeypatch.setattr(settings, "qbo_production_evidence_root", "/sealed")
    monkeypatch.setattr(router, "latest_bounded_evidence", lambda _root: packet)
    monkeypatch.setattr(router, "_admission_authority", lambda *_args: authority)
    monkeypatch.setattr(router, "load_bounded_envelopes", lambda _packet: [("x", object())])
    monkeypatch.setattr(
        router.qbo_native_application_service, "apply_clean_majority", apply
    )

    response = await router.apply_qbo_native_clean_majority(
        request=command,
        authorization=SimpleNamespace(company=SimpleNamespace(id=company_id)),
        factory=object(),
    )

    assert response.status_code == 200
    apply.assert_awaited_once()
