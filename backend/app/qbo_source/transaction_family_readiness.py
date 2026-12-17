"""Deterministic readiness projection for historical QBO transaction evidence.

This module is deliberately evidence-only.  It can describe which governed
step an exact source record is ready for, but it cannot grant admission,
posting, provider-write, or native-financial mutation authority.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path

from .admission_authority import QboAdmissionAuthority
from .family_universe import (
    APPROVED_NON_ACCOUNTING_FAMILIES,
    AUTHORITY_EVIDENCE_FAMILIES,
    canonical_family,
)


class QboTransactionFamilyReadinessError(ValueError):
    pass


READINESS_STATES = (
    "HOLD",
    "EVIDENCE_ADMISSION_READY",
    "NATIVE_APPLICATION_READY",
    "NATIVE_APPLICATION_VERIFIED",
)
_STATE_RANK = {state: rank for rank, state in enumerate(READINESS_STATES)}
_HEX64 = re.compile(r"[0-9a-f]{64}")

# A receipt can cover more than one source family (for example CreditMemo and
# RefundReceipt), but every record still has its own source identity and state.
NATIVE_FINANCIAL_APPLICATION_FAMILIES = frozenset(
    {
        "invoice",
        "payment",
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
    }
)

# These master records have governed native identities, but their readiness
# only authorizes a later exact-identity verification operation.  It does not
# authorize creating or changing the master record.
NATIVE_MASTER_VERIFICATION_FAMILIES = frozenset(
    {
        "item",
        "class",
        "department",
        "term",
        "payment_method",
        "tax_agency",
    }
)

# No governed native target contract exists for these source families in this
# candidate.  Exact evidence is still valuable and must be represented, but it
# may never advance beyond evidence admission readiness.
EVIDENCE_ONLY_FAMILIES = frozenset(
    {
        "employee",
        "purchase_order",
        "time_activity",
    }
    | AUTHORITY_EVIDENCE_FAMILIES
    | APPROVED_NON_ACCOUNTING_FAMILIES
)

SUPPORTED_EVIDENCE_FAMILIES = frozenset(
    NATIVE_FINANCIAL_APPLICATION_FAMILIES
    | NATIVE_MASTER_VERIFICATION_FAMILIES
    | EVIDENCE_ONLY_FAMILIES
)


def family_application_disposition(family: str) -> tuple[str, str]:
    family = canonical_family(family)
    if family in NATIVE_FINANCIAL_APPLICATION_FAMILIES:
        return "NATIVE_FINANCIAL_APPLICATION", "NATIVE_APPLICATION_VERIFIED"
    if family in NATIVE_MASTER_VERIFICATION_FAMILIES:
        return "NATIVE_MASTER_IDENTITY_VERIFICATION", "NATIVE_APPLICATION_VERIFIED"
    if family in EVIDENCE_ONLY_FAMILIES:
        if family in AUTHORITY_EVIDENCE_FAMILIES:
            return "AUTHORITY_EVIDENCE_ONLY", "EVIDENCE_ADMISSION_READY"
        if family in APPROVED_NON_ACCOUNTING_FAMILIES:
            return (
                "APPROVED_NON_ACCOUNTING_NON_ADMISSIBLE",
                "EVIDENCE_ADMISSION_READY",
            )
        return "EVIDENCE_ONLY_NO_GOVERNED_NATIVE_TARGET", "EVIDENCE_ADMISSION_READY"
    return "UNSUPPORTED", "HOLD"


def canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _digest(value: object, label: str) -> str:
    if not isinstance(value, str) or _HEX64.fullmatch(value) is None:
        raise QboTransactionFamilyReadinessError(f"{label}_invalid")
    return value


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise QboTransactionFamilyReadinessError(f"{label}_invalid")
    return value.strip()


def _sequence(value: object, label: str) -> Sequence[object]:
    if not isinstance(value, list):
        raise QboTransactionFamilyReadinessError(f"{label}_invalid")
    return value


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise QboTransactionFamilyReadinessError(f"{label}_invalid")
    return value


def _optional_digest(value: object, label: str) -> str | None:
    if value is None:
        return None
    return _digest(value, label)


def _receipt_index(values: Sequence[object]) -> dict[str, dict[str, object]]:
    receipts: dict[str, dict[str, object]] = {}
    for raw in values:
        value = _mapping(raw, "evidence_receipt")
        identity = _text(value.get("receipt_id"), "receipt_id")
        if identity in receipts:
            raise QboTransactionFamilyReadinessError("duplicate_receipt_id")
        raw_families = [
            _text(item, "receipt_family")
            for item in _sequence(value.get("families"), "receipt_families")
        ]
        families = sorted({canonical_family(item) for item in raw_families})
        if not families or any(item not in SUPPORTED_EVIDENCE_FAMILIES for item in families):
            raise QboTransactionFamilyReadinessError("receipt_family_invalid")
        if value.get("state") != "VERIFIED_EXACT_EVIDENCE":
            raise QboTransactionFamilyReadinessError("receipt_state_invalid")
        receipt = {
            "receipt_id": identity,
            "contract": _text(value.get("contract"), "receipt_contract"),
            "receipt_digest": _digest(value.get("receipt_digest"), "receipt_digest"),
            "file_sha256": _digest(value.get("file_sha256"), "receipt_file_sha256"),
            "families": families,
            "state": "VERIFIED_EXACT_EVIDENCE",
        }
        receipts[identity] = receipt
    return receipts


def _record_state(
    value: Mapping[str, object], *, receipts: Mapping[str, Mapping[str, object]]
) -> tuple[str, list[str], dict[str, object]]:
    raw_family = _text(value.get("family"), "record_family")
    family = canonical_family(raw_family)
    provider_id = _text(value.get("provider_id"), "provider_id")
    source_digest = _digest(value.get("source_digest"), "source_digest")
    holds = sorted({_text(item, "hold_code") for item in _sequence(value.get("hold_codes", []), "hold_codes")})
    receipt_id = value.get("receipt_id")
    receipt = receipts.get(str(receipt_id)) if receipt_id is not None else None
    binding_digest = _optional_digest(value.get("binding_digest"), "binding_digest")
    dependency_digest = _optional_digest(
        value.get("dependency_digest"), "dependency_digest"
    )
    duplicate_digest = _optional_digest(
        value.get("duplicate_exclusion_digest"), "duplicate_exclusion_digest"
    )
    evidence_admission_digest = _optional_digest(
        value.get("evidence_admission_receipt_digest"),
        "evidence_admission_receipt_digest",
    )
    native_contract_digest = _optional_digest(
        value.get("native_application_contract_digest"),
        "native_application_contract_digest",
    )
    native_approval_digest = _optional_digest(
        value.get("native_application_approval_digest"),
        "native_application_approval_digest",
    )
    native_receipt_digest = _optional_digest(
        value.get("native_application_receipt_digest"),
        "native_application_receipt_digest",
    )
    native_verification_digest = _optional_digest(
        value.get("native_application_verification_digest"),
        "native_application_verification_digest",
    )
    non_admissible_policy_digest = _optional_digest(
        value.get("non_admissible_policy_receipt_digest"),
        "non_admissible_policy_receipt_digest",
    )

    issues = list(holds)
    exact_evidence = (
        family in SUPPORTED_EVIDENCE_FAMILIES
        and receipt is not None
        and family in receipt["families"]
        and binding_digest is not None
        and dependency_digest is not None
        and duplicate_digest is not None
    )
    if not exact_evidence:
        issues.append("EXACT_EVIDENCE_RECEIPT_REQUIRED")
    if (
        family in APPROVED_NON_ACCOUNTING_FAMILIES
        and non_admissible_policy_digest is None
    ):
        issues.append("NON_ADMISSIBLE_POLICY_REQUIRED")
    state = "HOLD"
    application_disposition, maximum_readiness_state = family_application_disposition(
        family
    )
    if not issues:
        state = "EVIDENCE_ADMISSION_READY"
        if (
            family not in EVIDENCE_ONLY_FAMILIES
            and evidence_admission_digest
            and native_contract_digest
            and native_approval_digest
        ):
            state = "NATIVE_APPLICATION_READY"
            if native_receipt_digest and native_verification_digest:
                state = "NATIVE_APPLICATION_VERIFIED"
    result = {
        "family": family,
        "provider_id": provider_id,
        "source_digest": source_digest,
        "readiness_state": state,
        "native_application_disposition": application_disposition,
        "maximum_readiness_state": maximum_readiness_state,
        "hold_codes": sorted(set(issues)),
        "receipt_id": str(receipt_id) if receipt is not None else None,
        "evidence_receipt_digest": receipt["receipt_digest"] if receipt else None,
        "binding_digest": binding_digest,
        "dependency_digest": dependency_digest,
        "duplicate_exclusion_digest": duplicate_digest,
        "evidence_admission_receipt_digest": evidence_admission_digest,
        "native_application_contract_digest": native_contract_digest,
        "native_application_approval_digest": native_approval_digest,
        "native_application_receipt_digest": native_receipt_digest,
        "native_application_verification_digest": native_verification_digest,
        "non_admissible_policy_receipt_digest": non_admissible_policy_digest,
    }
    result["record_readiness_digest"] = canonical_digest(result)
    return state, result["hold_codes"], result


def build_transaction_family_readiness(
    value: Mapping[str, object], *, authority: QboAdmissionAuthority
) -> dict[str, object]:
    """Build a complete readiness register for an exact admission authority.

    Missing receipt evidence is a HOLD, never inferred readiness.  A malformed
    or scope-conflicting manifest fails closed because it cannot safely be
    associated with the protected package.
    """

    if value.get("contract") != "twelvehats.qbo-transaction-family-evidence-manifest.v1":
        raise QboTransactionFamilyReadinessError("manifest_contract_invalid")
    scope = _mapping(value.get("scope"), "scope")
    expected_scope = {
        "source_manifest_sha256": authority.source_manifest_sha256,
        "family_plan_digest": authority.family_plan_digest,
        "population_authority_version": authority.population_authority_version,
        "population_authority_digest": authority.population_authority_digest,
    }
    if any(scope.get(key) != expected for key, expected in expected_scope.items()):
        raise QboTransactionFamilyReadinessError("manifest_scope_mismatch")
    unsigned = dict(value)
    manifest_digest = _digest(unsigned.pop("manifest_digest", None), "manifest_digest")
    if canonical_digest(unsigned) != manifest_digest:
        raise QboTransactionFamilyReadinessError("manifest_digest_mismatch")

    receipts = _receipt_index(_sequence(value.get("evidence_receipts"), "evidence_receipts"))
    records: list[dict[str, object]] = []
    identities: set[tuple[str, str]] = set()
    counts: Counter[tuple[str, str]] = Counter()
    source_counts: Counter[str] = Counter()
    for raw in _sequence(value.get("source_records"), "source_records"):
        state, _, record = _record_state(_mapping(raw, "source_record"), receipts=receipts)
        identity = str(record["family"]), str(record["provider_id"])
        if identity in identities:
            raise QboTransactionFamilyReadinessError("duplicate_source_identity")
        identities.add(identity)
        source_counts[identity[0]] += 1
        counts[(identity[0], state)] += 1
        records.append(record)

    family_authorities: dict[str, dict[str, object]] = {}
    for item in authority.family_authorities:
        family = canonical_family(item.family)
        current = family_authorities.get(family)
        if current is None:
            family_authorities[family] = {
                "source_count": item.source_count,
                "dispositions": {item.disposition},
            }
        else:
            current["source_count"] = int(current["source_count"]) + item.source_count
            dispositions = current["dispositions"]
            assert isinstance(dispositions, set)
            dispositions.add(item.disposition)
    for family, count in source_counts.items():
        if family not in family_authorities:
            raise QboTransactionFamilyReadinessError("family_population_mismatch")
        expected_count = int(family_authorities[family]["source_count"])
        if count < expected_count:
            raise QboTransactionFamilyReadinessError("family_population_incomplete")
        if count > expected_count:
            raise QboTransactionFamilyReadinessError("family_population_mismatch")
    # Every supported source family in the authority must be represented,
    # including records that have no evidence and therefore remain held.
    for family, family_authority in family_authorities.items():
        if family in SUPPORTED_EVIDENCE_FAMILIES and source_counts[family] != int(
            family_authority["source_count"]
        ):
            raise QboTransactionFamilyReadinessError("family_population_incomplete")

    families: list[dict[str, object]] = []
    for family in sorted(source_counts):
        state_counts = {state: counts[(family, state)] for state in READINESS_STATES}
        family_state = min(
            (state for state in READINESS_STATES if state_counts[state]),
            key=_STATE_RANK.__getitem__,
        )
        family_result = {
            "family": family,
            "source_count": source_counts[family],
            "readiness_state": family_state,
            "state_counts": state_counts,
            "family_plan_disposition": "+".join(
                sorted(str(item) for item in family_authorities[family]["dispositions"])
            ),
            "native_application_disposition": family_application_disposition(family)[0],
            "maximum_readiness_state": family_application_disposition(family)[1],
        }
        family_result["family_readiness_digest"] = canonical_digest(family_result)
        families.append(family_result)

    result: dict[str, object] = {
        "contract": "twelvehats.qbo-transaction-family-readiness-register.v1",
        "state": (
            "NATIVE_APPLICATION_VERIFIED"
            if records and all(record["readiness_state"] == "NATIVE_APPLICATION_VERIFIED" for record in records)
            else "HOLD_OR_PARTIAL_READINESS"
        ),
        "scope": expected_scope,
        "manifest_digest": manifest_digest,
        "evidence_receipts": [receipts[key] for key in sorted(receipts)],
        "families": families,
        "records": sorted(records, key=lambda item: (str(item["family"]), str(item["provider_id"]))),
        "native_financial_mutation_authority": "none",
        "financial_posting_authority": "none",
        "provider_write_authority": "none",
    }
    result["readiness_digest"] = canonical_digest(result)
    return result


def load_transaction_family_readiness(
    path: Path, *, authority: QboAdmissionAuthority
) -> dict[str, object]:
    if path.is_symlink() or not path.is_file():
        raise QboTransactionFamilyReadinessError("readiness_manifest_unavailable")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QboTransactionFamilyReadinessError("readiness_manifest_invalid") from error
    if not isinstance(value, Mapping):
        raise QboTransactionFamilyReadinessError("readiness_manifest_invalid")
    return build_transaction_family_readiness(value, authority=authority)
