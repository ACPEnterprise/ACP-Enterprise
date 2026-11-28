from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from app.lia.intelligent_estimating import (
    REQUIRED_PRICING_INPUTS,
    ClauseStatus,
    CommissionProjection,
    CommissionState,
    EstimateClauseVersion,
    EvidenceState,
    InterpretationStatus,
    LuminaryPricingEnvelope,
    PricingEvidence,
    PricingOutcomeObservation,
    TechnicianGoalProgress,
    UpsellAssociation,
    assemble_estimate_language,
    clause_digest,
    eligible_upsells,
    interpret_pricing,
    learning_admission,
    sales_coaching_summary,
)

NOW = datetime(2026, 11, 28, 20, tzinfo=timezone.utc)
DIGEST = "a" * 64


def evidence(
    key: str, state: EvidenceState = EvidenceState.VERIFIED
) -> PricingEvidence:
    return PricingEvidence(
        key=key,
        state=state,
        value=Decimal(1) if state is EvidenceState.VERIFIED else None,
        unit="USD" if "capacity" not in key and "rate" not in key else "ratio",
        source="luminary"
        if key
        not in {
            "current_sales_pace",
            "technician_capacity",
            "estimate_conversion_rate",
            "cash_collection_timing",
        }
        else "beacon",
        evidence_digest=(key.encode().hex() + "0" * 64)[:64],
        observed_at=NOW if state is EvidenceState.VERIFIED else None,
    )


def envelope(**changes) -> LuminaryPricingEnvelope:
    value = LuminaryPricingEnvelope(
        company_id="company-1",
        branch_id="branch-1",
        price_book_item_id="service-1",
        currency="USD",
        minimum_financially_acceptable=Decimal(9450),
        management_approval_below=Decimal(9700),
        recommended_price=Decimal(9950),
        upper_recommended_price=Decimal(10555),
        evidence=tuple(evidence(key) for key in sorted(REQUIRED_PRICING_INPUTS)),
        policy_version="management-pricing-1",
        policy_digest=DIGEST,
        engine_version="luminary-pricing-1",
        calculation_digest="b" * 64,
        calculated_at=NOW,
        expires_at=NOW + timedelta(hours=4),
        management_approved_policy=True,
    )
    return replace(value, **changes)


def test_lia_interprets_luminary_limits_without_recalculation() -> None:
    result = interpret_pricing(
        envelope(), now=NOW + timedelta(minutes=5), proposed_price=Decimal(9800)
    )
    assert result.status is InterpretationStatus.READY
    assert result.recommended_price == Decimal(9950)
    assert result.minimum_financially_acceptable == Decimal(9450)
    assert result.authorized_negotiation_floor == Decimal(9700)
    assert result.upper_recommended_price == Decimal(10555)
    assert not result.management_approval_required
    assert result.mutation_authority == "none"


def test_lia_fails_closed_and_revenue_shortfall_never_overrides_minimum() -> None:
    incomplete = envelope(evidence=envelope().evidence[:-1])
    blocked = interpret_pricing(incomplete, now=NOW)
    assert blocked.status is InterpretationStatus.SOURCE_MISSING
    assert blocked.recommended_price is None

    below = interpret_pricing(envelope(), now=NOW, proposed_price=Decimal(9000))
    assert below.status is InterpretationStatus.BELOW_FINANCIAL_MINIMUM
    assert below.management_approval_required
    assert "revenue_shortfall_cannot_override_financial_minimum" in below.reasons

    stale = interpret_pricing(envelope(), now=NOW + timedelta(days=1))
    assert stale.status is InterpretationStatus.SOURCE_STALE
    assert stale.calculation_digest is None


def test_luminary_envelope_rejects_inconsistent_price_boundaries() -> None:
    with pytest.raises(ValueError, match="boundaries"):
        envelope(recommended_price=Decimal(9000))


def clause(
    clause_id: str,
    kind: str,
    body: str,
    *,
    mandatory: bool = False,
    questions: tuple[str, ...] = (),
) -> EstimateClauseVersion:
    digest = clause_digest(
        clause_id=clause_id,
        version=1,
        kind=kind,
        title=clause_id,
        body=body,
        mandatory=mandatory,
        required_answers=questions,
    )
    return EstimateClauseVersion(
        clause_id=clause_id,
        version=1,
        kind=kind,
        title=clause_id,
        body=body,
        status=ClauseStatus.APPROVED,
        mandatory=mandatory,
        required_answers=questions,
        approved_by="manager-1",
        approved_at=NOW,
        content_digest=digest,
    )


def test_estimate_language_uses_approved_mandatory_versions_and_freezes_acceptance() -> (
    None
):
    clauses = (
        clause(
            "payment", "payment_terms", "Payment is due as approved.", mandatory=True
        ),
        clause(
            "permit",
            "permitting",
            "Permit responsibility follows the approved scope.",
            questions=("permit_required",),
        ),
    )
    snapshot = assemble_estimate_language(
        library_version="library-1",
        clauses=clauses,
        selected_clause_ids=frozenset({"permit"}),
        job_answers={},
    )
    assert snapshot.clause_versions == (("payment", 1), ("permit", 1))
    assert snapshot.unanswered_questions == ("permit_required",)
    assert (
        assemble_estimate_language(
            library_version="library-2",
            clauses=(),
            selected_clause_ids=frozenset(),
            job_answers={},
            accepted_snapshot=snapshot,
        )
        is snapshot
    )


def test_upsells_require_condition_approval_profit_and_no_duplicate_item() -> None:
    allowed = UpsellAssociation(
        base_item_id="base",
        candidate_item_id="camera",
        relationship="complementary",
        required_condition="line_condition_requires_camera",
        customer_benefit="Confirms the repair scope.",
        incremental_price=Decimal(250),
        incremental_labor_cost=Decimal(50),
        incremental_material_cost=Decimal(10),
        incremental_commission_cost=Decimal(15),
        minimum_incremental_profit=Decimal(100),
        policy_digest=DIGEST,
        management_approved=True,
    )
    unprofitable = replace(
        allowed, candidate_item_id="unprofitable", incremental_price=Decimal(100)
    )
    duplicate = replace(allowed, candidate_item_id="base")
    result = eligible_upsells(
        (allowed, allowed, unprofitable, duplicate),
        base_item_ids=frozenset({"base"}),
        observed_conditions=frozenset({"line_condition_requires_camera"}),
    )
    assert result == (allowed,)


def test_sales_coaching_separates_revenue_and_commission_states() -> None:
    progress = TechnicianGoalProgress(
        period="daily",
        goal_amount=Decimal(2000),
        booked_revenue=Decimal(1800),
        completed_revenue=Decimal(1200),
        collected_revenue=Decimal(900),
        currency="USD",
        commissions=(
            CommissionProjection(
                amount=Decimal(100),
                currency="USD",
                state=CommissionState.PROJECTED,
                policy_version="commission-1",
                policy_digest=DIGEST,
            ),
            CommissionProjection(
                amount=Decimal(60),
                currency="USD",
                state=CommissionState.PAYABLE,
                policy_version="commission-1",
                policy_digest=DIGEST,
            ),
        ),
        source_digest=DIGEST,
    )
    private = sales_coaching_summary(progress, financial_detail_authorized=False)
    assert "goal" not in private and "commissions" not in private
    detailed = sales_coaching_summary(progress, financial_detail_authorized=True)
    assert detailed["booked"] == "1800"
    assert detailed["completed"] == "1200"
    assert detailed["collected"] == "900"
    assert detailed["commissions"] == {
        "projected": "100",
        "earned": "0",
        "approved": "0",
        "payable": "60",
    }


def test_learning_requires_verified_complete_financial_outcomes() -> None:
    observation = PricingOutcomeObservation(
        recommendation_digest=DIGEST,
        estimate_snapshot_digest="b" * 64,
        outcome="accepted",
        actual_job_cost=Decimal(500),
        collected_amount=Decimal(1000),
        collection_days=3,
        realized_profit=Decimal(500),
        evidence_state=EvidenceState.VERIFIED,
        evidence_digests=("c" * 64,),
    )
    accepted = learning_admission(observation)
    assert accepted["admitted"] is True
    assert accepted["automatic_policy_change"] is False
    blocked = learning_admission(replace(observation, actual_job_cost=None))
    assert blocked["admitted"] is False
