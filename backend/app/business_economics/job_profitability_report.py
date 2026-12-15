"""Governed, job-scoped access to admitted profitability evidence.

This boundary deliberately does not calculate or persist a new economic result.
It composes the owning-domain native evidence projection with the immutable
profitability-result persistence boundary.  A report is available only when
both sides agree on the tenant-scoped Job and exactly one current admitted
result exists for the requested period.
"""

from __future__ import annotations

from datetime import date
from uuid import UUID

from pydantic import BaseModel, model_validator
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs.models import Job
from app.platform.permissions.authorization import AuthorizationContext

from .models import (
    EconomicsProfitabilityResultRecord,
    EconomicsProfitabilityResultSupersessionRecord,
)
from .native_evidence import NativeEconomicsEvidenceService
from .workspace import EconomicsWorkspaceService

JOB_PROFITABILITY_REPORT_VERSION = "business-economics.job-profitability-report.v1"


class JobProfitabilityReportRequest(BaseModel):
    """Explicit period supplied by the caller; no implicit dates are allowed."""

    period_start: date
    period_end: date

    @model_validator(mode="after")
    def validate_period(self) -> JobProfitabilityReportRequest:
        if self.period_end < self.period_start:
            raise ValueError("period end cannot precede period start")
        return self


class JobProfitabilityReportError(ValueError):
    """Base error for a report that cannot be established authoritatively."""


class JobProfitabilityReportNotFound(JobProfitabilityReportError):
    """The requested Job is not visible in the authorized tenant/branch scope."""


class JobProfitabilityEvidenceUnavailable(JobProfitabilityReportError):
    """Native Job evidence or an admitted result is unavailable."""


class JobProfitabilityEvidenceConflict(JobProfitabilityReportError):
    """More than one current admitted result exists for the report scope."""


class JobProfitabilityReportService:
    """Read the authoritative job report without manufacturing economic values."""

    async def report(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        job_id: UUID,
        period_start: date,
        period_end: date,
    ) -> dict[str, object]:
        if period_end < period_start:
            raise ValueError("period end cannot precede period start")

        job_query = select(Job).where(
            Job.id == job_id,
            Job.company_id == context.company.id,
            Job.branch_id.in_(context.authorized_branch_ids),
        )
        if context.active_branch is not None:
            job_query = job_query.where(Job.branch_id == context.active_branch.id)
        job = await session.scalar(job_query)
        if job is None:
            raise JobProfitabilityReportNotFound("job not found")

        native = await NativeEconomicsEvidenceService().project(
            session,
            context=context,
            period_start=period_start,
            period_end=period_end,
        )
        native_job = self._native_job(native, job_id)
        if native_job is None or not self._has_authoritative_job_identity(native_job):
            raise JobProfitabilityEvidenceUnavailable(
                "authoritative native job evidence is unavailable"
            )

        result_query = select(EconomicsProfitabilityResultRecord).where(
            EconomicsProfitabilityResultRecord.company_id == context.company.id,
            EconomicsProfitabilityResultRecord.subject_id == job_id,
            EconomicsProfitabilityResultRecord.subject_kind == "job",
            EconomicsProfitabilityResultRecord.scope == "job",
            EconomicsProfitabilityResultRecord.basis == "actual",
            EconomicsProfitabilityResultRecord.branch_id == job.branch_id,
            EconomicsProfitabilityResultRecord.period_start == period_start,
            EconomicsProfitabilityResultRecord.period_end == period_end,
            EconomicsProfitabilityResultRecord.lifecycle == "admitted",
            ~exists().where(
                EconomicsProfitabilityResultSupersessionRecord.company_id
                == EconomicsProfitabilityResultRecord.company_id,
                EconomicsProfitabilityResultSupersessionRecord.predecessor_result_id
                == EconomicsProfitabilityResultRecord.id,
            ),
        )

        results = tuple((await session.scalars(result_query)).all())
        if not results:
            raise JobProfitabilityEvidenceUnavailable(
                "no current admitted job profitability result is available"
            )
        if len(results) != 1:
            raise JobProfitabilityEvidenceConflict(
                "job profitability result authority is ambiguous"
            )

        try:
            persisted = await EconomicsWorkspaceService().detail(
                session,
                context=context,
                result_id=results[0].id,
            )
        except LookupError as error:
            raise JobProfitabilityEvidenceUnavailable(
                "admitted job profitability result is no longer available"
            ) from error
        return {
            "contract_version": JOB_PROFITABILITY_REPORT_VERSION,
            "authority_state": "admitted_current",
            "mutation_authority": "none",
            "job": {
                "id": str(job.id),
                "job_number": job.job_number,
                "status": job.status,
                "branch_id": str(job.branch_id),
            },
            "period": {
                "start": period_start.isoformat(),
                "end": period_end.isoformat(),
            },
            "source_evidence": {
                "contract_version": native.get("contract_version"),
                "authority": native.get("authority"),
                "evidence_digest": native.get("evidence_digest"),
                "job": native_job,
            },
            "report": persisted,
        }

    @staticmethod
    def _native_job(
        native: dict[str, object], job_id: UUID
    ) -> dict[str, object] | None:
        jobs = native.get("jobs")
        if not isinstance(jobs, list):
            return None
        for item in jobs:
            if isinstance(item, dict) and item.get("job_id") == str(job_id):
                return item
        return None

    @staticmethod
    def _has_authoritative_job_identity(job: dict[str, object]) -> bool:
        references = job.get("references")
        if not isinstance(references, list):
            return False
        return any(
            isinstance(reference, dict)
            and reference.get("family") == "JOB_IDENTITY"
            and reference.get("source") == "ACP_NATIVE"
            and reference.get("authority") == "accepted_owning_domain_record"
            and isinstance(reference.get("digest"), str)
            for reference in references
        )
