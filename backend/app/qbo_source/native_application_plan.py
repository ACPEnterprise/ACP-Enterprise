"""Compile historical QBO evidence into a deterministic, no-write native plan.

The compiler is intentionally pure.  It never opens a database session and it
never grants posting authority.  Its output is a reviewable dependency graph
that a separately governed executor may consume only after candidate-bound
authorization.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation

from .family_universe import (
    APPROVED_NON_ACCOUNTING_FAMILIES,
    AUTHORITY_EVIDENCE_FAMILIES,
    canonical_family,
)


class NativeApplicationPlanError(ValueError):
    pass


_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_GIT_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CENT = Decimal("0.01")

FAMILY_OPERATION = {
    "invoice": "VERIFY_EXISTING_INVOICE",
    "bill": "VERIFY_EXISTING_BILL",
    "payment": "APPLY_AR_PAYMENT",
    "credit_memo": "APPLY_AR_CREDIT",
    "refund_receipt": "LINK_AR_REFUND",
    "deposit": "LINK_BANK_DEPOSIT",
    "transfer": "LINK_BANK_TRANSFER",
    "purchase": "PROPOSE_PURCHASE_JOURNAL",
    "journal_entry": "PROPOSE_GENERAL_JOURNAL",
    "bill_payment": "APPLY_AP_PAYMENT",
    "sales_receipt": "PROPOSE_SALES_RECEIPT_JOURNAL",
    "credit_card_payment": "PROPOSE_CREDIT_CARD_PAYMENT_JOURNAL",
    "tax_payment": "PROPOSE_TAX_PAYMENT_JOURNAL",
    "item": "VERIFY_EXISTING_ITEM",
    "class": "VERIFY_EXISTING_CLASS",
    "department": "VERIFY_EXISTING_DEPARTMENT",
    "term": "VERIFY_EXISTING_TERM",
    "payment_method": "VERIFY_EXISTING_PAYMENT_METHOD",
    "tax_agency": "VERIFY_EXISTING_TAX_AGENCY",
}

EVIDENCE_ONLY_FAMILIES = frozenset(
    {"employee", "purchase_order", "time_activity"}
    | AUTHORITY_EVIDENCE_FAMILIES
    | APPROVED_NON_ACCOUNTING_FAMILIES
)
SUPPORTED_PLAN_FAMILIES = frozenset(FAMILY_OPERATION) | EVIDENCE_ONLY_FAMILIES

_APPLICATION_OPERATIONS = {
    "APPLY_AR_PAYMENT",
    "APPLY_AR_CREDIT",
    "LINK_AR_REFUND",
    "APPLY_AP_PAYMENT",
}
_JOURNAL_OPERATIONS = {
    "PROPOSE_PURCHASE_JOURNAL",
    "PROPOSE_GENERAL_JOURNAL",
    "PROPOSE_SALES_RECEIPT_JOURNAL",
    "PROPOSE_CREDIT_CARD_PAYMENT_JOURNAL",
    "PROPOSE_TAX_PAYMENT_JOURNAL",
}
_BANK_OPERATIONS = {"LINK_BANK_DEPOSIT", "LINK_BANK_TRANSFER"}
_VERIFY_OPERATIONS = {
    "VERIFY_EXISTING_INVOICE",
    "VERIFY_EXISTING_BILL",
    "VERIFY_EXISTING_ITEM",
    "VERIFY_EXISTING_CLASS",
    "VERIFY_EXISTING_DEPARTMENT",
    "VERIFY_EXISTING_TERM",
    "VERIFY_EXISTING_PAYMENT_METHOD",
    "VERIFY_EXISTING_TAX_AGENCY",
}


def canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise NativeApplicationPlanError(f"{label}_invalid")
    return value


def _sequence(value: object, label: str) -> Sequence[object]:
    if not isinstance(value, list):
        raise NativeApplicationPlanError(f"{label}_invalid")
    return value


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise NativeApplicationPlanError(f"{label}_invalid")
    return value.strip()


def _digest(value: object, label: str) -> str:
    result = _text(value, label)
    if _HEX64.fullmatch(result) is None:
        raise NativeApplicationPlanError(f"{label}_invalid")
    return result


def _money(value: object, label: str, *, allow_zero: bool = False) -> Decimal:
    if value is None or isinstance(value, (bool, float)):
        raise NativeApplicationPlanError(f"{label}_invalid")
    try:
        raw = Decimal(str(value))
        result = raw.quantize(_CENT)
    except (InvalidOperation, ValueError) as error:
        raise NativeApplicationPlanError(f"{label}_invalid") from error
    if not result.is_finite() or result != raw or result < 0:
        raise NativeApplicationPlanError(f"{label}_invalid")
    if not allow_zero and result == 0:
        raise NativeApplicationPlanError(f"{label}_invalid")
    return result


def _money_text(value: Decimal) -> str:
    return format(value, ".2f")


def _scope(value: Mapping[str, object]) -> dict[str, object]:
    candidate = _text(value.get("candidate_sha"), "candidate_sha")
    currency = _text(value.get("currency"), "currency")
    cutoff = _text(value.get("accounting_date_cutoff"), "accounting_date_cutoff")
    if _GIT_SHA.fullmatch(candidate) is None:
        raise NativeApplicationPlanError("candidate_sha_invalid")
    if re.fullmatch(r"[A-Z]{3}", currency) is None:
        raise NativeApplicationPlanError("currency_invalid")
    if _DATE.fullmatch(cutoff) is None:
        raise NativeApplicationPlanError("accounting_date_cutoff_invalid")
    return {
        "company_id": _text(value.get("company_id"), "company_id"),
        "branch_id": _text(value.get("branch_id"), "branch_id"),
        "candidate_sha": candidate,
        "currency": currency,
        "accounting_date_cutoff": cutoff,
        "package_receipt_sha256": _digest(
            value.get("package_receipt_sha256"), "package_receipt_sha256"
        ),
        "admission_run_id": _text(
            value.get("admission_run_id"), "admission_run_id"
        ),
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


def _verify_authorities(value: Mapping[str, object], scope: Mapping[str, object]) -> dict[str, object]:
    population = _mapping(value.get("population_authority"), "population_authority")
    admission = _mapping(value.get("admission_run"), "admission_run")
    if population.get("state") != "APPROVED":
        raise NativeApplicationPlanError("population_authority_not_approved")
    if admission.get("state") != "COMPLETED":
        raise NativeApplicationPlanError("admission_run_not_complete")
    normalized = {
        "population_authority": {
            "version": _text(population.get("version"), "population_version"),
            "digest": _digest(population.get("digest"), "population_digest"),
            "artifact_sha256": _digest(
                population.get("artifact_sha256"), "population_artifact_sha256"
            ),
            "state": "APPROVED",
        },
        "admission_run": {
            "run_id": _text(admission.get("run_id"), "run_id"),
            "completion_receipt_digest": _digest(
                admission.get("completion_receipt_digest"),
                "completion_receipt_digest",
            ),
            "package_receipt_sha256": _digest(
                admission.get("package_receipt_sha256"),
                "admission_package_receipt_sha256",
            ),
            "state": "COMPLETED",
        },
    }
    if (
        normalized["population_authority"]["version"]
        != scope["population_authority_version"]
        or normalized["population_authority"]["digest"]
        != scope["population_authority_digest"]
        or normalized["admission_run"]["run_id"] != scope["admission_run_id"]
        or normalized["admission_run"]["completion_receipt_digest"]
        != scope["admission_completion_receipt_digest"]
        or normalized["admission_run"]["package_receipt_sha256"]
        != scope["package_receipt_sha256"]
    ):
        raise NativeApplicationPlanError("scope_authority_mismatch")
    return normalized


def _evidence_registry(values: Sequence[object]) -> dict[str, dict[str, object]]:
    registry: dict[str, dict[str, object]] = {}
    seen_receipts: set[str] = set()
    for raw in values:
        value = _mapping(raw, "evidence_receipt")
        family = canonical_family(
            _text(value.get("family_id"), "evidence_family_id")
        )
        if family not in SUPPORTED_PLAN_FAMILIES:
            raise NativeApplicationPlanError("evidence_family_unsupported")
        receipt = _digest(value.get("receipt_digest"), "evidence_receipt_digest")
        if receipt in seen_receipts:
            raise NativeApplicationPlanError("evidence_receipt_duplicate")
        seen_receipts.add(receipt)
        if value.get("native_mutation_authority") != "none":
            raise NativeApplicationPlanError("evidence_receipt_has_mutation_authority")
        if value.get("provider_write_authority") != "none":
            raise NativeApplicationPlanError("evidence_receipt_has_provider_authority")
        records: dict[str, str] = {}
        for record_raw in _sequence(value.get("records"), "evidence_records"):
            record = _mapping(record_raw, "evidence_record")
            source_id = _text(record.get("source_record_id"), "source_record_id")
            disposition = _text(record.get("disposition"), "evidence_disposition")
            if source_id in records:
                raise NativeApplicationPlanError("evidence_record_duplicate")
            if disposition != "EXACT_EVIDENCE_ADMITTED":
                continue
            records[source_id] = _digest(
                record.get("evidence_record_digest"), "evidence_record_digest"
            )
        registry[receipt] = {"family_id": family, "records": records}
    return registry


def _readiness_registry(
    value: Mapping[str, object], *, scope: Mapping[str, object]
) -> tuple[dict[str, dict[str, object]], str]:
    if value.get("contract") != "twelvehats.qbo-transaction-family-readiness-register.v1":
        raise NativeApplicationPlanError("readiness_register_contract_invalid")
    unsigned = dict(value)
    declared = _digest(unsigned.pop("readiness_digest", None), "readiness_digest")
    if canonical_digest(unsigned) != declared:
        raise NativeApplicationPlanError("readiness_register_digest_mismatch")
    readiness_scope = _mapping(value.get("scope"), "readiness_scope")
    if (
        readiness_scope.get("population_authority_version")
        != scope["population_authority_version"]
        or readiness_scope.get("population_authority_digest")
        != scope["population_authority_digest"]
    ):
        raise NativeApplicationPlanError("readiness_register_scope_mismatch")
    if (
        value.get("native_financial_mutation_authority") != "none"
        or value.get("financial_posting_authority") != "none"
        or value.get("provider_write_authority") != "none"
    ):
        raise NativeApplicationPlanError("readiness_register_has_mutation_authority")
    records: dict[str, dict[str, object]] = {}
    for raw in _sequence(value.get("records"), "readiness_register_records"):
        record = _mapping(raw, "readiness_register_record")
        family = canonical_family(
            _text(record.get("family"), "readiness_record_family")
        )
        provider_id = _text(record.get("provider_id"), "readiness_provider_id")
        key = f"{family}:{provider_id}"
        if key in records:
            raise NativeApplicationPlanError("readiness_register_record_duplicate")
        records[key] = {
            "state": _text(
                record.get("readiness_state"), "readiness_record_state"
            ),
            "record_readiness_digest": _digest(
                record.get("record_readiness_digest"),
                "record_readiness_digest",
            ),
            "evidence_receipt_digest": record.get("evidence_receipt_digest"),
        }
    return records, declared


def _normalize_entries(values: Sequence[object]) -> tuple[list[dict[str, object]], Decimal, Decimal]:
    entries: list[dict[str, object]] = []
    debit_total = Decimal("0.00")
    credit_total = Decimal("0.00")
    for position, raw in enumerate(values, start=1):
        value = _mapping(raw, "account_entry")
        debit = _money(value.get("debit", "0.00"), "entry_debit", allow_zero=True)
        credit = _money(value.get("credit", "0.00"), "entry_credit", allow_zero=True)
        if (debit == 0) == (credit == 0):
            raise NativeApplicationPlanError("account_entry_must_be_one_sided")
        entry = {
            "position": position,
            "account_id": _text(value.get("account_id"), "account_id"),
            "debit": _money_text(debit),
            "credit": _money_text(credit),
            "line_evidence_digest": _digest(
                value.get("line_evidence_digest"), "line_evidence_digest"
            ),
        }
        entries.append(entry)
        debit_total += debit
        credit_total += credit
    if len(entries) != len({item["line_evidence_digest"] for item in entries}):
        raise NativeApplicationPlanError("account_entry_evidence_duplicate")
    return entries, debit_total, credit_total


def _normalize_operation(
    value: Mapping[str, object],
    *,
    family: str,
    source_record_id: str,
    currency: str,
    cutoff: str,
) -> dict[str, object]:
    expected_type = FAMILY_OPERATION[family]
    if value.get("operation_type") != expected_type:
        raise NativeApplicationPlanError("family_operation_type_mismatch")
    effective_date = _text(value.get("effective_date"), "effective_date")
    operation_currency = _text(value.get("currency"), "operation_currency")
    if _DATE.fullmatch(effective_date) is None or effective_date > cutoff:
        raise NativeApplicationPlanError("operation_effective_date_invalid")
    if operation_currency != currency:
        raise NativeApplicationPlanError("operation_currency_mismatch")
    amount = _money(
        value.get("amount"),
        "operation_amount",
        allow_zero=expected_type in _VERIFY_OPERATIONS,
    )
    native_entity = value.get("native_entity")
    normalized_entity: dict[str, str] | None = None
    if native_entity is not None:
        entity = _mapping(native_entity, "native_entity")
        normalized_entity = {
            "entity_type": _text(entity.get("entity_type"), "native_entity_type"),
            "entity_id": _text(entity.get("entity_id"), "native_entity_id"),
            "version": _text(entity.get("version"), "native_entity_version"),
        }
    raw_entries = value.get("account_entries", [])
    entries, debits, credits = _normalize_entries(
        _sequence(raw_entries, "account_entries")
    )
    application: dict[str, object] | None = None
    if value.get("application") is not None:
        raw_application = _mapping(value.get("application"), "application")
        application_amount = _money(
            raw_application.get("amount"), "application_amount"
        )
        application = {
            "source_document_id": _text(
                raw_application.get("source_document_id"), "source_document_id"
            ),
            "target_document_id": _text(
                raw_application.get("target_document_id"), "target_document_id"
            ),
            "amount": _money_text(application_amount),
            "allocation_digest": _digest(
                raw_application.get("allocation_digest"), "allocation_digest"
            ),
        }
        if application_amount != amount:
            raise NativeApplicationPlanError("application_amount_mismatch")
    links: list[dict[str, object]] = []
    for position, raw in enumerate(
        _sequence(value.get("bank_links", []), "bank_links"), start=1
    ):
        link = _mapping(raw, "bank_link")
        direction = _text(link.get("direction"), "bank_link_direction")
        if direction not in {"DEBIT", "CREDIT"}:
            raise NativeApplicationPlanError("bank_link_direction_invalid")
        links.append(
            {
                "position": position,
                "native_account_id": _text(
                    link.get("native_account_id"), "native_bank_account_id"
                ),
                "source_account_id": _text(
                    link.get("source_account_id"), "source_bank_account_id"
                ),
                "direction": direction,
                "amount": _money_text(_money(link.get("amount"), "bank_link_amount")),
                "link_digest": _digest(link.get("link_digest"), "bank_link_digest"),
            }
        )
    if expected_type in _VERIFY_OPERATIONS:
        if normalized_entity is None or entries or application or links:
            raise NativeApplicationPlanError("invoice_verification_operation_invalid")
    elif expected_type in _APPLICATION_OPERATIONS:
        if application is None or entries:
            raise NativeApplicationPlanError("application_operation_invalid")
    elif expected_type in _JOURNAL_OPERATIONS:
        if not entries or debits != credits or debits != amount:
            raise NativeApplicationPlanError("journal_operation_is_not_balanced")
    elif expected_type == "LINK_BANK_DEPOSIT":
        if len(links) != 1 or Decimal(str(links[0]["amount"])) != amount:
            raise NativeApplicationPlanError("deposit_bank_link_invalid")
    elif expected_type == "LINK_BANK_TRANSFER" and (
        len(links) != 2
        or {item["direction"] for item in links} != {"DEBIT", "CREDIT"}
        or len({item["native_account_id"] for item in links}) != 2
        or any(Decimal(str(item["amount"])) != amount for item in links)
    ):
        raise NativeApplicationPlanError("transfer_bank_links_invalid")
    operation = {
        "operation_type": expected_type,
        "source_record_id": source_record_id,
        "effective_date": effective_date,
        "currency": currency,
        "amount": _money_text(amount),
        "native_entity": normalized_entity,
        "application": application,
        "account_entries": entries,
        "bank_links": links,
        "source_operation_digest": _digest(
            value.get("source_operation_digest"), "source_operation_digest"
        ),
    }
    operation["operation_digest"] = canonical_digest(operation)
    return operation


def _normalize_records(
    values: Sequence[object],
    *,
    registry: Mapping[str, Mapping[str, object]],
    readiness: Mapping[str, Mapping[str, object]],
    scope: Mapping[str, object],
) -> tuple[dict[str, dict[str, object]], list[dict[str, object]]]:
    ready: dict[str, dict[str, object]] = {}
    held: list[dict[str, object]] = []
    for raw in values:
        value = _mapping(raw, "readiness_record")
        family = canonical_family(_text(value.get("family_id"), "family_id"))
        source_id = _text(value.get("source_record_id"), "source_record_id")
        key = f"{family}:{source_id}"
        if key in ready or any(item["record_key"] == key for item in held):
            raise NativeApplicationPlanError("readiness_record_duplicate")
        if family not in SUPPORTED_PLAN_FAMILIES:
            held.append({"record_key": key, "reasons": ["UNSUPPORTED_FAMILY"]})
            continue
        readiness_record = readiness.get(key)
        declared_readiness_record_digest = _digest(
            value.get("readiness_record_digest"), "readiness_record_digest"
        )
        if family in EVIDENCE_ONLY_FAMILIES:
            if (
                readiness_record is None
                or readiness_record["record_readiness_digest"]
                != declared_readiness_record_digest
                or readiness_record["state"] != "EVIDENCE_ADMISSION_READY"
            ):
                held.append(
                    {"record_key": key, "reasons": ["RECORD_NOT_EVIDENCE_READY"]}
                )
            else:
                held.append(
                    {
                        "record_key": key,
                        "reasons": ["EVIDENCE_ONLY_NO_GOVERNED_NATIVE_TARGET"],
                    }
                )
            continue
        if (
            readiness_record is None
            or readiness_record["record_readiness_digest"]
            != declared_readiness_record_digest
            or readiness_record["state"] != "NATIVE_APPLICATION_READY"
        ):
            held.append(
                {"record_key": key, "reasons": ["RECORD_NOT_APPLICATION_READY"]}
            )
            continue
        receipt = _digest(value.get("evidence_receipt_digest"), "evidence_receipt_digest")
        record_digest = _digest(value.get("evidence_record_digest"), "evidence_record_digest")
        if readiness_record["evidence_receipt_digest"] != receipt:
            held.append(
                {"record_key": key, "reasons": ["READINESS_EVIDENCE_MISMATCH"]}
            )
            continue
        receipt_records = registry.get(receipt)
        receipt_record_map = (
            receipt_records.get("records") if receipt_records is not None else None
        )
        if (
            receipt_records is None
            or receipt_records.get("family_id") != family
            or not isinstance(receipt_record_map, Mapping)
            or receipt_record_map.get(source_id) != record_digest
        ):
            held.append({"record_key": key, "reasons": ["EVIDENCE_RECEIPT_MISMATCH"]})
            continue
        dependencies = sorted(
            {_text(item, "dependency") for item in _sequence(value.get("dependencies", []), "dependencies")}
        )
        try:
            operation = _normalize_operation(
                _mapping(value.get("proposed_operation"), "proposed_operation"),
                family=family,
                source_record_id=source_id,
                currency=str(scope["currency"]),
                cutoff=str(scope["accounting_date_cutoff"]),
            )
        except NativeApplicationPlanError as error:
            held.append(
                {
                    "record_key": key,
                    "reasons": [f"OPERATION_{str(error).upper()}"],
                }
            )
            continue
        source_version = _text(value.get("source_version"), "source_version")
        source_digest = _digest(value.get("source_digest"), "source_digest")
        ready[key] = {
            "record_key": key,
            "family_id": family,
            "source_record_id": source_id,
            "source_version": source_version,
            "source_digest": source_digest,
            "evidence_receipt_digest": receipt,
            "evidence_record_digest": record_digest,
            "dependencies": dependencies,
            "operation": operation,
        }
    return ready, held


def _resolve_dependencies(
    ready: dict[str, dict[str, object]], held: list[dict[str, object]]
) -> list[str]:
    held_keys = {str(item["record_key"]) for item in held}
    changed = True
    while changed:
        changed = False
        for key, record in list(ready.items()):
            dependencies = [str(item) for item in record["dependencies"]]
            if any(item not in ready or item in held_keys for item in dependencies):
                held.append({"record_key": key, "reasons": ["DEPENDENCY_NOT_READY"]})
                held_keys.add(key)
                del ready[key]
                changed = True
                continue
            required_prefix = {
                "payment": "invoice:",
                "credit_memo": "invoice:",
                "refund_receipt": "invoice:",
                "bill_payment": "bill:",
            }.get(str(record["family_id"]))
            if required_prefix is None:
                continue
            document_dependencies = [
                dependency
                for dependency in dependencies
                if dependency.startswith(required_prefix)
            ]
            application = record["operation"]["application"]
            if len(document_dependencies) != 1 or not isinstance(application, Mapping):
                held.append(
                    {"record_key": key, "reasons": ["DOCUMENT_DEPENDENCY_INVALID"]}
                )
                held_keys.add(key)
                del ready[key]
                changed = True
                continue
            dependency_entity = ready[document_dependencies[0]]["operation"][
                "native_entity"
            ]
            if (
                not isinstance(dependency_entity, Mapping)
                or dependency_entity.get("entity_id")
                != application.get("target_document_id")
            ):
                held.append(
                    {
                        "record_key": key,
                        "reasons": ["DOCUMENT_DEPENDENCY_TARGET_MISMATCH"],
                    }
                )
                held_keys.add(key)
                del ready[key]
                changed = True
    order: list[str] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(key: str) -> bool:
        if key in visited:
            return True
        if key in visiting:
            return False
        visiting.add(key)
        for dependency in ready[key]["dependencies"]:
            if not visit(str(dependency)):
                return False
        visiting.remove(key)
        visited.add(key)
        order.append(key)
        return True

    cyclic: set[str] = set()
    for key in sorted(ready):
        visiting.clear()
        if not visit(key):
            cyclic.update(visiting)
    if cyclic:
        for key in sorted(cyclic):
            held.append({"record_key": key, "reasons": ["DEPENDENCY_CYCLE"]})
            ready.pop(key, None)
        return _resolve_dependencies(ready, held)
    return order


def _actor_assignments(value: Mapping[str, object]) -> dict[str, str]:
    actors = {
        role: _text(value.get(role), f"{role}_actor")
        for role in ("preparer", "approver", "poster", "reviewer")
    }
    if len(set(actors.values())) != 4:
        raise NativeApplicationPlanError("application_plan_actors_not_distinct")
    return actors


def _review(
    value: Mapping[str, object], *, subject_digest: str, actors: Mapping[str, str]
) -> tuple[dict[str, object], list[str]]:
    review = {
        "decision": _text(value.get("decision"), "review_decision"),
        "reviewed_by": _text(value.get("reviewed_by"), "reviewed_by"),
        "reviewed_at": _text(value.get("reviewed_at"), "reviewed_at"),
        "reviewed_evidence_digest": _digest(
            value.get("reviewed_evidence_digest"), "reviewed_evidence_digest"
        ),
        "reviewer_session_receipt_digest": _digest(
            value.get("reviewer_session_receipt_digest"),
            "reviewer_session_receipt_digest",
        ),
    }
    declared = _digest(
        value.get("reviewer_attestation_digest"), "reviewer_attestation_digest"
    )
    expected = canonical_digest(review | {"subject_digest": subject_digest})
    review["reviewer_attestation_digest"] = declared
    issues: list[str] = []
    if review["decision"] != "APPROVED":
        issues.append("INDEPENDENT_REVIEW_NOT_APPROVED")
    if review["reviewed_by"] != actors["reviewer"]:
        issues.append("INDEPENDENT_REVIEWER_IDENTITY_MISMATCH")
    if review["reviewed_evidence_digest"] != subject_digest:
        issues.append("INDEPENDENT_REVIEW_SUBJECT_MISMATCH")
    if declared != expected:
        issues.append("INDEPENDENT_REVIEW_ATTESTATION_MISMATCH")
    return review, issues


def compile_native_application_plan(value: Mapping[str, object]) -> dict[str, object]:
    """Return a deterministic no-write proposal from exact evidence receipts."""

    if value.get("contract") != "twelvehats.qbo-native-application-plan-input.v1":
        raise NativeApplicationPlanError("application_plan_input_contract_invalid")
    if value.get("state") != "AUTHORIZED_EVIDENCE_READBACK":
        raise NativeApplicationPlanError("application_plan_input_state_invalid")
    scope = _scope(_mapping(value.get("scope"), "scope"))
    authorities = _verify_authorities(value, scope)
    actors = _actor_assignments(_mapping(value.get("actor_assignments"), "actor_assignments"))
    registry = _evidence_registry(
        _sequence(value.get("evidence_receipts"), "evidence_receipts")
    )
    readiness, readiness_register_digest = _readiness_registry(
        _mapping(value.get("readiness_register"), "readiness_register"),
        scope=scope,
    )
    readiness_records = _sequence(
        value.get("readiness_records"), "readiness_records"
    )
    declared_readiness_digest = _digest(
        value.get("readiness_digest"), "readiness_digest"
    )
    if declared_readiness_digest != canonical_digest(readiness_records):
        raise NativeApplicationPlanError("readiness_digest_mismatch")
    ready, held = _normalize_records(
        readiness_records, registry=registry, readiness=readiness, scope=scope
    )
    order = _resolve_dependencies(ready, held)
    phases: list[dict[str, object]] = []
    for sequence, key in enumerate(order, start=1):
        record = ready[key]
        operation = dict(record["operation"])
        idempotency_key = canonical_digest(
            {
                "company_id": scope["company_id"],
                "branch_id": scope["branch_id"],
                "package_receipt_sha256": scope["package_receipt_sha256"],
                "record_key": key,
                "source_version": record["source_version"],
                "source_digest": record["source_digest"],
                "operation_digest": operation["operation_digest"],
            }
        )
        phases.append(
            {
                "sequence": sequence,
                "record_key": key,
                "dependencies": record["dependencies"],
                "source_version": record["source_version"],
                "source_digest": record["source_digest"],
                "evidence_receipt_digest": record["evidence_receipt_digest"],
                "evidence_record_digest": record["evidence_record_digest"],
                "idempotency_key": idempotency_key,
                "operation": operation,
                "rollback_boundary": "INDEPENDENT_COMMIT_COMPENSATING_REVERSAL_ONLY",
                "execution_authority": "none",
            }
        )
    held = sorted(held, key=lambda item: str(item["record_key"]))
    subject = {
        "contract": "twelvehats.qbo-native-application-plan-subject.v1",
        "scope": scope,
        "authorities": authorities,
        "readiness_digest": declared_readiness_digest,
        "readiness_register_digest": readiness_register_digest,
        "evidence_receipt_digests": sorted(registry),
        "actor_assignments": actors,
        "phases": phases,
        "holds": held,
        "required_phase_order": [item["record_key"] for item in phases],
        "rollback_policy": "NO_ROLLBACK_ACROSS_COMMITTED_PHASES_USE_GOVERNED_REVERSAL",
        "external_mutation": False,
    }
    subject_digest = canonical_digest(subject)
    review, review_issues = _review(
        _mapping(value.get("independent_review"), "independent_review"),
        subject_digest=subject_digest,
        actors=actors,
    )
    issues = sorted(
        {reason for item in held for reason in item["reasons"]} | set(review_issues)
    )
    result: dict[str, object] = {
        "contract": "twelvehats.qbo-native-application-plan-receipt.v1",
        "state": "APPLICATION_PLAN_REVIEWED" if not issues else "REVIEW_REQUIRED",
        "scope": scope,
        "authorities": authorities,
        "readiness_digest": declared_readiness_digest,
        "readiness_register_digest": readiness_register_digest,
        "subject_digest": subject_digest,
        "actor_assignments": actors,
        "actor_requirements": {
            "required_distinct_roles": ["preparer", "approver", "poster", "reviewer"],
            "posting_requires_separate_candidate_bound_authority": True,
        },
        "phases": phases,
        "holds": held,
        "issues": issues,
        "independent_review": review,
        "rollback_policy": subject["rollback_policy"],
        "external_mutation": False,
        "database_write_authority": "none",
        "financial_posting_authority": "none",
        "provider_write_authority": "none",
    }
    result["plan_digest"] = canonical_digest(result)
    return result
