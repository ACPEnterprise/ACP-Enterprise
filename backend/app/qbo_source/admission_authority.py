"""Fail-closed authority for an exact protected QBO admission package."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


class QboAdmissionAuthorityError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class QboAdmissionAuthority:
    source_manifest_sha256: str
    bounded_snapshot_sha256: str
    admission_plan_sha256: str
    admission_plan_digest: str
    family_plan_digest: str
    accountant_register_sha256: str
    accountant_register_digest: str
    reconciliation_register_sha256: str
    archive_controls_sha256: str
    package_receipt_sha256: str
    source_record_count: int


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _digest(value: object, *, newline: bool = False) -> str:
    payload = json.dumps(
        value, sort_keys=True, separators=(",", ":"), default=str
    ).encode()
    if newline:
        payload += b"\n"
    return _sha256(payload)


def _hex_digest(value: object, label: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise QboAdmissionAuthorityError(f"{label}_invalid")
    return value


def _read_object(path: Path) -> tuple[dict[str, object], str]:
    if path.is_symlink() or not path.is_file():
        raise QboAdmissionAuthorityError(f"package_artifact_invalid:{path.name}")
    payload = path.read_bytes()
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QboAdmissionAuthorityError(
            f"package_artifact_invalid:{path.name}"
        ) from error
    if not isinstance(value, dict):
        raise QboAdmissionAuthorityError(f"package_artifact_invalid:{path.name}")
    return value, _sha256(payload)


def _verify_embedded_digest(
    value: Mapping[str, object], field: str, *, newline: bool = False
) -> str:
    expected = _hex_digest(value.get(field), field)
    unsigned = dict(value)
    unsigned.pop(field, None)
    if _digest(unsigned, newline=newline) != expected:
        raise QboAdmissionAuthorityError(f"{field}_mismatch")
    return expected


def _verify_register(register: Mapping[str, object]) -> str:
    if register.get("contract") != "all-county-qbo-accountant-decision-register/v1":
        raise QboAdmissionAuthorityError("accountant_register_contract_invalid")
    if register.get("state") != "ACCOUNTANT_DECISIONS_REQUIRED":
        raise QboAdmissionAuthorityError("accountant_register_state_invalid")
    digest = _verify_embedded_digest(register, "register_digest")
    aggregate = register.get("aggregate_ar_bridge")
    payments = register.get("payment_decisions")
    if not isinstance(aggregate, Mapping) or not isinstance(payments, list):
        raise QboAdmissionAuthorityError("accountant_register_content_invalid")
    decisions = [aggregate, *payments]
    identities: set[str] = set()
    for decision in decisions:
        if not isinstance(decision, Mapping):
            raise QboAdmissionAuthorityError("accountant_decision_invalid")
        identity = decision.get("decision_id")
        if not isinstance(identity, str) or not identity or identity in identities:
            raise QboAdmissionAuthorityError("accountant_decision_identity_invalid")
        identities.add(identity)
        _verify_embedded_digest(decision, "decision_digest")
    if register.get("decision_count") != len(decisions):
        raise QboAdmissionAuthorityError("accountant_decision_count_mismatch")
    return digest


def _verify_plan(plan: Mapping[str, object]) -> tuple[str, str]:
    if plan.get("contract") != "all-county-qbo-accounting-admission-plan/v1":
        raise QboAdmissionAuthorityError("admission_plan_contract_invalid")
    if plan.get("posting_authority") != "none" or plan.get("qbo_write_authority") != "none":
        raise QboAdmissionAuthorityError("admission_plan_authority_invalid")
    digest = _verify_embedded_digest(plan, "plan_digest", newline=True)
    family_digest = _hex_digest(plan.get("family_plan_digest"), "family_plan_digest")
    family_plan = {
        key: plan.get(key)
        for key in (
            "contract",
            "source_record_count",
            "families",
            "safe_admission_definition",
            "posting_authority",
            "qbo_write_authority",
        )
    }
    if _digest(family_plan) != family_digest:
        raise QboAdmissionAuthorityError("family_plan_digest_mismatch")
    return digest, family_digest


def load_qbo_admission_authority(
    root: Path,
    *,
    expected_receipt_sha256: str,
    expected_source_manifest_sha256: str,
    expected_bounded_snapshot_sha256: str,
) -> QboAdmissionAuthority:
    """Validate the complete package before any application-ledger mutation."""

    expected_receipt_sha256 = _hex_digest(
        expected_receipt_sha256, "expected_package_receipt_sha256"
    )
    expected_source_manifest_sha256 = _hex_digest(
        expected_source_manifest_sha256, "expected_source_manifest_sha256"
    )
    expected_bounded_snapshot_sha256 = _hex_digest(
        expected_bounded_snapshot_sha256, "expected_bounded_snapshot_sha256"
    )
    root = root.expanduser()
    if root.is_symlink() or not root.is_dir():
        raise QboAdmissionAuthorityError("admission_package_root_invalid")
    root = root.resolve()
    plan, plan_sha = _read_object(root / "accounting-admission-plan.json")
    register, register_sha = _read_object(root / "accountant-decision-register.json")
    receipt, receipt_sha = _read_object(
        root / "accounting-admission-package-receipt.json"
    )
    if receipt_sha != expected_receipt_sha256:
        raise QboAdmissionAuthorityError("package_receipt_sha256_mismatch")
    if receipt.get("contract") != "all-county-accounting-admission-package-receipt/v1":
        raise QboAdmissionAuthorityError("package_receipt_contract_invalid")
    if receipt.get("state") != "EXECUTABLE_PACKAGE_READY":
        raise QboAdmissionAuthorityError("package_receipt_state_invalid")
    if receipt.get("external_mutation") is not False:
        raise QboAdmissionAuthorityError("package_external_mutation_invalid")
    if receipt.get("qbo_write_authority") != "none":
        raise QboAdmissionAuthorityError("package_qbo_authority_invalid")
    plan_digest, family_digest = _verify_plan(plan)
    register_digest = _verify_register(register)
    exact: dict[str, object] = {
        "source_manifest_sha256": expected_source_manifest_sha256,
        "bounded_snapshot_sha256": expected_bounded_snapshot_sha256,
        "admission_plan_sha256": plan_sha,
        "admission_plan_digest": plan_digest,
        "family_plan_digest": family_digest,
        "accountant_register_sha256": register_sha,
        "accountant_register_digest": register_digest,
        "reconciliation_register_sha256": plan.get(
            "reconciliation_register_sha256"
        ),
        "archive_controls_sha256": plan.get("archive_controls_sha256"),
    }
    for field, expected in exact.items():
        if field.endswith(("sha256", "digest")):
            expected = _hex_digest(expected, field)
        if plan.get(field) != expected and field in {
            "source_manifest_sha256",
            "bounded_snapshot_sha256",
            "accountant_register_digest",
            "reconciliation_register_sha256",
            "archive_controls_sha256",
        }:
            raise QboAdmissionAuthorityError(f"plan_{field}_mismatch")
        if receipt.get(field) != expected:
            raise QboAdmissionAuthorityError(f"package_{field}_mismatch")
    count = receipt.get("source_record_count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise QboAdmissionAuthorityError("package_source_record_count_invalid")
    if plan.get("source_record_count") != count:
        raise QboAdmissionAuthorityError("plan_source_record_count_mismatch")
    if receipt.get("accountant_decisions_required") != register.get("decision_count"):
        raise QboAdmissionAuthorityError("package_accountant_decision_count_mismatch")

    return QboAdmissionAuthority(
        source_manifest_sha256=expected_source_manifest_sha256,
        bounded_snapshot_sha256=expected_bounded_snapshot_sha256,
        admission_plan_sha256=plan_sha,
        admission_plan_digest=plan_digest,
        family_plan_digest=family_digest,
        accountant_register_sha256=register_sha,
        accountant_register_digest=register_digest,
        reconciliation_register_sha256=_hex_digest(
            plan.get("reconciliation_register_sha256"),
            "reconciliation_register_sha256",
        ),
        archive_controls_sha256=_hex_digest(
            plan.get("archive_controls_sha256"), "archive_controls_sha256"
        ),
        package_receipt_sha256=receipt_sha,
        source_record_count=count,
    )
