from __future__ import annotations

import hashlib
import json
import stat
from copy import deepcopy
from pathlib import Path

import pytest
from app.qbo_source.native_application_plan import (
    EVIDENCE_ONLY_FAMILIES,
    FAMILY_OPERATION,
    NativeApplicationPlanError,
    canonical_digest,
    compile_native_application_plan,
)
from scripts.compile_qbo_native_application_plan import compile_file

DIGEST_A = "a" * 64
DIGEST_B = "b" * 64
DIGEST_C = "c" * 64
DIGEST_D = "d" * 64
DIGEST_E = "e" * 64


def _receipt(family: str, source_id: str, receipt: str, record: str) -> dict:
    return {
        "family_id": family,
        "receipt_digest": receipt,
        "native_mutation_authority": "none",
        "provider_write_authority": "none",
        "records": [
            {
                "source_record_id": source_id,
                "evidence_record_digest": record,
                "disposition": "EXACT_EVIDENCE_ADMITTED",
            }
        ],
    }


def _record(
    family: str,
    source_id: str,
    receipt: str,
    record_digest: str,
    operation: dict,
    *,
    dependencies: list[str] | None = None,
) -> dict:
    return {
        "family_id": family,
        "source_record_id": source_id,
        "source_version": "7",
        "source_digest": canonical_digest({"family": family, "id": source_id}),
        "evidence_receipt_digest": receipt,
        "evidence_record_digest": record_digest,
        "readiness_record_digest": DIGEST_A,
        "dependencies": dependencies or [],
        "proposed_operation": operation,
    }


def _sync_readiness(value: dict) -> dict:
    readiness_records = []
    for application_record in value["readiness_records"]:
        readiness_record = {
            "family": application_record["family_id"],
            "provider_id": application_record["source_record_id"],
            "source_digest": application_record["source_digest"],
            "readiness_state": "NATIVE_APPLICATION_READY",
            "hold_codes": [],
            "evidence_receipt_digest": application_record[
                "evidence_receipt_digest"
            ],
        }
        readiness_record["record_readiness_digest"] = canonical_digest(
            readiness_record
        )
        application_record["readiness_record_digest"] = readiness_record[
            "record_readiness_digest"
        ]
        readiness_records.append(readiness_record)
    register = {
        "contract": "twelvehats.qbo-transaction-family-readiness-register.v1",
        "state": "HOLD_OR_PARTIAL_READINESS",
        "scope": {
            "source_manifest_sha256": "f" * 64,
            "family_plan_digest": "e" * 64,
            "population_authority_version": value["scope"][
                "population_authority_version"
            ],
            "population_authority_digest": value["scope"][
                "population_authority_digest"
            ],
        },
        "manifest_digest": "d" * 64,
        "evidence_receipts": [],
        "families": [],
        "records": readiness_records,
        "native_financial_mutation_authority": "none",
        "financial_posting_authority": "none",
        "provider_write_authority": "none",
    }
    register["readiness_digest"] = canonical_digest(register)
    value["readiness_register"] = register
    value["readiness_digest"] = canonical_digest(value["readiness_records"])
    return value


def _operation(operation_type: str, amount: str = "100.00") -> dict:
    return {
        "operation_type": operation_type,
        "effective_date": "2026-11-25",
        "currency": "USD",
        "amount": amount,
        "native_entity": None,
        "application": None,
        "account_entries": [],
        "bank_links": [],
        "source_operation_digest": DIGEST_D,
    }


def _input() -> dict:
    invoice_operation = _operation("VERIFY_EXISTING_INVOICE", "0.00")
    invoice_operation["native_entity"] = {
        "entity_type": "invoice",
        "entity_id": "native-invoice-1",
        "version": "3",
    }
    payment_operation = _operation("APPLY_AR_PAYMENT")
    payment_operation["application"] = {
        "source_document_id": "native-receipt-1",
        "target_document_id": "native-invoice-1",
        "amount": "100.00",
        "allocation_digest": DIGEST_E,
    }
    journal_operation = _operation("PROPOSE_GENERAL_JOURNAL", "30.00")
    journal_operation["account_entries"] = [
        {
            "account_id": "expense-account",
            "debit": "30.00",
            "credit": "0.00",
            "line_evidence_digest": "1" * 64,
        },
        {
            "account_id": "cash-account",
            "debit": "0.00",
            "credit": "30.00",
            "line_evidence_digest": "2" * 64,
        },
    ]
    receipts = [
        _receipt("invoice", "qbo-invoice-1", DIGEST_A, "3" * 64),
        _receipt("payment", "qbo-payment-1", DIGEST_B, "4" * 64),
        _receipt("journal_entry", "qbo-journal-1", DIGEST_C, "5" * 64),
    ]
    records = [
        _record(
            "payment",
            "qbo-payment-1",
            DIGEST_B,
            "4" * 64,
            payment_operation,
            dependencies=["invoice:qbo-invoice-1"],
        ),
        _record(
            "invoice",
            "qbo-invoice-1",
            DIGEST_A,
            "3" * 64,
            invoice_operation,
        ),
        _record(
            "journal_entry",
            "qbo-journal-1",
            DIGEST_C,
            "5" * 64,
            journal_operation,
        ),
    ]
    value = {
        "contract": "twelvehats.qbo-native-application-plan-input.v1",
        "state": "AUTHORIZED_EVIDENCE_READBACK",
        "scope": {
            "company_id": "company-1",
            "branch_id": "branch-1",
            "candidate_sha": "6" * 40,
            "currency": "USD",
            "accounting_date_cutoff": "2026-11-25",
            "package_receipt_sha256": "7" * 64,
            "admission_run_id": "run-1",
            "admission_completion_receipt_digest": "8" * 64,
            "population_authority_version": "all-county-v1",
            "population_authority_digest": "9" * 64,
        },
        "population_authority": {
            "version": "all-county-v1",
            "digest": "9" * 64,
            "artifact_sha256": "0" * 64,
            "state": "APPROVED",
        },
        "admission_run": {
            "run_id": "run-1",
            "completion_receipt_digest": "8" * 64,
            "package_receipt_sha256": "7" * 64,
            "state": "COMPLETED",
        },
        "actor_assignments": {
            "preparer": "actor-preparer",
            "approver": "actor-approver",
            "poster": "actor-poster",
            "reviewer": "actor-reviewer",
        },
        "evidence_receipts": receipts,
        "readiness_records": records,
        "independent_review": {
            "decision": "APPROVED",
            "reviewed_by": "actor-reviewer",
            "reviewed_at": "2026-12-16T20:00:00Z",
            "reviewed_evidence_digest": DIGEST_A,
            "reviewer_session_receipt_digest": DIGEST_B,
            "reviewer_attestation_digest": DIGEST_C,
        },
    }
    return _sync_readiness(value)


def _approve(value: dict) -> dict:
    provisional = compile_native_application_plan(value)
    review = value["independent_review"]
    review["reviewed_evidence_digest"] = provisional["subject_digest"]
    review_without_attestation = {
        "decision": review["decision"],
        "reviewed_by": review["reviewed_by"],
        "reviewed_at": review["reviewed_at"],
        "reviewed_evidence_digest": review["reviewed_evidence_digest"],
        "reviewer_session_receipt_digest": review[
            "reviewer_session_receipt_digest"
        ],
    }
    review["reviewer_attestation_digest"] = canonical_digest(
        review_without_attestation | {"subject_digest": provisional["subject_digest"]}
    )
    return value


def test_compiles_dependency_ordered_reviewed_no_write_plan() -> None:
    receipt = compile_native_application_plan(_approve(_input()))

    assert receipt["state"] == "APPLICATION_PLAN_REVIEWED"
    assert receipt["issues"] == []
    assert [phase["record_key"] for phase in receipt["phases"]] == [
        "invoice:qbo-invoice-1",
        "journal_entry:qbo-journal-1",
        "payment:qbo-payment-1",
    ]
    assert receipt["phases"][2]["dependencies"] == ["invoice:qbo-invoice-1"]
    assert receipt["phases"][1]["operation"]["account_entries"][0]["debit"] == "30.00"
    assert receipt["database_write_authority"] == "none"
    assert receipt["financial_posting_authority"] == "none"
    assert receipt["provider_write_authority"] == "none"
    assert receipt["external_mutation"] is False
    assert len({phase["idempotency_key"] for phase in receipt["phases"]}) == 3


@pytest.mark.parametrize(
    ("family", "operation_type"),
    [
        ("credit_card_payment", "PROPOSE_CREDIT_CARD_PAYMENT_JOURNAL"),
        ("tax_payment", "PROPOSE_TAX_PAYMENT_JOURNAL"),
    ],
)
def test_card_and_tax_operations_require_balanced_mapped_entries(
    family: str, operation_type: str
) -> None:
    value = _input()
    operation = _operation(operation_type, "25.00")
    operation["account_entries"] = [
        {
            "account_id": "liability-account",
            "debit": "25.00",
            "credit": "0.00",
            "line_evidence_digest": "6" * 64,
        },
        {
            "account_id": "cash-account",
            "debit": "0.00",
            "credit": "25.00",
            "line_evidence_digest": "7" * 64,
        },
    ]
    receipt_digest = "8" * 64
    record_digest = "9" * 64
    value["evidence_receipts"].append(
        _receipt(family, f"qbo-{family}-1", receipt_digest, record_digest)
    )
    value["readiness_records"].append(
        _record(
            family,
            f"qbo-{family}-1",
            receipt_digest,
            record_digest,
            operation,
        )
    )
    _sync_readiness(value)

    compiled = compile_native_application_plan(_approve(value))

    phase = next(
        item
        for item in compiled["phases"]
        if item["record_key"] == f"{family}:qbo-{family}-1"
    )
    assert phase["operation"]["operation_type"] == operation_type
    assert phase["operation"]["account_entries"][0]["debit"] == "25.00"

    value = _input()
    operation["account_entries"][1]["credit"] = "24.00"
    value["evidence_receipts"].append(
        _receipt(family, f"qbo-{family}-1", receipt_digest, record_digest)
    )
    value["readiness_records"].append(
        _record(
            family,
            f"qbo-{family}-1",
            receipt_digest,
            record_digest,
            operation,
        )
    )
    _sync_readiness(value)
    compiled = compile_native_application_plan(_approve(value))
    assert any(
        item["record_key"] == f"{family}:qbo-{family}-1"
        and "BALANCED" in item["reasons"][0]
        for item in compiled["holds"]
    )


@pytest.mark.parametrize(
    ("family", "operation_type"),
    [
        ("item", "VERIFY_EXISTING_ITEM"),
        ("class", "VERIFY_EXISTING_CLASS"),
        ("department", "VERIFY_EXISTING_DEPARTMENT"),
        ("term", "VERIFY_EXISTING_TERM"),
        ("payment_method", "VERIFY_EXISTING_PAYMENT_METHOD"),
        ("tax_agency", "VERIFY_EXISTING_TAX_AGENCY"),
    ],
)
def test_master_families_compile_identity_verification_only(
    family: str, operation_type: str
) -> None:
    value = _input()
    operation = _operation(operation_type, "0.00")
    operation["native_entity"] = {
        "entity_type": family,
        "entity_id": f"native-{family}-1",
        "version": "2",
    }
    receipt_digest = "8" * 64
    record_digest = "9" * 64
    value["evidence_receipts"].append(
        _receipt(family, f"qbo-{family}-1", receipt_digest, record_digest)
    )
    value["readiness_records"].append(
        _record(
            family,
            f"qbo-{family}-1",
            receipt_digest,
            record_digest,
            operation,
        )
    )
    _sync_readiness(value)

    compiled = compile_native_application_plan(_approve(value))

    phase = next(
        item
        for item in compiled["phases"]
        if item["record_key"] == f"{family}:qbo-{family}-1"
    )
    assert phase["operation"]["operation_type"] == operation_type
    assert phase["operation"]["amount"] == "0.00"
    assert phase["operation"]["native_entity"]["entity_id"] == f"native-{family}-1"


@pytest.mark.parametrize("family", sorted(EVIDENCE_ONLY_FAMILIES))
def test_evidence_only_families_are_explicit_holds_not_unsupported(
    family: str,
) -> None:
    value = _input()
    receipt_digest = "8" * 64
    record_digest = "9" * 64
    value["evidence_receipts"].append(
        _receipt(family, f"qbo-{family}-1", receipt_digest, record_digest)
    )
    value["readiness_records"].append(
        _record(
            family,
            f"qbo-{family}-1",
            receipt_digest,
            record_digest,
            {},
        )
    )
    _sync_readiness(value)
    readiness_record = value["readiness_register"]["records"][-1]
    readiness_record["readiness_state"] = "EVIDENCE_ADMISSION_READY"
    readiness_record["record_readiness_digest"] = canonical_digest(
        {key: item for key, item in readiness_record.items() if key != "record_readiness_digest"}
    )
    value["readiness_records"][-1]["readiness_record_digest"] = readiness_record[
        "record_readiness_digest"
    ]
    value["readiness_digest"] = canonical_digest(value["readiness_records"])
    register = value["readiness_register"]
    register["readiness_digest"] = canonical_digest(
        {key: item for key, item in register.items() if key != "readiness_digest"}
    )

    compiled = compile_native_application_plan(_approve(value))

    hold = next(item for item in compiled["holds"] if item["record_key"].startswith(family))
    assert hold["reasons"] == ["EVIDENCE_ONLY_NO_GOVERNED_NATIVE_TARGET"]
    assert family not in FAMILY_OPERATION


def test_missing_dependency_holds_only_affected_record() -> None:
    value = _input()
    value["readiness_records"] = [
        record
        for record in value["readiness_records"]
        if record["family_id"] != "invoice"
    ]
    _sync_readiness(value)
    receipt = compile_native_application_plan(_approve(value))

    assert receipt["state"] == "REVIEW_REQUIRED"
    assert [phase["record_key"] for phase in receipt["phases"]] == [
        "journal_entry:qbo-journal-1"
    ]
    assert receipt["holds"] == [
        {
            "record_key": "payment:qbo-payment-1",
            "reasons": ["DEPENDENCY_NOT_READY"],
        }
    ]


def test_changed_evidence_receipt_is_held_not_planned() -> None:
    value = _input()
    value["readiness_records"][1]["evidence_record_digest"] = "f" * 64
    _sync_readiness(value)
    receipt = compile_native_application_plan(_approve(value))

    assert {item["record_key"] for item in receipt["holds"]} == {
        "invoice:qbo-invoice-1",
        "payment:qbo-payment-1",
    }
    assert [phase["record_key"] for phase in receipt["phases"]] == [
        "journal_entry:qbo-journal-1"
    ]


def test_bill_payment_requires_exact_existing_bill_dependency() -> None:
    value = _input()
    bill_receipt = "6" * 64
    payment_receipt = "7" * 64
    bill_record_digest = "8" * 64
    payment_record_digest = "9" * 64
    bill_operation = _operation("VERIFY_EXISTING_BILL", "0.00")
    bill_operation["native_entity"] = {
        "entity_type": "vendor_bill",
        "entity_id": "native-bill-1",
        "version": "2",
    }
    payment_operation = _operation("APPLY_AP_PAYMENT", "25.00")
    payment_operation["application"] = {
        "source_document_id": "native-disbursement-1",
        "target_document_id": "native-bill-1",
        "amount": "25.00",
        "allocation_digest": "0" * 64,
    }
    value["evidence_receipts"] = [
        _receipt("bill", "qbo-bill-1", bill_receipt, bill_record_digest),
        _receipt(
            "bill_payment",
            "qbo-bill-payment-1",
            payment_receipt,
            payment_record_digest,
        ),
    ]
    value["readiness_records"] = [
        _record(
            "bill_payment",
            "qbo-bill-payment-1",
            payment_receipt,
            payment_record_digest,
            payment_operation,
            dependencies=["bill:qbo-bill-1"],
        ),
        _record(
            "bill",
            "qbo-bill-1",
            bill_receipt,
            bill_record_digest,
            bill_operation,
        ),
    ]
    _sync_readiness(value)
    receipt = compile_native_application_plan(_approve(value))

    assert receipt["state"] == "APPLICATION_PLAN_REVIEWED"
    assert [phase["record_key"] for phase in receipt["phases"]] == [
        "bill:qbo-bill-1",
        "bill_payment:qbo-bill-payment-1",
    ]

    value["readiness_records"][0]["proposed_operation"]["application"][
        "target_document_id"
    ] = "different-bill"
    _sync_readiness(value)
    held = compile_native_application_plan(_approve(value))
    assert held["holds"] == [
        {
            "record_key": "bill_payment:qbo-bill-payment-1",
            "reasons": ["DOCUMENT_DEPENDENCY_TARGET_MISMATCH"],
        }
    ]


def test_transfer_requires_two_distinct_balanced_bank_legs() -> None:
    value = _input()
    receipt_digest = "6" * 64
    record_digest = "7" * 64
    operation = _operation("LINK_BANK_TRANSFER", "250.00")
    operation["bank_links"] = [
        {
            "native_account_id": "checking-1",
            "source_account_id": "qbo-checking-1",
            "direction": "CREDIT",
            "amount": "250.00",
            "link_digest": "8" * 64,
        },
        {
            "native_account_id": "checking-2",
            "source_account_id": "qbo-checking-2",
            "direction": "DEBIT",
            "amount": "250.00",
            "link_digest": "9" * 64,
        },
    ]
    value["evidence_receipts"] = [
        _receipt("transfer", "qbo-transfer-1", receipt_digest, record_digest)
    ]
    value["readiness_records"] = [
        _record(
            "transfer",
            "qbo-transfer-1",
            receipt_digest,
            record_digest,
            operation,
        )
    ]
    _sync_readiness(value)
    compiled = compile_native_application_plan(_approve(value))
    assert compiled["state"] == "APPLICATION_PLAN_REVIEWED"
    assert compiled["phases"][0]["operation"]["bank_links"][1]["direction"] == "DEBIT"


def test_unbalanced_journal_is_held_without_blocking_independent_records() -> None:
    value = _input()
    journal = value["readiness_records"][2]["proposed_operation"]
    journal["account_entries"][1]["credit"] = "29.99"
    _sync_readiness(value)
    receipt = compile_native_application_plan(_approve(value))

    assert receipt["state"] == "REVIEW_REQUIRED"
    assert [phase["record_key"] for phase in receipt["phases"]] == [
        "invoice:qbo-invoice-1",
        "payment:qbo-payment-1",
    ]
    assert receipt["holds"] == [
        {
            "record_key": "journal_entry:qbo-journal-1",
            "reasons": ["OPERATION_JOURNAL_OPERATION_IS_NOT_BALANCED"],
        }
    ]


def test_actor_overlap_fails_closed() -> None:
    value = _input()
    value["actor_assignments"]["reviewer"] = "actor-poster"
    with pytest.raises(
        NativeApplicationPlanError, match="application_plan_actors_not_distinct"
    ):
        compile_native_application_plan(value)


def test_scope_authority_change_fails_closed() -> None:
    value = _input()
    value["population_authority"]["digest"] = "f" * 64
    with pytest.raises(NativeApplicationPlanError, match="scope_authority_mismatch"):
        compile_native_application_plan(value)


def test_owner_only_cli_is_idempotent_and_conflict_safe(tmp_path: Path) -> None:
    input_path = tmp_path / "input.json"
    output = tmp_path / "output"
    output.mkdir(mode=0o700)
    value = _approve(_input())
    payload = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
    input_path.write_bytes(payload)
    input_path.chmod(0o600)

    first = compile_file(
        input_path=input_path,
        expected_input_sha256=hashlib.sha256(payload).hexdigest(),
        output_dir=output,
    )
    second = compile_file(
        input_path=input_path,
        expected_input_sha256=hashlib.sha256(payload).hexdigest(),
        output_dir=output,
    )

    assert first["receipt_sha256"] == second["receipt_sha256"]
    receipt_path = output / "qbo-native-application-plan-receipt.json"
    assert stat.S_IMODE(receipt_path.stat().st_mode) == 0o600
    receipt_path.write_text("conflict", encoding="utf-8")
    with pytest.raises(ValueError, match="existing application plan conflicts"):
        compile_file(
            input_path=input_path,
            expected_input_sha256=hashlib.sha256(payload).hexdigest(),
            output_dir=output,
        )


def test_plan_digest_is_deterministic() -> None:
    value = _approve(_input())
    first = compile_native_application_plan(value)
    second = compile_native_application_plan(deepcopy(value))
    assert first == second
