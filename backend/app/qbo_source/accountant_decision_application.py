"""Governed, non-posting application contract for QBO accountant decisions.

The contract turns independently approved decision-register rows into immutable
opening-control proposals.  It deliberately has no database or Journal service
dependency: a receipt proves what may be presented to a later authorized
isolated admission, never that a financial adjustment was posted.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from decimal import Decimal, DecimalException
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

AR_FAMILY = "accounts_receivable_control"
PAYMENT_FAMILY = "payment"
HOLD_TREATMENT = "HOLD_PENDING_ACCOUNTANT"

ALLOWED_TREATMENTS = {
    AR_FAMILY: frozenset(
        {
            HOLD_TREATMENT,
            "RECONCILE_VERIFIED_PAYMENT_APPLICATIONS",
            "PRESERVE_UNAPPLIED_CUSTOMER_CREDITS",
            "APPROVED_OPENING_CONTROL_ADJUSTMENT",
        }
    ),
    PAYMENT_FAMILY: frozenset(
        {
            HOLD_TREATMENT,
            "APPLY_TO_VERIFIED_EXISTING_INVOICE",
            "RETAIN_AS_UNAPPLIED_CUSTOMER_RECEIPT_OR_CREDIT",
            "RECLASSIFY_NON_CUSTOMER_RECEIPT",
            "PROVEN_DUPLICATE_VOID_OR_REFUND",
        }
    ),
}


class DecisionApplicationSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DecisionPopulationScope(DecisionApplicationSchema):
    company_id: str = Field(min_length=1, max_length=160)
    realm_id: str = Field(min_length=1, max_length=160)
    source_run_id: str = Field(min_length=1, max_length=200)
    package_identity: str = Field(min_length=1, max_length=200)
    source_population_version: str = Field(min_length=1, max_length=120)
    source_record_count: int = Field(gt=0)
    accounting_date_cutoff: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    source_manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    population_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    accountant_register_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class ApprovedDecisionInput(DecisionApplicationSchema):
    decision_id: str = Field(min_length=1, max_length=200)
    family: str = Field(min_length=1, max_length=80)
    decision_version: int = Field(ge=1)
    register_decision_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_identities: tuple[str, ...] = Field(min_length=1)
    amount: Decimal = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    selected_treatment: str = Field(min_length=1, max_length=120)
    treatment_evidence: dict[str, object] = Field(default_factory=dict)
    financial_consequence: str = Field(min_length=1, max_length=1_000)
    accountant_actor_reference: str | None = Field(default=None, max_length=200)
    accountant_approval_reference: str | None = Field(default=None, max_length=240)
    accountant_approved_at: datetime | None = None
    independent_approver_reference: str | None = Field(default=None, max_length=200)
    independent_approval_reference: str | None = Field(default=None, max_length=240)
    independently_approved_at: datetime | None = None

    @model_validator(mode="after")
    def unique_source_identities(self) -> ApprovedDecisionInput:
        if any(not value.strip() for value in self.source_identities):
            raise ValueError("source identities must be non-empty")
        return self


class DecisionApplicationRequest(DecisionApplicationSchema):
    contract: str = "all-county-qbo-accountant-decision-application/v1"
    scope: DecisionPopulationScope
    decisions: tuple[ApprovedDecisionInput, ...] = Field(min_length=1)


class DecisionApplicationItem(DecisionApplicationSchema):
    decision_id: str
    family: str
    decision_version: int
    source_identities: tuple[str, ...]
    amount: Decimal
    currency: str
    selected_treatment: str
    disposition: str
    blockers: tuple[str, ...]
    proposal: dict[str, object] | None
    decision_binding_digest: str


class DecisionApplicationReceipt(DecisionApplicationSchema):
    contract: str
    scope: DecisionPopulationScope
    state: str
    ready_count: int
    held_count: int
    items: tuple[DecisionApplicationItem, ...]
    request_digest: str
    receipt_digest: str
    external_mutation: bool = False
    qbo_write_authority: str = "none"
    journal_creation_authority: str = "none"
    migration_completion_authority: str = "none"


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _text(value: object, field: str) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    result = value.strip()
    if field.endswith("digest") and re.fullmatch(r"[0-9a-f]{64}", result) is None:
        return None
    return result


def _required_treatment_evidence(decision: ApprovedDecisionInput) -> tuple[str, ...]:
    evidence = decision.treatment_evidence
    treatment = decision.selected_treatment
    required: tuple[str, ...]
    if treatment == "RECONCILE_VERIFIED_PAYMENT_APPLICATIONS":
        required = (
            "payment_application_register_digest",
            "reconciled_payment_count",
            "reconciled_payment_amount",
        )
    elif treatment == "PRESERVE_UNAPPLIED_CUSTOMER_CREDITS":
        required = ("unapplied_control_digest", "customer_binding_register_digest")
    elif treatment == "APPROVED_OPENING_CONTROL_ADJUSTMENT":
        required = (
            "debit_account_id",
            "credit_account_id",
            "opening_control_amount",
            "accountant_offset_rationale_digest",
        )
    elif treatment == "APPLY_TO_VERIFIED_EXISTING_INVOICE":
        required = (
            "native_invoice_id",
            "provider_invoice_id",
            "application_evidence_digest",
            "application_amount",
        )
    elif treatment == "RETAIN_AS_UNAPPLIED_CUSTOMER_RECEIPT_OR_CREDIT":
        required = ("native_customer_id", "customer_binding_digest")
    elif treatment == "RECLASSIFY_NON_CUSTOMER_RECEIPT":
        required = (
            "source_account_id",
            "offset_account_id",
            "classification_evidence_digest",
        )
    elif treatment == "PROVEN_DUPLICATE_VOID_OR_REFUND":
        required = (
            "provider_transaction_id",
            "duplicate_or_reversal_evidence_digest",
            "treatment_kind",
        )
    else:
        return ()
    missing = []
    for field in required:
        value = evidence.get(field)
        if field.endswith("_digest"):
            present = _text(value, "digest") is not None
        elif field.endswith("_amount"):
            try:
                present = Decimal(str(value)) == decision.amount
            except (DecimalException, TypeError, ValueError):
                present = False
        elif field.endswith("_count"):
            present = (
                isinstance(value, int) and not isinstance(value, bool) and value > 0
            )
        else:
            present = _text(value, field) is not None
        if not present:
            missing.append(field)
    if treatment == "APPROVED_OPENING_CONTROL_ADJUSTMENT" and (
        evidence.get("debit_account_id") == evidence.get("credit_account_id")
    ):
        missing.append("distinct_opening_control_accounts")
    if treatment == "PROVEN_DUPLICATE_VOID_OR_REFUND" and evidence.get(
        "treatment_kind"
    ) not in {"duplicate_exclusion", "provider_void", "refund_liability_only"}:
        missing.append("supported_treatment_kind")
    return tuple(sorted(set(missing)))


def _approval_blockers(decision: ApprovedDecisionInput) -> list[str]:
    blockers: list[str] = []
    approvals = (
        decision.accountant_actor_reference,
        decision.accountant_approval_reference,
        decision.accountant_approved_at,
        decision.independent_approver_reference,
        decision.independent_approval_reference,
        decision.independently_approved_at,
    )
    if any(value is None for value in approvals):
        blockers.append("APPROVAL_EVIDENCE_INCOMPLETE")
    elif decision.accountant_actor_reference == decision.independent_approver_reference:
        blockers.append("INDEPENDENT_APPROVER_REQUIRED")
    dates = (decision.accountant_approved_at, decision.independently_approved_at)
    if any(value is not None and value.tzinfo is None for value in dates):
        blockers.append("APPROVAL_TIMESTAMP_NOT_TIMEZONE_AWARE")
    return blockers


def preview_accountant_decision_application(
    request: DecisionApplicationRequest,
) -> DecisionApplicationReceipt:
    """Return isolated-admission proposals while holding invalid rows independently."""
    decision_counts = Counter(item.decision_id for item in request.decisions)
    source_counts = Counter(
        identity
        for item in request.decisions
        for identity in set(item.source_identities)
    )
    items: list[DecisionApplicationItem] = []
    for decision in request.decisions:
        blockers = _approval_blockers(decision)
        allowed = ALLOWED_TREATMENTS.get(decision.family)
        if allowed is None:
            blockers.append("UNSUPPORTED_DECISION_FAMILY")
        elif decision.selected_treatment not in allowed:
            blockers.append("UNSUPPORTED_TREATMENT")
        if decision.selected_treatment == HOLD_TREATMENT:
            blockers.append("ACCOUNTANT_TREATMENT_NOT_SELECTED")
        if decision.currency != "USD":
            blockers.append("UNSUPPORTED_CURRENCY")
        if decision_counts[decision.decision_id] != 1:
            blockers.append("CONFLICTING_DECISION_IDENTITY")
        if len(set(decision.source_identities)) != len(decision.source_identities):
            blockers.append("DUPLICATE_SOURCE_IDENTITY_WITHIN_DECISION")
        if any(source_counts[identity] != 1 for identity in decision.source_identities):
            blockers.append("SOURCE_IDENTITY_ASSIGNED_TO_MULTIPLE_DECISIONS")
        missing = _required_treatment_evidence(decision)
        if missing:
            blockers.extend(f"MISSING_OR_INVALID:{field}" for field in missing)
        blockers = sorted(set(blockers))
        binding = {
            "scope": request.scope.model_dump(mode="json"),
            "decision": decision.model_dump(mode="json"),
        }
        binding_digest = _digest(binding)
        proposal: dict[str, Any] | None = None
        if not blockers:
            proposal = {
                "contract": "accounting-opening-exception-proposal/v1",
                "package_identity": request.scope.package_identity,
                "population_version": request.scope.source_population_version,
                "decision_id": decision.decision_id,
                "decision_version": decision.decision_version,
                "family": decision.family,
                "source_identities": list(decision.source_identities),
                "amount": format(decision.amount, "f"),
                "currency": decision.currency,
                "selected_treatment": decision.selected_treatment,
                "treatment_evidence": decision.treatment_evidence,
                "financial_consequence": decision.financial_consequence,
                "register_decision_digest": decision.register_decision_digest,
                "source_evidence_digest": decision.source_evidence_digest,
                "decision_binding_digest": binding_digest,
                "next_authority": "SEPARATE_ISOLATED_OPENING_CONTROL_ADMISSION",
                "journal_created": False,
                "accounting_posted": False,
                "migration_complete": False,
            }
            proposal["proposal_digest"] = _digest(proposal)
        items.append(
            DecisionApplicationItem(
                decision_id=decision.decision_id,
                family=decision.family,
                decision_version=decision.decision_version,
                source_identities=decision.source_identities,
                amount=decision.amount,
                currency=decision.currency,
                selected_treatment=decision.selected_treatment,
                disposition=("READY_FOR_ISOLATED_ADMISSION" if proposal else "HELD"),
                blockers=tuple(blockers),
                proposal=proposal,
                decision_binding_digest=binding_digest,
            )
        )
    ready_count = sum(
        item.disposition == "READY_FOR_ISOLATED_ADMISSION" for item in items
    )
    request_digest = _digest(request.model_dump(mode="json"))
    state = (
        "READY_WITH_INDEPENDENT_HOLDS"
        if ready_count and ready_count != len(items)
        else "READY_FOR_ISOLATED_ADMISSION"
        if ready_count == len(items)
        else "HELD_FOR_ACCOUNTANT_OR_EVIDENCE"
    )
    unsigned = {
        "contract": "all-county-qbo-accountant-decision-application-receipt/v1",
        "scope": request.scope.model_dump(mode="json"),
        "state": state,
        "ready_count": ready_count,
        "held_count": len(items) - ready_count,
        "items": [item.model_dump(mode="json") for item in items],
        "request_digest": request_digest,
        "external_mutation": False,
        "qbo_write_authority": "none",
        "journal_creation_authority": "none",
        "migration_completion_authority": "none",
    }
    return DecisionApplicationReceipt(
        contract="all-county-qbo-accountant-decision-application-receipt/v1",
        scope=request.scope,
        state=state,
        ready_count=ready_count,
        held_count=len(items) - ready_count,
        items=tuple(items),
        request_digest=request_digest,
        receipt_digest=_digest(unsigned),
        external_mutation=False,
        qbo_write_authority="none",
        journal_creation_authority="none",
        migration_completion_authority="none",
    )


def verify_decision_application_receipt(
    receipt: DecisionApplicationReceipt,
) -> None:
    unsigned = receipt.model_dump(mode="json", exclude={"receipt_digest"})
    if _digest(unsigned) != receipt.receipt_digest:
        raise ValueError("accountant_decision_application_receipt_digest_mismatch")
    if (
        receipt.external_mutation
        or receipt.qbo_write_authority != "none"
        or receipt.journal_creation_authority != "none"
        or receipt.migration_completion_authority != "none"
    ):
        raise ValueError("accountant_decision_application_authority_invalid")
