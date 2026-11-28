"""Governed contracts for LIA-assisted estimating.

Luminary calculates financial limits, Beacon measures operations, and LIA only
interprets complete evidence.  Nothing in this module changes a Price Book,
compensation policy, contractual clause, Estimate, or accounting record.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

CONTRACT_VERSION = "lia.intelligent-estimating.v1"
MUTATION_AUTHORITY = "none"
REQUIRED_PRICING_INPUTS = frozenset(
    {
        "operating_break_even",
        "cash_flow_break_even",
        "fixed_expenses",
        "debt_repayment",
        "required_revenue",
        "current_sales_pace",
        "labor_cost",
        "material_cost",
        "commission_cost",
        "processing_cost",
        "technician_capacity",
        "estimate_conversion_rate",
        "cash_collection_timing",
    }
)
CLAUSE_KINDS = frozenset(
    {
        "scope",
        "exclusion",
        "warranty",
        "payment_terms",
        "concealed_conditions",
        "change_orders",
        "restoration",
        "permitting",
        "customer_responsibility",
        "acceptance",
    }
)


class EvidenceState(StrEnum):
    VERIFIED = "verified"
    MISSING = "missing"
    STALE = "stale"
    CONFLICTING = "conflicting"


class InterpretationStatus(StrEnum):
    READY = "ready"
    SOURCE_MISSING = "source_missing"
    SOURCE_STALE = "source_stale"
    SOURCE_CONFLICTING = "source_conflicting"
    POLICY_REQUIRED = "policy_required"
    BELOW_FINANCIAL_MINIMUM = "below_financial_minimum"


class ClauseStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    RETIRED = "retired"


class CommissionState(StrEnum):
    PROJECTED = "projected"
    EARNED = "earned"
    APPROVED = "approved"
    PAYABLE = "payable"


@dataclass(frozen=True, slots=True)
class PricingEvidence:
    key: str
    state: EvidenceState
    value: Decimal | None
    unit: str
    source: str
    evidence_digest: str
    observed_at: datetime | None
    limitations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.key.strip() or not self.unit.strip() or not self.source.strip():
            raise ValueError("pricing evidence identity, unit, and source are required")
        _digest_required(self.evidence_digest)
        if self.state is EvidenceState.VERIFIED and (
            self.value is None or self.observed_at is None
        ):
            raise ValueError(
                "verified pricing evidence requires a value and observation"
            )
        if self.state is not EvidenceState.VERIFIED and self.value is not None:
            raise ValueError("unverified pricing evidence cannot carry a usable value")


@dataclass(frozen=True, slots=True)
class LuminaryPricingEnvelope:
    company_id: str
    branch_id: str | None
    price_book_item_id: str
    currency: str
    minimum_financially_acceptable: Decimal
    management_approval_below: Decimal
    recommended_price: Decimal
    upper_recommended_price: Decimal
    evidence: tuple[PricingEvidence, ...]
    policy_version: str
    policy_digest: str
    engine_version: str
    calculation_digest: str
    calculated_at: datetime
    expires_at: datetime
    management_approved_policy: bool

    def __post_init__(self) -> None:
        if len(self.currency) != 3 or not self.currency.isalpha():
            raise ValueError("pricing envelope requires an ISO currency")
        if not (
            Decimal(0)
            <= self.minimum_financially_acceptable
            <= self.management_approval_below
            <= self.recommended_price
            <= self.upper_recommended_price
        ):
            raise ValueError("Luminary price boundaries are inconsistent")
        if self.expires_at <= self.calculated_at:
            raise ValueError("Luminary pricing envelope expiry is invalid")
        keys = tuple(item.key for item in self.evidence)
        if len(keys) != len(set(keys)):
            raise ValueError("Luminary pricing evidence keys must be unique")
        for digest in (self.policy_digest, self.calculation_digest):
            _digest_required(digest)
        if not self.policy_version.strip() or not self.engine_version.strip():
            raise ValueError("Luminary policy and engine versions are required")


@dataclass(frozen=True, slots=True)
class PricingInterpretation:
    contract_version: str
    status: InterpretationStatus
    recommended_price: Decimal | None
    minimum_financially_acceptable: Decimal | None
    authorized_negotiation_floor: Decimal | None
    upper_recommended_price: Decimal | None
    proposed_price: Decimal | None
    management_approval_required: bool
    reasons: tuple[str, ...]
    evidence_digests: tuple[str, ...]
    calculation_digest: str | None
    mutation_authority: str = MUTATION_AUTHORITY


def interpret_pricing(
    envelope: LuminaryPricingEnvelope,
    *,
    now: datetime,
    proposed_price: Decimal | None = None,
) -> PricingInterpretation:
    """Interpret Luminary output without recalculating or mutating its limits."""
    by_key = {item.key: item for item in envelope.evidence}
    missing = tuple(sorted(REQUIRED_PRICING_INPUTS.difference(by_key)))
    if missing:
        return _blocked(
            InterpretationStatus.SOURCE_MISSING,
            tuple(f"missing:{key}" for key in missing),
            envelope,
            proposed_price,
        )
    conflicting = tuple(
        sorted(
            key
            for key, item in by_key.items()
            if item.state is EvidenceState.CONFLICTING
        )
    )
    if conflicting:
        return _blocked(
            InterpretationStatus.SOURCE_CONFLICTING,
            tuple(f"conflicting:{key}" for key in conflicting),
            envelope,
            proposed_price,
        )
    unavailable = tuple(
        sorted(
            key for key, item in by_key.items() if item.state is EvidenceState.MISSING
        )
    )
    if unavailable:
        return _blocked(
            InterpretationStatus.SOURCE_MISSING,
            tuple(f"missing:{key}" for key in unavailable),
            envelope,
            proposed_price,
        )
    stale = tuple(
        sorted(key for key, item in by_key.items() if item.state is EvidenceState.STALE)
    )
    if now >= envelope.expires_at or stale:
        reasons = tuple(f"stale:{key}" for key in stale) or ("envelope_expired",)
        return _blocked(
            InterpretationStatus.SOURCE_STALE, reasons, envelope, proposed_price
        )
    if not envelope.management_approved_policy:
        return _blocked(
            InterpretationStatus.POLICY_REQUIRED,
            ("management_pricing_policy_not_approved",),
            envelope,
            proposed_price,
        )
    if (
        proposed_price is not None
        and proposed_price < envelope.minimum_financially_acceptable
    ):
        return PricingInterpretation(
            contract_version=CONTRACT_VERSION,
            status=InterpretationStatus.BELOW_FINANCIAL_MINIMUM,
            recommended_price=envelope.recommended_price,
            minimum_financially_acceptable=envelope.minimum_financially_acceptable,
            authorized_negotiation_floor=envelope.management_approval_below,
            upper_recommended_price=envelope.upper_recommended_price,
            proposed_price=proposed_price,
            management_approval_required=True,
            reasons=(
                "proposed_price_below_financial_minimum",
                "revenue_shortfall_cannot_override_financial_minimum",
            ),
            evidence_digests=_evidence_digests(envelope),
            calculation_digest=envelope.calculation_digest,
        )
    approval = proposed_price is not None and (
        proposed_price < envelope.management_approval_below
        or proposed_price > envelope.upper_recommended_price
    )
    reasons = (
        ("management_approval_threshold_crossed",)
        if approval
        else ("luminary_limits_interpreted_without_recalculation",)
    )
    return PricingInterpretation(
        contract_version=CONTRACT_VERSION,
        status=InterpretationStatus.READY,
        recommended_price=envelope.recommended_price,
        minimum_financially_acceptable=envelope.minimum_financially_acceptable,
        authorized_negotiation_floor=envelope.management_approval_below,
        upper_recommended_price=envelope.upper_recommended_price,
        proposed_price=proposed_price,
        management_approval_required=approval,
        reasons=reasons,
        evidence_digests=_evidence_digests(envelope),
        calculation_digest=envelope.calculation_digest,
    )


@dataclass(frozen=True, slots=True)
class EstimateClauseVersion:
    clause_id: str
    version: int
    kind: str
    title: str
    body: str
    status: ClauseStatus
    mandatory: bool
    required_answers: tuple[str, ...]
    approved_by: str | None
    approved_at: datetime | None
    content_digest: str

    def __post_init__(self) -> None:
        if self.kind not in CLAUSE_KINDS or self.version < 1:
            raise ValueError("estimate clause kind or version is invalid")
        _digest_required(self.content_digest)
        expected = _digest(
            {
                "clause_id": self.clause_id,
                "version": self.version,
                "kind": self.kind,
                "title": self.title,
                "body": self.body,
                "mandatory": self.mandatory,
                "required_answers": self.required_answers,
            }
        )
        if self.content_digest != expected:
            raise ValueError("estimate clause digest does not match its content")
        if self.status is ClauseStatus.APPROVED and (
            not self.approved_by or self.approved_at is None
        ):
            raise ValueError("approved estimate clause requires management evidence")


@dataclass(frozen=True, slots=True)
class EstimateLanguageSnapshot:
    library_version: str
    clause_versions: tuple[tuple[str, int], ...]
    rendered_clauses: tuple[str, ...]
    unanswered_questions: tuple[str, ...]
    accepted_at: datetime | None
    digest: str


def assemble_estimate_language(
    *,
    library_version: str,
    clauses: tuple[EstimateClauseVersion, ...],
    selected_clause_ids: frozenset[str],
    job_answers: dict[str, str],
    accepted_snapshot: EstimateLanguageSnapshot | None = None,
) -> EstimateLanguageSnapshot:
    """Assemble approved clauses; an accepted snapshot is immutable."""
    if accepted_snapshot is not None:
        return accepted_snapshot
    approved = tuple(item for item in clauses if item.status is ClauseStatus.APPROVED)
    identities = tuple((item.clause_id, item.version) for item in approved)
    if len(identities) != len(set(identities)):
        raise ValueError("estimate clause version is duplicated")
    chosen = tuple(
        item
        for item in approved
        if item.mandatory or item.clause_id in selected_clause_ids
    )
    missing_selected = selected_clause_ids.difference(
        item.clause_id for item in approved
    )
    if missing_selected:
        raise ValueError("unapproved or unavailable estimate clause was selected")
    questions = tuple(
        sorted(
            {
                question
                for item in chosen
                for question in item.required_answers
                if not job_answers.get(question, "").strip()
            }
        )
    )
    canonical = {
        "library_version": library_version,
        "clause_versions": tuple((item.clause_id, item.version) for item in chosen),
        "rendered_clauses": tuple(item.body for item in chosen),
        "unanswered_questions": questions,
        "accepted_at": None,
    }
    return EstimateLanguageSnapshot(
        library_version=library_version,
        clause_versions=tuple((item.clause_id, item.version) for item in chosen),
        rendered_clauses=tuple(item.body for item in chosen),
        unanswered_questions=questions,
        accepted_at=None,
        digest=_digest(canonical),
    )


@dataclass(frozen=True, slots=True)
class UpsellAssociation:
    base_item_id: str
    candidate_item_id: str
    relationship: str
    required_condition: str
    customer_benefit: str
    incremental_price: Decimal
    incremental_labor_cost: Decimal
    incremental_material_cost: Decimal
    incremental_commission_cost: Decimal
    minimum_incremental_profit: Decimal
    policy_digest: str
    management_approved: bool


def eligible_upsells(
    associations: tuple[UpsellAssociation, ...],
    *,
    base_item_ids: frozenset[str],
    observed_conditions: frozenset[str],
) -> tuple[UpsellAssociation, ...]:
    """Return only approved, condition-backed, nonduplicate profitable options."""
    admitted: dict[str, UpsellAssociation] = {}
    for item in associations:
        _digest_required(item.policy_digest)
        direct_cost = (
            item.incremental_labor_cost
            + item.incremental_material_cost
            + item.incremental_commission_cost
        )
        if (
            not item.management_approved
            or item.base_item_id not in base_item_ids
            or item.candidate_item_id in base_item_ids
            or item.required_condition not in observed_conditions
            or item.incremental_price - direct_cost < item.minimum_incremental_profit
        ):
            continue
        admitted.setdefault(item.candidate_item_id, item)
    return tuple(admitted[key] for key in sorted(admitted))


@dataclass(frozen=True, slots=True)
class CommissionProjection:
    amount: Decimal
    currency: str
    state: CommissionState
    policy_version: str
    policy_digest: str


@dataclass(frozen=True, slots=True)
class TechnicianGoalProgress:
    period: str
    goal_amount: Decimal
    booked_revenue: Decimal
    completed_revenue: Decimal
    collected_revenue: Decimal
    currency: str
    commissions: tuple[CommissionProjection, ...]
    source_digest: str


def sales_coaching_summary(
    progress: TechnicianGoalProgress, *, financial_detail_authorized: bool
) -> dict[str, object]:
    """Keep revenue and commission states distinct and permission-scoped."""
    _digest_required(progress.source_digest)
    if not financial_detail_authorized:
        return {
            "period": progress.period,
            "message": "Your progress is available from your manager.",
            "financial_detail_authorized": False,
            "mutation_authority": MUTATION_AUTHORITY,
        }
    commissions = {
        state.value: str(
            sum(
                (item.amount for item in progress.commissions if item.state is state),
                Decimal(),
            )
        )
        for state in CommissionState
    }
    return {
        "period": progress.period,
        "goal": str(progress.goal_amount),
        "booked": str(progress.booked_revenue),
        "completed": str(progress.completed_revenue),
        "collected": str(progress.collected_revenue),
        "currency": progress.currency,
        "commissions": commissions,
        "financial_detail_authorized": True,
        "mutation_authority": MUTATION_AUTHORITY,
    }


@dataclass(frozen=True, slots=True)
class PricingOutcomeObservation:
    recommendation_digest: str
    estimate_snapshot_digest: str
    outcome: str
    actual_job_cost: Decimal | None
    collected_amount: Decimal | None
    collection_days: int | None
    realized_profit: Decimal | None
    evidence_state: EvidenceState
    evidence_digests: tuple[str, ...]


def learning_admission(observation: PricingOutcomeObservation) -> dict[str, object]:
    """Admit only verified, auditable outcomes to future model evidence."""
    for digest in (
        observation.recommendation_digest,
        observation.estimate_snapshot_digest,
        *observation.evidence_digests,
    ):
        _digest_required(digest)
    complete = all(
        value is not None
        for value in (
            observation.actual_job_cost,
            observation.collected_amount,
            observation.collection_days,
            observation.realized_profit,
        )
    )
    admitted = observation.evidence_state is EvidenceState.VERIFIED and complete
    return {
        "admitted": admitted,
        "reason": "verified_complete_outcome"
        if admitted
        else "verified_complete_financial_outcome_required",
        "observation_digest": _digest(asdict(observation)),
        "automatic_policy_change": False,
        "management_oversight_required": True,
        "mutation_authority": MUTATION_AUTHORITY,
    }


def clause_digest(
    *,
    clause_id: str,
    version: int,
    kind: str,
    title: str,
    body: str,
    mandatory: bool,
    required_answers: tuple[str, ...] = (),
) -> str:
    return _digest(
        {
            "clause_id": clause_id,
            "version": version,
            "kind": kind,
            "title": title,
            "body": body,
            "mandatory": mandatory,
            "required_answers": required_answers,
        }
    )


def _blocked(
    status: InterpretationStatus,
    reasons: tuple[str, ...],
    envelope: LuminaryPricingEnvelope,
    proposed_price: Decimal | None,
) -> PricingInterpretation:
    return PricingInterpretation(
        contract_version=CONTRACT_VERSION,
        status=status,
        recommended_price=None,
        minimum_financially_acceptable=None,
        authorized_negotiation_floor=None,
        upper_recommended_price=None,
        proposed_price=proposed_price,
        management_approval_required=False,
        reasons=reasons,
        evidence_digests=_evidence_digests(envelope),
        calculation_digest=None,
    )


def _evidence_digests(envelope: LuminaryPricingEnvelope) -> tuple[str, ...]:
    return tuple(sorted(item.evidence_digest for item in envelope.evidence))


def _digest_required(value: str) -> None:
    if len(value) != 64 or any(
        character not in "0123456789abcdef" for character in value
    ):
        raise ValueError("evidence digest must be lowercase SHA-256")


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
