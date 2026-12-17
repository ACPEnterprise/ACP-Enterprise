from __future__ import annotations

import hashlib
import json
import stat
from pathlib import Path

import pytest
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
    }
    controls = [
        {
            "control_id": identity,
            "authoritative_source_total": "100.00",
            "native_total": "100.00",
            "variance": "0.00",
            "unexplained_variance": "0.00",
            "quality_state": "COMPLETE_RECONCILED",
            "report_checksum": hashlib.sha256(f"report:{identity}".encode()).hexdigest(),
            "source_evidence_digest": hashlib.sha256(
                f"source:{identity}".encode()
            ).hexdigest(),
            "cutoff": scope["accounting_date_cutoff"],
            "currency": scope["currency"],
            "branch_id": scope["branch_id"],
        }
        for identity in REQUIRED_CONTROL_IDS
    ]
    families = [
        {
            "family_id": identity,
            "source_count": 2,
            "admitted_count": 1,
            "held_count": 1,
            "explained_hold_count": 1,
            "approved_exception_count": 0,
            "unexplained_hold_count": 0,
            "disposition_digest": hashlib.sha256(
                f"family:{identity}".encode()
            ).hexdigest(),
        }
        for identity in REQUIRED_FAMILY_IDS
    ]
    subject = {
        "contract": "twelvehats.qbo-native-migration-verification-input.v1",
        "state": "AUTHENTICATED_NATIVE_READBACK",
        "scope": scope,
        "authentication": authentication,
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
    controls = value["controls"]
    assert isinstance(controls, list)
    control = controls[0]
    assert isinstance(control, dict)
    control["native_total"] = "101.00"
    control["variance"] = "1.00"
    control["unexplained_variance"] = "1.00"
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
    controls = value["controls"]
    assert isinstance(controls, list)
    control = controls[0]
    assert isinstance(control, dict)
    control["native_total"] = 100.0
    with pytest.raises(NativeMigrationVerificationError, match="native_total_invalid"):
        build_native_migration_verification(value)


def _reseal(value: dict[str, object]) -> None:
    subject = {
        key: value[key]
        for key in (
            "contract",
            "state",
            "scope",
            "authentication",
            "required_families",
            "controls",
            "family_dispositions",
        )
    }
    subject["controls"] = sorted(
        subject["controls"], key=lambda item: item["control_id"]  # type: ignore[index]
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
        ("controls", "branch_id", "other", "branch_mismatch"),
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
    if field is None:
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


def test_required_families_cover_supported_evidence() -> None:
    from app.qbo_source.dimension_master_admission_models import FAMILIES
    from app.qbo_source.transaction_family_readiness import SUPPORTED_EVIDENCE_FAMILIES

    assert set(FAMILIES) | SUPPORTED_EVIDENCE_FAMILIES <= set(REQUIRED_FAMILY_IDS)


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
