"""Authenticated, read-only collection of native-accounting verification evidence.

The collector deliberately owns no credentials and has no mutation methods.  A
protected-host adapter supplies a short-lived credential to an injected GET-only
transport.  The resulting document is the review subject for
``post_admission_verification``; an independent reviewer must still attest it.
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Protocol
from urllib.parse import urlencode, urlsplit, urlunsplit

from app.qbo_source.family_universe import canonical_family
from app.qbo_source.post_admission_verification import (
    REQUIRED_CONTROL_IDS,
    REQUIRED_FAMILY_IDS,
    canonical_digest,
)


class NativeReadbackCollectionError(ValueError):
    """The runtime cannot support an authoritative readback receipt."""


_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_ZERO = Decimal("0.00")


@dataclass(frozen=True, slots=True)
class ReadbackHttpResponse:
    status: int
    url: str
    headers: Mapping[str, str]
    payload: object


class ReadbackTransport(Protocol):
    def get(
        self, path: str, *, headers: Mapping[str, str]
    ) -> ReadbackHttpResponse: ...


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise NativeReadbackCollectionError(f"{label}_invalid")
    return value


def _sequence(value: object, label: str) -> Sequence[object]:
    if not isinstance(value, list):
        raise NativeReadbackCollectionError(f"{label}_invalid")
    return value


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise NativeReadbackCollectionError(f"{label}_invalid")
    return value.strip()


def _digest(value: object, label: str) -> str:
    result = _text(value, label)
    if _HEX64.fullmatch(result) is None:
        raise NativeReadbackCollectionError(f"{label}_invalid")
    return result


def _count(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise NativeReadbackCollectionError(f"{label}_invalid")
    return value


def _money(value: object, label: str) -> Decimal:
    if value is None or isinstance(value, (bool, float)):
        raise NativeReadbackCollectionError(f"{label}_invalid")
    try:
        result = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as error:
        raise NativeReadbackCollectionError(f"{label}_invalid") from error
    if not result.is_finite():
        raise NativeReadbackCollectionError(f"{label}_invalid")
    return result


def _money_text(value: Decimal) -> str:
    return format(value, ".2f")


def _origin(value: str) -> tuple[str, str, int | None]:
    parsed = urlsplit(value)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise NativeReadbackCollectionError("runtime_origin_invalid")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise NativeReadbackCollectionError("runtime_origin_invalid")
    if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise NativeReadbackCollectionError("runtime_origin_must_use_https")
    return parsed.scheme, parsed.hostname.lower(), parsed.port


def _response_origin(value: str) -> tuple[str, str, int | None]:
    parsed = urlsplit(value)
    if parsed.username or parsed.password or parsed.fragment:
        raise NativeReadbackCollectionError("runtime_response_url_invalid")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise NativeReadbackCollectionError("runtime_response_url_invalid")
    return parsed.scheme, parsed.hostname.lower(), parsed.port


def _origin_text(value: tuple[str, str, int | None]) -> str:
    scheme, hostname, port = value
    authority = f"[{hostname}]" if ":" in hostname else hostname
    if port is not None:
        authority = f"{authority}:{port}"
    return f"{scheme}://{authority}"


def _sealed_receipt(
    *, contract: str, state: str, subject: Mapping[str, object]
) -> dict[str, object]:
    normalized = dict(subject)
    subject_digest = canonical_digest(normalized)
    receipt: dict[str, object] = {
        "contract": contract,
        "state": state,
        "subject": normalized,
        "subject_digest": subject_digest,
    }
    receipt["receipt_digest"] = canonical_digest(receipt)
    return receipt


def _path(path: str, **query: object) -> str:
    pairs = [(key, str(value)) for key, value in query.items() if value is not None]
    return urlunsplit(("", "", path, urlencode(pairs), ""))


def _at(value: object, dotted_path: str) -> object:
    current = value
    for part in dotted_path.split("."):
        if isinstance(current, Mapping):
            if part not in current:
                raise NativeReadbackCollectionError(
                    f"native_total_path_missing:{dotted_path}"
                )
            current = current[part]
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            if index >= len(current):
                raise NativeReadbackCollectionError(
                    f"native_total_path_missing:{dotted_path}"
                )
            current = current[index]
        else:
            raise NativeReadbackCollectionError(
                f"native_total_path_missing:{dotted_path}"
            )
    return current


def _canonical_lines(payload: Mapping[str, object]) -> list[object]:
    rows = _sequence(payload.get("rows"), "general_ledger_rows")
    evidence: list[object] = []
    for raw in rows:
        row = _mapping(raw, "general_ledger_row")
        value = _mapping(row.get("canonical_evidence"), "canonical_line_evidence")
        unsigned = dict(value)
        line_version = _mapping(unsigned.pop("line_version", None), "line_version")
        if line_version.get("contract") != "ledger-line-evidence/v1":
            raise NativeReadbackCollectionError("ledger_line_contract_invalid")
        if line_version.get("proof") != canonical_digest(unsigned):
            raise NativeReadbackCollectionError("ledger_line_proof_invalid")
        evidence.append(value)
    return evidence


class NativeReadbackCollector:
    def __init__(self, transport: ReadbackTransport) -> None:
        self._transport = transport

    def collect(
        self,
        request: Mapping[str, object],
        *,
        authorization_value: str,
    ) -> dict[str, object]:
        if not authorization_value.strip():
            raise NativeReadbackCollectionError("authorization_value_empty")
        if request.get("contract") != "twelvehats.qbo-native-readback-collection.v1":
            raise NativeReadbackCollectionError("collection_contract_invalid")
        runtime = _mapping(request.get("runtime"), "runtime")
        scope = _mapping(request.get("scope"), "scope")
        authentication = _mapping(request.get("authentication"), "authentication")
        expected_origin = _origin(_text(runtime.get("base_url"), "base_url"))
        environment = _text(runtime.get("expected_environment"), "environment")
        disposable = runtime.get("disposable_environment") is True
        if environment == "production" and (
            not disposable
            or not _HEX64.fullmatch(str(runtime.get("disposable_authorization_digest", "")))
        ):
            raise NativeReadbackCollectionError("production_runtime_not_disposable")
        candidate = _text(scope.get("candidate_sha"), "candidate_sha")
        if _SHA.fullmatch(candidate) is None:
            raise NativeReadbackCollectionError("candidate_sha_invalid")
        company_id = _text(scope.get("company_id"), "company_id")
        branch_id = _text(scope.get("branch_id"), "branch_id")
        cutoff = _text(scope.get("accounting_date_cutoff"), "cutoff")
        start = _text(scope.get("period_start"), "period_start")
        currency = _text(scope.get("currency"), "currency")
        credential_reference = _text(
            authentication.get("credential_reference"), "credential_reference"
        )
        if not credential_reference.startswith(("/", "env://")):
            raise NativeReadbackCollectionError("credential_reference_invalid")
        if "token" in credential_reference.casefold() and authorization_value in credential_reference:
            raise NativeReadbackCollectionError("credential_reference_contains_secret")
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {authorization_value}",
            "X-Company-ID": company_id,
            "X-Branch-ID": branch_id,
        }
        observed: dict[str, object] = {}

        def get(name: str, path: str) -> Mapping[str, object]:
            response = self._transport.get(path, headers=headers)
            if response.status != 200:
                raise NativeReadbackCollectionError(f"endpoint_failed:{name}")
            if _response_origin(response.url) != expected_origin:
                raise NativeReadbackCollectionError(f"endpoint_origin_changed:{name}")
            payload = _mapping(response.payload, f"{name}_payload")
            observed[name] = {
                "path": path,
                "payload_digest": canonical_digest(payload),
                "request_id": response.headers.get("x-request-id"),
            }
            return payload

        health = get("health", "/health")
        ready = get("ready", "/health/ready")
        if health.get("version") != candidate:
            raise NativeReadbackCollectionError("runtime_candidate_sha_mismatch")
        if health.get("environment") != environment:
            raise NativeReadbackCollectionError("runtime_environment_mismatch")
        if health.get("database") != "connected":
            raise NativeReadbackCollectionError("runtime_database_not_connected")
        if ready.get("state") != "HEALTHY":
            raise NativeReadbackCollectionError("runtime_not_ready")
        components = _sequence(ready.get("components"), "readiness_components")
        database_components = [
            _mapping(item, "readiness_component")
            for item in components
            if isinstance(item, Mapping) and item.get("component") == "database"
        ]
        if len(database_components) != 1 or database_components[0].get("state") != "HEALTHY":
            raise NativeReadbackCollectionError("runtime_database_readiness_invalid")

        report_paths = {
            "general_ledger": _path(
                "/api/v1/accounting/reports/general-ledger",
                start_date=start,
                end_date=cutoff,
                branch_id=branch_id,
            ),
            "trial_balance": _path(
                "/api/v1/accounting/reports/trial-balance",
                start_date=start,
                as_of=cutoff,
                branch_id=branch_id,
            ),
            "profit_and_loss": _path(
                "/api/v1/accounting/reports/income-statement",
                start_date=start,
                end_date=cutoff,
                branch_id=branch_id,
            ),
            "balance_sheet": _path(
                "/api/v1/accounting/reports/balance-sheet",
                as_of=cutoff,
                branch_id=branch_id,
            ),
        }
        report_payloads: dict[str, Mapping[str, object]] = {}
        for identity, path in report_paths.items():
            first = get(identity, path)
            # A second independent read must identify the same immutable report.
            second = get(f"{identity}_repeat", path)
            first_manifest = _mapping(first.get("manifest"), f"{identity}_manifest")
            second_manifest = _mapping(
                second.get("manifest"), f"{identity}_repeat_manifest"
            )
            checksum = _digest(first_manifest.get("checksum"), f"{identity}_checksum")
            if second_manifest.get("checksum") != checksum:
                raise NativeReadbackCollectionError(f"report_checksum_unstable:{identity}")
            if (
                str(first_manifest.get("company_id")) != company_id
                or str(first_manifest.get("branch_id")) != branch_id
                or first_manifest.get("currency") != currency
                or first_manifest.get("as_of_date") != cutoff
            ):
                raise NativeReadbackCollectionError(f"report_scope_mismatch:{identity}")
            if not first_manifest.get("chart_version_id") or not isinstance(
                first_manifest.get("chart_version"), int
            ):
                raise NativeReadbackCollectionError(f"chart_version_missing:{identity}")
            policies = first_manifest.get("accounting_policy_versions")
            if not isinstance(policies, list):
                raise NativeReadbackCollectionError(f"policy_versions_missing:{identity}")
            _digest(first_manifest.get("ledger_cutoff"), f"{identity}_ledger_cutoff")
            quality = _mapping(first.get("quality"), f"{identity}_quality")
            if quality.get("integrity") != "passed":
                raise NativeReadbackCollectionError(f"report_integrity_failed:{identity}")
            report_payloads[identity] = first

        gl_lines = _canonical_lines(report_payloads["general_ledger"])
        gl_manifest = _mapping(
            report_payloads["general_ledger"].get("manifest"), "general_ledger_manifest"
        )
        if gl_manifest.get("ledger_cutoff") != canonical_digest(gl_lines):
            raise NativeReadbackCollectionError("general_ledger_cutoff_invalid")
        if gl_manifest.get("contributing_line_count") != len(gl_lines):
            raise NativeReadbackCollectionError("general_ledger_count_invalid")

        cash_flow = get(
            "cash_flow",
            _path(
                "/api/v1/accounting/banking/cash-flow",
                period_start=start,
                period_end=cutoff,
            ),
        )
        if cash_flow.get("cutoff") != cutoff or cash_flow.get("currency") != currency:
            raise NativeReadbackCollectionError("cash_flow_scope_mismatch")
        ar = get(
            "accounts_receivable",
            _path(
                "/api/v1/invoices/receivables-summary",
                as_of=cutoff,
                branch_id=branch_id,
            ),
        )
        if str(ar.get("branch_id")) != branch_id or ar.get("currency") != currency:
            raise NativeReadbackCollectionError("accounts_receivable_scope_mismatch")
        ap = self._collect_ap(
            get=get, cutoff=cutoff, currency=currency
        )
        opening_package_id = _text(
            request.get("opening_package_id"), "opening_package_id"
        )
        opening = get(
            "opening_balances",
            f"/api/v1/accounting/opening-controls/{opening_package_id}",
        )
        native_ledger = get(
            "native_application",
            "/api/v1/accounting/source-evidence/qbo/native-application",
        )
        admission_run = _mapping(native_ledger.get("admission_run"), "admission_run")
        if admission_run.get("run_id") != scope.get("admission_run_id"):
            raise NativeReadbackCollectionError("admission_run_identity_mismatch")
        readiness = _mapping(
            native_ledger.get("transaction_family_readiness"),
            "transaction_family_readiness",
        )
        if readiness.get("native_financial_mutation_authority") != "none":
            raise NativeReadbackCollectionError("family_readiness_authority_invalid")
        native_records: list[object] = []
        record_offset = 0
        record_total: int | None = None
        while True:
            page = get(
                f"native_application_records_{record_offset}",
                _path(
                    "/api/v1/accounting/source-evidence/qbo/native-application/records",
                    offset=record_offset,
                    limit=500,
                ),
            )
            if page.get("contract") != "twelvehats.qbo-native-record-readback.v1":
                raise NativeReadbackCollectionError("native_record_contract_invalid")
            if (
                str(page.get("company_id")) != company_id
                or str(page.get("branch_id")) != branch_id
                or page.get("source_bytes_included") is not False
                or page.get("qbo_write_performed") is not False
                or page.get("accounting_posting_performed") is not False
            ):
                raise NativeReadbackCollectionError("native_record_scope_mismatch")
            page_run = _mapping(page.get("admission_run"), "native_record_admission_run")
            if (
                page_run != admission_run
                or page_run.get("run_id") != scope.get("admission_run_id")
            ):
                raise NativeReadbackCollectionError("native_record_run_mismatch")
            if _count(page.get("offset"), "native_record_offset") != record_offset:
                raise NativeReadbackCollectionError("native_record_page_invalid")
            declared_total = _count(page.get("total"), "native_record_total")
            if record_total is None:
                record_total = declared_total
            elif record_total != declared_total:
                raise NativeReadbackCollectionError("native_record_total_changed")
            page_items = list(_sequence(page.get("items"), "native_record_items"))
            native_records.extend(page_items)
            next_offset = page.get("next_offset")
            if next_offset is None:
                break
            expected_offset = record_offset + len(page_items)
            if _count(next_offset, "native_record_next_offset") != expected_offset:
                raise NativeReadbackCollectionError("native_record_page_invalid")
            if expected_offset <= record_offset:
                raise NativeReadbackCollectionError("native_record_page_invalid")
            record_offset = expected_offset
        if record_total != len(native_records):
            raise NativeReadbackCollectionError("native_record_population_incomplete")
        audit = get(
            "audit_export",
            _path(
                "/api/v1/accounting/audit/export",
                start_at=_text(request.get("audit_start_at"), "audit_start_at"),
                end_at=_text(request.get("audit_end_at"), "audit_end_at"),
                branch_id=branch_id,
                limit=1000,
            ),
        )
        entries = _sequence(audit.get("entries"), "audit_entries")
        if (
            audit.get("complete") is not True
            or audit.get("row_count") != len(entries)
            or audit.get("total_count") != len(entries)
            or str(audit.get("branch_id")) != branch_id
        ):
            raise NativeReadbackCollectionError("audit_export_incomplete")
        _digest(audit.get("evidence_digest"), "audit_evidence_digest")

        payloads: dict[str, Mapping[str, object]] = {
            **report_payloads,
            "cash_flow": cash_flow,
            "accounts_receivable": ar,
            "accounts_payable": ap,
            "opening_balances": opening,
        }
        authority_receipts = dict(
            _mapping(request.get("authority_receipts"), "authority_receipts")
        )
        if set(authority_receipts) != {
            "admission_completion",
            "family_readiness",
            "native_application_plan",
            "native_application_execution",
        }:
            raise NativeReadbackCollectionError("authority_receipt_set_incomplete")
        runtime_identity = {
            "origin": _origin_text(expected_origin),
            "candidate_sha": candidate,
            "environment": environment,
            "database": "connected",
            "readiness_digest": canonical_digest(ready),
        }
        session_subject = {
            "runtime_identity": runtime_identity,
            "company_id": company_id,
            "branch_id": branch_id,
            "credential_reference": credential_reference,
            "observed": observed,
            "audit_evidence_digest": audit["evidence_digest"],
            "family_readiness_digest": readiness.get("readiness_digest"),
        }
        authenticated_session_receipt_digest = canonical_digest(session_subject)
        collector_receipt_digest = canonical_digest(
            {
                "contract": "twelvehats.qbo-native-readback-collector-receipt.v1",
                "runtime_identity": runtime_identity,
                "session_receipt_digest": authenticated_session_receipt_digest,
                "scope": dict(scope),
                "observed": observed,
                "http_methods": ["GET"],
                "external_mutation": False,
            }
        )
        report_receipts, controls = self._report_receipts(
            _sequence(request.get("source_controls"), "source_controls"),
            payloads=payloads,
            scope=scope,
            collector_receipt_digest=collector_receipt_digest,
        )
        families = self._families(
            _sequence(request.get("family_authority"), "family_authority"),
            runtime_families=_sequence(native_ledger.get("families"), "runtime_families"),
            runtime_records=native_records,
        )
        subject: dict[str, object] = {
            "contract": "twelvehats.qbo-native-migration-verification-input.v1",
            "state": "AUTHENTICATED_NATIVE_READBACK",
            "scope": {
                key: scope[key]
                for key in (
                    "company_id",
                    "branch_id",
                    "source_run_id",
                    "accounting_date_cutoff",
                    "currency",
                    "candidate_sha",
                    "package_receipt_sha256",
                    "admission_run_id",
                    "admission_completion_receipt_digest",
                    "population_authority_version",
                    "population_authority_digest",
                )
            },
            "authentication": {
                "state": "AUTHENTICATED_READBACK",
                "prepared_by": _text(authentication.get("prepared_by"), "prepared_by"),
                "captured_at": _text(request.get("captured_at"), "captured_at"),
                "authenticated_session_receipt_digest": authenticated_session_receipt_digest,
                "runtime_identity_digest": canonical_digest(runtime_identity),
                "collector_receipt_digest": collector_receipt_digest,
            },
            "authority_receipts": authority_receipts,
            "report_receipts": report_receipts,
            "required_families": sorted(REQUIRED_FAMILY_IDS),
            "controls": controls,
            "family_dispositions": families,
        }
        subject["readback_digest"] = canonical_digest(subject)
        return {
            "contract": "twelvehats.qbo-native-readback-capture.v1",
            "verification_input": subject,
            "review_subject_digest": subject["readback_digest"],
            "runtime_identity": runtime_identity,
            "audit_evidence_digest": audit["evidence_digest"],
            "collector_receipt_digest": collector_receipt_digest,
            "external_mutation": False,
            "http_methods": ["GET"],
            "credential_material_included": False,
        }

    @staticmethod
    def finalize(
        capture: Mapping[str, object], *, independent_review: Mapping[str, object]
    ) -> dict[str, object]:
        if capture.get("contract") != "twelvehats.qbo-native-readback-capture.v1":
            raise NativeReadbackCollectionError("capture_contract_invalid")
        value = dict(_mapping(capture.get("verification_input"), "verification_input"))
        if independent_review.get("reviewed_evidence_digest") != capture.get(
            "review_subject_digest"
        ):
            raise NativeReadbackCollectionError("independent_review_subject_mismatch")
        value["independent_review"] = dict(independent_review)
        return value

    @staticmethod
    def _collect_ap(*, get: object, cutoff: str, currency: str) -> dict[str, object]:
        getter = get
        offset = 0
        items: list[object] = []
        total: int | None = None
        issues: list[object] = []
        while True:
            page = getter(
                f"accounts_payable_page_{offset}",
                _path("/api/v1/accounts-payable/aging", as_of=cutoff, limit=200, offset=offset),
            )
            if page.get("as_of") != cutoff:
                raise NativeReadbackCollectionError("accounts_payable_cutoff_mismatch")
            page_items = list(_sequence(page.get("items"), "accounts_payable_items"))
            if total is None:
                total = _count(page.get("total"), "accounts_payable_total")
            elif page.get("total") != total:
                raise NativeReadbackCollectionError("accounts_payable_total_changed")
            if page.get("offset") != offset or page.get("limit") != 200:
                raise NativeReadbackCollectionError("accounts_payable_page_mismatch")
            items.extend(page_items)
            issues.extend(_sequence(page.get("issues"), "accounts_payable_issues"))
            next_offset = page.get("next_offset")
            if next_offset is None:
                if page.get("completeness") != "COMPLETE":
                    raise NativeReadbackCollectionError("accounts_payable_incomplete")
                break
            if not isinstance(next_offset, int) or next_offset <= offset:
                raise NativeReadbackCollectionError("accounts_payable_pagination_invalid")
            offset = next_offset
        if total != len(items):
            raise NativeReadbackCollectionError("accounts_payable_truncated")
        total_open = _ZERO
        for raw in items:
            item = _mapping(raw, "accounts_payable_item")
            if item.get("currency") != currency:
                raise NativeReadbackCollectionError("accounts_payable_currency_mismatch")
            if item.get("evidence_status") != "AVAILABLE" or item.get("open_amount") is None:
                raise NativeReadbackCollectionError("accounts_payable_evidence_incomplete")
            total_open += _money(item["open_amount"], "accounts_payable_open_amount")
        result: dict[str, object] = {
            "as_of": cutoff,
            "currency": currency,
            "items": items,
            "total": total,
            "issues": issues,
            "completeness": "COMPLETE",
            "total_open_amount": _money_text(total_open),
        }
        result["evidence_digest"] = canonical_digest(result)
        return result

    @staticmethod
    def _report_receipts(
        values: Sequence[object],
        *,
        payloads: Mapping[str, Mapping[str, object]],
        scope: Mapping[str, object],
        collector_receipt_digest: str,
    ) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
        authorities: dict[str, Mapping[str, object]] = {}
        for raw in values:
            value = _mapping(raw, "source_control")
            identity = _text(value.get("control_id"), "control_id")
            if identity in authorities:
                raise NativeReadbackCollectionError("duplicate_source_control")
            authorities[identity] = value
        if set(authorities) != set(REQUIRED_CONTROL_IDS):
            raise NativeReadbackCollectionError("source_control_set_incomplete")
        controls: list[dict[str, object]] = []
        receipts: list[dict[str, object]] = []
        for identity in REQUIRED_CONTROL_IDS:
            authority = authorities[identity]
            payload = payloads[identity]
            source_total = _money(
                authority.get("authoritative_source_total"), "authoritative_source_total"
            )
            native_total = _money(
                _at(payload, _text(authority.get("native_total_path"), "native_total_path")),
                "native_total",
            )
            unexplained = _money(
                authority.get("unexplained_variance", "0.00"), "unexplained_variance"
            )
            quality_state = NativeReadbackCollector._quality(identity, payload)
            source_bytes_b64 = _text(
                authority.get("source_bytes_b64"), "source_bytes_b64"
            )
            try:
                source_bytes = base64.b64decode(source_bytes_b64, validate=True)
            except ValueError as error:
                raise NativeReadbackCollectionError("source_bytes_b64_invalid") from error
            source_manifest = dict(
                _mapping(authority.get("source_manifest"), "source_manifest")
            )
            if (
                source_manifest.get("company_id") != scope["company_id"]
                or source_manifest.get("branch_id") != scope["branch_id"]
                or _money(
                    source_manifest.get("authoritative_source_total"),
                    "source_manifest_total",
                )
                != source_total
                or source_manifest.get("source_bytes_sha256")
                != hashlib.sha256(source_bytes).hexdigest()
            ):
                raise NativeReadbackCollectionError(
                    f"source_manifest_scope_or_digest_mismatch:{identity}"
                )
            runtime_manifest = payload.get("manifest")
            report_manifest: dict[str, object] = {
                "control_id": identity,
                "company_id": scope["company_id"],
                "branch_id": scope["branch_id"],
                "cutoff": scope["accounting_date_cutoff"],
                "currency": scope["currency"],
                "native_total": _money_text(native_total),
                "unexplained_variance": _money_text(unexplained),
                "quality_state": quality_state,
                "runtime_payload_digest": canonical_digest(payload),
                "runtime_report_manifest": (
                    dict(_mapping(runtime_manifest, "runtime_report_manifest"))
                    if runtime_manifest is not None
                    else None
                ),
            }
            receipt = _sealed_receipt(
                contract="twelvehats.qbo-native-pinned-report-receipt.v1",
                state="PINNED_AUTHENTICATED",
                subject={
                    "control_id": identity,
                    "collector_receipt_digest": collector_receipt_digest,
                    "report_manifest": report_manifest,
                    "report_checksum": canonical_digest(report_manifest),
                    "source_manifest": source_manifest,
                    "source_evidence_digest": canonical_digest(source_manifest),
                    "source_bytes_b64": source_bytes_b64,
                },
            )
            receipts.append(receipt)
            controls.append(
                {
                    "control_id": identity,
                    "report_receipt_digest": receipt["receipt_digest"],
                }
            )
        return (
            sorted(
                receipts,
                key=lambda item: str(_mapping(item["subject"], "subject")["control_id"]),
            ),
            sorted(controls, key=lambda item: str(item["control_id"])),
        )

    @staticmethod
    def _quality(identity: str, payload: Mapping[str, object]) -> str:
        if identity in {"general_ledger", "trial_balance", "profit_and_loss", "balance_sheet"}:
            quality = _mapping(payload.get("quality"), "report_quality")
            return (
                "COMPLETE_RECONCILED"
                if quality.get("completeness") in {"complete", "COMPLETE"}
                and quality.get("integrity") == "passed"
                and quality.get("review") in {"not_required", "complete", "COMPLETE"}
                and quality.get("reconciliation") in {"reconciled", "not_applicable"}
                and _money(quality.get("variance"), "report_variance") == _ZERO
                else "REVIEW_REQUIRED"
            )
        if identity == "cash_flow":
            return (
                "COMPLETE_RECONCILED"
                if payload.get("completeness") == "COMPLETE"
                and payload.get("tie_status") == "RECONCILED"
                and _money(payload.get("difference"), "cash_flow_difference") == _ZERO
                else "REVIEW_REQUIRED"
            )
        if identity == "accounts_receivable":
            return (
                "COMPLETE_RECONCILED"
                if payload.get("evidence_state") in {"AVAILABLE", "MEASURED_ZERO"}
                and payload.get("reconstruction_hold_count") == 0
                else "REVIEW_REQUIRED"
            )
        if identity == "accounts_payable":
            return (
                "COMPLETE_RECONCILED"
                if payload.get("completeness") == "COMPLETE" and not payload.get("issues")
                else "REVIEW_REQUIRED"
            )
        return (
            "COMPLETE_RECONCILED"
            if payload.get("status") in {"POSTED", "VERIFIED", "COMPLETE"}
            and payload.get("balanced") is not False
            else "REVIEW_REQUIRED"
        )

    @staticmethod
    def _families(
        values: Sequence[object], *, runtime_families: Sequence[object],
        runtime_records: Sequence[object]
    ) -> list[dict[str, object]]:
        authority: dict[str, dict[str, object]] = {}
        for raw in values:
            source = dict(_mapping(raw, "family_authority"))
            family = canonical_family(
                _text(source.get("family_id"), "family_id")
            )
            source["family_id"] = family
            existing = authority.get(family)
            if existing is None:
                authority[family] = source
                continue
            existing["source_count"] = _count(
                existing.get("source_count"), "source_count"
            ) + _count(source.get("source_count"), "source_count")
            existing["approved_exception_count"] = _count(
                existing.get("approved_exception_count", 0),
                "approved_exception_count",
            ) + _count(source.get("approved_exception_count", 0), "approved_exception_count")
            existing["unexplained_hold_count"] = _count(
                existing.get("unexplained_hold_count", 0),
                "unexplained_hold_count",
            ) + _count(source.get("unexplained_hold_count", 0), "unexplained_hold_count")
            existing_records = list(
                _sequence(existing.get("record_dispositions"), "record_dispositions")
            )
            existing_records.extend(
                _sequence(source.get("record_dispositions"), "record_dispositions")
            )
            existing["record_dispositions"] = existing_records
            if source.get("non_admissible_policy") is not None:
                if existing.get("non_admissible_policy") is not None:
                    raise NativeReadbackCollectionError(
                        "duplicate_non_admissible_policy"
                    )
                existing["non_admissible_policy"] = source["non_admissible_policy"]

        runtime: dict[str, dict[str, object]] = {}
        runtime_count_keys = (
            "total_source",
            "applied",
            "bound",
            "approved_non_admissible",
            "quarantined",
            "provider_unavailable",
            "unsupported",
            "rejected",
            "unexplained",
        )
        for raw in runtime_families:
            observed = dict(_mapping(raw, "runtime_family"))
            family = canonical_family(
                _text(observed.get("source_family"), "source_family")
            )
            observed["source_family"] = family
            existing = runtime.get(family)
            if existing is None:
                runtime[family] = observed
                continue
            for key in runtime_count_keys:
                existing[key] = _count(existing.get(key, 0), key) + _count(
                    observed.get(key, 0), key
                )
        if set(authority) != set(REQUIRED_FAMILY_IDS) or set(runtime) != set(
            REQUIRED_FAMILY_IDS
        ):
            raise NativeReadbackCollectionError("family_population_incomplete")
        runtime_states = {
            "APPLIED": "NATIVE_APPLIED",
            "BOUND": "VERIFIED_EXISTING_BOUND",
            "QUARANTINED": "HELD",
            "PROVIDER_UNAVAILABLE": "HELD",
            "UNSUPPORTED": "HELD",
            "REJECTED_WITH_REASON": "HELD",
        }
        exact_runtime: dict[str, Mapping[str, object]] = {}
        for raw in runtime_records:
            item = _mapping(raw, "native_record")
            family = canonical_family(
                _text(item.get("source_family"), "native_record_family")
            )
            provider_id = _text(
                item.get("provider_record_id"), "native_record_provider_id"
            )
            record_key = f"{family}:{provider_id}"
            if item.get("record_key") != record_key or record_key in exact_runtime:
                raise NativeReadbackCollectionError("native_record_identity_invalid")
            _digest(item.get("source_digest"), "native_record_source_digest")
            _digest(item.get("evidence_digest"), "native_record_evidence_digest")
            state = runtime_states.get(str(item.get("disposition")))
            if state is None:
                raise NativeReadbackCollectionError("native_record_disposition_invalid")
            if state in {"NATIVE_APPLIED", "VERIFIED_EXISTING_BOUND"} and (
                not item.get("native_type") or not item.get("native_id")
            ):
                raise NativeReadbackCollectionError("native_record_target_missing")
            exact_runtime[record_key] = item
        result: list[dict[str, object]] = []
        for family in REQUIRED_FAMILY_IDS:
            source = authority[family]
            observed = runtime[family]
            source_count = _count(source.get("source_count"), "source_count")
            if observed.get("total_source") != source_count:
                raise NativeReadbackCollectionError(f"family_source_count_mismatch:{family}")
            records = [
                dict(_mapping(item, "record_disposition"))
                for item in _sequence(
                    source.get("record_dispositions"), "record_dispositions"
                )
            ]
            if len(records) != source_count:
                raise NativeReadbackCollectionError(
                    f"family_record_population_mismatch:{family}"
                )
            counts = {
                state: sum(item.get("disposition") == state for item in records)
                for state in (
                    "NATIVE_APPLIED",
                    "VERIFIED_EXISTING_BOUND",
                    "APPROVED_NON_ADMISSIBLE",
                    "HELD",
                )
            }
            runtime_applied = _count(observed.get("applied"), "applied")
            runtime_bound = _count(observed.get("bound"), "bound")
            runtime_non_admissible = _count(
                observed.get("approved_non_admissible", 0),
                "approved_non_admissible",
            )
            runtime_held = sum(
                _count(observed.get(key), key)
                for key in (
                    "quarantined",
                    "provider_unavailable",
                    "unsupported",
                    "rejected",
                )
            )
            if (
                counts["NATIVE_APPLIED"] != runtime_applied
                or counts["VERIFIED_EXISTING_BOUND"] != runtime_bound
                or counts["APPROVED_NON_ADMISSIBLE"]
                != runtime_non_admissible
                or counts["HELD"] != runtime_held
            ):
                raise NativeReadbackCollectionError(
                    f"family_runtime_disposition_mismatch:{family}"
                )
            held = counts["HELD"]
            unexplained = _count(
                source.get("unexplained_hold_count", 0), "unexplained_hold_count"
            )
            approved = _count(
                source.get("approved_exception_count", 0), "approved_exception_count"
            )
            explained = held - approved - unexplained
            if explained < 0:
                raise NativeReadbackCollectionError(
                    f"family_hold_accounting_invalid:{family}"
                )
            records.sort(key=lambda item: str(item.get("record_key")))
            for record in records:
                record_key = _text(record.get("record_key"), "record_key")
                expected_state = _text(
                    record.get("disposition"), "record_disposition"
                )
                # Approved non-accounting records are bound by the independently
                # sealed policy receipt below and intentionally have no native row.
                if expected_state == "APPROVED_NON_ADMISSIBLE":
                    continue
                runtime_record = exact_runtime.pop(record_key, None)
                if runtime_record is None:
                    raise NativeReadbackCollectionError(
                        f"native_record_missing:{record_key}"
                    )
                expected_runtime = {
                    "provider_version": record.get("provider_version"),
                    "source_digest": _digest(
                        record.get("source_digest"), "record_source_digest"
                    ),
                    "evidence_digest": _digest(
                        record.get("runtime_evidence_digest"),
                        "record_runtime_evidence_digest",
                    ),
                    "native_type": record.get("native_type"),
                    "native_id": record.get("native_id"),
                    "application_version": _count(
                        record.get("application_version"),
                        "record_application_version",
                    ),
                }
                if any(
                    runtime_record.get(key) != expected
                    for key, expected in expected_runtime.items()
                ):
                    raise NativeReadbackCollectionError(
                        f"native_record_evidence_mismatch:{record_key}"
                    )
                runtime_state = runtime_states[str(runtime_record["disposition"])]
                if runtime_state != expected_state:
                    raise NativeReadbackCollectionError(
                        f"native_record_disposition_mismatch:{record_key}"
                    )
            sealed_records = [
                {
                    "record_key": _text(item.get("record_key"), "record_key"),
                    "disposition": _text(
                        item.get("disposition"), "record_disposition"
                    ),
                    "evidence_receipt_digest": _digest(
                        item.get("evidence_receipt_digest"),
                        "record_evidence_receipt_digest",
                    ),
                }
                for item in records
            ]
            disposition = {
                "family_id": family,
                "source_count": source_count,
                "native_applied_count": counts["NATIVE_APPLIED"],
                "verified_existing_bound_count": counts["VERIFIED_EXISTING_BOUND"],
                "approved_non_admissible_count": counts["APPROVED_NON_ADMISSIBLE"],
                "held_count": held,
                "explained_hold_count": explained,
                "approved_exception_count": approved,
                "unexplained_hold_count": unexplained,
                "record_dispositions": sealed_records,
                "disposition_digest": canonical_digest(sealed_records),
            }
            if counts["APPROVED_NON_ADMISSIBLE"]:
                disposition["non_admissible_policy"] = dict(
                    _mapping(
                        source.get("non_admissible_policy"),
                        "non_admissible_policy",
                    )
                )
            result.append(disposition)
        if exact_runtime:
            raise NativeReadbackCollectionError("unexpected_native_records")
        return sorted(result, key=lambda item: str(item["family_id"]))
