"""Application boundary for admitting and persisting job profitability.

The transport layer accepts only sealed measurement packages, or a governed
evidence payload from which the existing sealing service can deterministically
create one.  Tenant, branch, and job scope are always derived from the
authenticated request; callers cannot choose a different company or branch.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs.models import Job
from app.platform.permissions.authorization import AuthorizationContext

from .findings import (
    EconomicInconsistencyFinding,
    FindingEvidence,
    FindingState,
    FindingType,
    SubjectKind,
)
from .measurement_admission import (
    AdmissionState,
    CalculationAdmissionRequest,
    CalculationAdmissionResult,
    evaluate_calculation_admission,
)
from .measurement_contract import (
    MEASUREMENT_DEFINITION_VERSION,
    ComponentMeasurementGate,
    ContributionMeasurementGate,
    MeasurementComponent,
    MeasurementEvidenceInput,
    MeasurementGateState,
    PolicyPrerequisite,
    PrerequisiteState,
)
from .measurement_package import (
    MEASUREMENT_PACKAGE_VERSION,
    MeasurementReadinessPackage,
    seal_measurement_readiness_package,
)
from .profitability_admission import AdmittedProfitabilityEngine
from .profitability_computation import (
    ProfitabilityAllocationInput,
    ProfitabilityComputationRequest,
    ProfitabilityFactInput,
)
from .profitability_domain import EconomicCategory
from .profitability_engine import (
    AcquiredProfitabilityFact,
    AllocatedProfitabilityCost,
    AllocationCostRole,
)
from .profitability_intelligence import (
    AllocationBoundary,
    AllocationPolicyReference,
    ProfitabilityBasis,
    ProfitabilityEvidence,
    ProfitabilityPeriod,
    ProfitabilityScope,
    ProfitabilityValueState,
)
from .profitability_persistence import (
    EconomicsProfitabilityPersistenceService,
)
from .source_conformance import EconomicComponent, EvidenceConfidence

PERMITTED_MEASUREMENT_AUTHORITIES = frozenset(
    {
        "acp_job_domain_accepted",
        "acp_accounting_posting_fact_accepted",
        "acp_finance_accepted_earned_value",
        "acp_approved_job_participation",
        "acp_inventory_material_issue",
        "acp_inventory_accepted_cost_layer",
        "acp_accepted_job_direct_cost",
        "company_finance_policy_parameter",
        "business_economics_reconciliation",
    }
)


class JobProfitabilityAdmissionError(ValueError):
    """The supplied evidence cannot be admitted for the requested job."""


class JobProfitabilityJobNotFound(JobProfitabilityAdmissionError):
    """The job is not visible in the authenticated company/branch scope."""


class JobProfitabilityAdmissionRejected(JobProfitabilityAdmissionError):
    """The existing measurement admission gate rejected the package."""

    def __init__(self, admission: CalculationAdmissionResult) -> None:
        self.admission = admission
        super().__init__(
            "job profitability evidence was not admitted: "
            f"{admission.state.value}"
        )


class EvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner: str
    source_system: str
    record_type: str
    record_id: str
    source_version: str
    content_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    effective_at: datetime
    business_event_id: UUID | None = None

    def to_domain(self) -> ProfitabilityEvidence:
        return ProfitabilityEvidence(**self.model_dump())


class PolicyReferenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: UUID
    policy_key: str
    policy_version: int = Field(ge=1)
    run_id: UUID
    run_version: int = Field(ge=1)
    boundary: AllocationBoundary
    driver: str
    input_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    explanation: str

    def to_domain(self) -> AllocationPolicyReference:
        return AllocationPolicyReference(**self.model_dump())


class MeasurementEvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_id: str
    subject_id: str
    reconciliation_key: str
    component: MeasurementComponent
    source_authority: str
    evidence_state: FindingState
    confidence: EvidenceConfidence
    source_value: Decimal | None = None
    currency: str | None = None
    unit: str | None = None
    effective_date: date | None = None
    as_of: datetime | None = None
    accepted_for_measurement: bool
    limitations: tuple[str, ...] = ()
    evidence_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    value_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    package_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    definition_version: str
    company_id: UUID | None = None
    branch_id: UUID | None = None

    def to_domain(self) -> MeasurementEvidenceInput:
        return MeasurementEvidenceInput(**self.model_dump())


class ComponentGateModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    component: MeasurementComponent
    state: FindingState
    evidence_ids: tuple[str, ...]
    source_authorities: tuple[str, ...]
    blocking_reasons: tuple[str, ...]

    def to_domain(self) -> ComponentMeasurementGate:
        return ComponentMeasurementGate(**self.model_dump())


class PolicyPrerequisiteModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dependency_id: str
    component: MeasurementComponent
    state: PrerequisiteState
    authority: str
    policy_version: str | None = None
    evidence_digest: str | None = Field(
        default=None, pattern=r"^[a-f0-9]{64}$"
    )

    def to_domain(self) -> PolicyPrerequisite:
        return PolicyPrerequisite(**self.model_dump())


class FindingEvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assertion_id: str
    source_system: str
    source_authority: str
    confidence: EvidenceConfidence
    evidence_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    value_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    package_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    limitations: tuple[str, ...] = ()

    def to_domain(self) -> FindingEvidence:
        return FindingEvidence(**self.model_dump())


class FindingModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_id: str
    definition_version: str
    finding_type: FindingType
    subject_id: str
    reconciliation_key: str
    component: EconomicComponent
    state: FindingState
    confidence: EvidenceConfidence
    measured_condition: str
    evidence: tuple[FindingEvidenceModel, ...]
    source_authorities: tuple[str, ...]
    limitations: tuple[str, ...]
    explanation_facts: tuple[str, ...]

    def to_domain(self) -> EconomicInconsistencyFinding:
        return EconomicInconsistencyFinding(
            **{
                **self.model_dump(exclude={"evidence"}),
                "evidence": tuple(item.to_domain() for item in self.evidence),
            }
        )


class GateModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gate_id: str
    definition_version: str
    subject_id: str
    subject_kind: SubjectKind
    reconciliation_key: str
    state: MeasurementGateState
    components: tuple[ComponentGateModel, ...]
    evidence: tuple[MeasurementEvidenceModel, ...]
    policy_dependencies: tuple[PolicyPrerequisiteModel, ...]
    blocking_components: tuple[MeasurementComponent, ...]
    explanation_facts: tuple[str, ...]

    def domain(self) -> ContributionMeasurementGate:
        return ContributionMeasurementGate(
            gate_id=self.gate_id,
            definition_version=self.definition_version,
            subject_id=self.subject_id,
            subject_kind=self.subject_kind,
            reconciliation_key=self.reconciliation_key,
            state=self.state,
            components=tuple(item.to_domain() for item in self.components),
            evidence=tuple(item.to_domain() for item in self.evidence),
            policy_dependencies=tuple(
                item.to_domain() for item in self.policy_dependencies
            ),
            blocking_components=self.blocking_components,
            explanation_facts=self.explanation_facts,
        )


class MeasurementPackageModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package_id: str
    package_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    package_version: str
    company_id: UUID
    branch_id: UUID | None
    subject_id: str
    subject_kind: SubjectKind
    reconciliation_key: str
    measurement_definition_version: str
    evidence: tuple[MeasurementEvidenceModel, ...]
    findings: tuple[FindingModel, ...]
    policy_dependencies: tuple[PolicyPrerequisiteModel, ...]
    gate: GateModel

    def to_domain(self) -> MeasurementReadinessPackage:
        return MeasurementReadinessPackage(
            package_id=self.package_id,
            package_digest=self.package_digest,
            package_version=self.package_version,
            company_id=self.company_id,
            branch_id=self.branch_id,
            subject_id=self.subject_id,
            subject_kind=self.subject_kind,
            reconciliation_key=self.reconciliation_key,
            measurement_definition_version=self.measurement_definition_version,
            evidence=tuple(item.to_domain() for item in self.evidence),
            findings=tuple(item.to_domain() for item in self.findings),
            policy_dependencies=tuple(
                item.to_domain() for item in self.policy_dependencies
            ),
            gate=self.gate.domain(),
        )


class GovernedEvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gate: GateModel
    findings: tuple[FindingModel, ...]


class ProfitabilityRequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period_start: date
    period_end: date
    as_of: datetime
    close_state: str
    accounting_basis: str
    basis: ProfitabilityBasis
    currency: str = Field(min_length=3, max_length=3, pattern=r"^[A-Za-z]{3}$")
    projection_ids: tuple[UUID, ...] = Field(min_length=1)
    responsible_owner: str
    maximum_evidence_age: timedelta
    analysis_version: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def validate_period(self):
        if self.period_end < self.period_start:
            raise ValueError("period end cannot precede period start")
        if self.basis is not ProfitabilityBasis.ACTUAL:
            raise ValueError("job admission only accepts actual profitability")
        if self.maximum_evidence_age <= timedelta(0):
            raise ValueError("maximum evidence age must be positive")
        return self


class FactModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact_id: UUID
    measurement_id: UUID
    scope: ProfitabilityScope
    subject_id: UUID
    period_start: date
    period_end: date
    basis: ProfitabilityBasis
    category: EconomicCategory
    fact_key: str
    version: int = Field(ge=1)
    state: ProfitabilityValueState
    amount_minor: int
    currency: str = Field(min_length=3, max_length=3, pattern=r"^[A-Za-z]{3}$")
    confidence_percent: int = Field(ge=0, le=100)
    evidence: tuple[EvidenceModel, ...] = Field(min_length=1)


class AcquiredFactModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact: FactModel
    acquisition_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    completeness_percent: int = Field(ge=0, le=100)
    explanation_id: UUID


class AllocationModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allocation_id: UUID
    scope: ProfitabilityScope
    subject_id: UUID
    period_start: date
    period_end: date
    basis: ProfitabilityBasis
    category: EconomicCategory
    amount_minor: int
    currency: str = Field(min_length=3, max_length=3, pattern=r"^[A-Za-z]{3}$")
    confidence_percent: int = Field(ge=0, le=100)
    policy: PolicyReferenceModel
    evidence: tuple[EvidenceModel, ...] = Field(min_length=1)
    role: AllocationCostRole
    allocation_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    completeness_percent: int = Field(ge=0, le=100)


class JobProfitabilityAdmissionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package: MeasurementPackageModel | None = None
    evidence_payload: GovernedEvidenceModel | None = None
    request: ProfitabilityRequestModel
    facts: tuple[AcquiredFactModel, ...]
    allocations: tuple[AllocationModel, ...] = ()

    @model_validator(mode="after")
    def require_one_measurement_source(self):
        if (self.package is None) == (self.evidence_payload is None):
            raise ValueError(
                "submit exactly one sealed package or governed evidence payload"
            )
        return self


class JobProfitabilityAdmissionService:
    """Orchestrate existing admission, computation, and persistence services."""

    async def admit_and_persist(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        job_id: UUID,
        payload: JobProfitabilityAdmissionPayload,
    ) -> dict[str, object]:
        job = await self._job(session, context, job_id)
        package = self._package(context, job.branch_id, job_id, payload)
        request = self._request(context, job.branch_id, job_id, payload.request)
        admission = evaluate_calculation_admission(
            package,
            CalculationAdmissionRequest(
                company_id=context.company.id,
                branch_id=job.branch_id,
                subject_id=str(job_id),
                subject_kind=SubjectKind.JOB,
                reconciliation_key=package.reconciliation_key,
                supported_package_versions=(MEASUREMENT_PACKAGE_VERSION,),
                supported_measurement_versions=(MEASUREMENT_DEFINITION_VERSION,),
                permitted_accepted_authorities=tuple(
                    sorted(PERMITTED_MEASUREMENT_AUTHORITIES)
                ),
            ),
        )
        if admission.state is not AdmissionState.ADMITTED:
            raise JobProfitabilityAdmissionRejected(admission)
        result = AdmittedProfitabilityEngine().compute(
            admission=admission,
            request=request,
            facts=tuple(
                self._fact(
                    item,
                    company_id=context.company.id,
                    branch_id=job.branch_id,
                )
                for item in payload.facts
            ),
            allocations=tuple(
                self._allocation(
                    item,
                    company_id=context.company.id,
                    branch_id=job.branch_id,
                )
                for item in payload.allocations
            ),
        )
        persisted = await EconomicsProfitabilityPersistenceService().persist(
            session,
            context=context,
            request=request,
            result=result,
        )
        return {
            "result_id": str(persisted.id),
            "result_digest": persisted.result_digest,
            "admission_id": admission.admission_id,
            "admission_digest": admission.result_digest,
            "package_id": package.package_id,
            "package_digest": package.package_digest,
            "authority_state": "admitted_current",
        }

    @staticmethod
    async def _job(
        session: AsyncSession, context: AuthorizationContext, job_id: UUID
    ) -> Job:
        query = select(Job).where(
            Job.id == job_id,
            Job.company_id == context.company.id,
            Job.branch_id.in_(context.authorized_branch_ids),
        )
        if context.active_branch is not None:
            query = query.where(Job.branch_id == context.active_branch.id)
        job = await session.scalar(query)
        if job is None:
            raise JobProfitabilityJobNotFound("job not found")
        return job

    @staticmethod
    def _package(
        context: AuthorizationContext,
        branch_id: UUID,
        job_id: UUID,
        payload: JobProfitabilityAdmissionPayload,
    ) -> MeasurementReadinessPackage:
        if payload.package is not None:
            try:
                package = payload.package.to_domain()
            except ValueError as error:
                raise JobProfitabilityAdmissionError(
                    "measurement package failed integrity validation"
                ) from error
        else:
            assert payload.evidence_payload is not None
            gate = payload.evidence_payload.gate.domain()
            try:
                package = seal_measurement_readiness_package(
                    company_id=context.company.id,
                    branch_id=branch_id,
                    gate=gate,
                    findings=tuple(
                        item.to_domain()
                        for item in payload.evidence_payload.findings
                    ),
                )
            except ValueError as error:
                raise JobProfitabilityAdmissionError(
                    "governed evidence payload failed sealing"
                ) from error
        if (
            package.company_id != context.company.id
            or package.branch_id != branch_id
            or package.subject_id != str(job_id)
            or package.subject_kind is not SubjectKind.JOB
        ):
            raise JobProfitabilityAdmissionError(
                "measurement package is outside the authenticated job scope"
            )
        return package

    @staticmethod
    def _request(
        context: AuthorizationContext,
        branch_id: UUID,
        job_id: UUID,
        payload: ProfitabilityRequestModel,
    ) -> ProfitabilityComputationRequest:
        return ProfitabilityComputationRequest(
            company_id=context.company.id,
            branch_id=branch_id,
            scope=ProfitabilityScope.JOB,
            subject_id=job_id,
            period=ProfitabilityPeriod(
                start=payload.period_start,
                end=payload.period_end,
                as_of=payload.as_of,
                close_state=payload.close_state,
                accounting_basis=payload.accounting_basis,
            ),
            basis=payload.basis,
            currency=payload.currency.upper(),
            projection_ids=payload.projection_ids,
            responsible_owner=payload.responsible_owner,
            maximum_evidence_age=payload.maximum_evidence_age,
            analysis_version=payload.analysis_version,
        )

    @staticmethod
    def _fact(
        payload: AcquiredFactModel,
        *,
        company_id: UUID,
        branch_id: UUID,
    ) -> AcquiredProfitabilityFact:
        value = payload.fact
        return AcquiredProfitabilityFact(
            fact=ProfitabilityFactInput(
                fact_id=value.fact_id,
                measurement_id=value.measurement_id,
                company_id=company_id,
                branch_id=branch_id,
                scope=value.scope,
                subject_id=value.subject_id,
                period_start=value.period_start,
                period_end=value.period_end,
                basis=value.basis,
                category=value.category,
                fact_key=value.fact_key,
                version=value.version,
                state=value.state,
                amount_minor=value.amount_minor,
                currency=value.currency.upper(),
                confidence_percent=value.confidence_percent,
                evidence=tuple(item.to_domain() for item in value.evidence),
            ),
            acquisition_digest=payload.acquisition_digest,
            completeness_percent=payload.completeness_percent,
            explanation_id=payload.explanation_id,
        )

    @staticmethod
    def _allocation(
        payload: AllocationModel,
        *,
        company_id: UUID,
        branch_id: UUID,
    ) -> AllocatedProfitabilityCost:
        return AllocatedProfitabilityCost(
            allocation=ProfitabilityAllocationInput(
                allocation_id=payload.allocation_id,
                company_id=company_id,
                branch_id=branch_id,
                scope=payload.scope,
                subject_id=payload.subject_id,
                period_start=payload.period_start,
                period_end=payload.period_end,
                basis=payload.basis,
                category=payload.category,
                amount_minor=payload.amount_minor,
                currency=payload.currency.upper(),
                confidence_percent=payload.confidence_percent,
                policy=payload.policy.to_domain(),
                evidence=tuple(item.to_domain() for item in payload.evidence),
            ),
            role=payload.role,
            allocation_digest=payload.allocation_digest,
            completeness_percent=payload.completeness_percent,
        )
