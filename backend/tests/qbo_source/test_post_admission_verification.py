from __future__ import annotations

import base64
import hashlib
import json
import stat
from pathlib import Path

import pytest
from app.qbo_source.family_universe import (
    APPROVED_NON_ACCOUNTING_FAMILIES,
    NON_ACCOUNTING_POLICY_REASON_CODES,
)
from app.qbo_source.post_admission_verification import (
    REQUIRED_CONTROL_IDS,
    REQUIRED_FAMILY_IDS,
    NativeMigrationVerificationError,
    build_native_migration_verification,
    canonical_digest,
)


def _input() -> dict[str, object]:
    scope = {
        "company_id": "company-1",
        "branch_id": "branch-1",
        "source_run_id": "source-run-1",
        "accounting_date_cutoff": "2026-11-19",
        "currency": "USD",
        "candidate_sha": "a" * 40,
        "package_receipt_sha256": "b" * 64,
        "admission_run_id": "admission-run-1",
        "admission_completion_receipt_digest": "c" * 64,
        "population_authority_version": "all-county-qbo/v1",
        "population_authority_digest": "d" * 64,
    }
    authentication = {
        "state": "AUTHENTICATED_READBACK",
        "prepared_by": "finance-preparer-1",
        "captured_at": "2026-12-16T15:00:00Z",
        "authenticated_session_receipt_digest": "e" * 64,
        "runtime_identity_digest": "f" * 64,
        "collector_receipt_digest": "2" * 64,
    }
    report_receipts = []
    controls = []
    for identity in REQUIRED_CONTROL_IDS:
        source_bytes = f"authoritative-source:{identity}:100.00".encode()
        source_manifest = {
            "company_id": scope["company_id"],
            "branch_id": scope["branch_id"],
            "control_id": identity,
            "authoritative_source_total": "100.00",
            "source_bytes_sha256": hashlib.sha256(source_bytes).hexdigest(),
        }
        report_manifest = {
            "company_id": scope["company_id"],
            "branch_id": scope["branch_id"],
            "control_id": identity,
            "native_total": "100.00",
            "unexplained_variance": "0.00",
            "quality_state": "COMPLETE_RECONCILED",
            "cutoff": scope["accounting_date_cutoff"],
            "currency": scope["currency"],
        }
        report = _seal_receipt(
            "twelvehats.native-report-readback.v1",
            "PINNED_AUTHENTICATED",
            {
                "control_id": identity,
                "collector_receipt_digest": authentication["collector_receipt_digest"],
                "report_manifest": report_manifest,
                "report_checksum": canonical_digest(report_manifest),
                "source_manifest": source_manifest,
                "source_evidence_digest": canonical_digest(source_manifest),
                "source_bytes_b64": base64.b64encode(source_bytes).decode(),
            },
        )
        report_receipts.append(report)
        controls.append(
            {
                "control_id": identity,
                "report_receipt_digest": report["receipt_digest"],
            }
        )
    families = [
        {
            "family_id": identity,
            "source_count": 2,
            "native_applied_count": 1,
            "verified_existing_bound_count": 1,
            "approved_non_admissible_count": 0,
            "held_count": 0,
            "explained_hold_count": 0,
            "approved_exception_count": 0,
            "unexplained_hold_count": 0,
            "record_dispositions": [
                {
                    "record_key": f"{identity}:1",
                    "disposition": "NATIVE_APPLIED",
                    "evidence_receipt_digest": hashlib.sha256(
                        f"family:{identity}:1".encode()
                    ).hexdigest(),
                },
                {
                    "record_key": f"{identity}:2",
                    "disposition": "VERIFIED_EXISTING_BOUND",
                    "evidence_receipt_digest": hashlib.sha256(
                        f"family:{identity}:2".encode()
                    ).hexdigest(),
                },
            ],
        }
        for identity in REQUIRED_FAMILY_IDS
    ]
    for family in families:
        if family["family_id"] == "company_info":
            family["native_applied_count"] = 0
            family["verified_existing_bound_count"] = 2
            for record in family["record_dispositions"]:
                record["disposition"] = "VERIFIED_EXISTING_BOUND"
        if family["family_id"] in APPROVED_NON_ACCOUNTING_FAMILIES:
            family["native_applied_count"] = 0
            family["verified_existing_bound_count"] = 0
            family["approved_non_admissible_count"] = 2
            for record in family["record_dispositions"]:
                record["disposition"] = "APPROVED_NON_ADMISSIBLE"
            family["non_admissible_policy"] = _seal_receipt(
                "twelvehats.qbo-non-admissible-policy.v1",
                "APPROVED",
                {
                    "family_id": family["family_id"],
                    "approved_record_keys": sorted(
                        record["record_key"]
                        for record in family["record_dispositions"]
                    ),
                    "reason_code": NON_ACCOUNTING_POLICY_REASON_CODES[
                        str(family["family_id"])
                    ],
                },
            )
        family["disposition_digest"] = canonical_digest(
            sorted(family["record_dispositions"], key=lambda row: row["record_key"])
        )
    family_digests = {
        str(row["family_id"]): str(row["disposition_digest"]) for row in families
    }
    receipt_scope = {
        "company_id": scope["company_id"],
        "branch_id": scope["branch_id"],
        "package_receipt_sha256": scope["package_receipt_sha256"],
        "admission_run_id": scope["admission_run_id"],
        "population_authority_digest": scope["population_authority_digest"],
    }
    admission = _seal_receipt(
        "twelvehats.qbo-admission-completion.v1", "COMPLETED", receipt_scope
    )
    scope["admission_completion_receipt_digest"] = admission["receipt_digest"]
    readiness = _seal_receipt(
        "twelvehats.qbo-family-readiness.v1",
        "COMPLETE",
        receipt_scope
        | {
            "admission_completion_receipt_digest": admission["receipt_digest"],
            "family_disposition_digests": family_digests,
        },
    )
    plan = _seal_receipt(
        "twelvehats.qbo-native-application-plan.v1",
        "REVIEWED",
        receipt_scope
        | {
            "family_readiness_receipt_digest": readiness["receipt_digest"],
            "family_disposition_digests": family_digests,
        },
    )
    execution = _seal_receipt(
        "twelvehats.qbo-native-application-execution.v1",
        "COMPLETED",
        receipt_scope
        | {
            "native_application_plan_receipt_digest": plan["receipt_digest"],
            "family_disposition_digests": family_digests,
            "execution_receipt_digest": "e" * 64,
            "event_chain_root": "f" * 64,
            "completed_event_count": sum(
                len(family["record_dispositions"]) for family in families
            ),
        },
    )
    authority_receipts = {
        "admission_completion": admission,
        "family_readiness": readiness,
        "native_application_plan": plan,
        "native_application_execution": execution,
    }
    subject = {
        "contract": "twelvehats.qbo-native-migration-verification-input.v1",
        "state": "AUTHENTICATED_NATIVE_READBACK",
        "scope": scope,
        "authentication": authentication,
        "authority_receipts": authority_receipts,
        "report_receipts": sorted(
            report_receipts, key=lambda item: item["subject"]["control_id"]
        ),
        "required_families": sorted(REQUIRED_FAMILY_IDS),
        "controls": sorted(controls, key=lambda item: item["control_id"]),
        "family_dispositions": sorted(families, key=lambda item: item["family_id"]),
    }
    subject_digest = canonical_digest(subject)
    review = {
        "decision": "APPROVED",
        "reviewed_by": "independent-reviewer-1",
        "reviewed_at": "2026-12-16T16:00:00Z",
        "reviewed_evidence_digest": subject_digest,
        "reviewer_session_receipt_digest": "1" * 64,
    }
    review["reviewer_attestation_digest"] = canonical_digest(
        review | {"subject_digest": subject_digest}
    )
    return {
        **subject,
        "controls": controls,
        "family_dispositions": families,
        "readback_digest": subject_digest,
        "independent_review": review,
    }


def _seal_receipt(
    contract: str, state: str, subject: dict[str, object]
) -> dict[str, object]:
    subject_digest = canonical_digest(subject)
    receipt = {
        "contract": contract,
        "state": state,
        "subject": subject,
        "subject_digest": subject_digest,
    }
    receipt["receipt_digest"] = canonical_digest(receipt)
    return receipt


def test_verifies_only_complete_exact_zero_variance_evidence() -> None:
    result = build_native_migration_verification(_input())

    assert result["state"] == "NATIVE_MIGRATION_VERIFIED"
    assert result["issues"] == []
    assert result["zero_unexplained_variance"] is True
    assert result["disposition_complete"] is True
    assert result["external_mutation"] is False
    assert len(str(result["verification_digest"])) == 64


def test_nonzero_or_unexplained_control_never_verifies() -> None:
    value = _input()
    report = value["report_receipts"][0]
    report["subject"]["report_manifest"]["native_total"] = "101.00"
    report["subject"]["report_manifest"]["unexplained_variance"] = "1.00"
    _reseal(value)

    result = build_native_migration_verification(value)

    assert result["state"] == "REVIEW_REQUIRED"
    assert any("nonzero_variance" in item for item in result["issues"])
    assert result["zero_unexplained_variance"] is False


def test_missing_family_and_unexplained_hold_never_verify() -> None:
    value = _input()
    families = value["family_dispositions"]
    assert isinstance(families, list)
    families.pop()
    family = families[0]
    assert isinstance(family, dict)
    family["explained_hold_count"] = 0
    family["unexplained_hold_count"] = 1
    family["verified_existing_bound_count"] = 0
    family["held_count"] = 1
    family["record_dispositions"][1]["disposition"] = "HELD"
    _reseal(value)

    result = build_native_migration_verification(value)

    assert result["state"] == "REVIEW_REQUIRED"
    assert any("required_family_missing" in item for item in result["issues"])
    assert any("unexplained_holds" in item for item in result["issues"])


def test_rejects_unauthenticated_or_digest_changed_readback() -> None:
    value = _input()
    authentication = value["authentication"]
    assert isinstance(authentication, dict)
    authentication["state"] = "SYNTHETIC"
    with pytest.raises(
        NativeMigrationVerificationError, match="readback_not_authenticated"
    ):
        build_native_migration_verification(value)

    value = _input()
    value["readback_digest"] = "9" * 64
    with pytest.raises(
        NativeMigrationVerificationError,
        match="authenticated_readback_digest_mismatch",
    ):
        build_native_migration_verification(value)


def test_reviewer_must_be_independent_and_attest_exact_subject() -> None:
    value = _input()
    review = value["independent_review"]
    assert isinstance(review, dict)
    review["reviewed_by"] = "finance-preparer-1"
    review["reviewer_attestation_digest"] = "8" * 64

    result = build_native_migration_verification(value)

    assert result["state"] == "REVIEW_REQUIRED"
    assert "independent_reviewer_not_distinct" in result["issues"]
    assert "independent_review_attestation_mismatch" in result["issues"]


def test_decimal_numbers_must_not_arrive_as_binary_floats() -> None:
    value = _input()
    report = value["report_receipts"][0]
    report["subject"]["report_manifest"]["native_total"] = 100.0
    _reseal(value)
    with pytest.raises(NativeMigrationVerificationError, match="native_total_invalid"):
        build_native_migration_verification(value)


def _reseal(value: dict[str, object]) -> None:
    reports = value["report_receipts"]
    assert isinstance(reports, list)
    for report in reports:
        subject = report["subject"]
        manifest = subject["report_manifest"]
        source_manifest = subject["source_manifest"]
        subject["report_checksum"] = canonical_digest(manifest)
        subject["source_evidence_digest"] = canonical_digest(source_manifest)
        _reseal_receipt(report)
    controls = value["controls"]
    assert isinstance(controls, list)
    reports_by_id = {report["subject"]["control_id"]: report for report in reports}
    for control in controls:
        control["report_receipt_digest"] = reports_by_id[control["control_id"]][
            "receipt_digest"
        ]
    families = value["family_dispositions"]
    assert isinstance(families, list)
    for family in families:
        records = sorted(
            family["record_dispositions"], key=lambda row: row["record_key"]
        )
        family["disposition_digest"] = canonical_digest(records)
    family_digests = {row["family_id"]: row["disposition_digest"] for row in families}
    scope = value["scope"]
    authorities = value["authority_receipts"]
    admission = authorities["admission_completion"]
    _reseal_receipt(admission)
    scope["admission_completion_receipt_digest"] = admission["receipt_digest"]
    readiness = authorities["family_readiness"]
    readiness["subject"]["admission_completion_receipt_digest"] = admission[
        "receipt_digest"
    ]
    readiness["subject"]["family_disposition_digests"] = family_digests
    _reseal_receipt(readiness)
    plan = authorities["native_application_plan"]
    plan["subject"]["family_readiness_receipt_digest"] = readiness["receipt_digest"]
    plan["subject"]["family_disposition_digests"] = family_digests
    _reseal_receipt(plan)
    execution = authorities["native_application_execution"]
    execution["subject"]["native_application_plan_receipt_digest"] = plan[
        "receipt_digest"
    ]
    execution["subject"]["family_disposition_digests"] = family_digests
    _reseal_receipt(execution)
    _reseal_top(value)


def _reseal_top(value: dict[str, object]) -> None:
    subject = {
        key: value[key]
        for key in (
            "contract",
            "state",
            "scope",
            "authentication",
            "authority_receipts",
            "report_receipts",
            "required_families",
            "controls",
            "family_dispositions",
        )
    }
    subject["controls"] = sorted(
        subject["controls"],
        key=lambda item: item["control_id"],  # type: ignore[index]
    )
    subject["family_dispositions"] = sorted(
        subject["family_dispositions"],  # type: ignore[arg-type]
        key=lambda item: item["family_id"],  # type: ignore[index]
    )
    digest = canonical_digest(subject)
    value["readback_digest"] = digest
    review = value["independent_review"]
    assert isinstance(review, dict)
    review["reviewed_evidence_digest"] = digest
    review_without_attestation = {
        key: review[key]
        for key in (
            "decision",
            "reviewed_by",
            "reviewed_at",
            "reviewed_evidence_digest",
            "reviewer_session_receipt_digest",
        )
    }
    review["reviewer_attestation_digest"] = canonical_digest(
        review_without_attestation | {"subject_digest": digest}
    )


def _reseal_receipt(receipt: dict[str, object]) -> None:
    receipt["subject_digest"] = canonical_digest(receipt["subject"])
    receipt["receipt_digest"] = canonical_digest(
        {
            "contract": receipt["contract"],
            "state": receipt["state"],
            "subject": receipt["subject"],
            "subject_digest": receipt["subject_digest"],
        }
    )


def test_secure_cli_writes_owner_only_idempotent_receipt(tmp_path: Path) -> None:
    from scripts.verify_qbo_native_migration import verify_file

    input_path = tmp_path / "input.json"
    output_dir = tmp_path / "output"
    output_dir.mkdir(mode=0o700)
    payload = (
        json.dumps(_input(), sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()
    input_path.write_bytes(payload)
    input_path.chmod(0o600)
    expected = hashlib.sha256(payload).hexdigest()

    first = verify_file(
        input_path=input_path,
        expected_input_sha256=expected,
        output_dir=output_dir,
    )
    second = verify_file(
        input_path=input_path,
        expected_input_sha256=expected,
        output_dir=output_dir,
    )

    assert first["receipt_sha256"] == second["receipt_sha256"]
    receipt = output_dir / "native-migration-verification-receipt.json"
    assert stat.S_IMODE(receipt.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    ("section", "field", "replacement", "issue"),
    [
        ("controls", "quality_state", "UNKNOWN", "report_not_complete_reconciled"),
        ("controls", "currency", "GBP", "currency_mismatch"),
        ("controls", "cutoff", "2026-11-18", "cutoff_mismatch"),
        ("controls", None, None, "required_control_missing"),
        ("family_dispositions", None, None, "required_family_missing"),
        (
            "independent_review",
            "decision",
            "PENDING",
            "independent_review_not_approved",
        ),
        (
            "independent_review",
            "reviewed_by",
            " FINANCE-PREPARER-1 ",
            "independent_reviewer_not_distinct",
        ),
        (
            "independent_review",
            "reviewed_at",
            "2026-12-16T16:00:00+02:00",
            "independent_review_predates_readback",
        ),
        (
            "independent_review",
            "reviewer_session_receipt_digest",
            "e" * 64,
            "independent_review_session_reused",
        ),
    ],
)
def test_incomplete_proof_cannot_claim_zero(
    section: str, field: str | None, replacement: str | None, issue: str
) -> None:
    value = _input()
    target = value[section]
    if section == "controls" and field is not None:
        report = value["report_receipts"][0]
        row = report["subject"]["report_manifest"]
        row[field] = replacement
    elif field is None:
        assert isinstance(target, list)
        target.pop()
    else:
        row = target[0] if isinstance(target, list) else target
        assert isinstance(row, dict)
        row[field] = replacement
    _reseal(value)
    receipt = build_native_migration_verification(value)
    assert receipt["state"] == "REVIEW_REQUIRED"
    assert receipt["zero_unexplained_variance"] is False
    assert any(item.endswith(issue) for item in receipt["issues"])
    if section == "family_dispositions":
        assert receipt["disposition_complete"] is False


@pytest.mark.parametrize(
    ("section", "field", "invalid"),
    [
        ("scope", "accounting_date_cutoff", "2026-02-29"),
        ("authentication", "captured_at", "2026-12-16T15:00:00"),
        ("independent_review", "reviewed_at", "invalid"),
    ],
)
def test_invalid_evidence_dates_are_rejected(
    section: str, field: str, invalid: str
) -> None:
    value = _input()
    target = value[section]
    assert isinstance(target, dict)
    target[field] = invalid
    _reseal(value)
    with pytest.raises(NativeMigrationVerificationError, match=f"{field}_invalid"):
        build_native_migration_verification(value)


@pytest.mark.parametrize("omitted", ["credit_card_payment", "tax_payment"])
def test_readback_cannot_drop_a_supported_family_from_both_lists(omitted: str) -> None:
    value = _input()
    required = value["required_families"]
    rows = value["family_dispositions"]
    assert isinstance(required, list) and isinstance(rows, list)
    required.remove(omitted)
    value["family_dispositions"] = [row for row in rows if row["family_id"] != omitted]
    _reseal(value)
    receipt = build_native_migration_verification(value)
    assert "required_family_contract_incomplete" in receipt["issues"]
    assert f"{omitted}:required_family_missing" in receipt["issues"]
    assert receipt["disposition_complete"] is False
    assert receipt["zero_unexplained_variance"] is False


def test_empty_population_cannot_prove_a_migration() -> None:
    value = _input()
    families = value["family_dispositions"]
    assert isinstance(families, list)
    for row in families:
        for key in row:
            if key.endswith("_count"):
                row[key] = 0
    _reseal(value)
    receipt = build_native_migration_verification(value)
    assert "source_population_empty" in receipt["issues"]
    assert receipt["disposition_complete"] is False
    assert receipt["zero_unexplained_variance"] is False


def test_all_held_population_can_never_verify_migration() -> None:
    value = _input()
    families = value["family_dispositions"]
    assert isinstance(families, list)
    for family in families:
        family["native_applied_count"] = 0
        family["verified_existing_bound_count"] = 0
        family["held_count"] = family["source_count"]
        family["explained_hold_count"] = family["source_count"]
        for record in family["record_dispositions"]:
            record["disposition"] = "HELD"
    _reseal(value)

    receipt = build_native_migration_verification(value)

    assert receipt["state"] == "REVIEW_REQUIRED"
    assert any("native_application_incomplete" in issue for issue in receipt["issues"])
    assert receipt["zero_unexplained_variance"] is False


def test_arbitrary_report_checksum_is_rejected_even_when_receipt_is_resealed() -> None:
    value = _input()
    report = value["report_receipts"][0]
    report["subject"]["report_checksum"] = "9" * 64
    _reseal_receipt(report)
    value["controls"][0]["report_receipt_digest"] = report["receipt_digest"]
    _reseal_top(value)

    with pytest.raises(
        NativeMigrationVerificationError, match="report_manifest_checksum_mismatch"
    ):
        build_native_migration_verification(value)


def test_changed_source_bytes_are_rejected_against_pinned_manifest() -> None:
    value = _input()
    report = value["report_receipts"][0]
    report["subject"]["source_bytes_b64"] = base64.b64encode(b"changed").decode()
    _reseal_receipt(report)
    value["controls"][0]["report_receipt_digest"] = report["receipt_digest"]
    _reseal_top(value)

    with pytest.raises(
        NativeMigrationVerificationError, match="source_bytes_digest_mismatch"
    ):
        build_native_migration_verification(value)


def test_missing_native_application_execution_receipt_is_rejected() -> None:
    value = _input()
    del value["authority_receipts"]["native_application_execution"]
    _reseal_top(value)

    with pytest.raises(
        NativeMigrationVerificationError,
        match="native_application_execution_receipt_invalid",
    ):
        build_native_migration_verification(value)


@pytest.mark.parametrize(
    ("field", "replacement", "match"),
    [
        ("event_chain_root", None, "event_chain_root_invalid"),
        ("execution_receipt_digest", "not-a-digest", "execution_digest_invalid"),
        ("completed_event_count", 0, "completed_event_count_invalid"),
    ],
)
def test_native_execution_receipt_requires_bound_event_chain(
    field: str, replacement: object, match: str
) -> None:
    value = _input()
    receipt = value["authority_receipts"]["native_application_execution"]
    receipt["subject"][field] = replacement
    _reseal_receipt(receipt)
    _reseal_top(value)

    if field == "completed_event_count":
        result = build_native_migration_verification(value)
        assert result["state"] == "REVIEW_REQUIRED"
        assert any(match in issue for issue in result["issues"])
    else:
        with pytest.raises(NativeMigrationVerificationError, match=match):
            build_native_migration_verification(value)


def test_cross_family_count_drift_never_verifies() -> None:
    value = _input()
    family = value["family_dispositions"][0]
    family["native_applied_count"] = 2
    family["verified_existing_bound_count"] = 0
    _reseal(value)

    receipt = build_native_migration_verification(value)

    assert receipt["state"] == "REVIEW_REQUIRED"
    assert any("native_applied_count_mismatch" in issue for issue in receipt["issues"])


def test_non_admissible_records_require_exact_approved_policy() -> None:
    value = _input()
    family = value["family_dispositions"][0]
    family["verified_existing_bound_count"] = 0
    family["approved_non_admissible_count"] = 1
    family["record_dispositions"][1]["disposition"] = "APPROVED_NON_ADMISSIBLE"
    _reseal(value)

    with pytest.raises(
        NativeMigrationVerificationError, match="non_admissible_policy_receipt_invalid"
    ):
        build_native_migration_verification(value)


def test_explicit_non_admissible_family_requires_and_accepts_exact_policy() -> None:
    value = _input()
    family = value["family_dispositions"][0]
    family["native_applied_count"] = 0
    family["verified_existing_bound_count"] = 0
    family["approved_non_admissible_count"] = 2
    for record in family["record_dispositions"]:
        record["disposition"] = "APPROVED_NON_ADMISSIBLE"
    family["non_admissible_policy"] = _seal_receipt(
        "twelvehats.qbo-non-admissible-policy.v1",
        "APPROVED",
        {
            "family_id": family["family_id"],
            "approved_record_keys": sorted(
                record["record_key"] for record in family["record_dispositions"]
            ),
            "reason_code": "SOURCE_FAMILY_HAS_NO_NATIVE_ACCOUNTING_EFFECT",
        },
    )
    _reseal(value)

    receipt = build_native_migration_verification(value)

    assert receipt["state"] == "NATIVE_MIGRATION_VERIFIED"


def test_report_scope_drift_is_rejected_before_verification() -> None:
    value = _input()
    report = value["report_receipts"][0]
    report["subject"]["report_manifest"]["branch_id"] = "other"
    _reseal(value)

    with pytest.raises(
        NativeMigrationVerificationError, match="report_branch_id_mismatch"
    ):
        build_native_migration_verification(value)


def test_required_families_cover_supported_evidence() -> None:
    from app.qbo_source.contracts import EntityKind
    from app.qbo_source.dimension_master_admission_models import FAMILIES
    from app.qbo_source.transaction_family_readiness import SUPPORTED_EVIDENCE_FAMILIES

    assert set(FAMILIES) | SUPPORTED_EVIDENCE_FAMILIES <= set(REQUIRED_FAMILY_IDS)
    assert {"company_info", "estimate", "attachable"} <= set(REQUIRED_FAMILY_IDS)
    assert "check" not in REQUIRED_FAMILY_IDS
    assert {kind.value for kind in EntityKind} == set(REQUIRED_FAMILY_IDS)


@pytest.mark.parametrize("family", sorted(APPROVED_NON_ACCOUNTING_FAMILIES))
def test_non_accounting_family_requires_exact_policy_reason(family: str) -> None:
    value = _input()
    row = next(
        item for item in value["family_dispositions"] if item["family_id"] == family
    )
    row["non_admissible_policy"]["subject"]["reason_code"] = "OTHER"
    _reseal_receipt(row["non_admissible_policy"])
    _reseal(value)

    receipt = build_native_migration_verification(value)

    assert receipt["state"] == "REVIEW_REQUIRED"
    assert f"{family}:non_admissible_policy_reason_invalid" in receipt["issues"]


def test_readback_rejects_ambiguous_or_redirected_evidence(tmp_path: Path) -> None:
    from scripts.verify_qbo_native_migration import verify_file

    source = tmp_path / "input.json"
    output = tmp_path / "output"
    output.mkdir(mode=0o700)
    source.write_bytes(b'{"scope":{"currency":"CAD","currency":"USD"}}')
    source.chmod(0o600)

    def verify(path=source, destination=output):
        return verify_file(
            input_path=path,
            expected_input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            output_dir=destination,
        )

    with pytest.raises(ValueError, match="duplicate verification field"):
        verify()
    source.write_text(json.dumps(_input()))
    link = tmp_path / "link"
    link.symlink_to(source)
    with pytest.raises(ValueError, match="regular file"):
        verify(path=link)
    redirected = tmp_path / "redirected"
    redirected.symlink_to(output)
    with pytest.raises(ValueError, match="real directory"):
        verify(destination=redirected)
    assert not list(output.iterdir())
    verify()
    (output / "native-migration-verification-receipt.json").chmod(0o644)
    with pytest.raises(ValueError, match="receipt conflicts"):
        verify()
