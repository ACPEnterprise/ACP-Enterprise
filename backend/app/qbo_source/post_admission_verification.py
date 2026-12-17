"""Canonical, evidence-only verification for a completed QBO native migration.

This module deliberately does not query or mutate accounting state.  The
protected runtime must first capture authenticated, checksum-bound readback
evidence.  This verifier then proves whether that evidence supports the much
stronger ``NATIVE_MIGRATION_VERIFIED`` claim.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .family_universe import (
    APPROVED_NON_ACCOUNTING_FAMILIES,
    AUTHORITY_EVIDENCE_FAMILIES,
    NON_ACCOUNTING_POLICY_REASON_CODES,
    canonical_family,
)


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
    "company_info",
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
    "estimate",
    "attachable",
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
        raise NativeMigrationVerificationError(
            "accounting_date_cutoff_invalid"
        ) from error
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
        "collector_receipt_digest": _digest(
            value.get("collector_receipt_digest"), "collector_receipt_digest"
        ),
    }


def _sealed_receipt(
    value: object, *, label: str, required_state: str
) -> dict[str, object]:
    """Validate a canonical receipt instead of trusting a caller-supplied hash."""

    raw = _mapping(value, label)
    contract = _text(raw.get("contract"), f"{label}_contract")
    state = _text(raw.get("state"), f"{label}_state")
    subject = dict(_mapping(raw.get("subject"), f"{label}_subject"))
    declared_subject_digest = _digest(
        raw.get("subject_digest"), f"{label}_subject_digest"
    )
    expected_subject_digest = canonical_digest(subject)
    if declared_subject_digest != expected_subject_digest:
        raise NativeMigrationVerificationError(f"{label}_subject_digest_mismatch")
    declared_receipt_digest = _digest(
        raw.get("receipt_digest"), f"{label}_receipt_digest"
    )
    canonical_receipt = {
        "contract": contract,
        "state": state,
        "subject": subject,
        "subject_digest": declared_subject_digest,
    }
    if declared_receipt_digest != canonical_digest(canonical_receipt):
        raise NativeMigrationVerificationError(f"{label}_receipt_digest_mismatch")
    if state != required_state:
        raise NativeMigrationVerificationError(f"{label}_state_invalid")
    return canonical_receipt | {"receipt_digest": declared_receipt_digest}


def _authority_receipts(
    value: Mapping[str, object], *, scope: Mapping[str, object]
) -> tuple[dict[str, dict[str, object]], list[str]]:
    issues: list[str] = []
    receipts = {
        "admission_completion": _sealed_receipt(
            value.get("admission_completion"),
            label="admission_completion_receipt",
            required_state="COMPLETED",
        ),
        "family_readiness": _sealed_receipt(
            value.get("family_readiness"),
            label="family_readiness_receipt",
            required_state="COMPLETE",
        ),
        "native_application_plan": _sealed_receipt(
            value.get("native_application_plan"),
            label="native_application_plan_receipt",
            required_state="REVIEWED",
        ),
        "native_application_execution": _sealed_receipt(
            value.get("native_application_execution"),
            label="native_application_execution_receipt",
            required_state="COMPLETED",
        ),
    }
    admission_subject = receipts["admission_completion"]["subject"]
    readiness_subject = receipts["family_readiness"]["subject"]
    plan_subject = receipts["native_application_plan"]["subject"]
    execution_subject = receipts["native_application_execution"]["subject"]
    assert isinstance(admission_subject, dict)
    assert isinstance(readiness_subject, dict)
    assert isinstance(plan_subject, dict)
    assert isinstance(execution_subject, dict)
    expected_scope = {
        "company_id": scope["company_id"],
        "branch_id": scope["branch_id"],
        "package_receipt_sha256": scope["package_receipt_sha256"],
        "admission_run_id": scope["admission_run_id"],
        "population_authority_digest": scope["population_authority_digest"],
    }
    for name, subject in (
        ("admission_completion", admission_subject),
        ("family_readiness", readiness_subject),
        ("native_application_plan", plan_subject),
        ("native_application_execution", execution_subject),
    ):
        for key, expected in expected_scope.items():
            if subject.get(key) != expected:
                issues.append(f"{name}:{key}_mismatch")
    if (
        receipts["admission_completion"]["receipt_digest"]
        != scope["admission_completion_receipt_digest"]
    ):
        issues.append("admission_completion:scope_digest_mismatch")
    if (
        readiness_subject.get("admission_completion_receipt_digest")
        != receipts["admission_completion"]["receipt_digest"]
    ):
        issues.append("family_readiness:admission_receipt_mismatch")
    if (
        plan_subject.get("family_readiness_receipt_digest")
        != receipts["family_readiness"]["receipt_digest"]
    ):
        issues.append("native_application_plan:readiness_receipt_mismatch")
    if (
        execution_subject.get("native_application_plan_receipt_digest")
        != receipts["native_application_plan"]["receipt_digest"]
    ):
        issues.append("native_application_execution:plan_receipt_mismatch")
    _digest(
        execution_subject.get("execution_receipt_digest"),
        "native_application_execution_receipt_execution_digest",
    )
    _digest(
        execution_subject.get("event_chain_root"),
        "native_application_execution_event_chain_root",
    )
    completed_event_count = execution_subject.get("completed_event_count")
    if not isinstance(completed_event_count, int) or completed_event_count < 1:
        issues.append("native_application_execution:completed_event_count_invalid")
    return receipts, issues


def _source_bytes(value: object, label: str) -> bytes:
    encoded = _text(value, label)
    try:
        return base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise NativeMigrationVerificationError(f"{label}_invalid") from error


def _report_receipts(
    values: Sequence[object], *, scope: Mapping[str, object], collector_digest: str
) -> dict[str, dict[str, object]]:
    receipts: dict[str, dict[str, object]] = {}
    for raw in values:
        sealed = _sealed_receipt(
            raw, label="report_receipt", required_state="PINNED_AUTHENTICATED"
        )
        subject = sealed["subject"]
        assert isinstance(subject, dict)
        identity = _text(subject.get("control_id"), "report_control_id")
        if identity in receipts:
            raise NativeMigrationVerificationError(
                f"duplicate_report_receipt:{identity}"
            )
        manifest = dict(_mapping(subject.get("report_manifest"), "report_manifest"))
        source_manifest = dict(
            _mapping(subject.get("source_manifest"), "source_manifest")
        )
        source_bytes = _source_bytes(
            subject.get("source_bytes_b64"), "source_bytes_b64"
        )
        if _digest(
            subject.get("report_checksum"), "report_checksum"
        ) != canonical_digest(manifest):
            raise NativeMigrationVerificationError("report_manifest_checksum_mismatch")
        if _digest(
            subject.get("source_evidence_digest"), "source_evidence_digest"
        ) != canonical_digest(source_manifest):
            raise NativeMigrationVerificationError("source_manifest_digest_mismatch")
        if (
            _digest(source_manifest.get("source_bytes_sha256"), "source_bytes_sha256")
            != hashlib.sha256(source_bytes).hexdigest()
        ):
            raise NativeMigrationVerificationError("source_bytes_digest_mismatch")
        for key in ("company_id", "branch_id"):
            if (
                manifest.get(key) != scope[key]
                or source_manifest.get(key) != scope[key]
            ):
                raise NativeMigrationVerificationError(f"report_{key}_mismatch")
        if subject.get("collector_receipt_digest") != collector_digest:
            raise NativeMigrationVerificationError("report_collector_receipt_mismatch")
        receipts[identity] = sealed
    return receipts


def _normalize_controls(
    values: Sequence[object],
    *,
    scope: Mapping[str, object],
    report_receipts: Mapping[str, Mapping[str, object]],
) -> tuple[list[dict[str, object]], list[str]]:
    controls: dict[str, dict[str, object]] = {}
    issues: list[str] = []
    for raw in values:
        value = _mapping(raw, "control")
        identity = _text(value.get("control_id"), "control_id")
        if identity in controls:
            raise NativeMigrationVerificationError(f"duplicate_control:{identity}")
        report_receipt = report_receipts.get(identity)
        if report_receipt is None:
            issues.append(f"{identity}:pinned_report_receipt_missing")
            continue
        if value.get("report_receipt_digest") != report_receipt["receipt_digest"]:
            issues.append(f"{identity}:report_receipt_digest_mismatch")
        subject = report_receipt["subject"]
        assert isinstance(subject, Mapping)
        manifest = _mapping(subject.get("report_manifest"), "report_manifest")
        source_manifest = _mapping(subject.get("source_manifest"), "source_manifest")
        source_total = _money(
            source_manifest.get("authoritative_source_total"), "source_total"
        )
        native_total = _money(manifest.get("native_total"), "native_total")
        variance = native_total - source_total
        unexplained = _money(
            manifest.get("unexplained_variance"), "unexplained_variance"
        )
        quality_state = _text(manifest.get("quality_state"), "quality_state")
        control = {
            "control_id": identity,
            "authoritative_source_total": _money_text(source_total),
            "native_total": _money_text(native_total),
            "variance": _money_text(variance),
            "unexplained_variance": _money_text(unexplained),
            "quality_state": quality_state,
            "report_checksum": _digest(
                subject.get("report_checksum"), "report_checksum"
            ),
            "source_evidence_digest": _digest(
                subject.get("source_evidence_digest"), "source_evidence_digest"
            ),
            "report_receipt_digest": report_receipt["receipt_digest"],
            "cutoff": _text(manifest.get("cutoff"), "control_cutoff"),
            "currency": _text(manifest.get("currency"), "control_currency"),
            "branch_id": _text(manifest.get("branch_id"), "control_branch_id"),
        }
        controls[identity] = control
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
    values: Sequence[object],
    *,
    required_families: Sequence[object],
    authority_receipts: Mapping[str, Mapping[str, object]],
) -> tuple[list[dict[str, object]], list[str]]:
    declared_required = [
        canonical_family(_text(value, "required_family"))
        for value in required_families
    ]
    if len(declared_required) != len(set(declared_required)):
        raise NativeMigrationVerificationError("duplicate_required_family")
    issues: list[str] = []
    if set(declared_required) != set(REQUIRED_FAMILY_IDS):
        issues.append("required_family_contract_incomplete")
    families: dict[str, dict[str, object]] = {}
    for raw in values:
        value = _mapping(raw, "family_disposition")
        identity = canonical_family(_text(value.get("family_id"), "family_id"))
        if identity in families:
            raise NativeMigrationVerificationError(f"duplicate_family:{identity}")
        source = _count(value.get("source_count"), "source_count")
        native_applied = _count(
            value.get("native_applied_count"), "native_applied_count"
        )
        verified_bound = _count(
            value.get("verified_existing_bound_count"), "verified_existing_bound_count"
        )
        approved_non_admissible = _count(
            value.get("approved_non_admissible_count"), "approved_non_admissible_count"
        )
        held = _count(value.get("held_count"), "held_count")
        explained = _count(value.get("explained_hold_count"), "explained_hold_count")
        approved = _count(
            value.get("approved_exception_count"), "approved_exception_count"
        )
        unexplained = _count(
            value.get("unexplained_hold_count"), "unexplained_hold_count"
        )
        records = []
        seen_records: set[str] = set()
        for record_raw in _sequence(
            value.get("record_dispositions"), "record_dispositions"
        ):
            record = _mapping(record_raw, "record_disposition")
            record_key = _text(record.get("record_key"), "record_key")
            if record_key in seen_records:
                raise NativeMigrationVerificationError("duplicate_record_disposition")
            seen_records.add(record_key)
            disposition = _text(record.get("disposition"), "record_disposition_state")
            if disposition not in {
                "NATIVE_APPLIED",
                "VERIFIED_EXISTING_BOUND",
                "APPROVED_NON_ADMISSIBLE",
                "HELD",
            }:
                raise NativeMigrationVerificationError(
                    "record_disposition_state_invalid"
                )
            records.append(
                {
                    "record_key": record_key,
                    "disposition": disposition,
                    "evidence_receipt_digest": _digest(
                        record.get("evidence_receipt_digest"),
                        "record_evidence_receipt_digest",
                    ),
                }
            )
        records.sort(key=lambda item: str(item["record_key"]))
        computed_disposition_digest = canonical_digest(records)
        policy_receipt: dict[str, object] | None = None
        if approved_non_admissible:
            policy_receipt = _sealed_receipt(
                value.get("non_admissible_policy"),
                label="non_admissible_policy_receipt",
                required_state="APPROVED",
            )
            policy_subject = policy_receipt["subject"]
            assert isinstance(policy_subject, Mapping)
            approved_keys = sorted(
                str(item["record_key"])
                for item in records
                if item["disposition"] == "APPROVED_NON_ADMISSIBLE"
            )
            if policy_subject.get("family_id") != identity:
                issues.append(f"{identity}:non_admissible_policy_family_mismatch")
            if policy_subject.get("approved_record_keys") != approved_keys:
                issues.append(f"{identity}:non_admissible_policy_population_mismatch")
            if not policy_subject.get("reason_code"):
                issues.append(f"{identity}:non_admissible_policy_reason_missing")
            expected_reason = NON_ACCOUNTING_POLICY_REASON_CODES.get(identity)
            if expected_reason and policy_subject.get("reason_code") != expected_reason:
                issues.append(f"{identity}:non_admissible_policy_reason_invalid")
        elif value.get("non_admissible_policy") is not None:
            issues.append(f"{identity}:unexpected_non_admissible_policy")
        family = {
            "family_id": identity,
            "source_count": source,
            "native_applied_count": native_applied,
            "verified_existing_bound_count": verified_bound,
            "approved_non_admissible_count": approved_non_admissible,
            "held_count": held,
            "explained_hold_count": explained,
            "approved_exception_count": approved,
            "unexplained_hold_count": unexplained,
            "record_dispositions": records,
            "disposition_digest": computed_disposition_digest,
            "non_admissible_policy": policy_receipt,
        }
        families[identity] = family
        if (
            _digest(value.get("disposition_digest"), "disposition_digest")
            != computed_disposition_digest
        ):
            issues.append(f"{identity}:disposition_digest_mismatch")
        if len(records) != source:
            issues.append(f"{identity}:record_population_mismatch")
        if native_applied + verified_bound + approved_non_admissible + held != source:
            issues.append(f"{identity}:population_not_disposition_complete")
        if explained + approved + unexplained != held:
            issues.append(f"{identity}:hold_accounting_mismatch")
        if unexplained:
            issues.append(f"{identity}:unexplained_holds")
        expected_counts = {
            "NATIVE_APPLIED": native_applied,
            "VERIFIED_EXISTING_BOUND": verified_bound,
            "APPROVED_NON_ADMISSIBLE": approved_non_admissible,
            "HELD": held,
        }
        for state, expected in expected_counts.items():
            if sum(item["disposition"] == state for item in records) != expected:
                issues.append(f"{identity}:{state.casefold()}_count_mismatch")
        if held:
            issues.append(f"{identity}:native_application_incomplete")
        if (
            source
            and native_applied + verified_bound == 0
            and approved_non_admissible != source
        ):
            issues.append(f"{identity}:native_population_not_applied_or_bound")
        if identity in AUTHORITY_EVIDENCE_FAMILIES and (
            native_applied != 0
            or verified_bound != source
            or approved_non_admissible != 0
            or held != 0
        ):
            issues.append(f"{identity}:authority_evidence_not_verified_bound")
        if identity in APPROVED_NON_ACCOUNTING_FAMILIES and (
            native_applied != 0
            or verified_bound != 0
            or approved_non_admissible != source
            or held != 0
        ):
            issues.append(f"{identity}:non_accounting_disposition_invalid")
    if not any(item["source_count"] for item in families.values()):
        issues.append("source_population_empty")
    for identity in REQUIRED_FAMILY_IDS:
        if identity not in families:
            issues.append(f"{identity}:required_family_missing")
    for identity in families:
        if identity not in declared_required:
            issues.append(f"{identity}:family_not_in_manifest")
    readiness_subject = authority_receipts["family_readiness"]["subject"]
    plan_subject = authority_receipts["native_application_plan"]["subject"]
    execution_subject = authority_receipts["native_application_execution"]["subject"]
    assert isinstance(readiness_subject, Mapping)
    assert isinstance(plan_subject, Mapping)
    assert isinstance(execution_subject, Mapping)
    canonical_digests = {
        key: value["disposition_digest"] for key, value in families.items()
    }
    for name, subject in (
        ("family_readiness", readiness_subject),
        ("native_application_plan", plan_subject),
        ("native_application_execution", execution_subject),
    ):
        if subject.get("family_disposition_digests") != canonical_digests:
            issues.append(f"{name}:family_disposition_digests_mismatch")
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
    authority_receipts, authority_issues = _authority_receipts(
        _mapping(value.get("authority_receipts"), "authority_receipts"), scope=scope
    )
    report_receipts = _report_receipts(
        _sequence(value.get("report_receipts"), "report_receipts"),
        scope=scope,
        collector_digest=str(authentication["collector_receipt_digest"]),
    )
    raw_controls = _sequence(value.get("controls"), "controls")
    controls, control_issues = _normalize_controls(
        raw_controls,
        scope=scope,
        report_receipts=report_receipts,
    )
    required_families = _sequence(value.get("required_families"), "required_families")
    raw_families = _sequence(value.get("family_dispositions"), "family_dispositions")
    families, family_issues = _normalize_families(
        raw_families,
        required_families=required_families,
        authority_receipts=authority_receipts,
    )
    authenticated_subject = {
        "contract": value["contract"],
        "state": value["state"],
        "scope": scope,
        "authentication": authentication,
        "authority_receipts": authority_receipts,
        "report_receipts": [report_receipts[key] for key in sorted(report_receipts)],
        "required_families": sorted(str(item) for item in required_families),
        "controls": sorted(
            (dict(_mapping(item, "control")) for item in raw_controls),
            key=lambda item: str(item.get("control_id")),
        ),
        "family_dispositions": sorted(
            (dict(_mapping(item, "family_disposition")) for item in raw_families),
            key=lambda item: str(item.get("family_id")),
        ),
    }
    authenticated_subject_digest = canonical_digest(authenticated_subject)
    if (
        _digest(value.get("readback_digest"), "readback_digest")
        != authenticated_subject_digest
    ):
        raise NativeMigrationVerificationError("authenticated_readback_digest_mismatch")
    review, review_issues = _review(
        _mapping(value.get("independent_review"), "independent_review"),
        subject_digest=authenticated_subject_digest,
        prepared_by=str(authentication["prepared_by"]),
    )
    if (
        review["reviewer_session_receipt_digest"]
        == authentication["authenticated_session_receipt_digest"]
    ):
        review_issues.append("independent_review_session_reused")
    if _instant(review["reviewed_at"], "reviewed_at") < _instant(
        authentication["captured_at"], "captured_at"
    ):
        review_issues.append("independent_review_predates_readback")
    issues = sorted(
        set(authority_issues + control_issues + family_issues + review_issues)
    )
    state = "NATIVE_MIGRATION_VERIFIED" if not issues else "REVIEW_REQUIRED"
    receipt: dict[str, object] = {
        "contract": "twelvehats.qbo-native-migration-verification-receipt.v1",
        "state": state,
        "scope": scope,
        "authentication": authentication,
        "authority_receipts": authority_receipts,
        "report_receipts": [report_receipts[key] for key in sorted(report_receipts)],
        "readback_digest": authenticated_subject_digest,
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
