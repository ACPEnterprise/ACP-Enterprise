import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.main import app
from app.payroll import setup_router
from fastapi import HTTPException
from pydantic import ValidationError


def test_employee_setup_routes_are_bounded_and_separate_approval() -> None:
    paths = app.openapi()["paths"]
    assert set(paths["/api/v1/payroll/setup/employees/{employee_id}"]) == {"get"}
    assert set(paths["/api/v1/payroll/setup/employees/{employee_id}/readiness"]) == {
        "get"
    }
    assert set(
        paths["/api/v1/payroll/setup/employees/{employee_id}/compensations"]
    ) == {"post"}
    assert set(paths["/api/v1/payroll/setup/employees/{employee_id}/inputs"]) == {
        "post"
    }
    assert set(paths["/api/v1/payroll/setup/compensations/{authority_id}/approve"]) == {
        "post"
    }
    assert set(paths["/api/v1/payroll/setup/inputs/{authority_id}/approve"]) == {"post"}


def test_protected_values_are_write_only() -> None:
    operation = app.openapi()["paths"]["/api/v1/payroll/setup/employees/{employee_id}"][
        "get"
    ]
    assert "protected_values" not in repr(operation)
    readiness = app.openapi()["paths"][
        "/api/v1/payroll/setup/employees/{employee_id}/readiness"
    ]["get"]
    rendered = repr(readiness)
    assert "protected_values" not in rendered
    assert "ciphertext" not in rendered
    assert "nonce" not in rendered


def test_compensation_draft_allows_only_governed_commission_authority() -> None:
    body = setup_router.CompensationDraft(
        effective_start="2026-12-14",
        compensation_type="hourly",
        hourly_rate="25.00",
        additional_earning_types=["commission"],
        audit_reason="Synthetic commission authority",
    )
    assert body.additional_earning_types == ["commission"]
    with pytest.raises(ValidationError):
        setup_router.CompensationDraft(
            effective_start="2026-12-14",
            compensation_type="hourly",
            hourly_rate="25.00",
            additional_earning_types=["bonus"],
            audit_reason="Synthetic unsupported authority",
        )


@pytest.mark.asyncio
async def test_compensation_route_preserves_commission_as_unapproved_draft(
    monkeypatch,
) -> None:
    employee_id = uuid4()
    company_id = uuid4()
    session = SimpleNamespace(scalar=AsyncMock(side_effect=[employee_id, None]))
    context = SimpleNamespace(company=SimpleNamespace(id=company_id))
    captured = {}
    draft_id = uuid4()

    async def draft_compensation(*args, **kwargs):
        captured["command"] = kwargs["command"]
        return SimpleNamespace(
            id=draft_id,
            authority_version=1,
            lifecycle="draft",
            effective_start=kwargs["command"].effective_start,
            effective_end=None,
            compensation_type="hourly",
            hourly_rate=kwargs["command"].hourly_rate,
            salary_amount=None,
            salary_frequency=None,
            worker_class_reference=None,
            additional_earning_types=["commission"],
            supersedes_authority_id=None,
        )

    monkeypatch.setattr(
        setup_router.payroll_authority_service,
        "draft_compensation",
        draft_compensation,
    )
    result = await setup_router.draft_compensation(
        employee_id,
        setup_router.CompensationDraft(
            effective_start="2026-12-14",
            compensation_type="hourly",
            hourly_rate="25.00",
            additional_earning_types=["commission"],
            audit_reason="Synthetic commission authority",
        ),
        context,
        session,
    )

    assert captured["command"].additional_earning_types == ("commission",)
    assert result["lifecycle"] == "draft"
    assert result["additional_earning_types"] == ["commission"]


def test_protected_input_keyring_loads_from_secret_file(tmp_path, monkeypatch) -> None:
    key_file = tmp_path / "payroll-keyring.json"
    key_file.write_text(
        json.dumps({"preview-v1": base64.urlsafe_b64encode(b"k" * 32).decode()}),
        encoding="utf-8",
    )
    monkeypatch.setattr(setup_router.settings, "payroll_input_active_kid", "preview-v1")
    monkeypatch.setattr(setup_router.settings, "payroll_input_encryption_keys", {})
    monkeypatch.setattr(
        setup_router.settings, "payroll_input_encryption_key_file", str(key_file)
    )

    service = setup_router._input_service()

    assert service._cipher is not None


def native_tax_body(**overrides):
    values = {
        "domain": "tax",
        "authority_key": "federal_income_tax",
        "applicability": "required",
        "effective_start": "2026-12-14",
        "jurisdiction_reference": "US-FEDERAL",
        "calculation_basis": "federal-2026",
        "protected_values": {
            "filing_status": "single",
            "step_2_checked": False,
            "step_3_credits": "0.00",
            "step_4a_other_income": "0.00",
            "step_4b_deductions": "0.00",
            "step_4c_extra_withholding": "0.00",
            "social_security_wages_ytd": "0.00",
            "medicare_wages_ytd": "0.00",
        },
        "audit_reason": "Synthetic native tax qualification authority",
    }
    values.update(overrides)
    return setup_router.InputDraft(**values)


@pytest.mark.asyncio
async def test_native_tax_authority_is_bounded_and_remains_unapproved_draft(
    monkeypatch,
) -> None:
    employee_id = uuid4()
    company_id = uuid4()
    session = SimpleNamespace(scalar=AsyncMock(side_effect=[employee_id, None]))
    context = SimpleNamespace(
        company=SimpleNamespace(id=company_id),
        has_permission=lambda permission: True,
    )
    captured = {}
    draft_id = uuid4()

    class Service:
        async def draft(self, *args, **kwargs):
            captured["command"] = kwargs["command"]
            command = kwargs["command"]
            return SimpleNamespace(
                id=draft_id,
                authority_domain="tax",
                authority_key=command.authority_key,
                authority_version=1,
                lifecycle="draft",
                applicability="required",
                effective_start=command.effective_start,
                effective_end=None,
                jurisdiction_reference=command.jurisdiction_reference,
                calculation_basis=command.calculation_basis,
                priority=None,
                public_parameters={},
                protected_envelope_id=uuid4(),
                supersedes_authority_id=None,
            )

    monkeypatch.setattr(setup_router, "_input_service", lambda: Service())
    result = await setup_router.draft_input(
        employee_id, native_tax_body(), context, session
    )

    assert result["key"] == "federal_income_tax"
    assert result["lifecycle"] == "draft"
    assert result["protected_values_present"] is True
    assert set(captured["command"].protected_payload) == (
        setup_router._NATIVE_CALCULATION_PROTECTED_FIELDS
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        native_tax_body(protected_values={"filing_status": "single"}),
        native_tax_body(applicability="not_applicable"),
        native_tax_body(jurisdiction_reference=None),
        native_tax_body(authority_key="arbitrary_native_tax"),
    ],
)
async def test_native_tax_authority_rejects_incomplete_or_arbitrary_contract(
    body,
) -> None:
    employee_id = uuid4()
    session = SimpleNamespace(scalar=AsyncMock(return_value=employee_id))
    context = SimpleNamespace(company=SimpleNamespace(id=uuid4()))
    with pytest.raises(HTTPException) as captured:
        await setup_router.draft_input(employee_id, body, context, session)
    assert captured.value.status_code == 422
