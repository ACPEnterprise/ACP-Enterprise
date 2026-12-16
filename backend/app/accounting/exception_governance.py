from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.errors import (
    AccountingConflict,
    AccountingNotFound,
    AccountingValidation,
)
from app.accounting.models import (
    AccountingOperationalException,
    AccountingSourcePopulation,
)

_DIGEST = frozenset("0123456789abcdef")


def _validate_digest(value: str, field: str) -> None:
    if len(value) != 64 or not set(value) <= _DIGEST:
        raise AccountingValidation(f"{field} must be a lowercase SHA-256 digest")


@dataclass(frozen=True, slots=True)
class SourcePopulationDraft:
    source_system: str
    population_key: str
    version: int
    as_of: datetime
    record_count: int
    manifest_digest: str
    evidence_digest: str


@dataclass(frozen=True, slots=True)
class OperationalExceptionDraft:
    population_id: UUID
    exception_identity: str
    family: str
    classification: str
    severity: str
    operation_restriction: str
    source_identity: str | None
    native_identity: str | None
    amount: Decimal | None
    currency: str | None
    description: str
    evidence_digest: str


class AccountingExceptionGovernanceService:
    async def register_population(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        actor_id: UUID,
        draft: SourcePopulationDraft,
    ) -> AccountingSourcePopulation:
        self._validate_population(draft)
        existing = await session.scalar(
            select(AccountingSourcePopulation).where(
                AccountingSourcePopulation.company_id == company_id,
                AccountingSourcePopulation.source_system == draft.source_system,
                AccountingSourcePopulation.population_key == draft.population_key,
                AccountingSourcePopulation.version == draft.version,
            )
        )
        if existing is not None:
            if (
                existing.record_count != draft.record_count
                or existing.manifest_digest != draft.manifest_digest
                or existing.evidence_digest != draft.evidence_digest
                or existing.as_of != draft.as_of
            ):
                raise AccountingConflict("Source population version conflicts with sealed evidence")
            return existing
        prior = tuple(
            (
                await session.scalars(
                    select(AccountingSourcePopulation).where(
                        AccountingSourcePopulation.company_id == company_id,
                        AccountingSourcePopulation.source_system == draft.source_system,
                        AccountingSourcePopulation.population_key == draft.population_key,
                        AccountingSourcePopulation.status == "sealed",
                    )
                )
            ).all()
        )
        if prior and draft.version <= max(item.version for item in prior):
            raise AccountingConflict("Source population version must advance monotonically")
        for item in prior:
            item.status = "superseded"
        row = AccountingSourcePopulation(
            company_id=company_id,
            source_system=draft.source_system.strip(),
            population_key=draft.population_key.strip(),
            version=draft.version,
            as_of=draft.as_of,
            record_count=draft.record_count,
            manifest_digest=draft.manifest_digest,
            evidence_digest=draft.evidence_digest,
            status="sealed",
            created_by_user_id=actor_id,
        )
        session.add(row)
        await session.flush()
        return row

    async def record_exception(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        actor_id: UUID,
        draft: OperationalExceptionDraft,
    ) -> AccountingOperationalException:
        self._validate_exception(draft)
        population = await session.scalar(
            select(AccountingSourcePopulation).where(
                AccountingSourcePopulation.company_id == company_id,
                AccountingSourcePopulation.id == draft.population_id,
            )
        )
        if population is None:
            raise AccountingNotFound("Source population was not found")
        existing = await session.scalar(
            select(AccountingOperationalException).where(
                AccountingOperationalException.company_id == company_id,
                AccountingOperationalException.population_id == draft.population_id,
                AccountingOperationalException.exception_identity == draft.exception_identity,
            )
        )
        if existing is not None:
            existing_authority = (
                existing.family,
                existing.classification,
                existing.severity,
                existing.operation_restriction,
                existing.source_identity,
                existing.native_identity,
                existing.amount,
                existing.currency,
                existing.description,
                existing.evidence_digest,
            )
            requested_authority = (
                draft.family,
                draft.classification,
                draft.severity,
                draft.operation_restriction,
                draft.source_identity,
                draft.native_identity,
                draft.amount,
                draft.currency,
                draft.description,
                draft.evidence_digest,
            )
            if existing_authority != requested_authority:
                raise AccountingConflict("Exception identity conflicts with prior evidence")
            return existing
        row = AccountingOperationalException(
            company_id=company_id,
            created_by_user_id=actor_id,
            **asdict(draft),
        )
        session.add(row)
        await session.flush()
        return row

    async def recommend(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        exception_id: UUID,
        actor_id: UUID,
        expected_version: int,
        recommendation: str,
        evidence_digest: str,
    ) -> AccountingOperationalException:
        _validate_digest(evidence_digest, "recommendation_digest")
        row = await self._exception(session, company_id, exception_id, lock=True)
        if row.version != expected_version or row.status not in {"open", "held", "recommended"}:
            raise AccountingConflict("Exception state changed")
        if not recommendation.strip():
            raise AccountingValidation("Recommendation is required")
        row.recommendation = recommendation.strip()
        row.recommendation_digest = evidence_digest
        row.recommended_by_user_id = actor_id
        row.status = "recommended"
        row.version += 1
        row.updated_at = datetime.now(timezone.utc)
        return row

    async def resolve(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        exception_id: UUID,
        actor_id: UUID,
        expected_version: int,
        disposition: str,
        resolution: str,
        evidence_digest: str,
    ) -> AccountingOperationalException:
        _validate_digest(evidence_digest, "resolution_digest")
        if disposition not in {"resolved", "rejected"} or not resolution.strip():
            raise AccountingValidation("A governed terminal disposition and resolution are required")
        row = await self._exception(session, company_id, exception_id, lock=True)
        if row.version != expected_version or row.status in {"resolved", "rejected"}:
            raise AccountingConflict("Exception state changed")
        if actor_id in {row.created_by_user_id, row.recommended_by_user_id}:
            raise AccountingConflict("Exception resolution requires an independent approver")
        row.status = disposition
        row.resolution = resolution.strip()
        row.resolution_digest = evidence_digest
        row.resolved_by_user_id = actor_id
        row.version += 1
        row.updated_at = datetime.now(timezone.utc)
        return row

    @staticmethod
    def _validate_population(draft: SourcePopulationDraft) -> None:
        if not draft.source_system.strip() or not draft.population_key.strip():
            raise AccountingValidation("Source population identity is required")
        if draft.version < 1 or draft.record_count < 0 or draft.as_of.tzinfo is None:
            raise AccountingValidation("Source population version, count, and timezone are invalid")
        _validate_digest(draft.manifest_digest, "manifest_digest")
        _validate_digest(draft.evidence_digest, "evidence_digest")

    @staticmethod
    def _validate_exception(draft: OperationalExceptionDraft) -> None:
        if draft.severity not in {"information", "warning", "blocking"}:
            raise AccountingValidation("Exception severity is invalid")
        if draft.operation_restriction not in {"none", "source_identity", "family", "period_close"}:
            raise AccountingValidation("Exception operation restriction is invalid")
        if draft.operation_restriction == "source_identity" and not draft.source_identity:
            raise AccountingValidation("Source-identity restriction requires a source identity")
        if not all((draft.exception_identity.strip(), draft.family.strip(), draft.classification.strip(), draft.description.strip())):
            raise AccountingValidation("Complete exception identity and disclosure are required")
        if (draft.amount is None) != (draft.currency is None):
            raise AccountingValidation("Exception amount and currency must be supplied together")
        if draft.currency is not None and (len(draft.currency) != 3 or draft.currency != draft.currency.upper()):
            raise AccountingValidation("Exception currency is invalid")
        _validate_digest(draft.evidence_digest, "evidence_digest")

    @staticmethod
    async def _exception(
        session: AsyncSession, company_id: UUID, exception_id: UUID, *, lock: bool
    ) -> AccountingOperationalException:
        query = select(AccountingOperationalException).where(
            AccountingOperationalException.company_id == company_id,
            AccountingOperationalException.id == exception_id,
        )
        row = await session.scalar(query.with_for_update() if lock else query)
        if row is None:
            raise AccountingNotFound("Accounting exception was not found")
        return row


accounting_exception_governance_service = AccountingExceptionGovernanceService()
