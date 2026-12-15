from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.business_economics.job_profitability_report import (
    JobProfitabilityEvidenceUnavailable,
    JobProfitabilityReportService,
)


def _context(company_id, branch_id):
    return SimpleNamespace(
        company=SimpleNamespace(id=company_id),
        authorized_branch_ids=frozenset({branch_id}),
        active_branch=SimpleNamespace(id=branch_id),
    )


def _native_job(job_id):
    return {
        "job_id": str(job_id),
        "references": [
            {
                "family": "JOB_IDENTITY",
                "source": "ACP_NATIVE",
                "authority": "accepted_owning_domain_record",
                "digest": "a" * 64,
            }
        ],
    }


@pytest.mark.asyncio
async def test_job_report_fails_closed_without_authoritative_job_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id, branch_id, job_id = uuid4(), uuid4(), uuid4()
    job = SimpleNamespace(
        id=job_id,
        company_id=company_id,
        branch_id=branch_id,
        job_number="JOB-000001",
        status="completed",
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=job),
        scalars=AsyncMock(),
    )
    native = AsyncMock(return_value={"jobs": [], "evidence_digest": "b" * 64})
    monkeypatch.setattr(
        "app.business_economics.job_profitability_report.NativeEconomicsEvidenceService.project",
        native,
    )

    with pytest.raises(JobProfitabilityEvidenceUnavailable):
        await JobProfitabilityReportService().report(
            session,
            context=_context(company_id, branch_id),
            job_id=job_id,
            period_start=date(2026, 1, 1),
            period_end=date(2026, 1, 31),
        )

    session.scalars.assert_not_awaited()


@pytest.mark.asyncio
async def test_job_report_uses_current_admitted_result_and_native_lineage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_id, branch_id, job_id, result_id = uuid4(), uuid4(), uuid4(), uuid4()
    job = SimpleNamespace(
        id=job_id,
        company_id=company_id,
        branch_id=branch_id,
        job_number="JOB-000001",
        status="completed",
    )
    result = SimpleNamespace(id=result_id)
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=job),
        scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [result])),
    )
    native_job = _native_job(job_id)
    monkeypatch.setattr(
        "app.business_economics.job_profitability_report.NativeEconomicsEvidenceService.project",
        AsyncMock(
            return_value={
                "contract_version": "economics.native-evidence-admission.v1",
                "authority": "accepted_acp_native_owning_domain_facts",
                "evidence_digest": "b" * 64,
                "jobs": [native_job],
            }
        ),
    )
    persisted = {"id": str(result_id), "components": {"revenue": {"amount_minor": 100}}}
    monkeypatch.setattr(
        "app.business_economics.job_profitability_report.EconomicsWorkspaceService.detail",
        AsyncMock(return_value=persisted),
    )

    response = await JobProfitabilityReportService().report(
        session,
        context=_context(company_id, branch_id),
        job_id=job_id,
        period_start=date(2026, 1, 1),
        period_end=date(2026, 1, 31),
    )

    assert response["authority_state"] == "admitted_current"
    assert response["mutation_authority"] == "none"
    assert response["source_evidence"]["job"] == native_job
    assert response["report"] == persisted
