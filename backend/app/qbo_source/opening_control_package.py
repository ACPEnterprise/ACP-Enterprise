"""Build a sealed, non-posting opening-control authority from approved evidence.

This module deliberately stops before database admission or journal creation.  Its
output is the server-owned document consumed by :class:`SealedOpeningPackageAdapter`.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.accounting.opening_controls import (
    OpeningControlPreviewRequest,
    SubledgerItem,
    TrialBalanceLine,
)
from app.qbo_source.accountant_decision_application import (
    DecisionApplicationReceipt,
    verify_decision_application_receipt,
)


class OpeningPackageError(ValueError):
    """The supplied evidence cannot authorize an opening-control package."""


class OpeningPackageSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


class OpeningActorAuthority(OpeningPackageSchema):
    preparer_reference: str = Field(min_length=1, max_length=200)
    approver_reference: str = Field(min_length=1, max_length=200)
    poster_reference: str = Field(min_length=1, max_length=200)
    authority_evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def separate_duties(self) -> OpeningActorAuthority:
        if len(
            {
                self.preparer_reference,
                self.approver_reference,
                self.poster_reference,
            }
        ) != 3:
            raise ValueError("opening preparer, approver, and poster must differ")
        return self


class OpeningAccountMapping(OpeningPackageSchema):
    source_identity: str = Field(min_length=1, max_length=200)
    native_account_id: str = Field(min_length=1, max_length=200)
    account_type: str = Field(min_length=1, max_length=80)
    mapping_evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class SealedTrialBalanceLine(OpeningPackageSchema):
    source_identity: str = Field(min_length=1, max_length=200)
    account_type: str = Field(min_length=1, max_length=80)
    equity_category: str | None = None
    debit: Decimal = Field(default=Decimal(0), ge=0)
    credit: Decimal = Field(default=Decimal(0), ge=0)
    source_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def one_sided(self) -> SealedTrialBalanceLine:
        if (self.debit == 0) == (self.credit == 0):
            raise ValueError("sealed trial-balance lines must contain exactly one side")
        return self


class SealedTrialBalanceEvidence(OpeningPackageSchema):
    contract: Literal["qbo-sealed-trial-balance/v1"] = "qbo-sealed-trial-balance/v1"
    company_id: str = Field(min_length=1, max_length=160)
    branch_id: str | None = Field(default=None, max_length=160)
    realm_id: str = Field(min_length=1, max_length=160)
    package_identity: str = Field(min_length=1, max_length=200)
    source_version: str = Field(min_length=1, max_length=80)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    cutoff_at: datetime
    cutoff_timezone: str = Field(min_length=1, max_length=80)
    acquired_at: datetime
    source_as_of: datetime
    source_manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    population_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    lines: tuple[SealedTrialBalanceLine, ...] = Field(min_length=2)
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def complete_and_sealed(self) -> SealedTrialBalanceEvidence:
        if any(
            value.tzinfo is None
            for value in (self.cutoff_at, self.acquired_at, self.source_as_of)
        ):
            raise ValueError("sealed trial-balance timestamps must be timezone-aware")
        unsigned = self.model_dump(mode="json", exclude={"evidence_digest"})
        if canonical_digest(unsigned) != self.evidence_digest:
            raise ValueError("sealed trial-balance evidence digest mismatch")
        debits = sum((line.debit for line in self.lines), Decimal(0))
        credits = sum((line.credit for line in self.lines), Decimal(0))
        if debits != credits:
            raise ValueError("sealed trial balance must balance without a plug")
        return self


class SealedSubledgerEvidence(OpeningPackageSchema):
    contract: Literal["qbo-sealed-opening-subledger/v1"] = (
        "qbo-sealed-opening-subledger/v1"
    )
    family: Literal["AR", "AP"]
    company_id: str = Field(min_length=1, max_length=160)
    branch_id: str | None = Field(default=None, max_length=160)
    realm_id: str = Field(min_length=1, max_length=160)
    package_identity: str = Field(min_length=1, max_length=200)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    cutoff_at: datetime
    source_manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    population_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    control_source_identity: str = Field(min_length=1, max_length=200)
    native_control_account_id: str = Field(min_length=1, max_length=200)
    control_balance: Decimal = Field(ge=0)
    control_mapping_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_items: tuple[SubledgerItem, ...] = ()
    native_items: tuple[SubledgerItem, ...] = ()
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def complete_and_sealed(self) -> SealedSubledgerEvidence:
        if self.cutoff_at.tzinfo is None:
            raise ValueError("sealed subledger cutoff must be timezone-aware")
        unsigned = self.model_dump(mode="json", exclude={"evidence_digest"})
        if canonical_digest(unsigned) != self.evidence_digest:
            raise ValueError("sealed subledger evidence digest mismatch")
        identities = [item.source_identity for item in self.source_items]
        if len(identities) != len(set(identities)):
            raise ValueError("sealed subledger source identities must be unique")
        if any(item.as_of != self.cutoff_at for item in self.source_items):
            raise ValueError("sealed subledger evidence must share the exact cutoff")
        if sum((item.open_amount for item in self.source_items), Decimal(0)) != (
            self.control_balance
        ):
            raise ValueError("sealed subledger does not tie to its control balance")
        return self


class OpeningControlPackageBuildRequest(OpeningPackageSchema):
    contract: Literal["qbo-opening-control-package-build/v1"] = (
        "qbo-opening-control-package-build/v1"
    )
    decision_receipt: DecisionApplicationReceipt
    trial_balance: SealedTrialBalanceEvidence
    ar: SealedSubledgerEvidence
    ap: SealedSubledgerEvidence
    account_mappings: tuple[OpeningAccountMapping, ...] = Field(min_length=2)
    actors: OpeningActorAuthority


def _line_from_source(
    line: SealedTrialBalanceLine,
    mapping: OpeningAccountMapping,
    source_version: str,
) -> TrialBalanceLine:
    return TrialBalanceLine(
        source_identity=mapping.native_account_id,
        account_type=mapping.account_type,
        equity_category=line.equity_category,
        debit=line.debit,
        credit=line.credit,
        source_version=source_version,
        source_digest=canonical_digest(
            {
                "source_line": line.model_dump(mode="json"),
                "mapping": mapping.model_dump(mode="json"),
            }
        ),
    )


def build_opening_control_authority(
    request: OpeningControlPackageBuildRequest,
) -> dict[str, object]:
    """Build a deterministic authority document without creating accounting facts."""
    try:
        verify_decision_application_receipt(request.decision_receipt)
    except ValueError as error:
        raise OpeningPackageError(str(error)) from error

    scope = request.decision_receipt.scope
    tb = request.trial_balance
    ar = request.ar
    ap = request.ap
    if ar.family != "AR" or ap.family != "AP":
        raise OpeningPackageError("AR and AP sealed evidence families are required")
    lineage = {
        (
            value.company_id,
            value.branch_id,
            value.realm_id,
            value.package_identity,
            value.currency,
            value.cutoff_at,
            value.source_manifest_digest,
            value.population_digest,
        )
        for value in (tb, ar, ap)
    }
    if len(lineage) != 1:
        raise OpeningPackageError("sealed opening evidence lineage conflicts")
    if (
        tb.company_id != scope.company_id
        or tb.realm_id != scope.realm_id
        or tb.package_identity != scope.package_identity
        or tb.source_manifest_digest != scope.source_manifest_digest
        or tb.population_digest != scope.population_digest
        or tb.cutoff_at.date().isoformat() != scope.accounting_date_cutoff
        or tb.currency != "USD"
    ):
        raise OpeningPackageError("decision receipt and sealed evidence lineage conflict")

    mapping_by_source: dict[str, OpeningAccountMapping] = {}
    for mapping in request.account_mappings:
        if mapping.source_identity in mapping_by_source:
            raise OpeningPackageError("duplicate opening account mapping")
        mapping_by_source[mapping.source_identity] = mapping
    source_ids = {line.source_identity for line in tb.lines}
    if source_ids != set(mapping_by_source):
        raise OpeningPackageError("every trial-balance line requires one exact mapping")
    if any(
        mapping_by_source[line.source_identity].account_type != line.account_type
        for line in tb.lines
    ):
        raise OpeningPackageError("opening account mapping type conflicts")

    lines: tuple[TrialBalanceLine, ...] = tuple(
        _line_from_source(
            line, mapping_by_source[line.source_identity], tb.source_version
        )
        for line in tb.lines
    )
    mapping_by_native = {
        mapping.native_account_id: mapping for mapping in request.account_mappings
    }
    adjustment_lines: list[TrialBalanceLine] = []
    for item in request.decision_receipt.items:
        proposal = item.proposal
        if (
            item.disposition != "READY_FOR_ISOLATED_ADMISSION"
            or proposal is None
            or item.selected_treatment != "APPROVED_OPENING_CONTROL_ADJUSTMENT"
        ):
            continue
        evidence = proposal.get("treatment_evidence")
        if not isinstance(evidence, dict):
            raise OpeningPackageError("approved opening adjustment evidence is incomplete")
        debit_account = evidence.get("debit_account_id")
        credit_account = evidence.get("credit_account_id")
        if not isinstance(debit_account, str) or not isinstance(credit_account, str):
            raise OpeningPackageError("approved opening adjustment accounts are invalid")
        debit_mapping = mapping_by_native.get(debit_account)
        credit_mapping = mapping_by_native.get(credit_account)
        if debit_mapping is None or credit_mapping is None:
            raise OpeningPackageError("approved opening adjustment account is not mapped")
        amount = item.amount
        line_digest = canonical_digest(
            {
                "decision_binding_digest": item.decision_binding_digest,
                "proposal_digest": proposal.get("proposal_digest"),
                "treatment_evidence": evidence,
            }
        )
        adjustment_lines.extend(
            (
                TrialBalanceLine(
                    source_identity=debit_account,
                    account_type=debit_mapping.account_type,
                    debit=amount,
                    source_version=f"decision:{item.decision_version}",
                    source_digest=line_digest,
                ),
                TrialBalanceLine(
                    source_identity=credit_account,
                    account_type=credit_mapping.account_type,
                    credit=amount,
                    source_version=f"decision:{item.decision_version}",
                    source_digest=line_digest,
                ),
            )
        )
    lines = lines + tuple(adjustment_lines)
    debits = sum((line.debit for line in lines), Decimal(0))
    credits = sum((line.credit for line in lines), Decimal(0))
    if debits != credits:
        raise OpeningPackageError("proposed native opening lines are not balanced")

    held = tuple(
        {
            "decision_id": item.decision_id,
            "family": item.family,
            "amount": format(item.amount, "f"),
            "currency": item.currency,
            "blockers": list(item.blockers),
            "decision_binding_digest": item.decision_binding_digest,
        }
        for item in request.decision_receipt.items
        if item.disposition == "HELD"
    )
    ready_proposals = tuple(
        item.proposal
        for item in request.decision_receipt.items
        if item.disposition == "READY_FOR_ISOLATED_ADMISSION"
    )
    if any(proposal is None for proposal in ready_proposals):
        raise OpeningPackageError("approved decision proposal is incomplete")

    payload = OpeningControlPreviewRequest(
        realm_id=tb.realm_id,
        package_identity=tb.package_identity,
        source_version=tb.source_version,
        cutoff_at=tb.cutoff_at,
        cutoff_timezone=tb.cutoff_timezone,
        acquired_at=tb.acquired_at,
        source_as_of=tb.source_as_of,
        source_manifest_digest=tb.source_manifest_digest,
        trial_balance=lines,
        ar_control_balance=ar.control_balance,
        ap_control_balance=ap.control_balance,
        source_ar=ar.source_items,
        native_ar=ar.native_items,
        source_ap=ap.source_items,
        native_ap=ap.native_items,
    ).model_dump(mode="json")
    payload_digest = canonical_digest(payload)
    authority = {
        "contract": "qbo-sealed-opening-control-authority/v1",
        "output_mode": "PROTECTED_CUSTODY_NON_POSTING",
        "company_id": tb.company_id,
        "branch_id": tb.branch_id,
        "realm_id": tb.realm_id,
        "package_identity": tb.package_identity,
        "currency": tb.currency,
        "cutoff_at": tb.cutoff_at.isoformat(),
        "source_manifest_digest": tb.source_manifest_digest,
        "population_digest": tb.population_digest,
        "decision_receipt_digest": request.decision_receipt.receipt_digest,
        "trial_balance_evidence_digest": tb.evidence_digest,
        "ar_evidence_digest": ar.evidence_digest,
        "ap_evidence_digest": ap.evidence_digest,
        "account_mappings": [
            mapping.model_dump(mode="json") for mapping in request.account_mappings
        ],
        "control_mappings": [
            {
                "family": evidence.family,
                "source_identity": evidence.control_source_identity,
                "native_account_id": evidence.native_control_account_id,
                "control_mapping_digest": evidence.control_mapping_digest,
            }
            for evidence in (ar, ap)
        ],
        "approved_decision_proposals": list(ready_proposals),
        "unresolved_holds": list(held),
        "authority_separation": request.actors.model_dump(mode="json"),
        "authority_state": "SEPARATE_RUNTIME_APPROVAL_AND_POSTING_REQUIRED",
        "journal_created": False,
        "accounting_posted": False,
        "external_mutation": False,
        "opening_control_request": payload,
        "opening_control_request_digest": payload_digest,
    }
    authority["authority_digest"] = canonical_digest(authority)
    return authority


def verify_opening_control_authority(document: dict[str, object]) -> None:
    declared = document.get("authority_digest")
    if not isinstance(declared, str):
        raise OpeningPackageError("opening authority digest is missing")
    unsigned = {key: value for key, value in document.items() if key != "authority_digest"}
    if canonical_digest(unsigned) != declared:
        raise OpeningPackageError("opening authority digest mismatch")
    if (
        document.get("contract") != "qbo-sealed-opening-control-authority/v1"
        or document.get("output_mode") != "PROTECTED_CUSTODY_NON_POSTING"
        or document.get("journal_created") is not False
        or document.get("accounting_posted") is not False
        or document.get("external_mutation") is not False
        or document.get("authority_state")
        != "SEPARATE_RUNTIME_APPROVAL_AND_POSTING_REQUIRED"
    ):
        raise OpeningPackageError("opening authority grants unsupported authority")
    payload = document.get("opening_control_request")
    if not isinstance(payload, dict):
        raise OpeningPackageError("opening control request is missing")
    if canonical_digest(payload) != document.get("opening_control_request_digest"):
        raise OpeningPackageError("opening control request digest mismatch")
    OpeningControlPreviewRequest.model_validate(payload)
