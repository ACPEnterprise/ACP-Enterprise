from __future__ import annotations

import base64
import copy
import hashlib

import pytest
from app.qbo_source.family_universe import (
    APPROVED_NON_ACCOUNTING_FAMILIES,
    NON_ACCOUNTING_POLICY_REASON_CODES,
)
from app.qbo_source.native_readback_collector import (
    NativeReadbackCollectionError,
    NativeReadbackCollector,
    ReadbackHttpResponse,
)
from app.qbo_source.post_admission_verification import (
    REQUIRED_CONTROL_IDS,
    REQUIRED_FAMILY_IDS,
    build_native_migration_verification,
    canonical_digest,
)

SHA = "a" * 40
DIGEST = "b" * 64
COMPANY = "11111111-1111-1111-1111-111111111111"
BRANCH = "22222222-2222-2222-2222-222222222222"
CUTOFF = "2026-11-30"
START = "2024-12-01"


def sealed(contract: str, state: str, subject: dict[str, object]) -> dict[str, object]:
    value: dict[str, object] = {
        "contract": contract,
        "state": state,
        "subject": subject,
        "subject_digest": canonical_digest(subject),
    }
    value["receipt_digest"] = canonical_digest(value)
    return value


def line_evidence() -> dict[str, object]:
    value: dict[str, object] = {
        "company_id": COMPANY,
        "branch_id": BRANCH,
        "line_id": "line-1",
        "journal_id": "journal-1",
        "debit": "100.00",
        "credit": "100.00",
    }
    value["line_version"] = {
        "contract": "ledger-line-evidence/v1",
        "proof": canonical_digest(value),
    }
    return value


def report(name: str) -> dict[str, object]:
    lines = [line_evidence()] if name == "general_ledger" else []
    return {
        "scope": {"company_id": COMPANY, "branch_id": BRANCH},
        "manifest": {
            "report_name": name,
            "company_id": COMPANY,
            "branch_id": BRANCH,
            "currency": "USD",
            "as_of_date": CUTOFF,
            "chart_version_id": "33333333-3333-3333-3333-333333333333",
            "chart_version": 2,
            "accounting_policy_versions": ["policy-v2"],
            "ledger_cutoff": canonical_digest(lines) if lines else "c" * 64,
            "contributing_line_count": len(lines),
            "checksum": "d" * 64,
        },
        "quality": {
            "completeness": "complete",
            "integrity": "passed",
            "review": "not_required",
            "reconciliation": (
                "not_applicable"
                if name in {"general_ledger", "income_statement"}
                else "reconciled"
            ),
            "variance": "0.00",
        },
        "rows": [
            {"canonical_evidence": value} for value in lines
        ],
        "ending_balance": "100.00",
        "total_debits": "100.00",
        "net_income": "100.00",
        "total_assets": "100.00",
    }


def family_records() -> tuple[list[dict[str, object]], dict[str, str]]:
    families: list[dict[str, object]] = []
    digests: dict[str, str] = {}
    for family in REQUIRED_FAMILY_IDS:
        disposition = (
            "APPROVED_NON_ADMISSIBLE"
            if family in APPROVED_NON_ACCOUNTING_FAMILIES
            else "VERIFIED_EXISTING_BOUND"
            if family == "company_info"
            else "NATIVE_APPLIED"
        )
        records = [
            {
                "record_key": f"{family}:1",
                "disposition": disposition,
                "evidence_receipt_digest": hashlib.sha256(family.encode()).hexdigest(),
                **(
                    {}
                    if disposition == "APPROVED_NON_ADMISSIBLE"
                    else {
                        "provider_version": "1",
                        "source_digest": hashlib.sha256(
                            f"{family}:source".encode()
                        ).hexdigest(),
                        "runtime_evidence_digest": hashlib.sha256(
                            family.encode()
                        ).hexdigest(),
                        "native_type": family,
                        "native_id": "33333333-3333-3333-3333-333333333333",
                        "application_version": 1,
                    }
                ),
            }
        ]
        digests[family] = canonical_digest(
            [
                {
                    key: record[key]
                    for key in (
                        "record_key",
                        "disposition",
                        "evidence_receipt_digest",
                    )
                }
                for record in records
            ]
        )
        family_value: dict[str, object] = {
                "family_id": family,
                "source_count": 1,
                "approved_exception_count": 0,
                "unexplained_hold_count": 0,
                "record_dispositions": records,
        }
        if family in APPROVED_NON_ACCOUNTING_FAMILIES:
            family_value["non_admissible_policy"] = sealed(
                "twelvehats.qbo-non-admissible-policy.v1",
                "APPROVED",
                {
                    "family_id": family,
                    "approved_record_keys": [f"{family}:1"],
                    "reason_code": NON_ACCOUNTING_POLICY_REASON_CODES[family],
                },
            )
        families.append(family_value)
    return families, digests


def authority_receipts(family_digests: dict[str, str]) -> tuple[dict[str, object], str]:
    base = {
        "company_id": COMPANY,
        "branch_id": BRANCH,
        "package_receipt_sha256": DIGEST,
        "admission_run_id": "run-1",
        "population_authority_digest": DIGEST,
    }
    admission = sealed("admission/v1", "COMPLETED", base)
    readiness = sealed(
        "readiness/v1",
        "COMPLETE",
        {
            **base,
            "admission_completion_receipt_digest": admission["receipt_digest"],
            "family_disposition_digests": family_digests,
        },
    )
    plan = sealed(
        "plan/v1",
        "REVIEWED",
        {
            **base,
            "family_readiness_receipt_digest": readiness["receipt_digest"],
            "family_disposition_digests": family_digests,
        },
    )
    execution = sealed(
        "execution/v1",
        "COMPLETED",
        {
            **base,
            "native_application_plan_receipt_digest": plan["receipt_digest"],
            "family_disposition_digests": family_digests,
            "execution_receipt_digest": "7" * 64,
            "event_chain_root": "8" * 64,
            "completed_event_count": 1,
        },
    )
    return {
        "admission_completion": admission,
        "family_readiness": readiness,
        "native_application_plan": plan,
        "native_application_execution": execution,
    }, str(admission["receipt_digest"])


def request() -> dict[str, object]:
    families, family_digests = family_records()
    receipts, admission_digest = authority_receipts(family_digests)
    controls = []
    paths = {
        "general_ledger": "ending_balance",
        "trial_balance": "total_debits",
        "profit_and_loss": "net_income",
        "balance_sheet": "total_assets",
        "cash_flow": "ending_cash",
        "accounts_receivable": "total_open_amount",
        "accounts_payable": "total_open_amount",
        "opening_balances": "total",
    }
    for identity in REQUIRED_CONTROL_IDS:
        source_bytes = f"authoritative-{identity}".encode()
        source_manifest = {
            "company_id": COMPANY,
            "branch_id": BRANCH,
            "authoritative_source_total": "100.00",
            "source_bytes_sha256": hashlib.sha256(source_bytes).hexdigest(),
        }
        controls.append(
            {
                "control_id": identity,
                "authoritative_source_total": "100.00",
                "native_total_path": paths[identity],
                "source_manifest": source_manifest,
                "source_bytes_b64": base64.b64encode(source_bytes).decode(),
            }
        )
    return {
        "contract": "twelvehats.qbo-native-readback-collection.v1",
        "runtime": {
            "base_url": "https://qualified.example.test",
            "expected_environment": "test",
            "disposable_environment": True,
        },
        "scope": {
            "company_id": COMPANY,
            "branch_id": BRANCH,
            "source_run_id": "source-1",
            "period_start": START,
            "accounting_date_cutoff": CUTOFF,
            "currency": "USD",
            "candidate_sha": SHA,
            "package_receipt_sha256": DIGEST,
            "admission_run_id": "run-1",
            "admission_completion_receipt_digest": admission_digest,
            "population_authority_version": "qbo-population-v1",
            "population_authority_digest": DIGEST,
        },
        "authentication": {
            "credential_reference": "/protected/readback.token",
            "prepared_by": "collector-user",
        },
        "captured_at": "2026-12-16T12:00:00+00:00",
        "opening_package_id": "opening-1",
        "audit_start_at": "2024-12-01T00:00:00+00:00",
        "audit_end_at": "2026-12-01T00:00:00+00:00",
        "authority_receipts": receipts,
        "source_controls": controls,
        "family_authority": families,
    }


def payloads() -> dict[str, object]:
    runtime_families = [
        {
            "source_family": family,
            "total_source": 1,
            "applied": (
                0
                if family in APPROVED_NON_ACCOUNTING_FAMILIES
                or family == "company_info"
                else 1
            ),
            "bound": 1 if family == "company_info" else 0,
            "approved_non_admissible": (
                1 if family in APPROVED_NON_ACCOUNTING_FAMILIES else 0
            ),
            "quarantined": 0,
            "provider_unavailable": 0,
            "unsupported": 0,
            "rejected": 0,
            "unexplained": 0,
        }
        for family in REQUIRED_FAMILY_IDS
    ]
    runtime_records = [
        {
            "record_key": f"{family}:1",
            "source_family": family,
            "provider_record_id": "1",
            "provider_version": "1",
            "source_digest": hashlib.sha256(f"{family}:source".encode()).hexdigest(),
            "evidence_digest": hashlib.sha256(family.encode()).hexdigest(),
            "disposition": "BOUND" if family == "company_info" else "APPLIED",
            "reason_code": "exact_test_evidence",
            "native_type": family,
            "native_id": "33333333-3333-3333-3333-333333333333",
            "application_version": 1,
        }
        for family in REQUIRED_FAMILY_IDS
        if family not in APPROVED_NON_ACCOUNTING_FAMILIES
    ]
    return {
        "/health": {
            "status": "healthy",
            "version": SHA,
            "environment": "test",
            "database": "connected",
        },
        "/health/ready": {
            "state": "HEALTHY",
            "components": [{"component": "database", "state": "HEALTHY"}],
        },
        "general-ledger": report("general_ledger"),
        "trial-balance": report("trial_balance"),
        "income-statement": report("income_statement"),
        "balance-sheet": report("balance_sheet"),
        "cash-flow": {
            "cutoff": CUTOFF,
            "currency": "USD",
            "completeness": "COMPLETE",
            "tie_status": "RECONCILED",
            "difference": "0.00",
            "ending_cash": "100.00",
        },
        "receivables-summary": {
            "branch_id": BRANCH,
            "currency": "USD",
            "evidence_state": "AVAILABLE",
            "reconstruction_hold_count": 0,
            "total_open_amount": "100.00",
        },
        "accounts-payable": {
            "as_of": CUTOFF,
            "items": [
                {
                    "currency": "USD",
                    "evidence_status": "AVAILABLE",
                    "open_amount": "100.00",
                }
            ],
            "total": 1,
            "limit": 200,
            "offset": 0,
            "next_offset": None,
            "completeness": "COMPLETE",
            "issues": [],
        },
        "opening-controls": {
            "status": "COMPLETE",
            "balanced": True,
            "total": "100.00",
        },
        "native-application": {
            "families": runtime_families,
            "admission_run": {"run_id": "run-1"},
            "transaction_family_readiness": {
                "state": "NATIVE_APPLICATION_VERIFIED",
                "readiness_digest": "e" * 64,
                "native_financial_mutation_authority": "none",
            },
        },
        "native-application/records": {
            "contract": "twelvehats.qbo-native-record-readback.v1",
            "company_id": COMPANY,
            "branch_id": BRANCH,
            "admission_run": {"run_id": "run-1"},
            "items": runtime_records,
            "total": len(runtime_records),
            "offset": 0,
            "limit": 500,
            "next_offset": None,
            "source_bytes_included": False,
            "qbo_write_performed": False,
            "accounting_posting_performed": False,
        },
        "audit/export": {
            "complete": True,
            "row_count": 1,
            "total_count": 1,
            "branch_id": BRANCH,
            "entries": [{"id": "audit-1"}],
            "evidence_digest": "f" * 64,
        },
    }


class FakeTransport:
    def __init__(self, values: dict[str, object]) -> None:
        self.values = values
        self.paths: list[str] = []
        self.origin = "https://qualified.example.test"

    def get(self, path: str, *, headers: dict[str, str]) -> ReadbackHttpResponse:
        self.paths.append(path)
        assert headers["X-Company-ID"] == COMPANY
        assert headers["X-Branch-ID"] == BRANCH
        assert headers["Authorization"] == "Bearer secret-value"
        key = next(
            (item for item in sorted(self.values, key=len, reverse=True) if item in path),
            None,
        )
        if key is None:
            raise AssertionError(path)
        return ReadbackHttpResponse(
            status=200,
            url=self.origin + path,
            headers={"x-request-id": f"req-{len(self.paths)}"},
            payload=copy.deepcopy(self.values[key]),
        )


def collect(
    *, request_value: dict[str, object] | None = None, values: dict[str, object] | None = None
) -> tuple[dict[str, object], FakeTransport]:
    transport = FakeTransport(values or payloads())
    capture = NativeReadbackCollector(transport).collect(
        request_value or request(), authorization_value="secret-value"
    )
    return capture, transport


def test_zero_variance_capture_finalizes_to_hardened_verifier() -> None:
    capture, transport = collect()
    subject = str(capture["review_subject_digest"])
    review_core = {
        "decision": "APPROVED",
        "reviewed_by": "independent-reviewer",
        "reviewed_at": "2026-12-16T13:00:00+00:00",
        "reviewed_evidence_digest": subject,
        "reviewer_session_receipt_digest": "9" * 64,
    }
    review = {
        **review_core,
        "reviewer_attestation_digest": canonical_digest(
            review_core | {"subject_digest": subject}
        ),
    }
    value = NativeReadbackCollector.finalize(capture, independent_review=review)
    receipt = build_native_migration_verification(value)
    assert receipt["state"] == "NATIVE_MIGRATION_VERIFIED"
    assert capture["credential_material_included"] is False
    assert "secret-value" not in str(capture)
    assert all(path.startswith("/") for path in transport.paths)


def test_legacy_check_family_is_normalized_to_purchase_without_count_drift() -> None:
    request_value = request()
    purchase_authority = next(
        row
        for row in request_value["family_authority"]
        if row["family_id"] == "purchase"
    )
    purchase_authority["family_id"] = "check"
    values = payloads()
    purchase_runtime = next(
        row
        for row in values["native-application"]["families"]
        if row["source_family"] == "purchase"
    )
    purchase_runtime["source_family"] = "check"

    capture, _ = collect(request_value=request_value, values=values)

    families = capture["verification_input"]["family_dispositions"]
    assert len(families) == len(REQUIRED_FAMILY_IDS)
    assert any(row["family_id"] == "purchase" for row in families)
    assert all(row["family_id"] != "check" for row in families)


def test_stale_serving_sha_fails_closed() -> None:
    values = payloads()
    values["/health"]["version"] = "0" * 40  # type: ignore[index]
    with pytest.raises(NativeReadbackCollectionError, match="candidate_sha_mismatch"):
        collect(values=values)


def test_scope_drift_fails_closed() -> None:
    values = payloads()
    values["trial-balance"]["manifest"]["branch_id"] = "wrong"  # type: ignore[index]
    with pytest.raises(NativeReadbackCollectionError, match="report_scope_mismatch"):
        collect(values=values)


def test_bad_line_checksum_fails_closed() -> None:
    values = payloads()
    values["general-ledger"]["rows"][0]["canonical_evidence"]["line_version"][  # type: ignore[index]
        "proof"
    ] = "0" * 64
    with pytest.raises(NativeReadbackCollectionError, match="ledger_line_proof_invalid"):
        collect(values=values)


@pytest.mark.parametrize(
    ("field", "replacement", "error"),
    [
        ("source_digest", "0" * 64, "native_record_evidence_mismatch"),
        ("native_id", "44444444-4444-4444-4444-444444444444", "native_record_evidence_mismatch"),
        ("provider_record_id", "other", "native_record_identity_invalid"),
    ],
)
def test_record_level_identity_drift_fails_closed(
    field: str, replacement: str, error: str
) -> None:
    values = payloads()
    records = values["native-application/records"]["items"]  # type: ignore[index]
    records[0][field] = replacement  # type: ignore[index]
    with pytest.raises(NativeReadbackCollectionError, match=error):
        collect(values=values)


def test_record_readback_must_match_exact_admission_run() -> None:
    values = payloads()
    values["native-application/records"]["admission_run"] = {  # type: ignore[index]
        "run_id": "other-run"
    }
    with pytest.raises(NativeReadbackCollectionError, match="native_record_run_mismatch"):
        collect(values=values)


def test_report_checksum_change_between_reads_fails_closed() -> None:
    class UnstableTransport(FakeTransport):
        calls = 0

        def get(self, path: str, *, headers: dict[str, str]) -> ReadbackHttpResponse:
            response = super().get(path, headers=headers)
            if "general-ledger" in path:
                self.calls += 1
                if self.calls == 2:
                    payload = copy.deepcopy(response.payload)
                    payload["manifest"]["checksum"] = "0" * 64  # type: ignore[index]
                    return ReadbackHttpResponse(
                        response.status, response.url, response.headers, payload
                    )
            return response

    with pytest.raises(NativeReadbackCollectionError, match="checksum_unstable"):
        NativeReadbackCollector(UnstableTransport(payloads())).collect(
            request(), authorization_value="secret-value"
        )


def test_partial_ap_page_fails_closed() -> None:
    values = payloads()
    values["accounts-payable"]["completeness"] = "PARTIAL"  # type: ignore[index]
    with pytest.raises(NativeReadbackCollectionError, match="accounts_payable_incomplete"):
        collect(values=values)


def test_ap_pagination_is_complete() -> None:
    values = payloads()
    first = values["accounts-payable"]
    assert isinstance(first, dict)
    first.update(total=2, next_offset=1, items=[first["items"][0]])  # type: ignore[index]

    class PagedTransport(FakeTransport):
        def get(self, path: str, *, headers: dict[str, str]) -> ReadbackHttpResponse:
            if "accounts-payable" in path and "offset=1" in path:
                self.paths.append(path)
                payload = copy.deepcopy(first)
                payload.update(offset=1, next_offset=None)
                return ReadbackHttpResponse(
                    200, self.origin + path, {"x-request-id": "page-2"}, payload
                )
            return super().get(path, headers=headers)

    transport = PagedTransport(values)
    capture = NativeReadbackCollector(transport).collect(
        request(), authorization_value="secret-value"
    )
    assert capture["contract"] == "twelvehats.qbo-native-readback-capture.v1"
    assert any("offset=1" in path for path in transport.paths)


def test_redirected_origin_is_rejected() -> None:
    transport = FakeTransport(payloads())
    transport.origin = "https://attacker.example.test"
    with pytest.raises(NativeReadbackCollectionError, match="origin_changed"):
        NativeReadbackCollector(transport).collect(
            request(), authorization_value="secret-value"
        )


def test_production_requires_disposable_authorization() -> None:
    value = request()
    value["runtime"] = {
        "base_url": "https://qualified.example.test",
        "expected_environment": "production",
        "disposable_environment": False,
    }
    with pytest.raises(NativeReadbackCollectionError, match="not_disposable"):
        collect(request_value=value)
