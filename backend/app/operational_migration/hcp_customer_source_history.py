"""Read-only Customer history projection from sealed HCP SOURCE.4 evidence."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Collection, Mapping
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.customers.normalization import (
    address_search_terms,
    address_term_options,
    normalize_search_text,
    starts_with_address_number,
)

CONTRACT: Final = "hcp-customer-source-history/v3"
EARLIER_CUSTOMER_SNAPSHOT_CONTRACT: Final = "hcp-earlier-customer-snapshot-index/v1"
EARLIER_APPOINTMENT_INDEX_CONTRACT: Final = (
    "hcp-earlier-appointment-snapshot-index/v1"
)
EARLIER_APPOINTMENT_SOURCE_CONTRACT: Final = (
    "hcp-earlier-appointment-source-manifest/v1"
)
EARLIER_JOB_INDEX_CONTRACT: Final = "hcp-earlier-job-snapshot-index/v1"
EARLIER_JOB_SOURCE_CONTRACT: Final = "hcp-earlier-job-source-manifest/v1"


class HcpCustomerSourceHistoryError(ValueError):
    pass


def _unique_source_rows(
    rows: list[dict[str, Any]], family: str
) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for row in rows:
        identity = row.get("id")
        if not isinstance(identity, str) or not identity:
            raise HcpCustomerSourceHistoryError(f"missing_{family}_identity")
        prior = unique.get(identity)
        if prior is not None and prior != row:
            raise HcpCustomerSourceHistoryError(f"conflicting_{family}_identity")
        unique.setdefault(identity, row)
    return list(unique.values())


def _invoice_line_rows(invoice: Mapping[str, Any]) -> list[Any]:
    """Select one provider line collection without treating aliases as fallbacks."""
    line_items = invoice.get("line_items")
    items = invoice.get("items")
    if line_items is not None and not isinstance(line_items, list):
        raise HcpCustomerSourceHistoryError("invalid_invoice_line_collection")
    if items is not None and not isinstance(items, list):
        raise HcpCustomerSourceHistoryError("invalid_invoice_line_collection")
    populated_line_items = line_items if isinstance(line_items, list) and line_items else None
    populated_items = items if isinstance(items, list) and items else None
    if (
        populated_line_items is not None
        and populated_items is not None
        and populated_line_items != populated_items
    ):
        raise HcpCustomerSourceHistoryError("conflicting_invoice_line_collections")
    return populated_line_items or populated_items or []


def _check_invoice_parent(row: object, kind: str, parents: Mapping[str, object]) -> None:
    if not isinstance(row, Mapping):
        raise HcpCustomerSourceHistoryError(f"invalid_{kind}_row")
    for field, expected in parents.items():
        if row.get(field) is not None and row[field] != expected:
            raise HcpCustomerSourceHistoryError(f"{kind}_{field}_mismatch")


def _validate_invoice_child_provenance(
    invoices: list[dict[str, Any]], jobs_by_id: Mapping[str, Mapping[str, Any]]
) -> None:
    """Reject child identities claimed by conflicting Invoice/Customer parents."""
    payments: dict[str, tuple[str, str | None, Mapping[str, Any]]] = {}
    refunds: dict[str, tuple[str, str | None, Mapping[str, Any]]] = {}
    invoice_lines: dict[str, tuple[str, str, Mapping[str, Any]]] = {}
    for invoice in invoices:
        invoice_id = str(invoice["id"])
        job = jobs_by_id.get(str(invoice.get("job_id")))
        customer_id = (
            str((job.get("customer") or {}).get("id"))
            if job and (job.get("customer") or {}).get("id") is not None
            else None
        )
        for field in ("customer_id", "_source_customer_id"):
            if invoice.get(field) is not None and invoice[field] != customer_id:
                raise HcpCustomerSourceHistoryError("invoice_customer_mismatch")
        for collection in ("payments", "refunds"):
            children = invoice.get(collection)
            if children is not None and not isinstance(children, list):
                raise HcpCustomerSourceHistoryError(f"invalid_invoice_{collection}")
        payment_ids: set[str] = set()
        parents = {"invoice_id": invoice_id, "job_id": invoice.get("job_id"), "customer_id": customer_id}

        for payment in invoice.get("payments") or []:
            _check_invoice_parent(payment, "payment", parents)
            identity = payment.get("id")
            if not isinstance(identity, str) or not identity:
                raise HcpCustomerSourceHistoryError("missing_payment_identity")
            claim = (invoice_id, customer_id, payment)
            prior = payments.get(identity)
            if prior is not None and prior != claim:
                raise HcpCustomerSourceHistoryError("conflicting_payment_identity")
            payments.setdefault(identity, claim)
            payment_ids.add(identity)
        for refund in invoice.get("refunds") or []:
            _check_invoice_parent(refund, "refund", parents)
            reference = refund.get("payment_id")
            if reference is not None and (
                not isinstance(reference, str) or reference not in payment_ids
            ):
                raise HcpCustomerSourceHistoryError("refund_payment_parent_mismatch")
            identity = refund.get("id")
            if identity is not None and not isinstance(identity, str):
                raise HcpCustomerSourceHistoryError("invalid_refund_identity")
            if not isinstance(identity, str) or not identity:
                continue
            claim = (invoice_id, customer_id, refund)
            prior = refunds.get(identity)
            if prior is not None and prior != claim:
                raise HcpCustomerSourceHistoryError("conflicting_refund_identity")
            refunds.setdefault(identity, claim)
        for line_item in _invoice_line_rows(invoice):
            _check_invoice_parent(line_item, "invoice_line", parents)
            identity = line_item.get("id")
            if not isinstance(identity, str) or not identity:
                continue
            claim = (invoice_id, str(invoice.get("job_id") or ""), line_item)
            prior = invoice_lines.get(identity)
            if prior is not None and prior != claim:
                raise HcpCustomerSourceHistoryError(
                    "conflicting_invoice_line_identity"
                )
            invoice_lines.setdefault(identity, claim)


def read_history_manifest(root: Path) -> tuple[bytes, dict[str, Any]]:
    """Use one selection and integrity policy for branch checks, search and downloads."""
    from app.core.config import settings

    path = root / "acquisition-package-manifest.json"
    if not path.exists():
        path = root / "current-source-manifest.json"
    if path.is_symlink():
        raise HcpCustomerSourceHistoryError("unsafe_history_manifest")
    raw = path.read_bytes()
    pin = settings.hcp_source4_manifest_sha256
    if pin and hashlib.sha256(raw).hexdigest() != pin:
        raise HcpCustomerSourceHistoryError("history_generation_mismatch")
    manifest = json.loads(raw)
    if not isinstance(manifest, dict):
        raise HcpCustomerSourceHistoryError("source_page_manifest_invalid")
    if "authority_digest" in manifest:
        unsigned = dict(manifest)
        digest = unsigned.pop("manifest_sha256", None)
        if (
            not _valid_sha256(manifest.get("authority_digest"))
            or _row_digest(unsigned) != digest
        ):
            raise HcpCustomerSourceHistoryError("derived_manifest_mismatch")
        # The staging script never emits a second job or media authority here.
        if any((root / name).exists() for name in (
            "operational-acquisition-manifest.json", "attachment-custody-manifest.json",
        )):
            raise HcpCustomerSourceHistoryError("unexpected_history_overlay")
        held = root / "reconciliation/unlinked-invoices.json"
        if (
            not held.is_file() or held.is_symlink()
            or _file_sha256(held) != manifest.get("unlinked_invoice_index_sha256")
        ):
            raise HcpCustomerSourceHistoryError("unlinked_invoice_index_mismatch")
    return raw, manifest


def _validate_manifest_scope(
    manifest: Mapping[str, Any], expected_company_id: str | None
) -> None:
    if expected_company_id is not None and str(manifest.get("company_id") or "") != str(
        expected_company_id
    ):
        raise HcpCustomerSourceHistoryError("source_package_company_mismatch")


def _job_details(root: Path) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    artifacts = _custody_artifacts(root)
    for path in sorted((root / "raw" / "job-details").glob("*.json")):
        artifact = artifacts.get(path.relative_to(root).as_posix())
        if artifact is None:
            # An unlisted file has no authority over the sealed collection.
            continue
        body = path.read_bytes()
        if path.is_symlink() or hashlib.sha256(body).hexdigest() != artifact.get("sha256"):
            raise HcpCustomerSourceHistoryError("job_detail_custody_mismatch")
        value = json.loads(body)
        if not isinstance(value, dict):
            raise HcpCustomerSourceHistoryError("missing_job_detail_identity")
        details.append(value)
    return details


def _readable_job_lists(
    row: dict[str, Any], conflicts: dict[str, tuple[dict[str, str], ...]] | None,
    incomplete: dict[str, set[str]], *, earlier: bool = False,
    listing: dict[str, Any] | None = None, detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Keep the sealed row intact. Only omit malformed collections from display."""
    prefix = "earlier_job" if earlier else "job"
    replacements = {}
    for field in ("notes", "assigned_employees"):
        value = row.get(field)
        if value is None or isinstance(value, list):
            continue
        reason = f"invalid_{prefix}_{field}"
        if conflicts is None:
            raise HcpCustomerSourceHistoryError(reason)
        token = hashlib.sha256(f"{reason}:{row['id']}".encode()).hexdigest()
        claim = detail if detail and field in detail else listing or row
        conflicts[token] = ({"digest": _row_digest(claim), "reason": reason.upper()},)
        incomplete.setdefault(row["customer"]["id"], set()).add(row["id"])
        replacements[field] = []
    return {**row, **replacements} if replacements else row


def _job_records(root: Path, *, isolate: bool, incomplete: dict[str, set[str]]):
    """Resolve one exact job or hold all claims, including detail-only claims."""
    listings: dict[str, list[dict[str, Any]]] = {}
    expansions: dict[str, list[dict[str, Any]]] = {}
    jobs = {}
    details = {}
    held = {}
    affected: dict[str, set[str]] = {}
    invalid = {}
    for rows, groups, family in (
        (_job_details(root), expansions, "job_detail"),
        (_rows(root, "jobs"), listings, "job"),
    ):
        for row in rows:
            identity = row.get("id")
            if isinstance(identity, str) and identity.strip():
                groups.setdefault(identity, []).append(row)
                continue
            reason = f"missing_{family}_identity"
            if not isolate:
                raise HcpCustomerSourceHistoryError(reason)
            digest = _row_digest(row)
            token = hashlib.sha256(f"{family}:{digest}".encode()).hexdigest()
            invalid[token] = ({"digest": digest, "reason": reason.upper()},)
            owner = row.get("customer")
            if isinstance(owner, Mapping) and isinstance(owner.get("id"), str):
                affected.setdefault(owner["id"], set()).add(token)

    for key in dict.fromkeys([*listings, *expansions]):
        listed = listings.get(key, [])
        expanded = expansions.get(key, [])
        original = listed[0] if listed else {}
        detail = expanded[0] if expanded else {}
        reason = None
        if any(item != original for item in listed[1:]):
            reason = "conflicting_job_identity"
        elif any(item != detail for item in expanded[1:]):
            reason = "conflicting_job_detail_identity"
        else:
            for field in ("customer", "address"):
                prior = original.get(field)
                if field not in detail or not isinstance(prior, Mapping) or not prior.get("id"):
                    continue
                candidate = detail[field]
                if not isinstance(candidate, Mapping) or candidate.get("id") != prior["id"]:
                    reason = f"conflicting_job_{field}_identity"
                    break
        merged = {**original, **detail}
        if reason is None and any(
            merged.get(field) is not None and not isinstance(merged[field], Mapping)
            for field in ("customer", "address")
        ):
            reason = "invalid_job_relationship"
        owner = merged.get("customer")
        if reason is None and (
            not isinstance(owner, Mapping) or not isinstance(owner.get("id"), str)
            or not owner["id"] or owner["id"] != owner["id"].strip()
        ):
            reason = "missing_job_customer_identity"
        if reason is not None:
            if not isolate:
                raise HcpCustomerSourceHistoryError(reason)
            claims = [*listed, *expanded]
            held[key] = tuple(
                {"digest": digest, "reason": reason.upper()}
                for digest in sorted({_row_digest(claim) for claim in claims})
            )
            for claim in claims:
                owner = claim.get("customer")
                if isinstance(owner, Mapping) and isinstance(owner.get("id"), str):
                    affected.setdefault(owner["id"], set()).add(key)
            continue
        if expanded:
            details[key] = detail
        jobs[key] = _readable_job_lists(
            merged, invalid if isolate else None, incomplete, listing=original, detail=detail,
        )
    return jobs, details, held, affected, invalid


def _file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _valid_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and value != "0" * 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _earlier_customer_snapshots(
    root: Path, customers: Mapping[str, Mapping[str, Any]],
    conflicts: Mapping[str, Mapping[str, dict[str, Any]]],
    listed: set[str],
) -> dict[str, dict[str, Any]]:
    """Load an explicitly sealed earlier snapshot without making it current.

    The current package must bind the index.  Each row then binds one immutable
    prior response by exact source Customer identity and digest.  These values
    are search/display metadata only; they never enter the current Customer
    payload or change its held disposition.
    """
    active_path = root / "acquisition-package-manifest.json"
    if not active_path.exists():
        active_path = root / "current-source-manifest.json"
    active = json.loads(active_path.read_bytes())
    expected = active.get("earlier_customer_snapshot_index_sha256")
    index_path = root / "reconciliation" / "earlier-customer-snapshot-index.json"
    if expected is None and not index_path.exists():
        return {}
    if (
        not _valid_sha256(expected)
        or not index_path.is_file()
        or _file_sha256(index_path) != expected
    ):
        raise HcpCustomerSourceHistoryError("earlier_customer_snapshot_index_mismatch")
    index = json.loads(index_path.read_bytes())
    active_branch_id = active.get("branch_id")
    index_branch_id = index.get("branch_id") if isinstance(index, Mapping) else None
    if (
        not isinstance(index, Mapping)
        or index.get("contract") != EARLIER_CUSTOMER_SNAPSHOT_CONTRACT
        or not isinstance(index.get("company_id"), str)
        or not index.get("company_id")
        or index.get("company_id") != active.get("company_id")
        or not isinstance(index.get("provider_company_id"), str)
        or not index.get("provider_company_id")
        or index.get("provider_company_id") != active.get("provider_company_id")
        or not _valid_sha256(index.get("earlier_source_manifest_sha256"))
        or not isinstance(index.get("acquisition_cutoff"), str)
        or not index.get("acquisition_cutoff")
        or not isinstance(index.get("entries"), list)
        or (
            active_branch_id is not None
            and index_branch_id is not None
            and str(index_branch_id) != str(active_branch_id)
        )
    ):
        raise HcpCustomerSourceHistoryError("earlier_customer_snapshot_index_invalid")
    try:
        cutoff = datetime.fromisoformat(
            str(index["acquisition_cutoff"]).replace("Z", "+00:00")
        )
    except ValueError as error:
        raise HcpCustomerSourceHistoryError(
            "earlier_customer_snapshot_index_invalid"
        ) from error
    if cutoff.tzinfo is None:
        raise HcpCustomerSourceHistoryError("earlier_customer_snapshot_index_invalid")
    active_cutoff_value = next(
        (
            active.get(field)
            for field in (
                "acquisition_cutoff",
                "acquisition_ended_at",
                "completed_at",
                "acquired_at",
                "generated_at",
            )
            if active.get(field)
        ),
        None,
    )
    try:
        active_cutoff = datetime.fromisoformat(
            str(active_cutoff_value).replace("Z", "+00:00")
        )
    except (TypeError, ValueError) as error:
        raise HcpCustomerSourceHistoryError(
            "earlier_customer_snapshot_index_invalid"
        ) from error
    if active_cutoff.tzinfo is None or cutoff >= active_cutoff:
        raise HcpCustomerSourceHistoryError("earlier_customer_snapshot_cutoff_invalid")

    detail_root = root / "raw" / "earlier-customer-snapshots"
    result: dict[str, dict[str, Any]] = {}
    seen_files: set[str] = set()
    for entry in index["entries"]:
        if not isinstance(entry, Mapping):
            raise HcpCustomerSourceHistoryError(
                "earlier_customer_snapshot_index_invalid"
            )
        customer_id = entry.get("source_customer_id")
        identity_digest = entry.get("source_customer_id_sha256")
        response_digest = entry.get("response_sha256")
        file_name = entry.get("file")
        entry_branch_id = entry.get("branch_id")
        if (
            not isinstance(customer_id, str)
            or not customer_id
            or hashlib.sha256(customer_id.encode()).hexdigest() != identity_digest
            or not _valid_sha256(response_digest)
            or not isinstance(file_name, str)
            or Path(file_name).name != file_name
            or file_name in seen_files
            or customer_id in result
            or (
                active_branch_id is not None
                and entry_branch_id is not None
                and str(entry_branch_id) != str(active_branch_id)
            )
        ):
            raise HcpCustomerSourceHistoryError(
                "earlier_customer_snapshot_index_invalid"
            )
        path = detail_root / file_name
        seen_files.add(file_name)
        if (
            not path.is_file()
            or path.is_symlink()
            or _file_sha256(path) != response_digest
        ):
            raise HcpCustomerSourceHistoryError(
                "earlier_customer_snapshot_digest_mismatch"
            )
        value = json.loads(path.read_bytes())
        rows = value.get("customers") if isinstance(value, Mapping) else None
        candidates = rows if isinstance(rows, list) else [value]
        exact = [
            row
            for row in candidates
            if isinstance(row, Mapping) and row.get("id") == customer_id
        ]
        if len(exact) != 1:
            raise HcpCustomerSourceHistoryError(
                "earlier_customer_snapshot_identity_mismatch"
            )
        if exact[0].get("company_id") != index["provider_company_id"]:
            raise HcpCustomerSourceHistoryError(
                "earlier_customer_snapshot_company_mismatch"
            )
        detail_branch_id = exact[0].get("branch_id")
        if (
            active_branch_id is not None
            and detail_branch_id is not None
            and str(detail_branch_id) != str(active_branch_id)
        ):
            raise HcpCustomerSourceHistoryError(
                "earlier_customer_snapshot_branch_mismatch"
            )
        if customer_id in customers or "current_row_sha256" in entry:
            # A pinned snapshot must bind to an exact row even when that identity
            # is withheld. The order of conflicting rows cannot decide membership.
            current_customer = customers.get(customer_id)
            if customer_id in conflicts:
                current_customer = conflicts[customer_id].get(str(entry.get("current_row_sha256")))
            if (
                current_customer is None
                or current_customer.get("company_id") != index["provider_company_id"]
                or entry.get("current_row_sha256") != _row_digest(current_customer)
                or not _valid_sha256(entry.get("original_page_sha256"))
            ):
                raise HcpCustomerSourceHistoryError("earlier_customer_snapshot_membership_mismatch")
        elif "original_page_sha256" in entry:
            # The earlier listing proves only historical directory membership.
            # An unlisted detail still needs an independently verified work link.
            if not _valid_sha256(entry["original_page_sha256"]) or response_digest != _row_digest(exact[0]):
                raise HcpCustomerSourceHistoryError("earlier_customer_snapshot_membership_mismatch")
            listed.add(customer_id)
        contact = _historical_contact(exact[0])
        result[customer_id] = {
            "_contact": contact,
            "display_name": contact["display_name"],
            "addresses": [
                {
                    key: str(address[key])
                    for key in _ADDRESS_FIELDS
                    if type(address.get(key)) in (str, int)
                }
                for address in _address_rows(exact[0])
                if isinstance(address, Mapping)
            ],
            "source_manifest_sha256": index["earlier_source_manifest_sha256"],
            "acquisition_cutoff": index["acquisition_cutoff"],
            "authority": "HCP_SOURCE_BACKED_EARLIER_CUSTOMER_SNAPSHOT",
        }
    return result


def _invalid_visit_fields(row: Mapping[str, Any]) -> bool:
    employees = row.get("dispatched_employees_ids")
    return any(
        row.get(key) is not None and not isinstance(row[key], str)
        for key in ("start_time", "start_date", "end_time")
    ) or (employees is not None and (
        not isinstance(employees, list)
        or any(not isinstance(item, str) or not item.strip() for item in employees)
    ))


def _earlier_appointment_versions(
    root: Path,
    *,
    active_manifest: Mapping[str, Any],
    active_manifest_sha256: str,
    jobs_by_id: Mapping[str, Mapping[str, Any]],
    current_appointments: list[dict[str, Any]],
    disputed_visits: Collection[str] = (),
    visit_conflicts: dict | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """Load explicitly sealed prior Visit versions without making them current.

    The active package seals the index. The index, in turn, seals an earlier
    manifest and every response body. Stable Customer/Job edges may be shown as
    separately dated history. A changed Customer edge is retained only as held
    evidence under its earlier Customer and is never transferred to the current
    Customer.
    """
    expected_index_digest = active_manifest.get(
        "earlier_appointment_snapshot_index_sha256"
    )
    index_path = root / "reconciliation" / "earlier-appointment-snapshot-index.json"
    if expected_index_digest is None and not index_path.exists():
        return {}, {}
    if (
        not _valid_sha256(expected_index_digest)
        or not index_path.is_file()
        or index_path.is_symlink()
        or _file_sha256(index_path) != expected_index_digest
    ):
        raise HcpCustomerSourceHistoryError(
            "earlier_appointment_snapshot_index_mismatch"
        )
    index = json.loads(index_path.read_bytes())
    active_company_id = active_manifest.get("company_id")
    active_branch_id = active_manifest.get("branch_id")
    if (
        not isinstance(index, Mapping)
        or index.get("contract") != EARLIER_APPOINTMENT_INDEX_CONTRACT
        or not isinstance(active_company_id, str)
        or not active_company_id
        or index.get("company_id") != active_company_id
        or not _valid_sha256(index.get("earlier_source_manifest_sha256"))
        or not _valid_sha256(index.get("original_source_manifest_sha256"))
        or not isinstance(index.get("earlier_acquisition_cutoff"), str)
        or not isinstance(index.get("entries"), list)
        or (
            active_branch_id is not None
            and str(index.get("branch_id") or "") != str(active_branch_id)
        )
    ):
        raise HcpCustomerSourceHistoryError(
            "earlier_appointment_snapshot_index_invalid"
        )

    source_manifest_path = (
        root / "reconciliation" / "earlier-appointment-source-manifest.json"
    )
    if (
        not source_manifest_path.is_file()
        or source_manifest_path.is_symlink()
        or _file_sha256(source_manifest_path)
        != index["earlier_source_manifest_sha256"]
    ):
        raise HcpCustomerSourceHistoryError(
            "earlier_appointment_source_manifest_mismatch"
        )
    source_manifest = json.loads(source_manifest_path.read_bytes())
    source_responses = (
        source_manifest.get("responses")
        if isinstance(source_manifest, Mapping)
        else None
    )
    if (
        not isinstance(source_manifest, Mapping)
        or source_manifest.get("contract") != EARLIER_APPOINTMENT_SOURCE_CONTRACT
        or source_manifest.get("company_id") != active_company_id
        or source_manifest.get("branch_id") != index.get("branch_id")
        or source_manifest.get("original_source_manifest_sha256")
        != index.get("original_source_manifest_sha256")
        or source_manifest.get("acquisition_cutoff")
        != index.get("earlier_acquisition_cutoff")
        or not isinstance(source_responses, list)
    ):
        raise HcpCustomerSourceHistoryError(
            "earlier_appointment_source_manifest_invalid"
        )

    def parsed_cutoff(value: object) -> datetime:
        if not isinstance(value, str) or not value:
            raise HcpCustomerSourceHistoryError(
                "earlier_appointment_snapshot_cutoff_invalid"
            )
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise HcpCustomerSourceHistoryError(
                "earlier_appointment_snapshot_cutoff_invalid"
            ) from error
        if parsed.tzinfo is None:
            raise HcpCustomerSourceHistoryError(
                "earlier_appointment_snapshot_cutoff_invalid"
            )
        return parsed

    active_cutoff = parsed_cutoff(_source_cutoff(root, active_manifest))
    earlier_cutoff = parsed_cutoff(index["earlier_acquisition_cutoff"])
    if earlier_cutoff >= active_cutoff:
        raise HcpCustomerSourceHistoryError(
            "earlier_appointment_snapshot_cutoff_invalid"
        )

    def response_key(value: object) -> tuple[str, str, str, str, int]:
        if not isinstance(value, Mapping):
            raise HcpCustomerSourceHistoryError(
                "earlier_appointment_source_manifest_invalid"
            )
        job_id = value.get("source_job_id")
        customer_id = value.get("source_customer_id")
        file_name = value.get("file")
        response_sha256 = value.get("response_sha256")
        count = value.get("count")
        if (
            not isinstance(job_id, str)
            or not job_id
            or not isinstance(customer_id, str)
            or not customer_id
            or not isinstance(file_name, str)
            or Path(file_name).name != file_name
            or not _valid_sha256(response_sha256)
            or not isinstance(count, int)
            or isinstance(count, bool)
            or count < 0
        ):
            raise HcpCustomerSourceHistoryError(
                "earlier_appointment_source_manifest_invalid"
            )
        return job_id, customer_id, file_name, response_sha256, count

    manifest_response_keys = [response_key(value) for value in source_responses]
    if len(set(manifest_response_keys)) != len(manifest_response_keys):
        raise HcpCustomerSourceHistoryError(
            "earlier_appointment_source_manifest_invalid"
        )

    current_by_id = {str(row["id"]): row for row in current_appointments}
    earlier_by_customer: dict[str, list[dict[str, Any]]] = {}
    held_by_customer: dict[str, list[dict[str, Any]]] = {}
    frequencies: Counter[str] = Counter()
    batches = []
    seen_response_keys: set[tuple[str, str, str, str, int]] = set()
    earlier_root = root / "raw" / "earlier-appointment-snapshots"
    for entry in index["entries"]:
        key = response_key(entry)
        job_id, customer_id, file_name, response_sha256, count = key
        customer_id = entry.get("source_customer_id") if isinstance(entry, Mapping) else None
        if (
            key not in manifest_response_keys
            or key in seen_response_keys
            or not isinstance(customer_id, str)
            or not customer_id
            or entry.get("source_job_id_sha256")
            != hashlib.sha256(job_id.encode()).hexdigest()
            or entry.get("source_customer_id_sha256")
            != hashlib.sha256(customer_id.encode()).hexdigest()
        ):
            raise HcpCustomerSourceHistoryError(
                "earlier_appointment_snapshot_index_invalid"
            )
        seen_response_keys.add(key)
        path = earlier_root / file_name
        if (
            not path.is_file()
            or path.is_symlink()
            or _file_sha256(path) != response_sha256
        ):
            raise HcpCustomerSourceHistoryError(
                "earlier_appointment_snapshot_digest_mismatch"
            )
        value = json.loads(path.read_bytes())
        rows = value.get("appointments") if isinstance(value, Mapping) else None
        if not isinstance(rows, list) or len(rows) != count:
            raise HcpCustomerSourceHistoryError(
                "earlier_appointment_snapshot_layout_invalid"
            )
        batches.append((job_id, customer_id, response_sha256, rows))
        frequencies.update(
            row["id"] for row in rows
            if isinstance(row, Mapping) and isinstance(row.get("id"), str)
        )
    if set(manifest_response_keys) != seen_response_keys:
        raise HcpCustomerSourceHistoryError(
            "earlier_appointment_snapshot_membership_mismatch"
        )

    # Validate identities across every sealed response before releasing any version.
    for job_id, customer_id, response_sha256, rows in batches:
        current_job = jobs_by_id.get(job_id)
        current_customer_id = (
            (current_job.get("customer") or {}).get("id")
            if current_job is not None
            else None
        )
        stable_edge = current_job is not None and current_customer_id == customer_id
        for position, row in enumerate(rows):
            appointment_id = row.get("id") if isinstance(row, Mapping) else None
            reason = None
            if not isinstance(appointment_id, str) or not appointment_id.strip():
                reason = "MISSING_EARLIER_APPOINTMENT_IDENTITY"
            elif frequencies[appointment_id] > 1:
                reason = "CONFLICTING_EARLIER_APPOINTMENT_IDENTITY"
            elif row.get("job_id") not in (None, job_id) or row.get("customer_id") not in (None, customer_id):
                reason = "CONFLICTING_EARLIER_APPOINTMENT_PARENT"
            elif _invalid_visit_fields(row):
                reason = "INVALID_EARLIER_APPOINTMENT_FIELDS"
            if reason:
                if visit_conflicts is None:
                    raise HcpCustomerSourceHistoryError(
                        "earlier_appointment_snapshot_layout_invalid"
                        if not isinstance(row, Mapping) or reason == "INVALID_EARLIER_APPOINTMENT_FIELDS"
                        else "earlier_appointment_snapshot_identity_invalid"
                    )
                token = _row_digest({"earlier_response": response_sha256, "job": job_id, "position": position})
                visit_conflicts[token] = ({"reason": reason, "digest": _row_digest({"row": row})},)
                appointment_id = None
            evidence = {
                "source_id": appointment_id,
                "source_job_id": job_id,
                "source_customer_id": customer_id,
                "source_cutoff": index["earlier_acquisition_cutoff"],
                "source_manifest_sha256": index["earlier_source_manifest_sha256"],
                "original_source_manifest_sha256": index[
                    "original_source_manifest_sha256"
                ],
                "source_response_sha256": response_sha256,
                "active_source_manifest_sha256": active_manifest_sha256,
                "authority": (
                    "HCP_SOURCE_BACKED_EARLIER_APPOINTMENT_VERSION_NOT_CURRENT"
                ),
            }
            if reason:
                held_by_customer.setdefault(customer_id, []).append({
                    **evidence, "current_source_customer_id": None, "current_source_job_id": None,
                    "disposition": "HELD_INVALID_EVIDENCE",
                })
                continue
            current = current_by_id.get(appointment_id)
            current_parent_job_id = (
                current.get("_parent_job_id") if current is not None else None
            )
            if appointment_id in disputed_visits or not stable_edge or (
                current is not None and current_parent_job_id != job_id
            ):
                held_by_customer.setdefault(customer_id, []).append(
                    {
                        **evidence,
                        "current_source_customer_id": current_customer_id,
                        "current_source_job_id": current_parent_job_id,
                        "disposition": (
                            "HELD_CONFLICTING_VISIT" if appointment_id in disputed_visits else
                            "HELD_JOB_PARENT_CHANGED"
                            if current is not None and current_parent_job_id != job_id
                            else "HELD_CUSTOMER_PARENT_CHANGED"
                        ),
                    }
                )
                continue
            # Parent edges are validated independently above. Do not classify an
            # otherwise identical Visit as changed merely because one derivative
            # carries explicit parent fields and the provider body omits them.
            comparable = {
                key: item
                for key, item in row.items()
                if not key.startswith("_") and key not in {"job_id", "customer_id"}
            }
            current_comparable = (
                {
                    key: item
                    for key, item in current.items()
                    if not key.startswith("_")
                    and key not in {"job_id", "customer_id"}
                }
                if current is not None
                else None
            )
            if current_comparable == comparable:
                continue
            earlier_by_customer.setdefault(customer_id, []).append(
                {
                    **evidence,
                    "scheduled_start": row.get("start_time")
                    or row.get("start_date"),
                    "scheduled_end": row.get("end_time"),
                    "assigned_employee_source_ids": list(
                        row.get("dispatched_employees_ids") or []
                    ),
                    "version_disposition": (
                        "EARLIER_CHANGED_VERSION"
                        if current is not None
                        else "EARLIER_PRIOR_ONLY"
                    ),
                }
            )
    return earlier_by_customer, held_by_customer


def _project_invoices(
    invoices: tuple[dict[str, Any], ...],
) -> tuple[list[dict[str, Any]], int, int]:
    payment_count = 0
    refund_count = 0
    invoice_items = []
    payment_evidence: dict[str, tuple[str, Mapping[str, Any]]] = {}
    refund_evidence: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for invoice in sorted(invoices, key=lambda row: str(row.get("id"))):
        invoice_id = str(invoice.get("id"))
        raw_payments = invoice.get("payments")
        payments = raw_payments if isinstance(raw_payments, list) else []
        payment_items = []
        for payment in payments:
            if not isinstance(payment, Mapping):
                continue
            payment_id = payment.get("id")
            if not isinstance(payment_id, str) or not payment_id:
                raise HcpCustomerSourceHistoryError("missing_payment_identity")
            prior_payment = payment_evidence.get(payment_id)
            if prior_payment is not None:
                if prior_payment != (invoice_id, payment):
                    raise HcpCustomerSourceHistoryError(
                        "conflicting_payment_identity"
                    )
                continue
            payment_evidence[payment_id] = (invoice_id, payment)
            payment_count += 1
            imported_qbo = payment.get("payment_method") == "imported_from_quickbooks"
            payment_items.append(
                {
                    "source_id": payment.get("id"),
                    "source_invoice_id": invoice_id,
                    "source_job_id": invoice.get("job_id"),
                    "surcharge_cents": payment.get("surcharge_fee_amount"),
                    "status": payment.get("status"),
                    "amount_cents": payment.get("amount"),
                    "date": payment.get("paid_at") or payment.get("created_at"),
                    "payment_method": payment.get("payment_method"),
                    "source_note": (
                        {
                            "content": payment["note"],
                            "authority": "HCP_SOURCE_BACKED_PAYMENT_NOTE_NOT_TRANSACTION_AUTHORITY",
                        }
                        if isinstance(payment.get("note"), str)
                        and payment["note"].strip()
                        else None
                    ),
                    "overlap_disposition": (
                        "HOLD_FROM_AGGREGATION_PENDING_QBO_RECONCILIATION"
                        if imported_qbo
                        else "HCP_ONLY_SOURCE_EVIDENCE"
                    ),
                    "authority": "HCP_SOURCE_BACKED_PAYMENT_EVIDENCE_NOT_ACCOUNTING_POSTING",
                }
            )
        raw_refunds = invoice.get("refunds")
        refunds = raw_refunds if isinstance(raw_refunds, list) else []
        refund_items = []
        for refund_index, refund in enumerate(refunds):
            if not isinstance(refund, Mapping):
                continue
            refund_id = refund.get("id")
            if isinstance(refund_id, str) and refund_id:
                prior_refund = refund_evidence.get(refund_id)
                if prior_refund is not None:
                    if prior_refund != (invoice_id, refund):
                        raise HcpCustomerSourceHistoryError(
                            "conflicting_refund_identity"
                        )
                    continue
                refund_evidence[refund_id] = (invoice_id, refund)
            refund_count += 1
            refund_items.append(
                {
                    "source_id": refund.get("id") or None,
                    "source_invoice_id": invoice_id,
                    "source_job_id": invoice.get("job_id"),
                    "source_payment_id": refund.get("payment_id"),
                    "surcharge_cents": refund.get("surcharge_fee_amount"),
                    "tip_cents": refund.get("tip_amount"),
                    "source_evidence_identity": hashlib.sha256(
                        json.dumps(
                            {
                                "invoice_id": invoice.get("id"),
                                "position": refund_index,
                                "refund": refund,
                            },
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode()
                    ).hexdigest(),
                    "status": refund.get("status"),
                    "amount_cents": refund.get("amount"),
                    "date": refund.get("refunded_at"),
                    "payment_method": refund.get("payment_method"),
                    "identity_disposition": (
                        "EXACT_PROVIDER_REFUND_ID"
                        if refund.get("id")
                        else "SOURCE_BACKED_UNLINKED_REFUND"
                    ),
                    "aggregation_safe": False,
                    "authority": "HCP_SOURCE_BACKED_REFUND_EVIDENCE_NOT_ACCOUNTING_POSTING",
                }
            )
        raw_line_items = _invoice_line_rows(invoice)
        line_items = []
        identified_line_items: set[str] = set()
        if isinstance(raw_line_items, list):
            for line_index, line_item in enumerate(raw_line_items):
                if not isinstance(line_item, Mapping):
                    continue
                line_id = line_item.get("id")
                if isinstance(line_id, str) and line_id:
                    if line_id in identified_line_items:
                        # Identical identified duplicates were validated globally above.
                        continue
                    identified_line_items.add(line_id)
                line_items.append(
                    {
                        "source_id": line_id if isinstance(line_id, str) and line_id else None,
                        "source_evidence_identity": hashlib.sha256(
                            json.dumps(
                                {
                                    "invoice_id": invoice_id,
                                    "job_id": invoice.get("job_id"),
                                    "position": line_index,
                                    "line_item": line_item,
                                },
                                sort_keys=True,
                                separators=(",", ":"),
                            ).encode()
                        ).hexdigest(),
                        "source_invoice_id": invoice_id,
                        "source_job_id": invoice.get("job_id"),
                        "description": line_item.get("description")
                        or line_item.get("name"),
                        "source_amount_cents": line_item.get("amount"),
                        "invoiced_amount_cents": line_item.get("invoiced_amount"),
                        "source_total_cents": line_item.get("total"),
                    }
                )
        invoice_items.append(
            {
                "source_id": invoice.get("id"),
                "source_job_id": invoice.get("job_id"),
                "number": invoice.get("invoice_number"),
                "status": invoice.get("status"),
                "amount_cents": invoice.get("amount"),
                "balance_cents": invoice.get("due_amount"),
                "invoice_date": invoice.get("invoice_date"),
                "service_date": invoice.get("service_date"),
                "line_items": line_items,
                "payments": payment_items,
                "refunds": refund_items,
                "authority": "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY",
            }
        )

    return invoice_items, payment_count, refund_count


def _address_rows(customer):
    rows = customer.get("addresses")
    return rows if isinstance(rows, list) else []


def _site_id(address):
    value = address.get("id") if isinstance(address, Mapping) else None
    return value if isinstance(value, str) and value and value == value.strip() else None


def _site_snapshot(address):
    if not isinstance(address, Mapping):
        return None

    def field(key):
        value = address.get(key)
        return (str(value).strip() or None) if type(value) in (str, int) else None

    return {
        "source_id": _site_id(address),
        "address": field("street") or field("address"),
        "address_line_2": field("street_line_2"),
        "city": field("city"),
        "state": field("state"),
        "postal_code": field("zip") or field("postal_code"),
        "authority": "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY",
    }


def _resolve_listed_sites(customers):
    """Keep only unambiguous directory claims. Never replace job snapshots."""
    claims = {}
    held = {}
    owners = {}
    retained = {}

    def hold(token, reason, entries):
        digests = set()
        for customer_id, address in entries:
            owners.setdefault(customer_id, set()).add(token)
            digests.add(_row_digest({"owner": customer_id, "address": address}))
        held[token] = tuple({"reason": reason, "digest": pin} for pin in sorted(digests))

    for customer_id, customer in customers.items():
        rows = customer.get("addresses")
        if rows is not None and not isinstance(rows, list):
            token = _row_digest({"owner": customer_id, "invalid_list": rows})
            hold(token, "INVALID_LOCATION_LIST", [(customer_id, rows)])
        for address in _address_rows(customer):
            key = _site_id(address)
            if key:
                claims.setdefault(key, []).append((customer_id, address))
            elif not isinstance(address, Mapping) or address.get("id") not in (None, ""):
                token = _row_digest({"owner": customer_id, "invalid_location": address})
                hold(token, "INVALID_LOCATION_IDENTITY", [(customer_id, address)])

    accepted = set()
    for key, entries in claims.items():
        token = hashlib.sha256(key.encode()).hexdigest()
        if len({owner for owner, _ in entries}) > 1:
            hold(token, "LOCATION_MULTIPLE_CUSTOMERS", entries)
        elif len({_row_digest(_site_snapshot(row)) for _, row in entries}) > 1:
            hold(token, "CONFLICTING_LOCATION_ADDRESS", entries)
        else:
            accepted.add(key)

    for customer_id, customer in customers.items():
        addresses = []
        for address in _address_rows(customer):
            if not isinstance(address, Mapping):
                continue
            key = _site_id(address)
            if key in accepted:
                accepted.remove(key)
            elif address.get("id") not in (None, ""):
                continue
            addresses.append(address)
        retained[customer_id] = {**customer, "addresses": addresses}
    return retained, held, {key: ({"count": len(ids)},) for key, ids in owners.items()}


def _project_estimates(estimates: tuple[dict[str, Any], ...]) -> list[dict[str, Any]]:
    estimate_items = []
    for estimate in sorted(estimates, key=lambda row: str(row.get("id"))):
        options = estimate.get("options")
        option_rows = options if isinstance(options, list) else []
        estimate_items.append(
            {
                "source_id": estimate.get("id"),
                "source_customer_id": (estimate.get("customer") or {}).get("id"),
                "number": estimate.get("estimate_number"),
                "status": estimate.get("work_status"),
                "created_at": estimate.get("created_at"),
                "updated_at": estimate.get("updated_at"),
                "source_location_id": _site_id(estimate.get("address")),
                "source_location": _site_snapshot(estimate.get("address")),
                "options": [
                    {
                        "source_id": option.get("id"),
                        "name": option.get("name"),
                        "status": option.get("status"),
                        "approval_status": option.get("approval_status"),
                        "approval_status_updated_at": option.get(
                            "approval_status_updated_at"
                        ),
                        "amount_cents": option.get("total_amount"),
                        "notes": [
                            {
                                "source_id": note.get("id"),
                                "content": note.get("content"),
                                "authority": "HCP_SOURCE_BACKED_ESTIMATE_OPTION_NOTE",
                            }
                            for note in option.get("notes") or []
                            if isinstance(note, Mapping)
                            and isinstance(note.get("content"), str)
                            and note["content"].strip()
                        ],
                    }
                    for option in option_rows
                    if isinstance(option, Mapping)
                ],
                "authority": "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY",
            }
        )

    return estimate_items


def _checked_history_file(file: Path, digest: object, kind: str) -> dict[str, Any]:
    if not _valid_sha256(digest) or file.is_symlink() or not file.is_file():
        raise HcpCustomerSourceHistoryError(f"earlier_{kind}_evidence_invalid")
    raw = file.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise HcpCustomerSourceHistoryError(f"earlier_{kind}_evidence_mismatch")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise HcpCustomerSourceHistoryError(f"earlier_{kind}_evidence_invalid")
    return value


def _earlier_index(
    root: Path, active: Mapping[str, Any], kind: str
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    expected = active.get(f"earlier_{kind}_index_sha256")
    path = root / f"reconciliation/earlier-{kind}s.json"
    if expected is None and not path.exists():
        return None
    index = _checked_history_file(path, expected, kind)
    prior = _checked_history_file(
        root / "reconciliation/earlier-job-snapshot-index.json",
        active.get("earlier_job_snapshot_index_sha256"),
        kind,
    )
    if (
        index.get("contract") != f"hcp-earlier-{kind}s/v1"
        or any(
            index.get(key) != active.get(key)
            for key in ("company_id", "branch_id", "provider_company_id")
        )
        or index.get("original_source_manifest_sha256")
        != prior["original_source_manifest_sha256"]
        or index.get("acquisition_cutoff") != prior["earlier_acquisition_cutoff"]
        or not isinstance(index.get("entries"), list)
    ):
        raise HcpCustomerSourceHistoryError(f"earlier_{kind}_scope_mismatch")
    return index, prior


def _row_digest(row: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _estimate_shape_error(row: Mapping[str, Any]) -> str | None:
    if row.get("address") is not None and not isinstance(row["address"], Mapping):
        return "ADDRESS"
    options = row.get("options")
    if options is not None and not isinstance(options, list):
        return "OPTIONS"
    option_ids: set[str] = set()
    for option in options or []:
        if not isinstance(option, Mapping):
            return "OPTIONS"
        notes = option.get("notes")
        if notes is not None and not isinstance(notes, list):
            return "OPTION_NOTES"
        note_ids: set[str] = set()
        for note in notes or []:
            if not isinstance(note, Mapping) or not isinstance(note.get("content"), str):
                return "OPTION_NOTES"
            identity = note.get("id")
            if not isinstance(identity, str) or not identity.strip() or identity in note_ids:
                return "OPTION_NOTES"
            note_ids.add(identity)
        key = option.get("id")
        if not isinstance(key, str) or not key.strip() or key in option_ids:
            return "OPTIONS"
        option_ids.add(key)
    return None


def _estimate_records(root: Path, *, isolate: bool):
    """Retain one exact claim per ID. Never choose between conflicting parents."""
    rows = _rows(root, "estimates")
    if not isolate:
        return _unique_source_rows(rows, "estimate"), {}, {}
    groups: dict[str, list[dict[str, Any]]] = {}
    affected: dict[str, set[str]] = {}
    held = {}
    accepted = []
    for row in rows:
        identity = row.get("id")
        key = (f"id:{identity}" if isinstance(identity, str) and identity.strip()
               else f"missing:{_row_digest(row)}")
        groups.setdefault(key, []).append(row)
    for key, claims in groups.items():
        first = claims[0]
        parent = first.get("customer")
        if key.startswith("missing:"):
            reason = "MISSING_ESTIMATE_IDENTITY"
        elif any(row != first for row in claims[1:]):
            reason = "CONFLICTING_ESTIMATE_IDENTITY"
        elif (not isinstance(parent, Mapping) or not isinstance(parent.get("id"), str)
              or not parent["id"] or parent["id"] != parent["id"].strip()):
            reason = "MISSING_ESTIMATE_CUSTOMER_IDENTITY"
        elif issue := _estimate_shape_error(first):
            reason = f"INVALID_ESTIMATE_{issue}"
        else:
            accepted.append(first)
            continue
        token = hashlib.sha256(key.encode()).hexdigest()
        held[token] = tuple(
            {"digest": digest, "reason": reason} for digest in sorted({_row_digest(row) for row in claims})
        )
        for row in claims:
            owner = row.get("customer")
            if isinstance(owner, Mapping) and isinstance(owner.get("id"), str):
                affected.setdefault(owner["id"], set()).add(token)
    return accepted, held, affected


def _earlier_estimate_versions(
    root: Path,
    active: Mapping[str, Any],
    estimates: list[dict[str, Any]],
    held: dict[str, tuple[dict[str, str], ...]],
    affected: dict[str, set[str]] | None = None,
    earlier_owners: set[str] | None = None,
) -> dict[str, tuple[dict[str, Any], ...]]:
    pair = _earlier_index(root, active, "estimate")
    if pair is None:
        return {}
    index, _ = pair
    current = {row["id"]: row for row in estimates}
    versions: dict[str, list[dict[str, Any]]] = {}
    seen: set[str] = set()
    for entry in index["entries"]:
        row = entry.get("row") if isinstance(entry, dict) else None
        if (
            not isinstance(row, dict)
            or row.get("company_id") != active["provider_company_id"]
        ):
            raise HcpCustomerSourceHistoryError("earlier_estimate_scope_mismatch")
        key = row.get("id")
        parent = row.get("customer")
        owner = parent.get("id") if isinstance(parent, Mapping) else None
        if isinstance(key, str) and key not in seen:
            token = hashlib.sha256(f"id:{key}".encode()).hexdigest()
            claims = held.get(token, ())
            if any(item["digest"] == entry.get("current_sha256") for item in claims):
                # Only a pinned, unassigned current row can explain a lost
                # earlier customer edge. Never expose either estimate body.
                if (earlier_owners is not None and affected is not None and len(claims) == 1
                        and claims[0].get("reason") == "MISSING_ESTIMATE_CUSTOMER_IDENTITY"
                        and isinstance(owner, str) and owner and owner == owner.strip()):
                    earlier_owners.add(owner)
                    affected.setdefault(owner, set()).add(token)
                seen.add(key)
                continue
        if (
            not isinstance(key, str)
            or key in seen
            or key not in current
            or not isinstance(owner, str)
            or not owner
            or _row_digest(current[key]) != entry.get("current_sha256")
        ):
            raise HcpCustomerSourceHistoryError("earlier_estimate_membership_mismatch")
        seen.add(key)
        version: dict[str, Any] = {
            "source_id": key,
            "source_customer_id": owner,
            "source_cutoff": index["acquisition_cutoff"],
            "original_source_manifest_sha256": index["original_source_manifest_sha256"],
            "source_body_sha256": _row_digest(row),
            "disposition": "HELD_PARENT_CHANGED",
        }
        if owner == (current[key].get("customer") or {}).get("id"):
            if issue := _estimate_shape_error(row):
                if affected is None:
                    raise HcpCustomerSourceHistoryError("invalid_earlier_estimate")
                token = hashlib.sha256(f"earlier:{key}".encode()).hexdigest()
                held[token] = ({"digest": _row_digest(row), "reason": f"INVALID_EARLIER_ESTIMATE_{issue}"},)
                affected.setdefault(owner, set()).add(token)
                continue
            version.update(
                disposition="EARLIER_CHANGED_VERSION",
                estimate=_project_estimates((row,))[0],
            )
        versions.setdefault(owner, []).append(version)
    return {key: tuple(values) for key, values in versions.items()}


def _earlier_invoice_versions(
    root: Path,
    active: Mapping[str, Any],
    jobs: Mapping[str, Mapping[str, Any]],
    invoices: list[dict[str, Any]],
) -> dict[str, tuple[dict[str, Any], ...]]:
    pair = _earlier_index(root, active, "invoice")
    if pair is None:
        return {}
    index, prior = pair
    owners = {
        row["source_job_id"]: row["source_customer_id"] for row in prior["entries"]
    }
    by_id = {row["id"]: row for row in invoices}
    seen: set[str] = set()
    versions: dict[str, list[dict[str, Any]]] = {}
    for entry in index["entries"]:
        if not isinstance(entry, dict):
            raise HcpCustomerSourceHistoryError("earlier_invoice_invalid")
        key = entry.get("id")
        if not isinstance(key, str) or key not in by_id or key in seen:
            raise HcpCustomerSourceHistoryError("earlier_invoice_membership_mismatch")
        seen.add(key)
        name = hashlib.sha256(key.encode()).hexdigest() + ".json"
        body = _checked_history_file(
            root / "raw/earlier-invoices" / name, entry.get("body_sha256"), "invoice"
        )
        current = by_id[key]
        parent = body.get("job_id")
        owner = owners.get(parent) if isinstance(parent, str) else None
        if (
            body.get("id") != key
            or not owner
            or entry.get("customer_id") != owner
            or entry.get("job_id") != parent
            or _row_digest(current) != entry.get("current_sha256")
        ):
            raise HcpCustomerSourceHistoryError("earlier_invoice_parent_mismatch")
        current_owner = (jobs.get(str(parent), {}).get("customer") or {}).get("id")
        evidence = {
            "source_id": key,
            "source_job_id": parent,
            "source_customer_id": owner,
            "source_cutoff": index["acquisition_cutoff"],
            "original_source_manifest_sha256": index["original_source_manifest_sha256"],
            "source_body_sha256": entry["body_sha256"],
        }
        if current.get("job_id") != parent or owner != current_owner:
            evidence["disposition"] = "HELD_PARENT_CHANGED"
        elif current != body:
            _validate_invoice_child_provenance([body], jobs)
            evidence["disposition"] = "EARLIER_CHANGED_VERSION"
            evidence["invoice"] = _project_invoices((body,))[0][0]
        else:
            raise HcpCustomerSourceHistoryError("earlier_invoice_unchanged")
        versions.setdefault(owner, []).append(evidence)
    return {key: tuple(values) for key, values in versions.items()}


def _held_appointment_attempts(
    root: Path,
    active: Mapping[str, Any],
) -> dict[str, tuple[dict[str, Any], ...]]:
    """Keep failed lookups under their original Job owner without inventing a Visit."""
    pin = active.get("held_earlier_appointment_failures_sha256")
    if pin is None:
        if (root / "reconciliation/held-earlier-appointment-failures.json").exists():
            raise HcpCustomerSourceHistoryError("appointment_hold_index_unbound")
        return {}

    def read_index(name: str, expected: object) -> Any:
        path = root / "reconciliation" / name
        if not _valid_sha256(expected) or path.is_symlink() or not path.is_file():
            raise HcpCustomerSourceHistoryError("appointment_hold_index_invalid")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise HcpCustomerSourceHistoryError("appointment_hold_index_mismatch")
        return json.loads(raw)

    failures = read_index("held-earlier-appointment-failures.json", pin)
    jobs = read_index("earlier-job-snapshot-index.json", active.get("earlier_job_snapshot_index_sha256"))
    visits = read_index("earlier-appointment-snapshot-index.json", active.get("earlier_appointment_snapshot_index_sha256"))
    if not isinstance(failures, list) or any(
        jobs.get(field) != visits.get(field)
        for field in ("original_source_manifest_sha256", "earlier_acquisition_cutoff")
    ):
        raise HcpCustomerSourceHistoryError("appointment_hold_scope_mismatch")
    # Both indexes and their response bodies have already passed their own
    # membership and scope checks in _source_indexes.
    owners = {row["source_job_id_sha256"]: row for row in jobs["entries"]}
    seen = {row["source_job_id_sha256"] for row in visits["entries"]}
    result: dict[str, list[dict[str, Any]]] = {}
    for row in failures:
        if not isinstance(row, Mapping):
            raise HcpCustomerSourceHistoryError("appointment_hold_invalid")
        key = row.get("job_identity_sha256")
        retry = row.get("effective_retry_sha256")
        if (
            not isinstance(key, str) or key not in owners or key in seen
            or row.get("http_status") != 400
            or row.get("disposition") != "HELD_MISSING_REQUEST_EVIDENCE"
            or not _valid_sha256(row.get("response_sha256"))
            or (retry is not None and not _valid_sha256(retry))
        ):
            raise HcpCustomerSourceHistoryError("appointment_hold_invalid")
        seen.add(key)
        parent = owners[key]
        customer_id = parent["source_customer_id"]
        result.setdefault(customer_id, []).append({
            "source_job_id": parent["source_job_id"],
            "source_customer_id": customer_id,
            "disposition": row["disposition"],
            "source_cutoff": jobs["earlier_acquisition_cutoff"],
            "original_source_manifest_sha256": jobs["original_source_manifest_sha256"],
            "http_status": 400,
            "request_timestamp": None,
            "response_sha256": row["response_sha256"],
            "retry_response_sha256": retry,
        })
    return {key: tuple(values) for key, values in result.items()}


def _service_address(value: object) -> dict[str, str | None] | None:
    return _service_site(_site_snapshot(value))


def _service_site(site):
    if site is None:
        return None
    return {
        "source_id": site["source_id"], "street": site["address"], "unit": site["address_line_2"],
        "city": site["city"], "state": site["state"], "postal_code": site["postal_code"],
    }


def _earlier_job_versions(
    root: Path,
    *,
    active_manifest: Mapping[str, Any],
    active_manifest_sha256: str,
    jobs_by_id: Mapping[str, Mapping[str, Any]],
    incomplete: dict[str, set[str]],
    disputed_jobs: Collection[str] = (),
    list_conflicts: dict[str, tuple[dict[str, str], ...]] | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """Return sealed narrative/activity versions without replacing current Jobs."""
    expected = active_manifest.get("earlier_job_snapshot_index_sha256")
    index_path = root / "reconciliation" / "earlier-job-snapshot-index.json"
    if expected is None and not index_path.exists():
        return {}, {}
    if (
        not _valid_sha256(expected)
        or not index_path.is_file()
        or index_path.is_symlink()
        or _file_sha256(index_path) != expected
    ):
        raise HcpCustomerSourceHistoryError("earlier_job_snapshot_index_mismatch")
    index = json.loads(index_path.read_bytes())
    active_company = active_manifest.get("company_id")
    active_branch = active_manifest.get("branch_id")
    if (
        not isinstance(index, Mapping)
        or index.get("contract") != EARLIER_JOB_INDEX_CONTRACT
        or not isinstance(active_company, str)
        or not active_company
        or index.get("company_id") != active_company
        or not _valid_sha256(index.get("earlier_source_manifest_sha256"))
        or not _valid_sha256(index.get("original_source_manifest_sha256"))
        or not isinstance(index.get("earlier_acquisition_cutoff"), str)
        or not isinstance(index.get("entries"), list)
        or (active_branch is not None and index.get("branch_id") != active_branch)
    ):
        raise HcpCustomerSourceHistoryError("earlier_job_snapshot_index_invalid")
    source_path = root / "reconciliation" / "earlier-job-source-manifest.json"
    if (
        not source_path.is_file()
        or source_path.is_symlink()
        or _file_sha256(source_path) != index["earlier_source_manifest_sha256"]
    ):
        raise HcpCustomerSourceHistoryError("earlier_job_source_manifest_mismatch")
    source = json.loads(source_path.read_bytes())
    if (
        not isinstance(source, Mapping)
        or source.get("contract") != EARLIER_JOB_SOURCE_CONTRACT
        or source.get("company_id") != active_company
        or source.get("branch_id") != index.get("branch_id")
        or source.get("acquisition_cutoff") != index.get("earlier_acquisition_cutoff")
        or source.get("original_source_manifest_sha256")
        != index.get("original_source_manifest_sha256")
        or not isinstance(source.get("jobs"), list)
    ):
        raise HcpCustomerSourceHistoryError("earlier_job_source_manifest_invalid")

    def cutoff(value: object) -> datetime:
        if not isinstance(value, str) or not value:
            raise HcpCustomerSourceHistoryError("earlier_job_snapshot_cutoff_invalid")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise HcpCustomerSourceHistoryError(
                "earlier_job_snapshot_cutoff_invalid"
            ) from error
        if parsed.tzinfo is None:
            raise HcpCustomerSourceHistoryError("earlier_job_snapshot_cutoff_invalid")
        return parsed

    earlier_cutoff = cutoff(index["earlier_acquisition_cutoff"])
    if earlier_cutoff >= cutoff(_source_cutoff(root, active_manifest)):
        raise HcpCustomerSourceHistoryError("earlier_job_snapshot_cutoff_invalid")

    def entry_key(value: object) -> tuple[str, str, str, str]:
        if not isinstance(value, Mapping):
            raise HcpCustomerSourceHistoryError("earlier_job_snapshot_index_invalid")
        job_id = value.get("source_job_id")
        customer_id = value.get("source_customer_id")
        file_name = value.get("file")
        body_digest = value.get("body_sha256")
        if (
            not isinstance(job_id, str)
            or not job_id
            or not isinstance(customer_id, str)
            or not customer_id
            or not isinstance(file_name, str)
            or Path(file_name).name != file_name
            or not _valid_sha256(body_digest)
        ):
            raise HcpCustomerSourceHistoryError("earlier_job_snapshot_index_invalid")
        return job_id, customer_id, file_name, body_digest

    source_keys = [entry_key(value) for value in source["jobs"]]
    index_keys = [entry_key(value) for value in index["entries"]]
    if (
        len(source_keys) != len(set(source_keys))
        or len(index_keys) != len(set(index_keys))
        or len({key[0] for key in source_keys}) != len(source_keys)
        or len({key[0] for key in index_keys}) != len(index_keys)
        or set(source_keys) != set(index_keys)
    ):
        raise HcpCustomerSourceHistoryError("earlier_job_snapshot_membership_mismatch")

    visible: dict[str, list[dict[str, Any]]] = {}
    held: dict[str, list[dict[str, Any]]] = {}
    earlier_root = root / "raw" / "earlier-job-snapshots"
    for entry in index["entries"]:
        job_id, customer_id, file_name, body_digest = entry_key(entry)
        if (
            entry.get("source_job_id_sha256")
            != hashlib.sha256(job_id.encode()).hexdigest()
            or entry.get("source_customer_id_sha256")
            != hashlib.sha256(customer_id.encode()).hexdigest()
        ):
            raise HcpCustomerSourceHistoryError("earlier_job_snapshot_identity_invalid")
        path = earlier_root / file_name
        if not path.is_file() or path.is_symlink() or _file_sha256(path) != body_digest:
            raise HcpCustomerSourceHistoryError("earlier_job_snapshot_digest_mismatch")
        row = json.loads(path.read_bytes())
        row_customer = (
            (row.get("customer") or {}).get("id") if isinstance(row, Mapping) else None
        )
        if not isinstance(row, Mapping) or row.get("id") != job_id or row_customer != customer_id:
            raise HcpCustomerSourceHistoryError("earlier_job_snapshot_identity_invalid")
        current = jobs_by_id.get(job_id)
        current_customer = (
            (current.get("customer") or {}).get("id") if current is not None else None
        )
        evidence = {
            "source_id": job_id,
            "source_customer_id": customer_id,
            "source_cutoff": index["earlier_acquisition_cutoff"],
            "source_manifest_sha256": index["earlier_source_manifest_sha256"],
            "original_source_manifest_sha256": index["original_source_manifest_sha256"],
            "source_body_sha256": body_digest,
            "active_source_manifest_sha256": active_manifest_sha256,
            "authority": "HCP_SOURCE_BACKED_EARLIER_JOB_VERSION_NOT_CURRENT",
        }
        # A disputed current claim is not proof that the job only existed earlier.
        if job_id in disputed_jobs:
            held.setdefault(customer_id, []).append({
                **evidence,
                "current_source_customer_id": None,
                "disposition": "HELD_DISPUTED_CURRENT_JOB",
            })
            continue
        if current is not None and current_customer != customer_id:
            held.setdefault(customer_id, []).append(
                {
                    **evidence,
                    "current_source_customer_id": current_customer,
                    "disposition": "HELD_CUSTOMER_PARENT_CHANGED",
                }
            )
            continue
        row = _readable_job_lists(row, list_conflicts, incomplete, earlier=True)
        earlier_content = {
            "description": row.get("description"),
            "notes": row.get("notes") or [],
            "work_timestamps": row.get("work_timestamps") or {},
            "status": row.get("work_status") or row.get("status"),
            "schedule": row.get("schedule") or {},
            "assigned_employee_source_ids": [
                employee["id"]
                for employee in row.get("assigned_employees") or []
                if isinstance(employee, Mapping)
                and isinstance(employee.get("id"), str)
                and employee.get("id")
            ],
            "deleted_at": row.get("deleted_at"),
            "canceled_at": row.get("canceled_at"),
        }
        current_content = (
            {
                "description": current.get("description"),
                "notes": current.get("notes") or [],
                "work_timestamps": current.get("work_timestamps") or {},
                "status": current.get("work_status") or current.get("status"),
                "schedule": current.get("schedule") or {},
                "assigned_employee_source_ids": [
                    employee["id"]
                    for employee in current.get("assigned_employees") or []
                    if isinstance(employee, Mapping)
                    and isinstance(employee.get("id"), str)
                    and employee.get("id")
                ],
                "deleted_at": current.get("deleted_at"),
                "canceled_at": current.get("canceled_at"),
            }
            if current is not None
            else None
        )
        address = _site_snapshot(row.get("address"))
        number = _job_number(row)
        address_changed = current is not None and address != _site_snapshot(current.get("address"))
        number_changed = current is not None and number != _job_number(current)
        if earlier_content == current_content and not address_changed and not number_changed:
            continue
        visible.setdefault(customer_id, []).append(
            {
                **evidence,
                **earlier_content,
                **({"address_changed": True} if address_changed else {}),
                **({"source_location": address} if address_changed or current is None else {}),
                **({"number_changed": True} if number_changed else {}),
                **({"number": number} if number_changed or current is None else {}),
                "version_disposition": (
                    "EARLIER_CHANGED_VERSION"
                    if current is not None
                    else "EARLIER_PRIOR_ONLY"
                ),
            }
        )
    return visible, held


_COLLECTION_FAMILIES: Final = ("customers", "jobs", "estimates", "invoices")


def _page_row_count(path: Path, family: str) -> int:
    value = json.loads(path.read_bytes())
    rows = value.get(family) if isinstance(value, Mapping) else None
    if not isinstance(rows, list):
        raise HcpCustomerSourceHistoryError(f"invalid_{family}_page")
    return len(rows)


def _validate_declared_page_counts(
    declaration: Mapping[str, Any], *, family: str, pages: list[Path]
) -> None:
    row_count = sum(_page_row_count(path, family) for path in pages)
    for field in ("record_count", "object_count"):
        declared = declaration.get(field)
        if declared is not None and declared != row_count:
            raise HcpCustomerSourceHistoryError("source_page_count_mismatch")
    declared_pages = declaration.get("page_count")
    if declared_pages is not None and declared_pages != len(pages):
        raise HcpCustomerSourceHistoryError("source_page_count_mismatch")


def _validate_collection_pages(
    root: Path, package: Mapping[str, Any], *, require_seal: bool
) -> None:
    expected_collection = package.get("collection_manifest_sha256")
    if expected_collection is None:
        if require_seal:
            raise HcpCustomerSourceHistoryError("source_page_manifest_missing")
        return
    collection_path = root / "collection-manifest.json"
    if (
        not isinstance(expected_collection, str)
        or not collection_path.is_file()
        or _file_sha256(collection_path) != expected_collection
    ):
        raise HcpCustomerSourceHistoryError("source_collection_manifest_mismatch")
    collection = json.loads(collection_path.read_bytes())
    declarations = collection.get("collections") if isinstance(collection, Mapping) else None
    if not isinstance(declarations, Mapping):
        raise HcpCustomerSourceHistoryError("source_collection_manifest_invalid")
    for family in _COLLECTION_FAMILIES:
        declaration = declarations.get(family)
        if not isinstance(declaration, Mapping):
            raise HcpCustomerSourceHistoryError("source_collection_manifest_invalid")
        expected = declaration.get("page_sha256s")
        if not isinstance(expected, list) or not all(
            isinstance(value, str) and len(value) == 64 for value in expected
        ):
            raise HcpCustomerSourceHistoryError("source_collection_manifest_invalid")
        pages = sorted((root / "raw" / family).glob("*.json"))
        if [path.name for path in pages] != [f"page-{index:04d}.json" for index in range(1, len(pages) + 1)]:
            raise HcpCustomerSourceHistoryError("source_page_membership_mismatch")
        if [_file_sha256(path) for path in pages] != expected:
            raise HcpCustomerSourceHistoryError("source_page_digest_mismatch")
        _validate_declared_page_counts(declaration, family=family, pages=pages)


def _validate_current_pages(root: Path, manifest: Mapping[str, Any]) -> None:
    families = manifest.get("families")
    if not isinstance(families, Mapping):
        raise HcpCustomerSourceHistoryError("source_page_manifest_invalid")
    for family in _COLLECTION_FAMILIES:
        declaration = families.get(family)
        if not isinstance(declaration, Mapping):
            raise HcpCustomerSourceHistoryError("source_page_manifest_invalid")
        entries = declaration.get("pages")
        if not isinstance(entries, list) or not all(
            isinstance(entry, Mapping) for entry in entries
        ):
            raise HcpCustomerSourceHistoryError("source_page_manifest_invalid")
        declared_by_name: dict[str, Mapping[str, Any]] = {}
        for entry in entries:
            file_value = entry.get("file")
            digest = entry.get("sha256")
            name = Path(str(file_value or "")).name
            if (
                not name
                or name in declared_by_name
                or not isinstance(digest, str)
                or len(digest) != 64
            ):
                raise HcpCustomerSourceHistoryError("source_page_manifest_invalid")
            declared_by_name[name] = entry
        pages = sorted((root / "raw" / family).glob("*.json"))
        if set(declared_by_name) != {path.name for path in pages}:
            raise HcpCustomerSourceHistoryError("source_page_membership_mismatch")
        for path in pages:
            entry = declared_by_name[path.name]
            if _file_sha256(path) != entry.get("sha256"):
                raise HcpCustomerSourceHistoryError("source_page_digest_mismatch")
            declared_rows = entry.get("count")
            if declared_rows is not None and declared_rows != _page_row_count(path, family):
                raise HcpCustomerSourceHistoryError("source_page_count_mismatch")
        _validate_declared_page_counts(declaration, family=family, pages=pages)


def _validate_source_page_integrity(root: Path, *, require_seal: bool = False) -> None:
    package_path = root / "acquisition-package-manifest.json"
    if package_path.exists():
        package = json.loads(package_path.read_bytes())
        if not isinstance(package, Mapping):
            raise HcpCustomerSourceHistoryError("source_collection_manifest_invalid")
        _validate_collection_pages(root, package, require_seal=require_seal)
        return
    current_path = root / "current-source-manifest.json"
    if not current_path.is_file():
        raise HcpCustomerSourceHistoryError("source_page_manifest_missing")
    current = json.loads(current_path.read_bytes())
    if not isinstance(current, Mapping):
        raise HcpCustomerSourceHistoryError("source_page_manifest_invalid")
    _validate_current_pages(root, current)


def _source_cutoff(
    root: Path, manifest: Mapping[str, Any]
) -> str | None:
    """Return the cutoff from the manifest that actually seals source pages."""
    expected_collection = manifest.get("collection_manifest_sha256")
    if expected_collection is not None:
        collection_path = root / "collection-manifest.json"
        if (
            not _valid_sha256(expected_collection)
            or not collection_path.is_file()
            or _file_sha256(collection_path) != expected_collection
        ):
            raise HcpCustomerSourceHistoryError("source_collection_manifest_mismatch")
        collection = json.loads(collection_path.read_bytes())
        cutoff = (
            collection.get("acquisition_completed_at")
            if isinstance(collection, Mapping)
            else None
        )
        return cutoff.strip() if isinstance(cutoff, str) and cutoff.strip() else None

    for key in ("completed_at", "acquisition_cutoff", "acquired_at", "generated_at"):
        cutoff = manifest.get(key)
        if isinstance(cutoff, str) and cutoff.strip():
            return cutoff.strip()
    return None


def _custody_artifacts(root: Path) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for name in (
        "acquisition-package-manifest.json",
        "operational-acquisition-manifest.json",
    ):
        path = root / name
        if not path.exists():
            continue
        value = json.loads(path.read_bytes())
        for artifact in value.get("artifacts", []):
            if not isinstance(artifact, Mapping):
                continue
            artifact_path = artifact.get("artifact")
            if isinstance(artifact_path, str) and artifact_path:
                result[artifact_path.lstrip("./")] = artifact
    return result


def _is_custody_verified(
    root: Path, path: Path, artifacts: Mapping[str, Mapping[str, Any]]
) -> bool:
    relative = path.relative_to(root).as_posix()
    artifact = artifacts.get(relative)
    expected = artifact.get("sha256") if artifact else None
    return isinstance(expected, str) and expected == _file_sha256(path)


def _customers_with_job_snapshots(
    root: Path, details: Mapping[str, dict[str, Any]], conflicts: dict[str, dict[str, dict[str, Any]]]
) -> list[dict[str, Any]]:
    """Include exact provider Customer snapshots embedded in Job details.

    HCP can return a Job whose Customer is absent from the paginated Customer
    collection.  The embedded object is source evidence, not an inferred
    identity, so it is safe to expose as historical-only data while retaining
    the missing-collection distinction.
    """
    by_id: dict[str, dict[str, Any]] = {}

    def add_customer(row: Mapping[str, Any]) -> None:
        identity = row.get("id")
        if not isinstance(identity, str) or not identity:
            raise HcpCustomerSourceHistoryError("missing_customer_identity")
        value = dict(row)
        prior = by_id.get(identity)
        if prior is not None and _row_digest(prior) != _row_digest(value):
            conflicts.setdefault(identity, {}).update({
                _row_digest(prior): prior, _row_digest(value): value,
            })
        by_id.setdefault(identity, value)

    for row in _rows(root, "customers"):
        add_customer(row)
    listed = set(by_id)
    for detail in details.values():
        customer = detail.get("customer")
        if (
            isinstance(customer, Mapping)
            and isinstance(customer.get("id"), str)
            and str(customer["id"]) not in listed
        ):
            add_customer(customer)
    closure_path = root / "reconciliation" / "referenced-customer-closure-safe.json"
    if closure_path.exists():
        package = json.loads((root / "acquisition-package-manifest.json").read_bytes())
        if package.get("referenced_customer_closure_sha256") != _file_sha256(
            closure_path
        ):
            raise HcpCustomerSourceHistoryError("customer_closure_manifest_mismatch")
        closure = json.loads(closure_path.read_bytes())
        entries = closure.get("results")
        if not isinstance(entries, list):
            raise HcpCustomerSourceHistoryError("customer_closure_manifest_invalid")
        detail_root = root / "raw" / "customer-details-referenced-not-listed"
        for entry in entries:
            if (
                not isinstance(entry, Mapping)
                or entry.get("http_status") != 200
                or not isinstance(entry.get("reference_count"), int)
                or entry.get("reference_count", 0) < 1
            ):
                continue
            customer_hash = entry.get("customer_native_id_sha256")
            digest = entry.get("response_sha256")
            if not isinstance(customer_hash, str) or not isinstance(digest, str):
                raise HcpCustomerSourceHistoryError("customer_closure_manifest_invalid")
            path = detail_root / f"{customer_hash}.json"
            if not path.is_file() or _file_sha256(path) != digest:
                raise HcpCustomerSourceHistoryError("customer_closure_digest_mismatch")
            value = json.loads(path.read_bytes())
            candidates = value.get("customers") if isinstance(value, Mapping) else None
            candidates = candidates if isinstance(candidates, list) else [value]
            exact = [
                row
                for row in candidates
                if isinstance(row, Mapping) and isinstance(row.get("id"), str)
            ]
            if len(exact) != 1:
                raise HcpCustomerSourceHistoryError("customer_closure_layout_invalid")
            if hashlib.sha256(str(exact[0]["id"]).encode()).hexdigest() != customer_hash:
                raise HcpCustomerSourceHistoryError("customer_closure_identity_mismatch")
            if str(exact[0]["id"]) not in by_id:
                add_customer(exact[0])
    return list(by_id.values())


def _appointment_rows(
    root: Path, jobs_by_id: Collection[str], *, isolate: bool = False
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Load manifest-bound visits and preserve per-Job retrieval disposition."""
    result: list[dict[str, Any]] = []
    retrieval: dict[str, dict[str, Any]] = {}

    def append_response(rows: list, job_id: str) -> None:
        # Count every sealed position before identity resolution. Filtering here
        # makes a malformed sibling look like an incomplete acquisition.
        for position, row in enumerate(rows):
            if not isinstance(row, dict):
                if not isolate:
                    raise HcpCustomerSourceHistoryError("invalid_appointments_page")
                row = {"_invalid_position": position, "_invalid_digest": _row_digest({"row": row})}
            elif not isolate and _invalid_visit_fields(row):
                raise HcpCustomerSourceHistoryError("invalid_appointments_page")
            result.append({**row, "_parent_job_id": job_id})

    def set_retrieval(
        job_id: str,
        *,
        disposition: str,
        http_status: int | None,
        request_timestamp: object = None,
        response_sha256: object = None,
    ) -> None:
        row = {
            "source_job_id": job_id,
            "disposition": disposition,
            "http_status": http_status,
            "request_timestamp": (
                request_timestamp if isinstance(request_timestamp, str) else None
            ),
            "response_sha256": (
                response_sha256 if isinstance(response_sha256, str) else None
            ),
            "authority": "HCP_SOURCE_BACKED_APPOINTMENT_RETRIEVAL_EVIDENCE",
        }
        prior = retrieval.get(job_id)
        if prior is not None and prior != row:
            retrieval[job_id] = {
                **row,
                "disposition": "HELD_INVALID_EVIDENCE",
                "http_status": None,
                "request_timestamp": None,
                "response_sha256": None,
            }
            return
        retrieval[job_id] = row

    def failure_disposition(artifact: Mapping[str, Any]) -> str:
        retry_evidence = (
            artifact.get("retry_attempted") is True
            or artifact.get("retry_http_status") is not None
            or artifact.get("effective_retry_http_status") is not None
            or artifact.get("retry_response_sha256") is not None
            or artifact.get("effective_retry_sha256") is not None
        )
        return "RETRY_EXHAUSTED" if retry_evidence else "RETRIEVAL_FAILED"

    def verified_failure_envelope(
        artifact: Mapping[str, Any],
        *,
        job_id: str,
        declared_status: int,
        files_by_digest: Mapping[str, Path],
    ) -> tuple[bool, str | None, str | None, int]:
        def parsed_timestamp(value: object) -> datetime | None:
            if not isinstance(value, str) or not value.strip():
                return None
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                return None
            return parsed if parsed.tzinfo is not None else None

        def verified_stage(
            *,
            digest: object,
            status: object,
            artifact_timestamp: object,
        ) -> tuple[bool, str | None, str | None, datetime | None]:
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or not isinstance(status, int)
            ):
                return False, digest if isinstance(digest, str) else None, None, None
            selected = files_by_digest.get(digest)
            if selected is None:
                return False, digest, None, None
            envelope = json.loads(selected.read_bytes())
            if not isinstance(envelope, Mapping):
                return False, digest, None, None
            envelope_job_id = envelope.get("native_job_id") or envelope.get("job_id")
            envelope_status = envelope.get("http_status")
            envelope_timestamp = envelope.get("request_timestamp") or envelope.get(
                "requested_at"
            )
            artifact_parsed = parsed_timestamp(artifact_timestamp)
            envelope_parsed = parsed_timestamp(envelope_timestamp)
            valid = (
                envelope_job_id == job_id
                and envelope_status == status
                and artifact_parsed is not None
                and envelope_parsed is not None
                and artifact_parsed == envelope_parsed
            )
            return (
                valid,
                digest,
                artifact_timestamp if isinstance(artifact_timestamp, str) else None,
                artifact_parsed,
            )

        retry_attempted = artifact.get("retry_attempted")
        retry_fields_present = any(
            artifact.get(field) is not None
            for field in (
                "retry_http_status",
                "effective_retry_http_status",
                "retry_response_sha256",
                "effective_retry_sha256",
            )
        )
        if retry_attempted is False and retry_fields_present:
            return False, None, None, declared_status
        retry_evidence = retry_attempted is True or retry_fields_present
        original_timestamp = artifact.get("request_timestamp") or artifact.get(
            "requested_at"
        )
        original_valid, original_digest, original_time, original_parsed = verified_stage(
            digest=artifact.get("response_sha256") or artifact.get("sha256"),
            status=declared_status,
            artifact_timestamp=original_timestamp,
        )
        if not retry_evidence:
            return original_valid, original_digest, original_time, declared_status

        effective_status = artifact.get("effective_retry_http_status") or artifact.get(
            "retry_http_status"
        )
        retry_timestamp = artifact.get("effective_retry_request_timestamp") or artifact.get(
            "retry_request_timestamp"
        ) or artifact.get("retry_requested_at")
        retry_valid, retry_digest, retry_time, retry_parsed = verified_stage(
            digest=artifact.get("effective_retry_sha256")
            or artifact.get("retry_response_sha256"),
            status=effective_status,
            artifact_timestamp=retry_timestamp,
        )
        valid = (
            original_valid
            and retry_valid
            and original_parsed is not None
            and retry_parsed is not None
            and retry_parsed >= original_parsed
        )
        return (
            valid,
            retry_digest,
            retry_time,
            effective_status if isinstance(effective_status, int) else declared_status,
        )
    relationship_path = root / "relationship-appointments-manifest.json"
    package_path = root / "acquisition-package-manifest.json"
    package = json.loads(package_path.read_bytes()) if package_path.exists() else {}
    if package.get("appointments_manifest_sha256") and not relationship_path.exists():
        raise HcpCustomerSourceHistoryError("appointment_manifest_missing")
    if relationship_path.exists():
        if package_path.exists() and package.get(
            "appointments_manifest_sha256"
        ) != _file_sha256(relationship_path):
            raise HcpCustomerSourceHistoryError(
                "appointment_manifest_digest_mismatch"
            )
        manifest = json.loads(relationship_path.read_bytes())
        artifacts = manifest.get("artifacts")
        if not isinstance(artifacts, list):
            raise HcpCustomerSourceHistoryError("appointment_manifest_layout_invalid")
        jobs_by_hash = {
            hashlib.sha256(job_id.encode()).hexdigest(): job_id
            for job_id in jobs_by_id
        }
        files: dict[str, Path] = {}
        for folder in ("job-appointments-2023-plus", "job-appointments-retry"):
            for path in (root / "raw" / folder).glob("*.json"):
                files[_file_sha256(path)] = path
        seen_relationship_jobs: set[str] = set()
        attempted_relationship_jobs: set[str] = set()
        for artifact in artifacts:
            if not isinstance(artifact, Mapping):
                raise HcpCustomerSourceHistoryError(
                    "appointment_manifest_layout_invalid"
                )
            job_id = jobs_by_hash.get(str(artifact.get("job_identity_sha256")))
            if job_id is None:
                raise HcpCustomerSourceHistoryError(
                    "appointment_parent_evidence_missing"
                )
            if job_id in attempted_relationship_jobs:
                set_retrieval(
                    job_id,
                    disposition="HELD_INVALID_EVIDENCE",
                    http_status=None,
                )
                continue
            attempted_relationship_jobs.add(job_id)
            http_status = artifact.get("http_status")
            if not isinstance(http_status, int):
                set_retrieval(
                    job_id,
                    disposition="HELD_INVALID_EVIDENCE",
                    http_status=None,
                )
                continue
            if http_status != 200:
                (
                    valid_failure,
                    failure_digest,
                    request_timestamp,
                    effective_status,
                ) = verified_failure_envelope(
                    artifact,
                    job_id=job_id,
                    declared_status=http_status,
                    files_by_digest=files,
                )
                set_retrieval(
                    job_id,
                    disposition=(
                        failure_disposition(artifact)
                        if valid_failure
                        else "HELD_INVALID_EVIDENCE"
                    ),
                    http_status=effective_status,
                    request_timestamp=request_timestamp,
                    response_sha256=failure_digest,
                )
                continue
            digest = artifact.get("effective_retry_sha256") or artifact.get(
                "response_sha256"
            )
            selected = files.get(str(digest))
            if selected is None:
                raise HcpCustomerSourceHistoryError(
                    "appointment_parent_evidence_missing"
                )
            if job_id in seen_relationship_jobs:
                raise HcpCustomerSourceHistoryError("duplicate_appointment_artifact")
            seen_relationship_jobs.add(job_id)
            value = json.loads(selected.read_bytes())
            rows = value.get("appointments")
            if not isinstance(rows, list):
                raise HcpCustomerSourceHistoryError("invalid_appointments_page")
            if not isolate and any(
                row.get("job_id") not in (None, job_id)
                for row in rows
                if isinstance(row, Mapping)
            ):
                raise HcpCustomerSourceHistoryError(
                    "appointment_parent_evidence_missing"
                )
            set_retrieval(
                job_id,
                disposition="AVAILABLE" if rows else "EMPTY_SUCCESS",
                http_status=http_status,
                request_timestamp=artifact.get("request_timestamp")
                or artifact.get("requested_at"),
                response_sha256=digest,
            )
            append_response(rows, job_id)
        declared_records = manifest.get("appointment_record_count")
        declared_objects = manifest.get("object_count")
        declared_targets = manifest.get("target_job_count")
        declared_parents = manifest.get("parent_job_count")
        parent_count = len(seen_relationship_jobs)
        for declared in (declared_records, declared_objects):
            if declared is not None and declared != len(result):
                raise HcpCustomerSourceHistoryError("appointment_count_mismatch")
        if declared_targets is not None and declared_targets != len(attempted_relationship_jobs):
            raise HcpCustomerSourceHistoryError("appointment_parent_count_mismatch")
        if declared_parents is not None and declared_parents != parent_count:
            raise HcpCustomerSourceHistoryError("appointment_parent_count_mismatch")

    custody = _custody_artifacts(root)
    direct_root = root / "raw" / "appointments"
    current_manifest_path = root / "current-source-manifest.json"
    current_files: set[Path] = set()
    current_result_start = len(result)
    if current_manifest_path.exists():
        package_path = root / "acquisition-package-manifest.json"
        if package_path.exists():
            package = json.loads(package_path.read_bytes())
            expected = package.get("current_source_manifest_sha256")
            if expected != _file_sha256(current_manifest_path):
                raise HcpCustomerSourceHistoryError(
                    "appointment_manifest_digest_mismatch"
                )
        current = json.loads(current_manifest_path.read_bytes())
        family = (current.get("families") or {}).get("appointments") or {}
        results = family.get("results") or []
        if not isinstance(results, list):
            raise HcpCustomerSourceHistoryError("appointment_manifest_layout_invalid")
        seen_current_jobs: set[str] = set()
        attempted_current_jobs: set[str] = set()
        for row in results:
            if not isinstance(row, Mapping):
                raise HcpCustomerSourceHistoryError(
                    "appointment_manifest_layout_invalid"
                )
            job_id = row.get("job_id")
            if not isinstance(job_id, str) or job_id not in jobs_by_id:
                raise HcpCustomerSourceHistoryError(
                    "appointment_parent_evidence_missing"
                )
            if job_id in attempted_current_jobs:
                set_retrieval(
                    job_id,
                    disposition="HELD_INVALID_EVIDENCE",
                    http_status=None,
                )
                continue
            attempted_current_jobs.add(job_id)
            status = row.get("status")
            if status != 200:
                failure_file = direct_root / Path(str(row.get("file") or "")).name
                failure_files = (
                    {_file_sha256(failure_file): failure_file}
                    if failure_file.is_file()
                    else {}
                )
                if isinstance(status, int):
                    (
                        valid_failure,
                        failure_digest,
                        request_timestamp,
                        effective_status,
                    ) = verified_failure_envelope(
                        row,
                        job_id=job_id,
                        declared_status=status,
                        files_by_digest=failure_files,
                    )
                else:
                    valid_failure = False
                    failure_digest = None
                    request_timestamp = None
                    effective_status = None
                set_retrieval(
                    job_id,
                    disposition=(
                        failure_disposition(row)
                        if valid_failure
                        else "HELD_INVALID_EVIDENCE"
                    ),
                    http_status=effective_status,
                    request_timestamp=request_timestamp,
                    response_sha256=failure_digest,
                )
                if failure_file.is_file():
                    current_files.add(failure_file)
                continue
            file_name = Path(str(row.get("file") or "")).name
            expected_name = f"job-{job_id}.json"
            if file_name != expected_name:
                raise HcpCustomerSourceHistoryError("appointment_parent_evidence_missing")
            if job_id in seen_current_jobs:
                raise HcpCustomerSourceHistoryError("duplicate_appointment_artifact")
            seen_current_jobs.add(job_id)
            path = direct_root / file_name
            if not path.is_file() or _file_sha256(path) != row.get("sha256"):
                raise HcpCustomerSourceHistoryError("appointment_parent_evidence_missing")
            value = json.loads(path.read_bytes())
            rows = value.get("appointments")
            if not isinstance(rows, list) or len(rows) != row.get("count"):
                raise HcpCustomerSourceHistoryError("invalid_appointments_page")
            if job_id not in jobs_by_id or (not isolate and any(
                item.get("job_id") not in (None, job_id)
                for item in rows
                if isinstance(item, Mapping)
            )):
                raise HcpCustomerSourceHistoryError("appointment_parent_evidence_missing")
            append_response(rows, job_id)
            set_retrieval(
                job_id,
                disposition="AVAILABLE" if rows else "EMPTY_SUCCESS",
                http_status=200,
                request_timestamp=row.get("request_timestamp")
                or row.get("requested_at"),
                response_sha256=row.get("sha256"),
            )
            current_files.add(path)
        if family.get("object_count") is not None and family.get("object_count") != (
            len(result) - current_result_start
        ):
            raise HcpCustomerSourceHistoryError("appointment_count_mismatch")
        if family.get("parent_job_count") is not None and family.get(
            "parent_job_count"
        ) != len(seen_current_jobs):
            raise HcpCustomerSourceHistoryError("appointment_parent_count_mismatch")
    for path in sorted(direct_root.rglob("*.json")):
        if path in current_files:
            continue
        if not _is_custody_verified(root, path, custody):
            continue
        relative = path.relative_to(direct_root)
        candidate = relative.parts[0] if len(relative.parts) > 1 else path.stem
        job_id = candidate.removeprefix("job-")
        if job_id not in jobs_by_id:
            raise HcpCustomerSourceHistoryError("appointment_parent_evidence_missing")
        value = json.loads(path.read_bytes())
        rows = value.get("appointments")
        if not isinstance(rows, list):
            raise HcpCustomerSourceHistoryError("invalid_appointments_page")
        append_response(rows, job_id)
        set_retrieval(
            job_id,
            disposition="AVAILABLE" if rows else "EMPTY_SUCCESS",
            http_status=200,
            response_sha256=_file_sha256(path),
        )
    return (result if isolate else _unique_source_rows(result, "appointment")), retrieval


def _resolve_visits(rows, jobs, retrieval):
    """Reconcile all parent claims before projecting any scheduling evidence."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for visit in rows:
        key = visit.get("id")
        if isinstance(key, str) and key.strip():
            token = hashlib.sha256(key.encode()).hexdigest()
        else:
            token = hashlib.sha256(("missing:" + _row_digest(visit)).encode()).hexdigest()
        groups.setdefault(token, []).append(visit)
    valid = []
    conflicts = {}
    disputed: set[str] = set()
    for token, claims in groups.items():
        first = claims[0]
        identity = first.get("id")
        parent = first["_parent_job_id"]
        owner = (jobs.get(parent, {}).get("customer") or {}).get("id")
        reason = None
        if not isinstance(identity, str) or not identity.strip():
            reason = "MISSING_APPOINTMENT_IDENTITY"
        elif any(claim != first for claim in claims[1:]):
            reason = "CONFLICTING_APPOINTMENT_IDENTITY"
        elif first.get("job_id") not in (None, parent) or first.get("customer_id") not in (None, owner):
            reason = "CONFLICTING_APPOINTMENT_PARENT"
        elif _invalid_visit_fields(first):
            reason = "INVALID_APPOINTMENT_FIELDS"
        elif parent not in jobs:
            # The Job hold already covers this visit. Do not expose prior versions.
            disputed.add(identity)
            continue
        if reason is None:
            valid.append(first)
            continue
        if isinstance(identity, str):
            disputed.add(identity)
        conflicts[token] = tuple(
            {"digest": digest, "reason": reason}
            for digest in sorted({_row_digest(claim) for claim in claims})
        )
        for claim in claims:
            key = claim["_parent_job_id"]
            if key in retrieval:
                retrieval[key] = {**retrieval[key], "disposition": "HELD_INVALID_EVIDENCE"}
    return valid, conflicts, disputed


def _valid_attachment_digest(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and value != "0" * 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _validate_custody_manifest(value: Mapping[str, Any]) -> None:
    """Require the exact private custody-manifest contract before body access."""
    if value.get("contract") != "hcp-attachment-custody-manifest/v1":
        raise HcpCustomerSourceHistoryError("attachment_custody_manifest_invalid")
    attachments = value.get("attachments")
    conflicts = value.get("conflicts")
    if not isinstance(attachments, list) or not isinstance(conflicts, list):
        raise HcpCustomerSourceHistoryError("attachment_custody_manifest_invalid")
    digest = value.get("digest")
    unsigned = dict(value)
    unsigned.pop("digest", None)
    expected = hashlib.sha256(
        json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    if not _valid_attachment_digest(digest) or digest != expected:
        raise HcpCustomerSourceHistoryError("attachment_custody_manifest_digest_mismatch")
    if value.get("count") != len(attachments):
        raise HcpCustomerSourceHistoryError("attachment_custody_manifest_count_mismatch")
    recovered = [
        row
        for row in attachments
        if isinstance(row, Mapping) and row.get("status") == "RECOVERED"
    ]
    sizes = [row.get("size_bytes") for row in recovered]
    if (
        len(recovered) + sum(
            isinstance(row, Mapping) and row.get("status") != "RECOVERED"
            for row in attachments
        )
        != len(attachments)
        or any(not isinstance(size, int) or size < 0 for size in sizes)
        or value.get("total_bytes") != sum(sizes)
    ):
        raise HcpCustomerSourceHistoryError("attachment_custody_manifest_count_mismatch")


def _attachment_label(value: object) -> str | None:
    if isinstance(value, str) and value.strip() and value.isprintable():
        return value
    return None


def _attachment_filename(value: object) -> str | None:
    label = _attachment_label(value)
    if not label:
        return None
    name = label.replace(chr(92), "/").split("/")[-1].strip()
    return name if name not in ("", ".", "..") else None


def _attachment_version(value: object) -> datetime | str | None:
    label = _attachment_label(value)
    if not label:
        return None
    try:
        instant = datetime.fromisoformat(label)
    except ValueError:
        return label
    # Compare explicit offsets as instants. Never guess a missing time zone.
    return instant if instant.tzinfo is not None else label


def _attachment_declaration_conflict(rows: list[Mapping[str, Any]]) -> str | None:
    versions = {
        _attachment_version(row["source_updated_at"])
        for row in rows if row.get("source_updated_at") is not None
    }
    if None in versions or len(versions) > 1:
        return "attachment_version_mismatch"
    names = {name for row in rows if (name := _attachment_filename(row.get("file_name")))}
    types = {kind.strip().lower() for row in rows if (kind := _attachment_label(row.get("file_type")))}
    if len(names) > 1 or len(types) > 1:
        return "attachment_metadata_mismatch"
    return None


def _valid_attachment_artifact(value: object) -> bool:
    name = _attachment_label(value)
    return bool(name and name not in (".", "..") and "/" not in name and chr(92) not in name)


def _held_attachment() -> dict[str, Any]:
    # The job may carry a notice, but no identifiers or metadata from a disputed file.
    return {
        "source_id": None, "file_name": None, "file_type": None, "size_bytes": None,
        "content_sha256": None, "status": "UNRESOLVED", "body_available": False,
        "conflict_reason": "attachment_relationship_held", "view_url": None,
    }


def _validated_attachment_index(
    root: Path,
    attachment_root: Path | None,
    jobs_by_id: Mapping[str, Mapping[str, Any]],
    *,
    source_manifest: Mapping[str, Any],
    metadata_only: bool = False,
    defer_files: bool = False,
    verification_key: str | None = None,
    requested_jobs: set[str] | None = None,
    requested_id: str | None = None,
    allow_unreadable_files: bool = False,
    review: dict[str, str] | None = None,
    custody_pin: str | None = None,
    expected_company_id: str | None = None,
) -> tuple[
    dict[str, tuple[dict[str, Any], ...]],
    dict[str, tuple[dict[str, Any], Path]],
]:
    """Build the single relationship/custody index used by display and serving."""
    manifest_paths = [root / "attachment-custody-manifest.json"]
    if attachment_root is not None:
        custody_manifest = attachment_root / "attachment-custody-manifest.json"
        if custody_manifest not in manifest_paths:
            manifest_paths.append(custody_manifest)
    manifests: list[Mapping[str, Any]] = []
    custody_manifest_indexes: set[int] = set()
    for path in manifest_paths:
        if not path.is_file():
            continue
        if path.is_symlink():
            raise HcpCustomerSourceHistoryError("unsafe_attachment_manifest")
        manifest_bytes = path.read_bytes()
        value = json.loads(manifest_bytes)
        if not isinstance(value, Mapping):
            raise HcpCustomerSourceHistoryError("attachment_manifest_invalid")
        company_id = value.get("company_id")
        is_custody_manifest = (
            attachment_root is not None
            and path.parent.resolve() == attachment_root.resolve()
        )
        if not is_custody_manifest:
            for key in ("branch_id", "provider_company_id", "application_sha"):
                if key in value and (
                    not isinstance(value[key], str) or not value[key].strip()
                    or value[key] != source_manifest.get(key)
                ):
                    raise HcpCustomerSourceHistoryError(f"attachment_{key}_mismatch")
        if is_custody_manifest:
            from app.core.config import settings

            if custody_pin is not None and hashlib.sha256(manifest_bytes).hexdigest() != custody_pin:
                raise HcpCustomerSourceHistoryError("attachment_generation_mismatch")
            pin = settings.hcp_historical_attachment_manifest_sha256
            if pin and hashlib.sha256(manifest_bytes).hexdigest() != pin:
                raise HcpCustomerSourceHistoryError("attachment_generation_mismatch")
            _validate_custody_manifest(value)
            for key in ("branch_id", "provider_company_id"):
                if key in source_manifest or key in value:
                    scope = value.get(key)
                    if not isinstance(scope, str) or not scope.strip() or scope != source_manifest.get(key):
                        raise HcpCustomerSourceHistoryError(f"attachment_{key}_mismatch")
            if source_manifest.get("application_sha") is not None and (
                value.get("application_sha") != source_manifest["application_sha"]
            ):
                raise HcpCustomerSourceHistoryError("attachment_application_mismatch")
            if value.get("mode") == "SYNTHETIC_QUALIFICATION" and settings.environment != "test":
                raise HcpCustomerSourceHistoryError("synthetic_attachment_custody")
        if (
            expected_company_id is not None
            and (is_custody_manifest or company_id is not None)
            and str(company_id) != expected_company_id
        ):
            raise HcpCustomerSourceHistoryError("attachment_company_mismatch")
        manifests.append(value)
        if is_custody_manifest:
            custody_manifest_indexes.add(len(manifests) - 1)
    if (custody_pin is not None or metadata_only) and not custody_manifest_indexes:
        raise HcpCustomerSourceHistoryError("attachment_custody_manifest_missing")
    if not manifests:
        return {}, {}

    conflicts: dict[str, dict[str, Any]] = {}
    disputed: dict[str, str] = {}
    held_parents: dict[str, set[str]] = {}
    declarations: dict[str, list[Mapping[str, Any]]] = {}
    custody_rows: dict[str, list[Mapping[str, Any]]] = {}
    unidentified_parents: list[str] = []

    def hold_unidentified(record: Mapping[str, Any]) -> None:
        if isinstance(record.get("job_id"), str):
            unidentified_parents.append(record["job_id"])
        if review is not None:
            review[_row_digest(record)] = "ATTACHMENT_ID_MISSING"

    for manifest_index, manifest in enumerate(manifests):
        seen_in_manifest: set[str] = set()
        for conflict in manifest.get("conflicts", []):
            if not isinstance(conflict, Mapping):
                continue
            if not conflict.get("attachment_id"):
                hold_unidentified(conflict)
                continue
            identity = str(conflict["attachment_id"])
            disputed.setdefault(identity, "attachment_relationship_held")
            if isinstance(conflict.get("job_id"), str):
                held_parents.setdefault(identity, set()).add(conflict["job_id"])
            conflicts[identity] = dict(conflict)
        for item in manifest.get("attachments", []):
            if not isinstance(item, Mapping) or not item.get("source_id"):
                if isinstance(item, Mapping):
                    hold_unidentified(item)
                continue
            source_id = str(item["source_id"])
            # A scoped manifest cannot override a conflicting scope on a row.
            if any(
                item.get(key) is not None and item[key] != source_manifest.get(key)
                for key in ("branch_id", "provider_company_id", "application_sha")
            ):
                disputed[source_id] = "attachment_scope_mismatch"
            row_company_id = item.get("company_id")
            if (
                expected_company_id is not None
                and row_company_id is not None
                and str(row_company_id) != expected_company_id
            ):
                disputed[source_id] = "attachment_company_mismatch"
            if (
                item.get("status") == "RECOVERED"
                and manifest_index in custody_manifest_indexes
                and (type(item.get("size_bytes")) is not int
                     or not _valid_attachment_artifact(item.get("artifact")))
            ):
                conflicts[source_id] = {
                    "attachment_id": source_id, "job_id": item.get("job_id"),
                    "reason": "attachment_custody_metadata_invalid",
                }
            if (
                item.get("status") == "RECOVERED"
                and not _valid_attachment_digest(item.get("content_sha256"))
            ):
                conflicts[source_id] = {
                    "attachment_id": source_id,
                    "job_id": item.get("job_id"),
                    "reason": "attachment_digest_invalid",
                }
            if (
                manifest_index in custody_manifest_indexes
                and item.get("status") != "RECOVERED"
            ):
                conflicts[source_id] = {
                    "attachment_id": source_id,
                    "job_id": item.get("job_id"),
                    "reason": item.get("unavailable_reason") if item.get("unavailable_reason") in (
                        "NO_APPROVED_GET_REFERENCE", "APPROVED_GET_REFERENCE_REQUIRES_EXECUTION",
                        "BODY_CUSTODY_UNAVAILABLE",
                    ) else "attachment_unavailable",
                }
            if (
                manifest_index not in custody_manifest_indexes
                and item.get("status") not in (None, "RECOVERED")
            ):
                conflicts[source_id] = {
                    "attachment_id": source_id,
                    "job_id": item.get("job_id"),
                    "reason": "attachment_source_status_held",
                }
            if source_id in seen_in_manifest:
                disputed.setdefault(source_id, "duplicate_attachment_identity")
            seen_in_manifest.add(source_id)
            declarations.setdefault(source_id, []).append(item)
            if manifest_index in custody_manifest_indexes:
                custody_rows.setdefault(source_id, []).append(item)

    by_job: dict[str, list[dict[str, Any]]] = {}
    by_id: dict[str, tuple[dict[str, Any], Path]] = {}
    generation = _row_digest(source_manifest) if (
        defer_files or metadata_only or requested_id is not None or verification_key is not None
    ) else None
    for source_id, rows in declarations.items():
        item = dict(rows[0])
        declaration_conflict = _attachment_declaration_conflict(rows)
        if declaration_conflict:
            disputed.setdefault(source_id, declaration_conflict)
        relationship_fields = ("job_id", "customer_id", "content_sha256", "size_bytes")
        for other in rows[1:]:
            for field in relationship_fields:
                left = item.get(field)
                right = other.get(field)
                if left is not None and right is not None and left != right:
                    disputed.setdefault(source_id, "conflicting_attachment_declaration")
            for field, value in other.items():
                if item.get(field) is None and value is not None:
                    item[field] = value
        job_id = item.get("job_id")
        job = jobs_by_id.get(str(job_id)) if isinstance(job_id, str) else None
        source_customer_id = (
            (job.get("customer") or {}).get("id") if job is not None else None
        )
        if job is None or not isinstance(source_customer_id, str):
            conflicts[source_id] = {
                "attachment_id": source_id,
                "job_id": job_id,
                "reason": "attachment_source_relationship_unavailable",
            }
        declared_customer_id = item.get("customer_id")
        if (
            isinstance(source_customer_id, str)
            and declared_customer_id is not None
            and declared_customer_id != source_customer_id
        ):
            disputed.setdefault(source_id, "attachment_customer_mismatch")
        if (
            source_id in (".", "..") or not _attachment_label(source_id)
            or "/" in source_id or chr(92) in source_id
            or any(not isinstance(row["source_id"], str) for row in rows)
        ):
            disputed.setdefault(source_id, "attachment_identity_invalid")
        if source_id in disputed:
            # Record every affected job, even when the first claim belongs to
            # a different customer. Never use declaration order to pick an owner.
            held_parents.setdefault(source_id, set()).update(
                row["job_id"] for row in rows if isinstance(row.get("job_id"), str)
            )
            conflicts[source_id] = {
                "attachment_id": source_id, "job_id": job_id, "reason": disputed[source_id],
            }
        conflict = conflicts.get(source_id)
        # Reconcile all declarations before narrowing live body access. A
        # conflicting parent outside the requested scope must still hold the ID.
        if requested_id is not None and source_id != requested_id:
            continue
        if requested_jobs is not None and (not isinstance(job_id, str) or job_id not in requested_jobs):
            continue
        custody_candidates = custody_rows.get(source_id, [])
        custody_item = custody_candidates[0] if len(custody_candidates) == 1 else None
        body = None
        # Directory searches only list scoped custody declarations with an
        # unambiguous owner. Held relationships never become searchable.
        if metadata_only and (custody_item is None or source_id in disputed):
            continue
        # A history listing can advertise a verification action, never availability.
        # Bind that action to the exact source generation, job, owner and declarations.
        binding = None
        if generation and not conflict and custody_item and custody_item.get("status") == "RECOVERED":
            binding = _row_digest({
                "source": generation, "job": job_id, "customer": source_customer_id,
                "declarations": rows,
            })
        if verification_key is not None and verification_key != binding:
            continue
        if not defer_files and not metadata_only and attachment_root is not None and conflict is None and custody_item is not None:
            try:
                body = verified_attachment_path(attachment_root, custody_item)
            except OSError:
                if not allow_unreadable_files:
                    raise
                # One unreadable body must not suppress independently verified files.
                conflict = {"reason": "attachment_custody_unavailable"}
        body_available = body is not None
        if review is not None and not body_available:
            # Never copy an arbitrary provider reason, path or filename to Intelligence.
            code = "ATTACHMENT_BODY_UNVERIFIED"
            if conflict is not None:
                reason = conflict.get("reason")
                code = "ATTACHMENT_HELD"
                if reason in (
                    "attachment_identity_invalid", "attachment_source_relationship_unavailable",
                    "attachment_customer_mismatch", "duplicate_attachment_identity",
                    "attachment_company_mismatch", "conflicting_attachment_declaration",
                    "attachment_digest_invalid", "attachment_custody_unavailable",
                    "attachment_custody_metadata_invalid", "attachment_scope_mismatch",
                    "attachment_version_mismatch", "attachment_metadata_mismatch",
                ):
                    code = str(reason).upper()
            review[hashlib.sha256(source_id.encode("utf-8", "surrogatepass")).hexdigest()] = code
        if source_id in disputed:
            continue
        row = {
            "source_id": source_id,
            "file_name": _attachment_filename(item.get("file_name")),
            "file_type": _attachment_label(item.get("file_type")),
            "size_bytes": item.get("size_bytes") if type(item.get("size_bytes")) is int else None,
            "content_sha256": item.get("content_sha256") if _valid_attachment_digest(item.get("content_sha256")) else None,
            "status": "RECOVERED" if body_available else "UNRESOLVED",
            "body_available": body_available,
            "conflict_reason": _attachment_label(conflict.get("reason")) if conflict else None,
            "view_url": (
                f"/api/v1/migration/source-history/attachments/{quote(source_id, safe='')}"
                if body_available
                else None
            ),
        }
        if binding:
            row["verification_key"] = binding
            if defer_files:
                row["status"] = "VERIFICATION_PENDING"
        if isinstance(job_id, str):
            by_job.setdefault(job_id, []).append(row)
        if body is not None:
            by_id[source_id] = (row, body)
    if metadata_only:
        # Directory results are candidates only. No body access or download URLs.
        return {key: tuple(value) for key, value in by_job.items()}, {}
    if requested_id is None:
        for parent in unidentified_parents:
            if parent in jobs_by_id and (requested_jobs is None or parent in requested_jobs):
                by_job.setdefault(parent, []).append(_held_attachment())
    for conflict in conflicts.values():
        source_id = str(conflict["attachment_id"])
        if review is not None:
            review.setdefault(hashlib.sha256(source_id.encode("utf-8", "surrogatepass")).hexdigest(), "ATTACHMENT_HELD")
        if requested_id is not None and source_id != requested_id:
            continue
        for parent in sorted(held_parents.get(source_id, ())):
            if parent in jobs_by_id and (requested_jobs is None or parent in requested_jobs):
                by_job.setdefault(parent, []).append(_held_attachment())
    return {key: tuple(value) for key, value in by_job.items()}, by_id


def verified_attachment_path(
    attachment_root: Path, item: Mapping[str, Any]
) -> Path | None:
    """Return a body only while its custody size and digest match exactly."""
    if item.get("status") != "RECOVERED":
        return None
    artifact = item.get("artifact")
    digest = item.get("content_sha256")
    size = item.get("size_bytes")
    if not isinstance(artifact, str) or not _valid_attachment_artifact(artifact):
        return None
    if not _valid_attachment_digest(digest):
        return None
    if type(size) is not int or size < 0:
        return None
    root = attachment_root.resolve()
    candidate = root / artifact
    if candidate.is_symlink():
        return None
    body = candidate.resolve()
    if body.parent != root or not body.is_file() or body.stat().st_size != size:
        return None
    return body if _file_sha256(body) == digest else None


def verified_source_attachment(
    root: Path,
    attachment_root: Path,
    *,
    attachment_id: str,
    expected_company_id: str,
    verification_key: str | None = None,
    expected_branch_id: str | None = None,
) -> tuple[dict[str, Any], Path] | None:
    """Recheck sealed source pages and the authorized generation even on a cached lookup."""
    pin, indexes = _directory_indexes(root, expected_company_id)
    manifest_bytes, manifest = read_history_manifest(root)
    if hashlib.sha256(manifest_bytes).hexdigest() != pin or (
        expected_branch_id is not None and manifest.get("branch_id") != expected_branch_id
    ):
        raise HcpCustomerSourceHistoryError("attachment_generation_mismatch")
    jobs_by_id = {
        key: value[0]
        for key, value in indexes["jobs_by_id"].items()
        if len(value) == 1 and len(indexes["customers"].get((value[0].get("customer") or {}).get("id"), ())) == 1
    }
    _, by_id = _validated_attachment_index(
        root,
        attachment_root,
        jobs_by_id,
        source_manifest=manifest,
        requested_id=attachment_id, verification_key=verification_key,
        expected_company_id=expected_company_id,
    )
    return by_id.get(attachment_id)


def _rows(root: Path, family: str, *, required: bool = True) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted((root / "raw" / family).glob("*.json")):
        value = json.loads(path.read_bytes())
        page = value.get(family)
        if not isinstance(page, list):
            raise HcpCustomerSourceHistoryError(f"invalid_{family}_page")
        for item in page:
            if isinstance(item, dict):
                rows.append(
                    {**item, "_parent_job_id": path.stem.removeprefix("job-")}
                    if family == "appointments" and path.stem.startswith("job-")
                    else item
                )
    if required and not rows:
        raise HcpCustomerSourceHistoryError(f"missing_{family}_evidence")
    return rows


@lru_cache(maxsize=2)
def _source_indexes(
    root_text: str,
    manifest_sha256: str,
    require_page_seal: bool,
    isolate_record_conflicts: bool = False,
) -> dict[str, dict[str, tuple[dict[str, Any], ...]]]:
    # The manifest digest is intentionally part of the cache key. Deployments mount
    # this evidence read-only; a newly sealed package receives a new digest.
    root = Path(root_text)
    _validate_source_page_integrity(root, require_seal=require_page_seal)
    incomplete: dict[str, set[str]] = {}
    jobs_by_id, details, held_jobs, affected, invalid_jobs = _job_records(
        root, isolate=isolate_record_conflicts, incomplete=incomplete,
    )
    conflicts: dict[str, dict[str, dict[str, Any]]] = {}
    customers_by_id = {
        str(row["id"]): row
        for row in _unique_source_rows(
            _customers_with_job_snapshots(root, details, conflicts), "customer"
        )
    }
    jobs_by_customer: dict[str, list[dict[str, Any]]] = {}
    for job in jobs_by_id.values():
        customer_id = (job.get("customer") or {}).get("id")
        if isinstance(customer_id, str):
            jobs_by_customer.setdefault(customer_id, []).append(job)
    estimates_by_customer: dict[str, list[dict[str, Any]]] = {}
    estimate_rows, held_estimates, estimate_owners = _estimate_records(
        root, isolate=isolate_record_conflicts,
    )
    for estimate in estimate_rows:
        customer_id = (estimate.get("customer") or {}).get("id")
        if isinstance(customer_id, str):
            estimates_by_customer.setdefault(customer_id, []).append(estimate)
    appointments_by_customer: dict[str, list[dict[str, Any]]] = {}
    # Verify even held parents against the package, but never assign their visits.
    appointment_rows, appointment_retrieval = _appointment_rows(
        root, jobs_by_id.keys() | held_jobs.keys(), isolate=isolate_record_conflicts,
    )
    visit_conflicts = {}
    disputed_visits: set[str] = set()
    if isolate_record_conflicts:
        appointment_rows, visit_conflicts, disputed_visits = _resolve_visits(
            appointment_rows, jobs_by_id, appointment_retrieval,
        )
    for appointment in appointment_rows:
        parent_job_id = appointment.get("_parent_job_id")
        parent_job = jobs_by_id.get(str(parent_job_id))
        customer_id = (
            (parent_job.get("customer") or {}).get("id") if parent_job else None
        )
        if isinstance(customer_id, str):
            appointments_by_customer.setdefault(customer_id, []).append(appointment)
    active_bytes, active_manifest = read_history_manifest(root)
    if hashlib.sha256(active_bytes).hexdigest() != manifest_sha256:
        raise HcpCustomerSourceHistoryError("history_generation_changed")
    (
        earlier_appointments_by_customer,
        held_earlier_appointments_by_customer,
    ) = _earlier_appointment_versions(
        root,
        active_manifest=active_manifest,
        active_manifest_sha256=manifest_sha256,
        jobs_by_id=jobs_by_id,
        current_appointments=appointment_rows,
        disputed_visits=disputed_visits,
        visit_conflicts=visit_conflicts if isolate_record_conflicts else None,
    )
    earlier_jobs_by_customer, held_earlier_jobs_by_customer = _earlier_job_versions(
        root,
        active_manifest=active_manifest,
        active_manifest_sha256=manifest_sha256,
        jobs_by_id=jobs_by_id,
        incomplete=incomplete, disputed_jobs=held_jobs,
        list_conflicts=invalid_jobs if isolate_record_conflicts else None,
    )
    held_prior_owners: set[str] = set()
    prior_estimates = _earlier_estimate_versions(
        root, active_manifest, estimate_rows, held_estimates,
        estimate_owners if isolate_record_conflicts else None, held_prior_owners,
    )
    held_attempts = _held_appointment_attempts(root, active_manifest)
    # A current acquisition can contain exact child rows whose Customer is not
    # present in its Customer collection.  Keep those identities accessible,
    # but never substitute an earlier Customer payload as current truth.  The
    # held row contains only the exact provider identity and reference domains.
    referenced_customer_domains: dict[str, set[str]] = {}
    for customer_id in jobs_by_customer:
        if customer_id not in customers_by_id:
            referenced_customer_domains.setdefault(customer_id, set()).add("job")
    for customer_id in estimates_by_customer:
        if customer_id not in customers_by_id:
            referenced_customer_domains.setdefault(customer_id, set()).add("estimate")
    for customer_id in prior_estimates:
        if customer_id not in customers_by_id:
            referenced_customer_domains.setdefault(customer_id, set()).add("earlier_estimate")
    for customer_id in held_earlier_appointments_by_customer:
        if customer_id not in customers_by_id:
            referenced_customer_domains.setdefault(customer_id, set()).add(
                "earlier_appointment_held"
            )
    for customer_id in held_earlier_jobs_by_customer:
        if customer_id not in customers_by_id:
            referenced_customer_domains.setdefault(customer_id, set()).add(
                "earlier_job_held"
            )
    for customer_id in set(held_attempts) | set(earlier_jobs_by_customer):
        if customer_id not in customers_by_id and customer_id not in referenced_customer_domains:
            referenced_customer_domains[customer_id] = {"earlier_job"}
    earlier_listed: set[str] = set()
    earlier_snapshots = _earlier_customer_snapshots(root, customers_by_id, conflicts, earlier_listed)
    for key in earlier_listed.difference(affected):
        referenced_customer_domains.setdefault(key, {"earlier customer listing"})
    for key in held_prior_owners.intersection(earlier_snapshots).difference(customers_by_id):
        referenced_customer_domains.setdefault(key, set()).add("earlier_estimate_held")
    for key in set(earlier_snapshots).intersection(customers_by_id):
        customers_by_id[key] = {**customers_by_id[key], "_earlier_snapshot": earlier_snapshots.pop(key)}
    # A withheld job cannot authorize a prior customer's profile. It can explain
    # membership in the sealed snapshot index without making that profile visible.
    if set(earlier_snapshots) - set(referenced_customer_domains) - set(affected):
        raise HcpCustomerSourceHistoryError(
            "earlier_customer_snapshot_membership_mismatch"
        )
    for customer_id, domains in referenced_customer_domains.items():
        customers_by_id[customer_id] = {
            "id": customer_id,
            "_history_disposition": "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE",
            "_history_reference_domains": sorted(domains),
            "_earlier_history_substituted": False,
            **(
                {"_earlier_snapshot": earlier_snapshots[customer_id]}
                if customer_id in earlier_snapshots
                else {}
            ),
        }
    invoices_by_customer: dict[str, list[dict[str, Any]]] = {}
    invoice_rows = _unique_source_rows(_rows(root, "invoices"), "invoice")
    _validate_invoice_child_provenance(invoice_rows, jobs_by_id)
    for invoice in invoice_rows:
        parent_job = jobs_by_id.get(str(invoice.get("job_id")))
        customer_id = (
            (parent_job.get("customer") or {}).get("id") if parent_job else None
        )
        if isinstance(customer_id, str):
            invoices_by_customer.setdefault(customer_id, []).append(invoice)
    directory, location_conflicts, location_counts = _resolve_listed_sites(customers_by_id)
    return {
        "location_conflicts": location_conflicts,
        "held_location_counts": location_counts,
        "earlier_estimate_versions": prior_estimates,
        "earlier_invoice_versions": _earlier_invoice_versions(root, active_manifest, jobs_by_id, invoice_rows),
        "held_appointment_attempts": held_attempts,
        "customers": {key: (value,) for key, value in directory.items() if key not in conflicts},
        "estimate_conflicts": held_estimates,
        "held_estimate_counts": {key: ({"count": len(ids)},) for key, ids in estimate_owners.items()},
        "visit_conflicts": visit_conflicts,
        "job_conflicts": {
            **invalid_jobs,
            **{hashlib.sha256(key.encode()).hexdigest(): rows for key, rows in held_jobs.items()},
        },
        "incomplete_job_counts": {key: ({"count": len(ids)},) for key, ids in incomplete.items()},
        "held_job_counts": {key: ({"count": len(ids)},) for key, ids in affected.items()},
        "customer_conflicts": {
            hashlib.sha256(key.encode()).hexdigest(): tuple({"digest": pin} for pin in sorted(pins))
            for key, pins in conflicts.items()
        },
        "jobs": {key: tuple(value) for key, value in jobs_by_customer.items()},
        "appointments": {
            key: tuple(value) for key, value in appointments_by_customer.items()
        },
        "earlier_appointment_versions": {
            key: tuple(value)
            for key, value in earlier_appointments_by_customer.items()
        },
        "held_earlier_appointment_versions": {
            key: tuple(value)
            for key, value in held_earlier_appointments_by_customer.items()
        },
        "earlier_job_versions": {
            key: tuple(value) for key, value in earlier_jobs_by_customer.items()
        },
        "held_earlier_job_versions": {
            key: tuple(value) for key, value in held_earlier_jobs_by_customer.items()
        },
        "appointment_retrieval": {
            key: (value,) for key, value in appointment_retrieval.items()
        },
        "estimates": {
            key: tuple(value) for key, value in estimates_by_customer.items()
        },
        "invoices": {key: tuple(value) for key, value in invoices_by_customer.items()},
        "jobs_by_id": {key: (value,) for key, value in jobs_by_id.items()},
    }


_PHONE_FIELDS = ("mobile_number", "home_number", "work_number", "phone")
_ADDRESS_FIELDS = ("street", "address", "street_line_2", "city", "state", "zip", "postal_code")


def _source_tags(record: Mapping[str, Any]) -> list[str]:
    labels = record.get("tags")
    if not isinstance(labels, list):
        return []
    return list(dict.fromkeys(
        label.strip() for label in labels if isinstance(label, str) and label.strip()
    ))


def _technicians(job: Mapping[str, Any]) -> list[str]:
    employees = job.get("assigned_employees")
    if not isinstance(employees, list):
        return []
    names = []
    for person in employees:
        if not isinstance(person, Mapping):
            continue
        name = " ".join(
            value.strip() for value in (person.get("first_name"), person.get("last_name"))
            if isinstance(value, str) and value.strip()
        )
        if name:
            names.append(name)
    return names


def _historical_contact(customer: Mapping[str, Any]) -> dict[str, str]:
    """Expose only directory fields, never the raw provider payload."""
    fields = (
        "display_name", "first_name", "last_name", "company_name", "company",
        "customer_number", "email", *_PHONE_FIELDS,
    )
    contact = {
        key: str(customer[key]).strip()
        for key in fields
        if isinstance(customer.get(key), str) and customer[key].strip()
    }
    # On provider-scoped HCP rows company_name identifies the service provider.
    # The customer's business is in company. Older flat exports lack company_id.
    if customer.get("company_id"):
        contact.pop("company_name", None)
    number = customer.get("customer_number")
    if isinstance(number, int) and not isinstance(number, bool):
        contact["customer_number"] = str(number)
    if "display_name" not in contact:
        name = " ".join(contact[key] for key in ("first_name", "last_name") if key in contact)
        contact["display_name"] = (
            contact.get("company") or name or contact.get("company_name") or "Name unavailable"
        )
    return contact


def _directory_text(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return " ".join(plain.replace(",", " ").split())


def _directory_names(contact: Mapping[str, str]) -> tuple[str, str]:
    first, last = contact.get("first_name", ""), contact.get("last_name", "")
    return f"{first} {last}", f"{last} {first}"


def _directory_address(address: Mapping[str, Any], *, include_unit: bool = True) -> str:
    def part(key: str) -> str:
        value = address.get(key)
        return str(value).strip() if type(value) in (str, int) else ""

    return ", ".join(filter(None, (
        part("street") or part("address"), part("street_line_2") if include_unit else "",
        part("city"), part("state"), part("zip") or part("postal_code"),
    )))


def _matches_directory_site(
    normalized: str, terms: set[str], label: str, address: Mapping[str, Any]
) -> bool:
    numbered = starts_with_address_number(normalized)

    def contains(text: str) -> bool:
        return " " + normalized in " " + text if numbered else normalized in text

    if contains(label):
        return True
    if terms:
        words = set(normalize_search_text(label).split())
        if terms.issubset(words) and not numbered:
            return True
        street = address.get("street") or address.get("address")
        street_words = set(normalize_search_text(street).split()) if isinstance(street, str) else set()
        last = normalize_search_text(normalized).split()[-1] if numbered else None
        for term in terms:
            options = address_term_options(term)
            if term in words and (term != last or len(options) == 1):
                continue
            if len(options) == 1 or street_words.isdisjoint(options):
                break
        else:
            return True
    # Street and city can repeat words. Keep both occurrences when skipping a unit.
    return bool(address.get("street_line_2")) and contains(_directory_text(
        _directory_address(address, include_unit=False)
    ))


def _phone_digits(value: str) -> str:
    digits = "".join(char for char in value if char.isdecimal())
    return digits[1:] if len(digits) == 11 and digits.startswith("1") else digits


def _matched_channels(record, phone_query, normalized):
    channels = [
        key for key in _PHONE_FIELDS
        if len(phone_query) >= 3 and phone_query in _phone_digits(record.get(key, ""))
    ]
    if (
        normalized
        and normalized in _directory_text(record.get("email", ""))
        and ("@" in normalized or normalized not in _directory_text(record.get("display_name", "")))
    ):
        channels.append("email")
    return channels


def _identity_matches(customer, contact, normalized, phone_query):
    earlier_snapshot = customer.get("_earlier_snapshot")
    prior_contact = earlier_snapshot["_contact"] if isinstance(earlier_snapshot, Mapping) else {}
    labels = [str(customer["id"])]
    for record in (contact, prior_contact):
        labels.extend(_directory_names(record))
        # A display fallback is not provider evidence of a customer's name.
        labels.extend(value for field, value in record.items()
                      if field != "display_name" or value != "Name unavailable")
    name_match = any(normalized in _directory_text(label) for label in labels)
    channels = _matched_channels(contact, phone_query, normalized)
    earlier_channels = _matched_channels(prior_contact, phone_query, normalized)
    return name_match, channels, earlier_channels


def _matches_customer_identity(customer, query: str) -> bool:
    normalized = _directory_text(query)
    phone = _phone_digits(query) if all(c.isdecimal() or c in " +().-" for c in query) else ""
    return bool(normalized) and any(_identity_matches(customer, _historical_contact(customer), normalized, phone))


def _customer_media(
    root: Path, attachment_root: Path | None, indexes, jobs,
    manifest: Mapping[str, Any], expected_company_id: str | None, *, allow_unavailable_media: bool, defer_files: bool,
):
    # Custody bodies can be removed or quarantined independently of the sealed
    # source package. Never reuse their prior availability from the source cache.
    indexed_jobs = {
        key: value[0]
        for key, value in indexes["jobs_by_id"].items()
        if value
    }
    # Only the interactive history read may continue without media. Source
    # integrity and customer scope have already been checked independently.
    media_unavailable = False
    try:
        live_attachments, _ = _validated_attachment_index(
            root,
            attachment_root,
            indexed_jobs,
            source_manifest=manifest,
            requested_jobs={str(job["id"]) for job in jobs},
            allow_unreadable_files=allow_unavailable_media, defer_files=defer_files,
            expected_company_id=expected_company_id,
        )
        if allow_unavailable_media:
            media_unavailable = attachment_root is None or not (
                attachment_root / "attachment-custody-manifest.json"
            ).is_file()
    except (OSError, ValueError, TypeError):
        if not allow_unavailable_media:
            raise
        live_attachments = {}
        media_unavailable = True

    return live_attachments, media_unavailable


def _job_number(job: Mapping[str, Any]) -> str | None:
    number = job.get("job_number")
    return (str(number).strip() or None) if type(number) in (int, str) else None


def _job_schedule(job: Mapping[str, Any]) -> Mapping[str, Any]:
    schedule = job.get("schedule")
    return schedule if isinstance(schedule, Mapping) else {}


def _job_zone(job: Mapping[str, Any]) -> ZoneInfo | None:
    name = _job_schedule(job).get("time_zone")
    if not isinstance(name, str) or not name.strip():
        return None
    try:
        return ZoneInfo(name.strip())
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def _service_time(value: object, zone: ZoneInfo | None) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        instant = datetime.fromisoformat(value)
        if zone is not None and instant.tzinfo is not None:
            return instant.astimezone(zone).isoformat()
        # Keep a date-only value or provider offset. Never assume server time.
        return value
    except (ValueError, OverflowError):
        return None


def _service_times(job: Mapping[str, Any], *, scheduling: bool) -> dict[str, str]:
    zone = _job_zone(job)
    work = job.get("work_timestamps")
    fields = {
        key: work.get(key) for key in ("on_my_way_at", "started_at", "completed_at")
    } if isinstance(work, Mapping) else {}
    if scheduling:
        schedule = _job_schedule(job)
        fields.update(
            scheduled_start=schedule.get("scheduled_start") or job.get("start_time"),
            scheduled_end=schedule.get("scheduled_end") or job.get("end_time"),
        )
    return {key: stamp for key, value in fields.items() if (stamp := _service_time(value, zone))}


def project_customer_source_history(
    root: Path,
    *,
    source_customer_id: str,
    attachment_root: Path | None = None,
    expected_company_id: str | None = None,
    allow_unavailable_media: bool = False,
    defer_files: bool = False,
    isolate_record_conflicts: bool = False,
) -> dict[str, object]:
    """Project exact provider-linked history without creating Accounting truth."""
    manifest_bytes, manifest = read_history_manifest(root)
    if manifest.get("contract") not in {
        "hcp-source-4-acquisition-package/v1",
        "hcp-current-provider-acquisition/v1",
    }:
        raise HcpCustomerSourceHistoryError("unsupported_source_package")
    _validate_manifest_scope(manifest, expected_company_id)
    if not (
        manifest.get("request_methods") == ["GET"]
        or manifest.get("policy") == "GET_ONLY"
    ):
        raise HcpCustomerSourceHistoryError("source_package_not_read_only")

    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    indexes = _source_indexes(
        str(root.resolve()),
        manifest_sha256,
        expected_company_id is not None,
        isolate_record_conflicts=isolate_record_conflicts,
    )
    customer_rows = indexes["customers"].get(source_customer_id, ())
    jobs = indexes["jobs"].get(source_customer_id, ())
    appointments = indexes["appointments"].get(source_customer_id, ())
    earlier_appointment_versions = indexes["earlier_appointment_versions"].get(
        source_customer_id, ()
    )
    held_earlier_appointment_versions = indexes[
        "held_earlier_appointment_versions"
    ].get(source_customer_id, ())
    earlier_job_versions = indexes["earlier_job_versions"].get(
        source_customer_id, ()
    )
    held_earlier_job_versions = indexes["held_earlier_job_versions"].get(
        source_customer_id, ()
    )
    appointment_retrieval = indexes["appointment_retrieval"]
    estimates = indexes["estimates"].get(source_customer_id, ())
    invoices = indexes["invoices"].get(source_customer_id, ())
    if len(customer_rows) != 1:
        raise HcpCustomerSourceHistoryError("exact_source_customer_unavailable")
    customer = customer_rows[0]
    raw_customer_note = customer.get("notes")
    source_cutoff = _source_cutoff(root, manifest)
    customer_note = (
        {
            "content": raw_customer_note,
            "source_customer_id": source_customer_id,
            "source_manifest_sha256": manifest_sha256,
            "source_cutoff": source_cutoff,
            "authority": "HCP_SOURCE_BACKED_CUSTOMER_NOTE",
        }
        if customer.get("_history_disposition")
        != "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE"
        and isinstance(raw_customer_note, str)
        and raw_customer_note.strip()
        else None
    )
    live_attachments, media_unavailable = _customer_media(
        root, attachment_root, indexes, jobs, manifest, expected_company_id,
        allow_unavailable_media=allow_unavailable_media, defer_files=defer_files,
    )

    location_items = [
        _site_snapshot(item) for item in _address_rows(customer) if _site_id(item)
    ]
    job_items = [
        {
            "source_id": job.get("id"),
            "source_customer_id": (job.get("customer") or {}).get("id"),
            "source_location_id": _site_id(job.get("address")),
            "number": _job_number(job),
            "service_times": _service_times(job, scheduling=True),
            "tags": _source_tags(job),
            "status": job.get("work_status") or job.get("status"),
            "created_at": job.get("created_at"),
            "updated_at": job.get("updated_at"),
            "deleted_at": job.get("deleted_at"),
            "canceled_at": job.get("canceled_at"),
            "scheduled_start": _job_schedule(job).get("scheduled_start")
            or job.get("start_time"),
            "scheduled_end": _job_schedule(job).get("scheduled_end")
            or job.get("end_time"),
            "service_date": _job_schedule(job).get("scheduled_start")
            or job.get("start_time"),
            "source_location": _site_snapshot(job.get("address")),
            "description": job.get("description"),
            "notes": [
                {
                    "source_id": note.get("id"),
                    "content": note.get("content"),
                }
                for note in job.get("notes") or []
                if isinstance(note, Mapping)
            ],
            "work_timestamps": job.get("work_timestamps") or {},
            "appointment_retrieval": (
                appointment_retrieval.get(str(job.get("id")), ({
                    "source_job_id": str(job.get("id")),
                    "disposition": "NOT_REQUESTED",
                    "http_status": None,
                    "request_timestamp": None,
                    "response_sha256": None,
                    "authority": "HCP_SOURCE_BACKED_APPOINTMENT_RETRIEVAL_EVIDENCE",
                },))[0]
            ),
            "original_estimate_id": job.get("original_estimate_id"),
            "original_estimate_ids": list(job.get("original_estimate_uuids") or []),
            "invoice_number": job.get("invoice_number"),
            "total_amount": job.get("total_amount"),
            "outstanding_balance": job.get("outstanding_balance"),
            "assigned_employee_source_ids": [
                str(item.get("id"))
                for item in (job["assigned_employees"] if isinstance(job.get("assigned_employees"), list) else [])
                if isinstance(item, Mapping) and item.get("id")
            ],
            "assigned_employee_names": _technicians(job),
            "attachments": list(live_attachments.get(str(job.get("id")), ())),
            "authority": "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY",
        }
        for job in sorted(jobs, key=lambda row: str(row.get("id")))
    ]
    zones = {job["id"]: _job_zone(job) for job in jobs}
    appointment_items = [
        {
            "source_id": item.get("id"),
            "service_start": _service_time(
                item.get("start_time") or item.get("start_date"), zones.get(item.get("_parent_job_id")),
            ),
            "service_end": _service_time(item.get("end_time"), zones.get(item.get("_parent_job_id"))),
            "source_job_id": item.get("_parent_job_id"),
            "scheduled_start": item.get("start_time") or item.get("start_date"),
            "scheduled_end": item.get("end_time"),
            "assigned_employee_source_ids": list(
                item.get("dispatched_employees_ids") or []
            ),
            "authority": "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY",
        }
        for item in sorted(appointments, key=lambda row: str(row.get("id")))
    ]

    held_estimates = indexes["held_estimate_counts"].get(source_customer_id)
    estimate_items = _project_estimates(estimates)
    invoice_items, payment_count, refund_count = _project_invoices(invoices)

    return {
        "contract": CONTRACT,
        **_held_service_notice(indexes, source_customer_id),
        **({"held_estimate_count": held_estimates[0]["count"]} if held_estimates else {}),
        **({"attachment_index_unavailable": True} if media_unavailable else {}),
        "authority": "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY",
        "accepted_as_acp_accounting": False,
        "mutation_authority": "none",
        "source_customer_id": source_customer_id,
        "historical_contact": (
            None if customer.get("_history_disposition") == "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE"
            else _historical_contact(customer)
        ),
        "customer_note": customer_note,
        "customer_tags": _source_tags(customer),
        "customer_evidence_disposition": customer.get(
            "_history_disposition", "EXACT_SOURCE_CUSTOMER_PAYLOAD"
        ),
        "customer_reference_domains": list(
            customer.get("_history_reference_domains") or []
        ),
        "earlier_history_substituted": bool(
            customer.get("_earlier_history_substituted", False)
        ),
        **(
            {
                "earlier_customer_snapshot": {
                    key: value for key, value in customer["_earlier_snapshot"].items() if key != "_contact"
                },
                "earlier_contact": customer["_earlier_snapshot"]["_contact"],
            }
            if isinstance(customer.get("_earlier_snapshot"), Mapping)
            else {}
        ),
        "source_manifest_sha256": manifest_sha256,
        "counts": {
            "locations": len(location_items),
            "jobs": len(job_items),
            "appointments": len(appointment_items),
            "earlier_appointment_versions": len(earlier_appointment_versions),
            "held_earlier_appointment_versions": len(
                held_earlier_appointment_versions
            ),
            "earlier_job_versions": len(earlier_job_versions),
            "held_earlier_job_versions": len(held_earlier_job_versions),
            "estimates": len(estimate_items),
            "invoices": len(invoice_items),
            "payments": payment_count,
            "refunds": refund_count,
        },
        "locations": location_items,
        "jobs": job_items,
        "appointments": appointment_items,
        "held_appointment_attempts": list(indexes["held_appointment_attempts"].get(source_customer_id, ())),
        "earlier_appointment_versions": [
            {**visit, **_earlier_visit_times(visit, earlier_job_versions, zones.get(visit["source_job_id"]))}
            for visit in earlier_appointment_versions
        ],
        "held_earlier_appointment_versions": list(
            held_earlier_appointment_versions
        ),
        "earlier_job_versions": [
            {k: v for k, v in version.items() if k not in ("address_changed", "number_changed")}
            for version in earlier_job_versions
        ],
        "held_earlier_job_versions": list(held_earlier_job_versions),
        "estimates": estimate_items,
        "invoices": invoice_items,
        "earlier_estimate_versions": list(indexes["earlier_estimate_versions"].get(source_customer_id, ())),
        "earlier_invoice_versions": list(indexes["earlier_invoice_versions"].get(source_customer_id, ())),
    }


def _directory_indexes(root: Path, expected_company_id: str | None) -> tuple[
    str, dict[str, dict[str, tuple[dict[str, Any], ...]]]
]:
    manifest_bytes, manifest = read_history_manifest(root)
    _validate_manifest_scope(manifest, expected_company_id)
    if not (
        manifest.get("request_methods") == ["GET"]
        or manifest.get("policy") == "GET_ONLY"
    ):
        raise HcpCustomerSourceHistoryError("source_package_not_read_only")

    if expected_company_id is not None:
        _validate_source_page_integrity(root, require_seal=True)

    indexes = _source_indexes(
        str(root.resolve()),
        hashlib.sha256(manifest_bytes).hexdigest(),
        expected_company_id is not None,
        isolate_record_conflicts=True,
    )
    return hashlib.sha256(manifest_bytes).hexdigest(), indexes


def _held_service_notice(indexes, customer_id: str) -> dict[str, int]:
    partial = indexes.get("incomplete_job_counts", {}).get(customer_id)
    rows = indexes["held_job_counts"].get(customer_id)
    sites = indexes["held_location_counts"].get(customer_id)
    return {
        **({"incomplete_job_count": partial[0]["count"]} if partial else {}),
        **({"held_job_count": rows[0]["count"]} if rows else {}),
        **({"held_location_count": sites[0]["count"]} if sites else {}),
    }


def _missing_profile_notice(customer: Mapping[str, Any]) -> dict[str, str]:
    if customer.get("_history_disposition") == "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE":
        return {"customer_evidence_disposition": "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE"}
    return {}


def _earlier_visit_times(visit, revisions, current_zone: ZoneInfo | None) -> dict[str, str | None]:
    """Use the earlier job schedule when it replaced the current time zone."""
    zone = current_zone
    for job in revisions:
        if job.get("source_id") != visit["source_job_id"]:
            continue
        # If the two snapshots cannot be paired, retain the provider offset.
        same_snapshot = all(
            job.get(key) and job[key] == visit.get(key)
            for key in ("source_customer_id", "source_cutoff", "original_source_manifest_sha256",
                        "active_source_manifest_sha256")
        )
        zone = _job_zone(job) if same_snapshot else None
        break
    return {
        "service_start": _service_time(visit.get("scheduled_start"), zone),
        "service_end": _service_time(visit.get("scheduled_end"), zone),
    }


def _earlier_service_visits(indexes, owner: str, pin: str) -> dict[str, list[dict[str, Any]]]:
    """Scheduling-only projection of verified visit revisions, separate from current appointments."""
    result: dict[str, list[dict[str, Any]]] = {}
    for visit in indexes.get("earlier_appointment_versions", {}).get(owner, ()):
        key = visit.get("source_job_id")
        jobs = indexes["jobs_by_id"].get(key, ())
        cutoff = _service_time(visit.get("source_cutoff"), None)
        kind = visit.get("version_disposition")
        if (
            not cutoff or visit.get("source_customer_id") != owner
            or not isinstance(visit.get("source_id"), str) or not visit["source_id"].strip()
            or visit.get("active_source_manifest_sha256") != pin
            or kind not in ("EARLIER_CHANGED_VERSION", "EARLIER_PRIOR_ONLY")
            or len(jobs) != 1 or (jobs[0].get("customer") or {}).get("id") != owner
        ):
            continue
        times = _earlier_visit_times(visit, indexes.get("earlier_job_versions", {}).get(owner, ()), _job_zone(jobs[0]))
        result.setdefault(key, []).append({
            "source_id": visit["source_id"], "cutoff": cutoff,
            "prior_only": kind == "EARLIER_PRIOR_ONLY",
            "start": times["service_start"], "end": times["service_end"],
        })
    return result


def _service_revisions(indexes, owner: str, pin: str, scheduling: bool) -> dict[str, dict[str, Any]]:
    """Only pair a revision with an unambiguous current job under the same customer."""
    revisions = {}
    for prior in indexes.get("earlier_job_versions", {}).get(owner, ()):
        key = prior.get("source_id")
        cutoff = _service_time(prior.get("source_cutoff"), None)
        if (
            not key or not cutoff or prior.get("source_customer_id") != owner
            or prior.get("active_source_manifest_sha256") != pin
            or prior.get("version_disposition") != "EARLIER_CHANGED_VERSION"
            or len(indexes["jobs_by_id"].get(key, ())) != 1
        ):
            continue
        notes = prior.get("notes")
        revisions[key] = {
            "cutoff": cutoff,
            "description": prior.get("description") if isinstance(prior.get("description"), str) else None,
            "status": prior.get("status") if isinstance(prior.get("status"), str) else None,
            "notes": [
                note["content"] for note in (notes if isinstance(notes, list) else [])
                if isinstance(note, Mapping) and isinstance(note.get("content"), str) and note["content"].strip()
            ],
            "service_times": _service_times(prior, scheduling=scheduling),
            **({"address": _service_site(prior["source_location"])} if "source_location" in prior else {}),
            **({"number": prior["number"]} if "number" in prior else {}),
            "address_changed": bool(prior.get("address_changed")),
            "number_changed": bool(prior.get("number_changed")),
        }
    return revisions


def _listed_saved_site(indexes, customer, source_customer_id: str, selected_site: str) -> bool:
    """Reject disputed IDs. An unlisted site still needs an exact service snapshot."""
    if (not selected_site or selected_site.strip() != selected_site
            or hashlib.sha256(selected_site.encode()).hexdigest() in indexes.get("location_conflicts", {})):
        raise HcpCustomerSourceHistoryError("saved_location_source_mismatch")
    listed = any(_site_id(item) == selected_site for item in _address_rows(customer))
    if not listed and any(
        _site_id(item) == selected_site
        for owner, profiles in indexes["customers"].items() if owner != source_customer_id
        for profile in profiles for item in _address_rows(profile)
    ):
        raise HcpCustomerSourceHistoryError("saved_location_owner_mismatch")
    return listed


def project_service_history(
    root: Path, *, source_customer_id: str, expected_company_id: str,
    expected_branch_id: str, attachment_root: Path | None, scheduling: bool,
    defer_files: bool = False, selected_job: tuple[str, str] | None = None,
    selected_site: str | None = None, missing_location_id: bool = False,
) -> dict[str, Any]:
    """Allowlist operational fields from sealed jobs without projecting other domains."""
    pin, indexes = _directory_indexes(root, expected_company_id)
    raw, manifest = read_history_manifest(root)
    if not expected_branch_id or not expected_company_id or not source_customer_id or (
        hashlib.sha256(raw).hexdigest() != pin or manifest.get("branch_id") != expected_branch_id
    ):
        raise HcpCustomerSourceHistoryError("service_history_scope_mismatch")
    customers = indexes["customers"].get(source_customer_id, ())
    if len(customers) != 1:
        raise HcpCustomerSourceHistoryError("exact_source_customer_unavailable")
    customer = customers[0]
    jobs = [
        job for job in indexes["jobs"].get(source_customer_id, ())
        if isinstance(job.get("customer"), Mapping)
        and job["customer"].get("id") == source_customer_id
        and isinstance(job.get("id"), str) and job["id"]
    ]
    if selected_job:
        key, site = selected_job
        jobs = [job for job in jobs if job["id"] == key]
        if len(jobs) != 1 or _site_id(jobs[0].get("address")) != site:
            raise HcpCustomerSourceHistoryError("saved_job_source_mismatch")
    revisions = _service_revisions(indexes, source_customer_id, pin, scheduling)
    rows = []
    scoped = selected_job is not None or selected_site is not None
    if missing_location_id and selected_site is None:
        raise HcpCustomerSourceHistoryError("saved_location_source_mismatch")
    site_filter = None if missing_location_id else selected_site
    unlinked_count = 0
    if selected_site is not None:
        if selected_job is not None:
            raise HcpCustomerSourceHistoryError("saved_location_source_mismatch")
        listed = _listed_saved_site(indexes, customer, source_customer_id, selected_site)
        current = []
        for job in jobs:
            key = job["id"]
            prior = revisions.get(key)
            site_id = _site_id(job.get("address"))
            # An absent revision address field cannot prove a past property.
            moved = prior and prior["address_changed"] and "address" in prior
            previous_id = (prior["address"] or {}).get("source_id") if moved else site_id
            if selected_site in (site_id, previous_id):
                listed = True
            if site_id is None or previous_id is None:
                unlinked_count += 1
            if site_id == site_filter:
                current.append(job)
            elif moved and previous_id == site_filter:
                # The current job belongs elsewhere. Only its previous snapshot
                # and visits proven at the same cutoff belong to this property.
                rows.append({
                    "source_id": key, "earlier": prior, "address": None, "earlier_only": True,
                    "number": prior.get("number") if prior.get("number_changed") else _job_number(job),
                    "notes": [], "attachments": [],
                })
        jobs = current
        if not listed:
            raise HcpCustomerSourceHistoryError("saved_location_source_mismatch")
    media, unavailable = _customer_media(
        root, attachment_root, indexes, jobs, manifest, expected_company_id,
        allow_unavailable_media=True, defer_files=defer_files,
    )

    def label(value: object) -> str | None:
        if isinstance(value, str) and value.strip():
            return value.strip()
        return str(value) if type(value) is int else None

    appointments: dict[str, list[dict[str, str | None]]] = {}
    failed_lookups = {}
    if scheduling:
        # Failed earlier requests belong to the earlier owner. Never attach a
        # transferred job's lookup to its new customer or expose raw evidence.
        failed_lookups = {
            item["source_job_id"]: {
                "cutoff": item["source_cutoff"],
                "retry_failed": item["retry_response_sha256"] is not None,
            }
            for item in indexes.get("held_appointment_attempts", {}).get(source_customer_id, ())
            if item["source_customer_id"] == source_customer_id
        }
        held_visits = {
            item["source_job_id"]
            for item in indexes.get("held_earlier_appointment_versions", {}).get(source_customer_id, ())
            if item["disposition"] == "HELD_INVALID_EVIDENCE"
        }
        prior_visits = _earlier_service_visits(indexes, source_customer_id, pin)
        for visit in indexes["appointments"].get(source_customer_id, ()):
            parent = visit.get("_parent_job_id")
            if isinstance(parent, str) and label(visit.get("id")):
                appointments.setdefault(parent, []).append({
                    "source_id": label(visit["id"]),
                    "start": label(visit.get("start_time")) or label(visit.get("start_date")),
                    "end": label(visit.get("end_time")),
                })
        for previous_row in rows:
            key = previous_row["source_id"]
            cutoff = previous_row["earlier"]["cutoff"]
            previous_row["earlier_appointments"] = [
                visit for visit in prior_visits.get(key, ()) if visit["cutoff"] == cutoff
            ]
            if key in failed_lookups and failed_lookups[key]["cutoff"] == cutoff:
                previous_row["earlier_lookup_failure"] = failed_lookups[key]

    def attachment(item: Mapping[str, Any]) -> dict[str, Any]:
        # Do not forward nested provider fields or free-form custody reasons.
        if item["source_id"] is None:
            return _held_attachment()
        result = {
            "source_id": item["source_id"], "file_name": item["file_name"],
            "file_type": item["file_type"],
            "size_bytes": item["size_bytes"] if type(item["size_bytes"]) is int else None,
            "content_sha256": item["content_sha256"] if _valid_attachment_digest(item["content_sha256"]) else None,
            "body_available": item["body_available"], "view_url": item["view_url"],
            "status": "RECOVERED" if item["body_available"] else "UNRESOLVED",
            "conflict_reason": None if item["body_available"] else "File unavailable",
        }
        if defer_files and item.get("verification_key"):
            result.update(status="VERIFICATION_PENDING", verification_key=item["verification_key"], conflict_reason=None)
        return result

    for job in jobs:
        key = job["id"]
        notes = job.get("notes")
        row = {
            "source_id": key,
            **({"earlier": revisions[key]} if key in revisions else {}),
            "number": _job_number(job),
            "service_times": _service_times(job, scheduling=scheduling),
            "tags": _source_tags(job),
            "status": label(job.get("work_status")) or label(job.get("status")),
            "created_at": label(job.get("created_at")),
            "description": label(job.get("description")),
            "address": _service_address(job.get("address")),
            "notes": [
                note["content"] for note in (notes if isinstance(notes, list) else [])
                if isinstance(note, Mapping) and isinstance(note.get("content"), str)
                and note["content"].strip()
            ],
            "attachments": [attachment(item) for item in media.get(key, ())],
            "deleted_at": label(job.get("deleted_at")),
            "canceled_at": label(job.get("canceled_at")),
        }
        if scheduling:
            schedule = _job_schedule(job)
            zone = _job_zone(job)
            for visit in appointments.get(key, []):
                visit["service_start"] = _service_time(visit["start"], zone)
                visit["service_end"] = _service_time(visit["end"], zone)
            if key in failed_lookups:
                row["earlier_lookup_failure"] = failed_lookups.pop(key)
            if key in held_visits:
                row["incomplete_earlier_visits"] = True
            if key in prior_visits:
                row["earlier_appointments"] = prior_visits[key]
            retrieval = indexes["appointment_retrieval"].get(key, ())
            row.update(
                scheduled_start=label(schedule.get("scheduled_start")) or label(job.get("start_time")),
                scheduled_end=label(schedule.get("scheduled_end")) or label(job.get("end_time")),
                appointments=appointments.get(key, []),
                assigned_employee_names=_technicians(job),
                appointment_evidence=label(retrieval[0].get("disposition")) if retrieval else None,
            )
        if scoped and key in revisions and revisions[key]["address_changed"]:
            previous = revisions[key].get("address") or {}
            if "address" not in revisions[key] or previous.get("source_id") != (
                selected_job[1] if selected_job else site_filter
            ):
                for field in ("earlier", "earlier_lookup_failure", "earlier_appointments", "incomplete_earlier_visits"):
                    row.pop(field, None)
        rows.append(row)
    locations = [] if scoped else customer.get("addresses")
    return {
        "contract": "hcp-service-history/v1", "mutation_authority": "none",
        **_missing_profile_notice(customer),
        **({"missing_location_id": missing_location_id, "unlinked_job_count": unlinked_count}
           if selected_site is not None else {}),
        **({} if scoped else _held_service_notice(indexes, source_customer_id)),
        **({"unlinked_earlier_lookup_count": len(failed_lookups)} if failed_lookups and not scoped else {}),
        "branch_id": expected_branch_id, "source_customer_id": source_customer_id,
        "source_manifest_sha256": pin, "attachment_index_unavailable": unavailable,
        "customer_tags": _source_tags(customer),
        "locations": [_service_address(item) for item in (locations if isinstance(locations, list) else [])
                      if isinstance(item, Mapping)],
        "jobs": rows,
    }


def search_historical_customer_notes(
    root: Path, *, term: str, page: int, expected_company_id: str, expected_branch_id: str,
    selected: str | None = None, expected_pin: str | None = None, customer_query: str = "",
) -> dict[str, Any]:
    """Only reveal a selected note from the same sealed search result."""
    needle = _directory_text(term)
    if (
        (not needle and (term.strip() or not _directory_text(customer_query)))
        or len(customer_query) > 300 or len(term) > 200 or not 1 <= page <= 100000
    ):
        raise HcpCustomerSourceHistoryError("invalid_note_search")
    pin, indexes = _directory_indexes(root, expected_company_id)
    raw, manifest = read_history_manifest(root)
    if not expected_company_id or not expected_branch_id or (
        hashlib.sha256(raw).hexdigest() != pin or manifest.get("branch_id") != expected_branch_id
        or (selected is not None and expected_pin != pin)
    ):
        raise HcpCustomerSourceHistoryError("note_search_scope_mismatch")
    items = []
    skip = (page - 1) * 20
    for key in sorted(indexes["customers"]):
        rows = indexes["customers"][key]
        if len(rows) != 1 or rows[0].get("id") != key:
            continue
        customer = rows[0]
        if customer.get("_history_disposition") == "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE":
            continue
        note = customer.get("notes")
        if not isinstance(note, str) or not note.strip() or needle not in _directory_text(note):
            continue
        if customer_query and not _matches_customer_identity(customer, customer_query):
            continue
        if skip:
            skip -= 1
            continue
        items.append({
            "id": key, "customer_id": key,
            "display_name": _historical_contact(customer)["display_name"],
            **({"content": note} if selected == key else {}),
        })
        if len(items) == 21:
            break
    matches = items[:20]
    if selected is not None:
        matches = [row for row in matches if row["id"] == selected]
        if len(matches) != 1:
            raise HcpCustomerSourceHistoryError("selected_note_unavailable")
    return {
        "source_manifest_sha256": pin, "branch_id": expected_branch_id,
        "items": matches, "has_more": selected is None and len(items) > 20,
    }


def _estimate_service_options(estimate: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Operational fields only. Omit unrelated provider fields and amounts."""
    options = estimate.get("options")
    if not isinstance(options, list):
        return []
    return [
        {
            **{key: option[key] for key in ("id", "name", "status", "approval_status")
               if isinstance(option.get(key), str) and option[key].strip()},
            "notes": [
                note["content"] for note in option.get("notes") or []
                if isinstance(note, Mapping) and isinstance(note.get("content"), str)
                and note["content"].strip()
            ],
        }
        for option in options if isinstance(option, Mapping)
    ]


def _operational_estimate(row: Mapping[str, Any]) -> dict[str, Any]:
    """Limit the customer estimate workspace to service information."""
    def label(value):
        return (str(value).strip() or None) if type(value) in (str, int) else None

    site = row.get("source_location") or {}
    return {
        "id": row["source_id"],
        "customer_id": row["source_customer_id"],
        "number": label(row.get("number")),
        "status": label(row.get("status")),
        "created_at": label(row.get("created_at")),
        "updated_at": label(row.get("updated_at")),
        "location_id": row.get("source_location_id"),
        "address": ", ".join(filter(None, (
            site.get("address"), site.get("address_line_2"), site.get("city"),
            site.get("state"), site.get("postal_code"),
        ))) or None,
        "options": _estimate_service_options({
            "options": [{**option, "id": option.get("source_id")} for option in row["options"]]
        }),
    }


def _earlier_estimates_for_owner(indexes, owner: str, current_ids: set[str]):
    """Only compare snapshots with an exact, unchanged source parent."""
    verified = {}
    withheld = 0
    for version in indexes.get("earlier_estimate_versions", {}).get(owner, ()):
        prior = version.get("estimate")
        key = version["source_id"]
        if (
            version["disposition"] != "EARLIER_CHANGED_VERSION"
            or version["source_customer_id"] != owner or key not in current_ids
            or not prior or prior["source_customer_id"] != owner or prior["source_id"] != key
        ):
            withheld += 1
            continue
        verified[key] = (prior, version["source_cutoff"])
    return verified, withheld


def project_estimate_history(
    root: Path, *, source_customer_id: str, expected_company_id: str,
    expected_branch_id: str, expected_pin: str | None = None, location_id: str | None = None,
    saved_location: bool = False, missing_location_id: bool = False,
) -> dict[str, Any]:
    pin, indexes = _directory_indexes(root, expected_company_id)
    raw, manifest = read_history_manifest(root)
    if not expected_company_id or not expected_branch_id or not source_customer_id or (
        hashlib.sha256(raw).hexdigest() != pin or manifest.get("branch_id") != expected_branch_id
        or (expected_pin is not None and expected_pin != pin)
    ):
        raise HcpCustomerSourceHistoryError("estimate_history_scope_mismatch")
    customers = indexes["customers"].get(source_customer_id, ())
    if len(customers) != 1 or customers[0]["id"] != source_customer_id:
        raise HcpCustomerSourceHistoryError("exact_source_customer_unavailable")
    if saved_location or missing_location_id:
        if not location_id:
            raise HcpCustomerSourceHistoryError("saved_location_source_mismatch")
        listed = _listed_saved_site(indexes, customers[0], source_customer_id, location_id)
    held = indexes["held_estimate_counts"].get(source_customer_id)
    withheld = held[0]["count"] if held else 0
    items = {}
    for row in _project_estimates(indexes["estimates"].get(source_customer_id, ())):
        if row["source_customer_id"] != source_customer_id:
            withheld += 1
            continue
        items[row["source_id"]] = _operational_estimate(row)
    earlier, unavailable = _earlier_estimates_for_owner(indexes, source_customer_id, set(items))
    withheld += unavailable
    for key, (prior, cutoff) in earlier.items():
        items[key]["earlier"] = {**_operational_estimate(prior), "cutoff": cutoff}
    if location_id is not None:
        # Pair by verified owner and estimate before filtering. A revision may
        # be the only version for this property, even at an identical address.
        target = None if missing_location_id else location_id
        selected = {}
        referenced = False
        unlinked = 0
        for key, row in items.items():
            previous = row.pop("earlier", None)
            if row["location_id"] == location_id or (previous and previous["location_id"] == location_id):
                referenced = True
            if row["location_id"] is None or (previous and previous["location_id"] is None):
                unlinked += 1
            if row["location_id"] == target:
                if previous and previous["location_id"] == target:
                    row["earlier"] = previous
                selected[key] = row
            elif previous and previous["location_id"] == target:
                previous["earlier_cutoff"] = previous.pop("cutoff")
                selected[key] = previous
        if (saved_location or missing_location_id) and not listed and not referenced:
            raise HcpCustomerSourceHistoryError("saved_location_source_mismatch")
        items = selected
    return {
        "contract": "hcp-customer-estimates/v1", "mutation_authority": "none",
        **({"location_id": location_id, "missing_location_id": missing_location_id,
            "unlinked_estimate_count": unlinked} if location_id is not None else {}),
        "source_manifest_sha256": pin, "branch_id": expected_branch_id,
        "source_customer_id": source_customer_id, **_missing_profile_notice(customers[0]),
        "items": list(items.values()), "withheld": withheld,
    }


def _matches_source_location(address: Any, location_id: str | None, missing: bool) -> bool:
    actual = _site_id(address)
    return (location_id is None or actual == location_id) and (not missing or actual is None)


def search_historical_estimates(
    root: Path, *, term: str, page: int, expected_company_id: str, expected_branch_id: str,
    location_id: str | None = None, missing_location_id: bool = False,
    customer_query: str = "", location_query: str = "", selected: str | None = None,
    selected_customer: str | None = None, expected_pin: str | None = None,
    earlier_only: bool = False, expected_cutoff: str | None = None,
) -> dict[str, Any]:
    """Re-run the same scoped page before disclosing the selected option notes."""
    needle = _directory_text(term).removeprefix("#").strip()
    site = _directory_text(location_query)
    if (
        not (needle or site or _directory_text(customer_query) or location_id or missing_location_id)
        or not 1 <= page <= 100000 or len(term) > 200
        or len(location_query) > 300 or len(customer_query) > 300
        or (selected is None and (selected_customer is not None or expected_pin is not None or expected_cutoff is not None))
        or (selected is not None and not (selected and selected_customer and expected_pin))
    ):
        raise HcpCustomerSourceHistoryError("invalid_estimate_search")
    pin, indexes = _directory_indexes(root, expected_company_id)
    raw, manifest = read_history_manifest(root)
    if not expected_company_id or not expected_branch_id or (
        hashlib.sha256(raw).hexdigest() != pin or manifest.get("branch_id") != expected_branch_id
        or (expected_pin is not None and expected_pin != pin)
    ):
        raise HcpCustomerSourceHistoryError("estimate_history_scope_mismatch")
    terms = needle.split()
    site_terms = set(address_search_terms(location_query))
    matches = []
    for owner, rows in indexes["estimates"].items():
        customers = indexes["customers"].get(owner, ())
        if len(customers) != 1 or customers[0]["id"] != owner:
            continue
        customer = customers[0]
        if customer_query and not _matches_customer_identity(customer, customer_query):
            continue
        current_ids = {row["id"] for row in rows if (row.get("customer") or {}).get("id") == owner}
        earlier, _ = _earlier_estimates_for_owner(indexes, owner, current_ids)
        for estimate in rows:
            if (estimate.get("customer") or {}).get("id") != owner:
                continue
            key = estimate["id"]
            versions = []
            if not earlier_only:
                versions.append((estimate, None))
            if key in earlier:
                versions.append(earlier[key])
            # Evaluate the address and every term against one version. Prefer an
            # exact number over a text match, then the current record on ties.
            best = None
            for version, cutoff in versions:
                if cutoff is None:
                    address = version.get("address") or {}
                    number = version.get("estimate_number")
                    status = version.get("work_status")
                    options = _estimate_service_options(version)
                else:
                    stored = version.get("source_location") or {}
                    address = {**stored, "id": version.get("source_location_id"),
                               "street_line_2": stored.get("address_line_2")}
                    number = version.get("number")
                    status = version.get("status")
                    options = _operational_estimate(version)["options"]
                if not _matches_source_location(address, location_id, missing_location_id):
                    continue
                label = _directory_address(address)
                if site and (not label or not _matches_directory_site(site, site_terms, _directory_text(label), address)):
                    continue
                number = str(number).strip() if type(number) in (str, int) else ""
                created = version.get("created_at")
                summary = {
                    "id": key, "customer_id": owner, "estimate_number": number or None,
                    "service_address": label or None,
                    "status": status if isinstance(status, str) else None,
                    "created_at": created if isinstance(created, str) else None,
                    "source_location_id": _site_id(address),
                    **({"earlier_cutoff": cutoff} if cutoff is not None else {}),
                }
                exact = bool(needle) and needle in (_directory_text(key), _directory_text(number))
                if terms and not exact:
                    fields = list(summary.values())
                    for option in options:
                        fields.extend(option.get(k) for k in ("id", "name", "status", "approval_status"))
                        fields.extend(option["notes"])
                    text = _directory_text(" ".join(value for value in fields if value))
                    if not all(word in text for word in terms):
                        continue
                if best is None or exact:
                    best = (not exact, key, summary, customer, options)
                if exact:
                    break
            if best is not None:
                matches.append(best)
    matches.sort(key=lambda hit: (hit[0], hit[1]))
    start = (page - 1) * 20
    items = []
    for _, key, summary, customer, options in matches[start:start + 20]:
        if selected is not None and (
            key != selected or summary["customer_id"] != selected_customer
            or summary.get("earlier_cutoff") != expected_cutoff
        ):
            continue
        items.append({
            **summary, **_missing_profile_notice(customer),
            "display_name": _historical_contact(customer)["display_name"],
            **({"options": options} if selected is not None else {}),
        })
    if selected is not None and len(items) != 1:
        raise HcpCustomerSourceHistoryError("selected_estimate_unavailable")
    return {
        "source_manifest_sha256": pin, "branch_id": expected_branch_id,
        "items": items, "has_more": selected is None and len(matches) > start + 20,
    }


def search_historical_jobs(
    root: Path, *, scheduling: bool = False, term: str, page: int, expected_company_id: str, expected_branch_id: str,
    location_id: str | None = None, missing_location_id: bool = False,
    customer_query: str = "", location_query: str = "",
) -> dict[str, Any]:
    """Locate a service record without reading attachments or disclosing note bodies."""
    needle = _directory_text(term)
    site_term = _directory_text(location_query)
    site_terms = set(address_search_terms(location_query))
    scoped = bool(location_id or missing_location_id)
    if (
        (not needle and (term.strip() or not (_directory_text(customer_query) or site_term or scoped)))
        or (location_query.strip() and not site_term) or len(location_query) > 300
        or len(customer_query) > 300 or len(term) > 200 or not 1 <= page <= 100000
    ):
        raise HcpCustomerSourceHistoryError("invalid_service_search")
    pin, indexes = _directory_indexes(root, expected_company_id)
    raw, manifest = read_history_manifest(root)
    if not expected_company_id or not expected_branch_id or (
        hashlib.sha256(raw).hexdigest() != pin or manifest.get("branch_id") != expected_branch_id
    ):
        raise HcpCustomerSourceHistoryError("service_history_scope_mismatch")
    visits: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    if scheduling:
        for owner, appointments in indexes["appointments"].items():
            for visit in appointments:
                parent_id = visit.get("_parent_job_id")
                if isinstance(parent_id, str):
                    visits.setdefault((owner, parent_id), []).append(visit)
    terms = needle.split()
    prior_visits: dict[str, dict[str, list[dict[str, Any]]]] = {}
    revisions: dict[str, dict[str, dict[str, Any]]] = {}
    customer_matches: dict[str, bool] = {}
    items = []
    skip = (page - 1) * 20

    def matches_site(address, label):
        return _matches_source_location(address, location_id, missing_location_id) and (
            not site_term or (label and _matches_directory_site(site_term, site_terms, _directory_text(label), address))
        )

    for key in sorted(indexes["jobs_by_id"]):
        versions = indexes["jobs_by_id"][key]
        if len(versions) != 1:
            continue
        job = versions[0]
        parent = job.get("customer")
        if not isinstance(parent, Mapping) or not isinstance(parent.get("id"), str):
            continue
        customer_id = parent["id"]
        customers = indexes["customers"].get(customer_id, ())
        if len(customers) != 1:
            continue
        if customer_query:
            if customer_id not in customer_matches:
                customer_matches[customer_id] = _matches_customer_identity(customers[0], customer_query)
            if not customer_matches[customer_id]:
                continue
        number = _job_number(job)
        address = job.get("address")
        site_id = _site_id(address)
        site = _directory_address(address) if isinstance(address, Mapping) else ""
        current_site = matches_site(address, site)
        if not current_site and not indexes.get("earlier_job_versions", {}).get(customer_id):
            continue
        times = _service_times(job, scheduling=scheduling)
        values = [key, number, job.get("description"), site, job.get("work_status") or job.get("status")]
        values.extend(value[:10] for value in times.values())
        tags = _source_tags(job)
        technicians = _technicians(job) if scheduling else []
        values.extend(tags)
        values.extend(technicians)
        notes = job.get("notes")
        if isinstance(notes, list):
            values.extend(note.get("content") for note in notes if isinstance(note, Mapping))
        searchable = _directory_text(" ".join(value for value in values if isinstance(value, str)))
        missing = [word for word in terms if word not in searchable]
        if missing:
            # A job date cannot stand in for the date of a named appointment.
            visit_terms = [word for word in terms if word in missing or re.fullmatch(r"\d{4}-\d{2}-\d{2}", word)]
            for visit in visits.get((customer_id, key), []):
                visit_fields = [visit.get("id")]
                for stamp in (visit.get("start_time") or visit.get("start_date"), visit.get("end_time")):
                    local = _service_time(stamp, _job_zone(job))
                    if local:
                        visit_fields.append(local[:10])
                visit_text = _directory_text(" ".join(v for v in visit_fields if isinstance(v, str)))
                if all(word in visit_text for word in visit_terms):
                    missing = []
                    break
        earlier_cutoff = None
        earlier_visit_id = None
        if missing or not current_site:
            if customer_id not in revisions:
                revisions[customer_id] = _service_revisions(indexes, customer_id, pin, scheduling)
                if scheduling:
                    prior_visits[customer_id] = _earlier_service_visits(indexes, customer_id, pin)
            prior = revisions[customer_id].get(key)
            if prior and prior["address_changed"]:
                if "address" not in prior and (site_term or scoped):
                    continue
                old = prior.get("address") or {}
                address = {**old, "id": old.get("source_id"), "street_line_2": old.get("unit")}
                site_id = _site_id(address)
                site = _directory_address(address)
                if not matches_site(address, site):
                    continue
            elif not current_site:
                continue
            if prior and prior["number_changed"]:
                number = prior.get("number")
            fields = [key, number, site]
            if prior:
                fields.extend([prior["description"], prior["status"], *prior["notes"]])
                fields.extend(stamp[:10] for stamp in prior["service_times"].values())
            earlier_text = _directory_text(" ".join(value for value in fields if isinstance(value, str)))
            if prior and all(word in earlier_text for word in terms):
                earlier_cutoff = prior["cutoff"]
                times = prior["service_times"]
            else:
                for visit in prior_visits.get(customer_id, {}).get(key, ()):
                    if prior and (prior["address_changed"] or prior["number_changed"]) and visit["cutoff"] != prior["cutoff"]:
                        continue
                    visit_text = _directory_text(" ".join([
                        key, number or "", site, visit["source_id"],
                        (visit["start"] or "")[:10], (visit["end"] or "")[:10],
                    ]))
                    if all(word in visit_text for word in terms):
                        earlier_cutoff = visit["cutoff"]
                        earlier_visit_id = visit["source_id"]
                        times = {"scheduled_start": visit["start"] or ""}
                        break
                if not earlier_visit_id:
                    continue
            tags, technicians = [], []
        if skip:
            skip -= 1
            continue
        def matched(labels: list[str]) -> list[str]:
            return [label for label in labels if any(word in _directory_text(label) for word in terms)]

        matched_tags, matched_staff = matched(tags), matched(technicians)
        items.append({
            **({"earlier_visit_id": earlier_visit_id} if earlier_visit_id else {}),
            **({"earlier_cutoff": earlier_cutoff} if earlier_cutoff else {}),
            **({"matching_tags": matched_tags} if matched_tags else {}),
            **({"matching_technicians": matched_staff} if matched_staff else {}),
            "id": key, "job_number": number or None, "customer_id": customer_id,
            "display_name": _historical_contact(customers[0])["display_name"],
            **_missing_profile_notice(customers[0]),
            "service_address": site or None,
            **({"source_location_id": site_id} if site_id or scoped or site_term else {}),
            "completed_date": times.get("completed_at", "")[:10] or None,
            **({"scheduled_date": times.get("scheduled_start", "")[:10] or None} if scheduling else {}),
        })
        if len(items) == 21:
            break
    return {
        "source_manifest_sha256": pin, "branch_id": expected_branch_id,
        "items": items[:20], "has_more": len(items) > 20,
    }


def _attachment_category(name: str, media_type: str | None) -> str:
    """Classify declarations for discovery only. Never grant preview or body access."""
    media = (media_type or "").partition(";")[0].strip().lower()
    if media.startswith("image/"):
        return "photos"
    if media == "application/pdf":
        return "documents"
    if media in ("", "application/octet-stream"):
        suffix = Path(name).suffix.lower()
        if suffix in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".tiff", ".tif"}:
            return "photos"
        if suffix == ".pdf":
            return "documents"
    return "other"


def search_historical_files(
    root: Path, custody: Path, *, filename: str, expected_company_id: str,
    expected_branch_id: str, page: int = 1, verify_id: str | None = None,
    category: str | None = None, location: str = "", customer_query: str = "",
    location_id: str | None = None, missing_location_id: bool = False,
    verification_key: str | None = None, unavailable_only: bool = False,
) -> dict[str, Any]:
    """Find sealed declarations first, then verify just the operator's selection."""
    customer_query = customer_query.strip()
    customer_term = _directory_text(customer_query)
    term = _directory_text(filename)
    job_term = term.removeprefix("#").strip()
    site_term = _directory_text(location)
    site_terms = set(address_search_terms(location))
    if (
        (unavailable_only and (verify_id is not None or verification_key is not None))
        or (not term and (filename.strip() or not (
            customer_term or category or site_term or location_id or missing_location_id or unavailable_only
        )))
        or (verification_key is not None and (not verify_id or not _valid_attachment_digest(verification_key)))
        or (customer_query and not customer_term) or len(customer_query) > 300
        or (location_id is not None and (
            missing_location_id or not location_id or location_id != location_id.strip() or len(location_id) > 300
        ))
        or (location.strip() and not site_term) or len(location) > 300
        or category not in (None, "photos", "documents", "other")
        or len(filename) > 180 or not 1 <= page <= 100000
    ):
        raise HcpCustomerSourceHistoryError("invalid_file_search")
    if not expected_company_id or not expected_branch_id or not (
        custody / "attachment-custody-manifest.json"
    ).is_file():
        raise HcpCustomerSourceHistoryError("attachment_review_scope_missing")
    pin, indexes = _directory_indexes(root, expected_company_id)
    manifest_bytes, manifest = read_history_manifest(root)
    if hashlib.sha256(manifest_bytes).hexdigest() != pin or manifest.get("branch_id") != expected_branch_id:
        raise HcpCustomerSourceHistoryError("attachment_generation_mismatch")
    jobs = {
        key: value[0] for key, value in indexes["jobs_by_id"].items()
        if len(value) == 1 and (value[0].get("customer") or {}).get("id") in indexes["customers"]
    }
    # Restrict body verification while keeping all jobs in conflict detection.
    customer_matches: dict[str, bool] = {}
    selected_sites = {}
    for job_id, job in jobs.items():
        address = job.get("address")
        identity = _site_id(address)
        if (missing_location_id and identity is not None) or (location_id and identity != location_id):
            continue
        site = _directory_address(address) if isinstance(address, Mapping) else ""
        if site_term and (not site or not _matches_directory_site(site_term, site_terms, _directory_text(site), address)):
            continue
        if customer_term:
            customer_id = job["customer"]["id"]
            if customer_id not in customer_matches:
                rows = indexes["customers"][customer_id]
                customer_matches[customer_id] = len(rows) == 1 and _matches_customer_identity(rows[0], customer_query)
            if not customer_matches[customer_id]:
                continue
        selected_sites[job_id] = (identity, site)
    by_job, _ = _validated_attachment_index(
        root, custody, jobs, source_manifest=manifest, expected_company_id=expected_company_id,
        requested_jobs=set(selected_sites), requested_id=verify_id, verification_key=verification_key,
        metadata_only=verify_id is None, allow_unreadable_files=True,
    )
    matches = []
    unavailable_count = 0
    for job_id, rows in by_job.items():
        if job_id not in selected_sites:
            continue
        customer_id = jobs[job_id]["customer"]["id"]
        customers = indexes["customers"][customer_id]
        if len(customers) != 1:
            continue
        identity, site = selected_sites[job_id]
        number = _job_number(jobs[job_id])
        job_match = not term or (job_term and (
            job_term in _directory_text(job_id) or job_term in _directory_text(number or "")
        ))
        for row in rows:
            if verify_id is not None and (row["source_id"] != verify_id or not row["body_available"]):
                continue
            unavailable = bool(row["conflict_reason"])
            if not unavailable and not row.get("verification_key"):
                continue
            name = row["file_name"] or row["source_id"]
            kind = _attachment_category(name, row["file_type"])
            if category and kind != category:
                continue
            if not job_match and term not in _directory_text(name) and term not in _directory_text(row["source_id"]):
                continue
            # Count only undisputed declarations that satisfy every active
            # filter. No body reads or identifiers from the other result set.
            if unavailable != unavailable_only:
                if unavailable and verify_id is None:
                    unavailable_count += 1
                continue
            matches.append({
                "id": row["source_id"], "filename": name, "job_id": job_id,
                "job_number": number or None, "category": kind,
                "source_location_id": identity, "job_address": site,
                **({"matching_locations": [site]} if site_term else {}),
                "customer_id": customer_id,
                "display_name": _historical_contact(customers[0])["display_name"],
                **_missing_profile_notice(customers[0]),
                **({"unavailable": True} if unavailable_only else {
                    "sha256": row["content_sha256"], "verification_key": row["verification_key"],
                }),
                **({"attachment": {**row, "file_name": name}} if verify_id is not None else {}),
            })
    def file_order(row):
        name = _directory_text(row["filename"])
        if term and term == _directory_text(row["id"]):
            rank = 0
        elif job_term and job_term in (_directory_text(row["job_id"]), _directory_text(row["job_number"] or "")):
            rank = 1
        elif term and term == name:
            rank = 2
        else:
            rank = 3
        return rank, name, row["id"]

    matches.sort(key=file_order)
    offset = (page - 1) * 20
    return {
        **({"customer_query": customer_query} if customer_term else {}),
        "source_manifest_sha256": pin, "branch_id": expected_branch_id,
        **({"unavailable_only": True} if unavailable_only else {}),
        **({"unavailable_count": unavailable_count} if unavailable_count else {}),
        "items": matches[offset:offset + 20], "has_more": len(matches) > offset + 20,
    }


def directory_conflict_evidence(root: Path, *, expected_company_id: str):
    """Private offline reconciliation only. Keep identifiers and payloads out of exports."""
    if not expected_company_id:
        raise HcpCustomerSourceHistoryError("source_package_company_mismatch")
    pin, indexes = _directory_indexes(root, expected_company_id)

    def evidence(key: str):
        return {
            identity: tuple(dict(row) for row in rows)
            for identity, rows in indexes[key].items()
        }

    return (
        pin, evidence("customer_conflicts"), evidence("job_conflicts"),
        evidence("visit_conflicts"), evidence("estimate_conflicts"), evidence("location_conflicts"),
    )


def customer_conflict_evidence(root: Path, *, expected_company_id: str) -> tuple[
    str, dict[str, tuple[dict[str, Any], ...]]
]:
    pin, customers, *_ = directory_conflict_evidence(root, expected_company_id=expected_company_id)
    return pin, customers


def attachment_conflict_evidence(
    root: Path, custody: Path, *, expected_company_id: str, custody_pin: str,
) -> tuple[str, dict[str, str]]:
    """Offline only. Verify every body against its sealed parent and custody manifest."""
    if not expected_company_id or not _valid_attachment_digest(custody_pin):
        raise HcpCustomerSourceHistoryError("attachment_review_scope_missing")
    source_pin, indexes = _directory_indexes(root, expected_company_id)
    raw, manifest = read_history_manifest(root)
    if hashlib.sha256(raw).hexdigest() != source_pin:
        raise HcpCustomerSourceHistoryError("source_generation_mismatch")
    review: dict[str, str] = {}
    _validated_attachment_index(
        root, custody,
        {
            key: rows[0] for key, rows in indexes["jobs_by_id"].items()
            if rows and (rows[0].get("customer") or {}).get("id") in indexes["customers"]
        },
        source_manifest=manifest, expected_company_id=expected_company_id,
        allow_unreadable_files=True, review=review, custody_pin=custody_pin,
    )
    return source_pin, review


def search_customer_source_history(
    root: Path,
    *,
    query: str = "",
    location_query: str = "",
    include_job_addresses: bool = False,
    limit: int = 20,
    offset: int = 0,
    expected_company_id: str | None = None,
) -> dict[str, object]:
    """Search sealed source Customers without requiring native admission."""
    normalized = _directory_text(query)
    phone_query = (
        _phone_digits(query)
        if all(char.isdecimal() or char in " +().-" for char in query) else ""
    )
    site = _directory_text(location_query)
    if (query.strip() and len(normalized) < 2) or (location_query.strip() and len(site) < 2):
        raise HcpCustomerSourceHistoryError("search_query_too_short")
    if not 1 <= limit <= 50:
        raise HcpCustomerSourceHistoryError("search_limit_invalid")
    if offset < 0:
        raise HcpCustomerSourceHistoryError("search_offset_invalid")

    terms = set(address_search_terms(query))
    site_terms = set(address_search_terms(location_query)) if site else set()

    manifest_pin, indexes = _directory_indexes(root, expected_company_id)
    matches: list[dict[str, object]] = []
    exact_ids = set()
    for customer_rows in indexes["customers"].values():
        if len(customer_rows) != 1:
            raise HcpCustomerSourceHistoryError("conflicting_customer_identity")
        customer = customer_rows[0]
        addresses = [
            address
            for address in _address_rows(customer)
            if isinstance(address, Mapping)
        ]
        earlier_snapshot = customer.get("_earlier_snapshot")
        earlier_addresses = [
            address
            for address in (
                earlier_snapshot.get("addresses")
                if isinstance(earlier_snapshot, Mapping)
                else []
            )
            if isinstance(address, Mapping)
        ]
        contact = _historical_contact(customer)
        display_name = contact["display_name"]
        primary = _directory_address(addresses[0]) if addresses else ""
        locations = []
        matched_sites = []
        matched_tags = []
        channels = []
        earlier_channels = []
        reference = None
        main_match = not normalized
        if normalized:
            matched_tags = [tag for tag in _source_tags(customer) if normalized in _directory_text(tag)]
            name_match, channels, earlier_channels = _identity_matches(
                customer, contact, normalized, phone_query,
            )
            main_match = bool(name_match or channels or earlier_channels or matched_tags)
        if normalized or site:
            # Match the two inputs independently on the same customer. Each
            # address must satisfy all its own terms, even across snapshots.
            primary_key = _directory_text(primary)
            seen = set()
            jobs = indexes["jobs"].get(str(customer["id"]), ()) if include_job_addresses else ()
            # IDs are opaque. Match the exact current location or an authorized
            # job, and apply an address filter to that same record.
            site_id = location_query.strip() if site else ""
            exact_site = next((row for row in addresses if site_id and _site_id(row) == site_id), None)
            exact = query.strip()
            if exact:
                candidates_by_id = [
                    ("location", address) for address in addresses if _site_id(address) == exact
                ]
                candidates_by_id.extend(
                    ("job", job.get("address")) for job in jobs if job.get("id") == exact
                )
                for source_kind, address in candidates_by_id:
                    label = _directory_address(address) if isinstance(address, Mapping) else ""
                    if exact_site is not None:
                        if _site_id(address) != site_id:
                            continue
                    elif site and (not label or not _matches_directory_site(
                        site, site_terms, _directory_text(label), address
                    )):
                        continue
                    reference = {"kind": source_kind, "id": exact, "address": label or None}
                    break
            job_addresses = (job.get("address") for job in jobs)
            for kind, candidates in (("customer", addresses), ("earlier_snapshot", earlier_addresses), ("job", job_addresses)):
                for address in candidates:
                    if not isinstance(address, Mapping):
                        continue
                    if exact_site is not None and (kind != "customer" or _site_id(address) != site_id):
                        continue
                    label = _directory_address(address)
                    key = _directory_text(label)
                    main_site = bool(normalized and key) and _matches_directory_site(normalized, terms, key, address)
                    main_match = main_match or main_site
                    if site:
                        if exact_site is None and (
                            not key or not _matches_directory_site(site, site_terms, key, address)
                        ):
                            continue
                    elif not main_site:
                        continue
                    # Keep separate listed properties even if their display text
                    # is identical. Job snapshots never establish a current site.
                    if kind == "customer" and (source_id := _site_id(address)) and not reference:
                        matched_sites.append({"id": source_id, "address": label or None})
                    if not key or key in seen or (not site and key == primary_key):
                        continue
                    seen.add(key)
                    locations.append({"kind": kind, "label": label})
            if reference:
                # A different property may share this street or city.
                locations = []
            elif not main_match or (site and not locations and not matched_sites):
                continue
            if exact == customer["id"] or reference or exact_site is not None:
                exact_ids.add(str(customer["id"]))
        matches.append(
            {
                "source_customer_id": str(customer["id"]),
                "display_name": str(display_name),
                "primary_location": primary or None,
                **({"customer_number": contact["customer_number"]} if "customer_number" in contact else {}),
                **({"matching_channels": channels} if channels else {}),
                **({"earlier_matching_channels": earlier_channels} if earlier_channels else {}),
                **({"matching_locations": locations} if locations else {}),
                **({"matching_reference": reference} if reference else {}),
                **({"matching_sites": matched_sites} if matched_sites else {}),
                **({"matching_tags": matched_tags} if matched_tags else {}),
                "authority": "HCP_SOURCE_BACKED_HISTORICAL_CUSTOMER",
                "accepted_as_native": False,
                **(
                    {"earlier_customer_snapshot": {key: value for key, value in earlier_snapshot.items() if key != "_contact"}}
                    if isinstance(earlier_snapshot, Mapping)
                    else {}
                ),
                **(
                    {"customer_evidence_disposition": customer["_history_disposition"]}
                    if customer.get("_history_disposition")
                    else {}
                ),
            }
        )
    ordered = sorted(
        matches,
        key=lambda item: (
            item["source_customer_id"] not in exact_ids,
            str(item["display_name"]).casefold(),
            str(item["source_customer_id"]),
        ),
    )
    return {
        "contract": "hcp-customer-source-search/v1",
        "authority": "HCP_SOURCE_BACKED_HISTORICAL_CUSTOMER",
        "mutation_authority": "none",
        "query": query,
        **({"location_query": location_query} if site else {}),
        "items": ordered[offset : offset + limit],
        "match_count": len(ordered),
        "held_customer_count": len(indexes["customer_conflicts"]),
        "offset": offset,
        "limit": limit,
        "limited": offset + limit < len(ordered),
        "source_manifest_sha256": manifest_pin,
    }
