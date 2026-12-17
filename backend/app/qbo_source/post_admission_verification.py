"""Canonical, evidence-only verification for a completed QBO native migration.

This module deliberately does not query or mutate accounting state.  The
protected runtime must first capture authenticated, checksum-bound readback
evidence.  This verifier then proves whether that evidence supports the much
stronger ``NATIVE_MIGRATION_VERIFIED`` claim.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


class NativeMigrationVerificationError(ValueError):
    pass


REQUIRED_CONTROL_IDS = (
    "general_ledger",
    "trial_balance",
    "profit_and_loss",
    "balance_sheet",
    "cash_flow",
    "accounts_receivable",
    "accounts_payable",
    "opening_balances",
)

# This is a contract surface, not a historical-population count.  Adding a
# supported accounting family must extend this list before a new migration can
# be described as complete.
REQUIRED_FAMILY_IDS = (
    "account",
    "customer",
    "vendor",
    "invoice",
    "payment",
    "bill",
    "vendor_credit",
    "credit_memo",
    "refund_receipt",
    "deposit",
    "transfer",
    "purchase",
    "journal_entry",
    "bill_payment",
    "check",
    "sales_receipt",
    "credit_card_payment",
    "tax_payment",
    "item",
    "class",
    "department",
    "term",
    "payment_method",
    "tax_agency",
    "employee",
    "purchase_order",
    "time_activity",
)

_HEX64 = re.compile(r"[0-9a-f]{64}")
_GIT_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_MONEY_QUANTUM = Decimal("0.01")


def canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise NativeMigrationVerificationError(f"{label}_invalid")
    return value


def _sequence(value: object, label: str) -> Sequence[object]:
    if not isinstance(value, list):
        raise NativeMigrationVerificationError(f"{label}_invalid")
    return value


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise NativeMigrationVerificationError(f"{label}_invalid")
    return value


def _digest(value: object, label: str) -> str:
    result = _text(value, label)
    if _HEX64.fullmatch(result) is None:
        raise NativeMigrationVerificationError(f"{label}_invalid")
    return result


def _count(value: object, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise NativeMigrationVerificationError(f"{label}_invalid")
    return value


def _money(value: object, label: str) -> Decimal:
    if isinstance(value, (bool, float)) or value is None:
        raise NativeMigrationVerificationError(f"{label}_invalid")
    try:
        raw = Decimal(str(value))
        result = raw.quantize(_MONEY_QUANTUM)
    except (InvalidOperation, ValueError) as error:
        raise NativeMigrationVerificationError(f"{label}_invalid") from error
    if not result.is_finite() or raw != result:
        raise NativeMigrationVerificationError(f"{label}_invalid")
    return result


def _money_text(value: Decimal) -> str:
    return format(value, ".2f")


def _instant(value: object, label: str) -> datetime:
    try:
        instant = datetime.fromisoformat(_text(value, label))
    except ValueError as error:
        raise NativeMigrationVerificationError(f"{label}_invalid") from error
    if instant.tzinfo is None:
        raise NativeMigrationVerificationError(f"{label}_invalid")
    return instant


def _scope(value: Mapping[str, object]) -> dict[str, object]:
    cutoff = _text(value.get("accounting_date_cutoff"), "accounting_date_cutoff")
    try:
        parsed = date.fromisoformat(cutoff)
    except ValueError as error:
        raise NativeMigrationVerificationError("accounting_date_cutoff_invalid") from error
    if parsed.isoformat() != cutoff:
        raise NativeMigrationVerificationError("accounting_date_cutoff_invalid")
    currency = _text(value.get("currency"), "currency")
    if re.fullmatch(r"[A-Z]{3}", currency) is None:
        raise NativeMigrationVerificationError("currency_invalid")
    candidate_sha = _text(value.get("candidate_sha"), "candidate_sha")
    if _GIT_SHA.fullmatch(candidate_sha) is None:
        raise NativeMigrationVerificationError("candidate_sha_invalid")
    return {
        "company_id": _text(value.get("company_id"), "company_id"),
        "branch_id": _text(value.get("branch_id"), "branch_id"),
        "source_run_id": _text(value.get("source_run_id"), "source_run_id"),
        "accounting_date_cutoff": cutoff,
        "currency": currency,
        "candidate_sha": candidate_sha,
        "package_receipt_sha256": _digest(
            value.get("package_receipt_sha256"), "package_receipt_sha256"
        ),
        "admission_run_id": _text(value.get("admission_run_id"), "admission_run_id"),
        "admission_completion_receipt_digest": _digest(
            value.get("admission_completion_receipt_digest"),
            "admission_completion_receipt_digest",
        ),
        "population_authority_version": _text(
            value.get("population_authority_version"),
            "population_authority_version",
        ),
        "population_authority_digest": _digest(
            value.get("population_authority_digest"),
            "population_authority_digest",
        ),
    }


def _authentication(value: Mapping[str, object]) -> dict[str, object]:
    if value.get("state") != "AUTHENTICATED_READBACK":
        raise NativeMigrationVerificationError("readback_not_authenticated")
    return {
        "state": "AUTHENTICATED_READBACK",
        "prepared_by": _text(value.get("prepared_by"), "prepared_by"),
        "captured_at": _text(value.get("captured_at"), "captured_at"),
        "authenticated_session_receipt_digest": _digest(
            value.get("authenticated_session_receipt_digest"),
            "authenticated_session_receipt_digest",
        ),
        "runtime_identity_digest": _digest(
            value.get("runtime_identity_digest"), "runtime_identity_digest"
        ),
    }


def _normalize_controls(
    values: Sequence[object], *, scope: Mapping[str, object]
) -> tuple[list[dict[str, object]], list[str]]:
    controls: dict[str, dict[str, object]] = {}
    issues: list[str] = []
    for raw in values:
        value = _mapping(raw, "control")
        identity = _text(value.get("control_id"), "control_id")
        if identity in controls:
            raise NativeMigrationVerificationError(f"duplicate_control:{identity}")
        source_total = _money(value.get("authoritative_source_total"), "source_total")
        native_total = _money(value.get("native_total"), "native_total")
        variance = _money(value.get("variance"), "variance")
        unexplained = _money(
            value.get("unexplained_variance"), "unexplained_variance"
        )
        quality_state = _text(value.get("quality_state"), "quality_state")
        control = {
            "control_id": identity,
            "authoritative_source_total": _money_text(source_total),
            "native_total": _money_text(native_total),
            "variance": _money_text(variance),
            "unexplained_variance": _money_text(unexplained),
            "quality_state": quality_state,
            "report_checksum": _digest(
                value.get("report_checksum"), "report_checksum"
            ),
            "source_evidence_digest": _digest(
                value.get("source_evidence_digest"), "source_evidence_digest"
            ),
            "cutoff": _text(value.get("cutoff"), "control_cutoff"),
            "currency": _text(value.get("currency"), "control_currency"),
            "branch_id": _text(value.get("branch_id"), "control_branch_id"),
        }
        controls[identity] = control
        if native_total - source_total != variance:
            issues.append(f"{identity}:declared_variance_mismatch")
        if variance != 0:
            issues.append(f"{identity}:nonzero_variance")
        if unexplained != 0:
            issues.append(f"{identity}:unexplained_variance")
        if quality_state != "COMPLETE_RECONCILED":
            issues.append(f"{identity}:report_not_complete_reconciled")
        if control["cutoff"] != scope["accounting_date_cutoff"]:
            issues.append(f"{identity}:cutoff_mismatch")
        if control["currency"] != scope["currency"]:
            issues.append(f"{identity}:currency_mismatch")
        if control["branch_id"] != scope["branch_id"]:
            issues.append(f"{identity}:branch_mismatch")
    for identity in REQUIRED_CONTROL_IDS:
        if identity not in controls:
            issues.append(f"{identity}:required_control_missing")
    for identity in controls:
        if identity not in REQUIRED_CONTROL_IDS:
            issues.append(f"{identity}:unexpected_control")
    return [controls[key] for key in sorted(controls)], issues


def _normalize_families(
    values: Sequence[object], *, required_families: Sequence[object]
) -> tuple[list[dict[str, object]], list[str]]:
    declared_required = [_text(value, "required_family") for value in required_families]
    if len(declared_required) != len(set(declared_required)):
        raise NativeMigrationVerificationError("duplicate_required_family")
    issues: list[str] = []
    if set(declared_required) != set(REQUIRED_FAMILY_IDS):
        issues.append("required_family_contract_incomplete")
    families: dict[str, dict[str, object]] = {}
    for raw in values:
        value = _mapping(raw, "family_disposition")
        identity = _text(value.get("family_id"), "family_id")
        if identity in families:
            raise NativeMigrationVerificationError(f"duplicate_family:{identity}")
        source = _count(value.get("source_count"), "source_count")
        admitted = _count(value.get("admitted_count"), "admitted_count")
        held = _count(value.get("held_count"), "held_count")
        explained = _count(
            value.get("explained_hold_count"), "explained_hold_count"
        )
        approved = _count(
            value.get("approved_exception_count"), "approved_exception_count"
        )
        unexplained = _count(
            value.get("unexplained_hold_count"), "unexplained_hold_count"
        )
        family = {
            "family_id": identity,
            "source_count": source,
            "admitted_count": admitted,
            "held_count": held,
            "explained_hold_count": explained,
            "approved_exception_count": approved,
            "unexplained_hold_count": unexplained,
            "disposition_digest": _digest(
                value.get("disposition_digest"), "disposition_digest"
            ),
        }
        families[identity] = family
        if admitted + held != source:
            issues.append(f"{identity}:population_not_disposition_complete")
        if explained + approved + unexplained != held:
            issues.append(f"{identity}:hold_accounting_mismatch")
        if unexplained:
            issues.append(f"{identity}:unexplained_holds")
    if not any(item["source_count"] for item in families.values()):
        issues.append("source_population_empty")
    for identity in REQUIRED_FAMILY_IDS:
        if identity not in families:
            issues.append(f"{identity}:required_family_missing")
    for identity in families:
        if identity not in declared_required:
            issues.append(f"{identity}:family_not_in_manifest")
    return [families[key] for key in sorted(families)], issues


def _review(
    value: Mapping[str, object], *, subject_digest: str, prepared_by: str
) -> tuple[dict[str, object], list[str]]:
    reviewer = _text(value.get("reviewed_by"), "reviewed_by")
    result: dict[str, object] = {
        "decision": _text(value.get("decision"), "review_decision"),
        "reviewed_by": reviewer,
        "reviewed_at": _text(value.get("reviewed_at"), "reviewed_at"),
        "reviewed_evidence_digest": _digest(
            value.get("reviewed_evidence_digest"), "reviewed_evidence_digest"
        ),
        "reviewer_session_receipt_digest": _digest(
            value.get("reviewer_session_receipt_digest"),
            "reviewer_session_receipt_digest",
        ),
    }
    declared_attestation = _digest(
        value.get("reviewer_attestation_digest"), "reviewer_attestation_digest"
    )
    expected_attestation = canonical_digest(result | {"subject_digest": subject_digest})
    result["reviewer_attestation_digest"] = declared_attestation
    issues: list[str] = []
    if result["decision"] != "APPROVED":
        issues.append("independent_review_not_approved")
    if reviewer.strip().casefold() == prepared_by.strip().casefold():
        issues.append("independent_reviewer_not_distinct")
    if result["reviewed_evidence_digest"] != subject_digest:
        issues.append("independent_review_subject_mismatch")
    if declared_attestation != expected_attestation:
        issues.append("independent_review_attestation_mismatch")
    return result, issues


def build_native_migration_verification(
    value: Mapping[str, object],
) -> dict[str, object]:
    """Build a canonical result from authenticated, immutable readback evidence."""

    if value.get("contract") != "twelvehats.qbo-native-migration-verification-input.v1":
        raise NativeMigrationVerificationError("verification_input_contract_invalid")
    if value.get("state") != "AUTHENTICATED_NATIVE_READBACK":
        raise NativeMigrationVerificationError("verification_input_state_invalid")
    scope = _scope(_mapping(value.get("scope"), "scope"))
    authentication = _authentication(
        _mapping(value.get("authentication"), "authentication")
    )
    controls, control_issues = _normalize_controls(
        _sequence(value.get("controls"), "controls"), scope=scope
    )
    required_families = _sequence(
        value.get("required_families"), "required_families"
    )
    families, family_issues = _normalize_families(
        _sequence(value.get("family_dispositions"), "family_dispositions"),
        required_families=required_families,
    )
    subject = {
        "contract": value["contract"],
        "state": value["state"],
        "scope": scope,
        "authentication": authentication,
        "required_families": sorted(str(item) for item in required_families),
        "controls": controls,
        "family_dispositions": families,
    }
    subject_digest = canonical_digest(subject)
    if _digest(value.get("readback_digest"), "readback_digest") != subject_digest:
        raise NativeMigrationVerificationError("authenticated_readback_digest_mismatch")
    review, review_issues = _review(
        _mapping(value.get("independent_review"), "independent_review"),
        subject_digest=subject_digest,
        prepared_by=str(authentication["prepared_by"]),
    )
    if review["reviewer_session_receipt_digest"] == authentication[
        "authenticated_session_receipt_digest"
    ]:
        review_issues.append("independent_review_session_reused")
    if _instant(review["reviewed_at"], "reviewed_at") < _instant(
        authentication["captured_at"], "captured_at"
    ):
        review_issues.append("independent_review_predates_readback")
    issues = sorted(set(control_issues + family_issues + review_issues))
    state = "NATIVE_MIGRATION_VERIFIED" if not issues else "REVIEW_REQUIRED"
    receipt: dict[str, object] = {
        "contract": "twelvehats.qbo-native-migration-verification-receipt.v1",
        "state": state,
        "scope": scope,
        "authentication": authentication,
        "readback_digest": subject_digest,
        "controls": controls,
        "family_dispositions": families,
        "independent_review": review,
        "issues": issues,
        "zero_unexplained_variance": not issues,
        "disposition_complete": not family_issues,
        "external_mutation": False,
        "financial_posting_authority": "none",
        "qbo_write_authority": "none",
    }
    receipt["verification_digest"] = canonical_digest(receipt)
    return receipt
