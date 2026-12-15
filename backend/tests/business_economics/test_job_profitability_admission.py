from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.business_economics.job_profitability_admission import (
    GovernedEvidenceModel,
    JobProfitabilityAdmissionPayload,
    JobProfitabilityAdmissionService,
    MeasurementPackageModel,
    ProfitabilityRequestModel,
)
from app.business_economics.measurement_admission import (
    AdmissionState,
    CalculationAdmissionResult,
)
from app.business_economics.measurement_contract import (
    MEASUREMENT_DEFINITION_VERSION,
)
from app.business_economics.measurement_package import (
    MEASUREMENT_PACKAGE_VERSION,
)
from app.business_economics.profitability_intelligence import (
    ProfitabilityBasis,
)
from pydantic import ValidationError


def _request(*, basis: ProfitabilityBasis = ProfitabilityBasis.ACTUAL):
    return ProfitabilityRequestModel(
        period_start=date(2026, 1, 1),
        period_end=date(2026, 1, 31),
        as_of=datetime(2026, 1, 31, tzinfo=timezone.utc),
        close_state="open",
        accounting_basis="accrual",
        basis=basis,
        currency="USD",
        projection_ids=(uuid4(),),
        responsible_owner="owner",
        maximum_evidence_age=timedelta(days=1),
    )


def test_payload_requires_exactly_one_sealed_measurement_source() -> None:
    request = _request()

    with pytest.raises(ValidationError, match="exactly one"):
        JobProfitabilityAdmissionPayload(
            request=request,
            facts=(),
            package=None,
            evidence_payload=None,
        )

    with pytest.raises(ValidationError, match="exactly one"):
        JobProfitabilityAdmissionPayload(
            request=request,
            facts=(),
            package=MeasurementPackageModel.model_construct(),
            evidence_payload=GovernedEvidenceModel.model_construct(),
        )


def test_job_admission_rejects_estimated_profitability() -> None:
    with pytest.raises(ValidationError, match="actual profitability"):
        _request(basis=ProfitabilityBasis.ESTIMATED)


def test_computation_request_is_bound_to_authenticated_job_scope() -> None:
    company_id, branch_id, job_id = uuid4(), uuid4(), uuid4()
    context = SimpleNamespace(company=SimpleNamespace(id=company_id))

    request = JobProfitabilityAdmissionService._request(
        context,
        branch_id,
        job_id,
        _request(),
    )

    assert request.company_id == company_id
    assert request.branch_id == branch_id
    assert request.subject_id == job_id
    assert request.scope.value == "job"
    assert request.basis is ProfitabilityBasis.ACTUAL


@pytest.mark.asyncio
async def test_rejected_measurement_never_reaches_compute_or_persistence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id, branch_id, job_id = uuid4(), uuid4(), uuid4()
    job = SimpleNamespace(branch_id=branch_id)
    context = SimpleNamespace(company=SimpleNamespace(id=company_id))
    service = JobProfitabilityAdmissionService()
    package = SimpleNamespace(
        package_version=MEASUREMENT_PACKAGE_VERSION,
        measurement_definition_version=MEASUREMENT_DEFINITION_VERSION,
        reconciliation_key="job:test",
        evidence=(),
    )
    admission = CalculationAdmissionResult(
        admission_id="eco-calculation-admission:" + "a" * 64,
        result_digest="a" * 64,
        admission_version="eco.measurement.admission.v1",
        package_id="eco-measurement-package:" + "b" * 64,
        package_digest="b" * 64,
        state=AdmissionState.REJECTED_PARTIAL,
        rejection_reasons=("measurement_gate_partial",),
        blocking_components=(),
        unresolved_policy_ids=(),
        authority_limitations=(),
        explanation_facts=(),
    )
    monkeypatch.setattr(service, "_job", AsyncMock(return_value=job))
    monkeypatch.setattr(service, "_package", lambda *_args: package)
    monkeypatch.setattr(service, "_request", lambda *_args: object())
    monkeypatch.setattr(
        "app.business_economics.job_profitability_admission.evaluate_calculation_admission",
        lambda *_args: admission,
    )

    class UnexpectedCompute:
        def compute(self, **_kwargs):
            raise AssertionError("rejected measurement reached computation")

    monkeypatch.setattr(
        "app.business_economics.job_profitability_admission.AdmittedProfitabilityEngine",
        lambda: UnexpectedCompute(),
    )

    with pytest.raises(ValueError, match="not admitted"):
        await service.admit_and_persist(
            SimpleNamespace(),
            context=context,
            job_id=job_id,
            payload=SimpleNamespace(facts=(), allocations=(), request=_request()),
        )


@pytest.mark.asyncio
async def test_admitted_result_returns_persisted_stable_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id, branch_id, job_id, result_id = uuid4(), uuid4(), uuid4(), uuid4()
    job = SimpleNamespace(branch_id=branch_id)
    context = SimpleNamespace(company=SimpleNamespace(id=company_id))
    service = JobProfitabilityAdmissionService()
    package = SimpleNamespace(
        package_id="eco-measurement-package:" + "b" * 64,
        package_digest="b" * 64,
        package_version=MEASUREMENT_PACKAGE_VERSION,
        measurement_definition_version=MEASUREMENT_DEFINITION_VERSION,
        reconciliation_key="job:test",
        evidence=(),
    )
    admission = CalculationAdmissionResult(
        admission_id="eco-calculation-admission:" + "a" * 64,
        result_digest="a" * 64,
        admission_version="eco.measurement.admission.v1",
        package_id=package.package_id,
        package_digest=package.package_digest,
        state=AdmissionState.ADMITTED,
        rejection_reasons=(),
        blocking_components=(),
        unresolved_policy_ids=(),
        authority_limitations=(),
        explanation_facts=(),
    )
    persisted = SimpleNamespace(id=result_id, result_digest="c" * 64)
    monkeypatch.setattr(service, "_job", AsyncMock(return_value=job))
    monkeypatch.setattr(service, "_package", lambda *_args: package)
    monkeypatch.setattr(service, "_request", lambda *_args: object())
    monkeypatch.setattr(
        "app.business_economics.job_profitability_admission.evaluate_calculation_admission",
        lambda *_args: admission,
    )
    monkeypatch.setattr(
        "app.business_economics.job_profitability_admission.AdmittedProfitabilityEngine",
        lambda: SimpleNamespace(compute=lambda **_kwargs: object()),
    )
    persist = pytest.importorskip("app.business_economics.profitability_persistence")
    monkeypatch.setattr(
        persist.EconomicsProfitabilityPersistenceService,
        "persist",
        AsyncMock(return_value=persisted),
    )

    response = await service.admit_and_persist(
        SimpleNamespace(),
        context=context,
        job_id=job_id,
        payload=SimpleNamespace(facts=(), allocations=(), request=_request()),
    )

    assert response["result_id"] == str(result_id)
    assert response["result_digest"] == "c" * 64
    assert response["authority_state"] == "admitted_current"
