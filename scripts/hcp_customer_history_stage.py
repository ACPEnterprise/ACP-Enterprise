"""Verify All County inputs offline, optionally stage a fresh authorized projection.

Default mode reads only. The published directory is never an acquisition input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

EARLIER = "2845b7a6b503071f0d4a9c53ba65b99f07e5fe7bbd2b1efbb8cb0591aad62075"
CURRENT = "18109586be5becbc1bfceb585452180fe84d6fbd13a3ad4e8640e8fad326b832"
EXPECTED = {
    "customers": 5381,
    "jobs": 5898,
    "estimates": 1348,
    "invoices": 5854,
    "current_visit_parents": 374,
    "current_visits": 478,
    "earlier_customers": 44,
    "earlier_listed": 5253,
    "changed_contacts": 6,
    "earlier_unlisted_details": 43,
    "earlier_jobs": 5801,
    "earlier_estimates": 1307,
    "changed_estimates": 47,
    "held_estimate_parents": 1,
    "earlier_visit_parents": 3030,
    "earlier_visits": 3219,
    "failed_direct": 908,
    "failed_retry": 12,
    "invoices_without_job": 154,
    "earlier_invoices": 5756,
    "earlier_invoices_without_job": 153,
    "changed_invoices": 36,
    "held_invoice_parents": 2,
}


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    require(len(result) == len(items), "duplicate JSON key")
    return result


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def read(path: Path, pin: str) -> tuple[dict[str, Any], bytes]:
    require(path.absolute() == path.resolve() and path.is_file(), "unsafe input")
    data = path.read_bytes()
    require(sha(data) == pin, "input digest mismatch")
    obj = json.loads(data, object_pairs_hook=unique)
    require(isinstance(obj, dict), "invalid source object")
    return obj, data


def scope_authority(path: Path, pin: str) -> dict[str, Any]:
    require(stat.S_IMODE(path.stat().st_mode) == 0o600, "private authority required")
    authority, _ = read(path, pin)
    require(
        authority["contract"] == "hcp-customer-history-stage-authority/v1", "authority"
    )
    for field in ("company_id", "branch_id"):
        value = UUID(authority[field])
        require(value.int and str(value) == authority[field], "invalid scope")
    require(
        authority["earlier_sha256"] == EARLIER
        and authority["current_sha256"] == CURRENT,
        "authority source mismatch",
    )
    repo = Path(__file__).resolve().parents[1]
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True
    ).strip()
    require(head == authority["application_sha"], "application revision mismatch")
    require(
        not subprocess.check_output(
            [
                "git",
                "status",
                "--porcelain",
                "--",
                "backend/app",
                "scripts/hcp_customer_history_stage.py",
            ],
            cwd=repo,
        ),
        "application changes pending",
    )
    return authority


def work_customer_id(row: dict[str, Any]) -> str | None:
    """Read only an explicit customer edge. Never infer it from a prior version or site."""
    parent = row.get("customer")
    key = parent.get("id") if isinstance(parent, dict) else None
    return key if isinstance(key, str) and key and key == key.strip() else None


def estimate_signature(row: dict[str, Any]) -> tuple:
    options = {}
    # Preserve malformed revisions as opaque evidence for the reader to isolate.
    raw = row.get("options")
    if raw is not None and not isinstance(raw, list):
        return ("invalid_options", sha(encode(row)))
    for option in raw or []:
        if not isinstance(option, dict) or not isinstance(option.get("id"), str):
            return ("invalid_option", sha(encode(row)))
        key = option["id"]
        if not key.strip() or key in options:
            return ("invalid_option", sha(encode(row)))
        notes = {}
        values = option.get("notes")
        if values is not None and not isinstance(values, list):
            return ("invalid_notes", sha(encode(row)))
        for note in values or []:
            if (not isinstance(note, dict) or not isinstance(note.get("id"), str)
                    or not isinstance(note.get("content"), str)):
                return ("invalid_note", sha(encode(row)))
            if not note["id"].strip() or note["id"] in notes:
                return ("invalid_note", sha(encode(row)))
            notes[note["id"]] = note["content"]
        options[key] = (
            option.get("name"),
            option.get("total_amount"),
            option.get("status"),
            option.get("approval_status"),
            notes,
        )
    address = row.get("address")
    site = tuple(address.get(key) for key in (
        "id", "street", "address", "street_line_2", "city", "state", "zip", "postal_code",
    )) if isinstance(address, dict) else None
    return (row.get("work_status"), options, row.get("estimate_number"), site)


def stage(
    old: Path,
    current: Path,
    output: Path | None = None,
    authority: dict[str, Any] | None = None,
    *,
    observe: Callable[[str, str, str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    require((output is None) == (authority is None), "authority required for staging")
    earlier, _ = read(old / "acquisition-package-manifest.json", EARLIER)
    latest, _ = read(current / "current-source-manifest.json", CURRENT)
    require(
        earlier["request_methods"] == ["GET"] and latest["policy"] == "GET_ONLY",
        "read-only acquisitions required",
    )
    collection, _ = read(
        old / "collection-manifest.json", earlier["collection_manifest_sha256"]
    )
    cutoff = collection["acquisition_completed_at"]
    counts: Counter[str] = Counter()
    providers: set[str] = set()

    def emit(relative: str, body: bytes) -> str:
        if output is not None:
            path = output / relative
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open("xb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(body)
        return sha(body)

    active = {key: latest[key] for key in ("contract", "policy", "completed_at")}
    families: dict[str, Any] = {}
    listed: set[str] = set()
    contact_keys = (
        "display_name",
        "first_name",
        "last_name",
        "company_name",
        "company",
        "customer_number",
        "email",
        "mobile_number",
        "home_number",
        "work_number",
        "phone",
    )
    contact_pins = {}

    def contact_values(row):
        return {key: row[key] for key in contact_keys if row.get(key)}

    parents: set[str] = set()
    current_jobs: set[str] = set()
    estimates: dict[str, tuple[str | None, str, tuple]] = {}
    owners: dict[str, str | None] = {}
    invoices: dict[str, tuple[str, str]] = {}
    unresolved: list[dict[str, str]] = []
    for family in ("customers", "jobs", "estimates", "invoices"):
        info = latest["families"][family]
        require(
            info["method"] == "GET" and info["complete_pagination"] is True,
            "pagination",
        )
        pages = []
        ids: set[str] = set()
        for n, entry in enumerate(info["pages"], 1):
            name = f"page-{n:04d}.json"
            require(
                Path(entry["file"]).name == name and entry["status"] == 200, "page path"
            )
            relative = f"raw/{family}/{name}"
            page, body = read(current / relative, entry["sha256"])
            require(len(page[family]) == entry["count"], "page count")
            for row in page[family]:
                key = row["id"]
                require(
                    isinstance(key, str) and key and key not in ids, "source identity"
                )
                ids.add(key)
                if observe:
                    observe(CURRENT, family, entry["sha256"], row)
                if family == "customers":
                    contact_pins[key] = (contact_values(row), sha(encode(row)))
                if family != "invoices":
                    providers.add(row["company_id"])
                if family in ("jobs", "estimates"):
                    owner = work_customer_id(row)
                    if owner is not None:
                        parents.add(owner)
                    if family == "estimates":
                        estimates[key] = (owner, sha(encode(row)), estimate_signature(row))
                    else:
                        owners[key] = owner
                if family == "invoices":
                    job = row["job_id"]
                    invoices[key] = (job, sha(encode(row)))
                    if job not in current_jobs:
                        counts["invoices_without_job"] += 1
                        unresolved.append(
                            {
                                "id": key,
                                "job_id": job,
                                "row_sha256": invoices[key][1],
                                "source_manifest_sha256": CURRENT,
                            }
                        )
            pages.append(dict(entry, file=name))
            emit(relative, body)
        counts[family] = len(ids)
        require(
            len(pages) == info["page_count"] and len(ids) == info["object_count"],
            "family count",
        )
        families[family] = {
            "pages": pages,
            "page_count": len(pages),
            "object_count": len(ids),
        }
        if family == "customers":
            listed = ids
        if family == "jobs":
            current_jobs = ids

    visits = latest["families"]["appointments"]
    results = []
    seen: set[str] = set()
    for result in visits["results"]:
        job_id = result["job_id"]
        name = Path(result["file"]).name
        require(
            job_id in current_jobs
            and job_id not in seen
            and result["status"] == 200
            and name == f"job-{job_id}.json",
            "current appointment parent",
        )
        seen.add(job_id)
        path = f"raw/appointments/{name}"
        doc, body = read(current / path, result["sha256"])
        require(len(doc["appointments"]) == result["count"], "current visit count")
        if observe:
            observe(
                CURRENT,
                "visits",
                result["sha256"],
                {"job_id": job_id, "appointments": doc["appointments"]},
            )
        counts["current_visits"] += result["count"]
        results.append(dict(result, file=name))
        emit(path, body)
    counts["current_visit_parents"] = len(results)
    require(
        len(results) == visits["parent_job_count"]
        and counts["current_visits"] == visits["object_count"],
        "current appointment membership",
    )
    families["appointments"] = {
        "results": results,
        "parent_job_count": len(results),
        "object_count": counts["current_visits"],
    }

    closure, _ = read(
        old / "reconciliation/referenced-customer-closure-safe.json",
        earlier["referenced_customer_closure_sha256"],
    )
    customer_entries = []
    outstanding = parents - listed
    unlisted: set[str] = set()
    for item in closure["results"]:
        digest = item["customer_native_id_sha256"]
        require(
            re.fullmatch("[0-9a-f]{64}", digest) and item["http_status"] == 200,
            "closure",
        )
        name = digest + ".json"
        detail, body = read(
            old / "raw/customer-details-referenced-not-listed" / name,
            item["response_sha256"],
        )
        if observe:
            observe(EARLIER, "unlisted", item["response_sha256"], detail)
        customer_id = detail["id"]
        require(
            isinstance(customer_id, str) and customer_id and customer_id == customer_id.strip()
            and customer_id not in listed and customer_id not in unlisted
            and sha(customer_id.encode()) == digest,
            "customer parent",
        )
        unlisted.add(customer_id)
        outstanding.discard(customer_id)
        providers.add(detail["company_id"])
        customer_entries.append(
            {
                "source_customer_id": customer_id,
                "source_customer_id_sha256": digest,
                "file": name,
                "response_sha256": emit("raw/earlier-customer-snapshots/" + name, body),
            }
        )
    require(not outstanding, "missing prior customer")
    counts["earlier_unlisted_details"] = len(customer_entries)
    # The current import may have lost a job or estimate's customer edge. An older
    # detail still needs an exact sealed parent before it can be retained.
    detached = unlisted - parents
    earlier_listed = set()
    for n, pin in enumerate(collection["collections"]["customers"]["page_sha256s"], 1):
        page, _ = read(old / f"raw/customers/page-{n:04d}.json", pin)
        for row in page["customers"]:
            if observe:
                observe(EARLIER, "customers", pin, row)
            customer_id = row["id"]
            require(
                customer_id and customer_id not in earlier_listed and customer_id not in detached,
                "earlier listed customer identity",
            )
            earlier_listed.add(customer_id)
            providers.add(row["company_id"])
            binding = {}
            if customer_id in listed:
                current_values, current_hash = contact_pins[customer_id]
                if not any(
                    current_values.get(key) != value
                    for key, value in contact_values(row).items()
                ):
                    continue
                counts["changed_contacts"] += 1
                binding["current_row_sha256"] = current_hash
            elif customer_id in parents:
                continue
            digest = sha(customer_id.encode())
            name = digest + ".json"
            customer_entries.append(
                {
                    "source_customer_id": customer_id,
                    "source_customer_id_sha256": digest,
                    "file": name,
                    **binding,
                    "original_page_sha256": pin,
                    "response_sha256": emit(
                        "raw/earlier-customer-snapshots/" + name, encode(row)
                    ),
                }
            )
    counts["earlier_listed"] = len(earlier_listed)
    counts["earlier_customers"] = len(customer_entries) - counts["changed_contacts"]
    directory = listed | parents | earlier_listed | unlisted

    # Count and verify the complete acquisition. Only an explicit earlier
    # customer edge may put work or its visits in a customer-facing index.
    job_ids: dict[str, str] = {}
    jobs = {}
    held_work = Counter()
    for n, pin in enumerate(collection["collections"]["jobs"]["page_sha256s"], 1):
        page, _ = read(old / f"raw/jobs/page-{n:04d}.json", pin)
        for row in page["jobs"]:
            if observe:
                observe(EARLIER, "jobs", pin, row)
            job_id, customer_id = row["id"], work_customer_id(row)
            if customer_id in detached and job_id in owners and owners[job_id] is None:
                detached.remove(customer_id)
            require(isinstance(job_id, str) and job_id.strip(), "earlier job identity")
            key = sha(job_id.encode())
            require(key not in job_ids, "earlier job identity")
            job_ids[key] = job_id
            providers.add(row["company_id"])
            if customer_id is None:
                held_work["jobs"] += 1
                continue
            require(customer_id in directory, "earlier job identity")
            name = key + ".json"
            jobs[key] = {
                "source_job_id": job_id,
                "source_job_id_sha256": key,
                "source_customer_id": customer_id,
                "source_customer_id_sha256": sha(customer_id.encode()),
                "file": name,
                "body_sha256": emit("raw/earlier-job-snapshots/" + name, encode(row)),
            }
    counts["earlier_jobs"] = len(job_ids)
    require(len(providers) == 1 and all(providers), "provider mismatch")
    prior_estimates = []
    seen_estimates: set[str] = set()
    for n, pin in enumerate(collection["collections"]["estimates"]["page_sha256s"], 1):
        page, _ = read(old / f"raw/estimates/page-{n:04d}.json", pin)
        for row in page["estimates"]:
            if observe:
                observe(EARLIER, "estimates", pin, row)
            key = row["id"]
            require(
                key in estimates
                and key not in seen_estimates
                and row["company_id"] in providers,
                "earlier estimate membership",
            )
            seen_estimates.add(key)
            current_owner, current_pin, signature = estimates[key]
            owner = work_customer_id(row)
            if owner is None:
                counts["held_estimate_parents"] += 1
                held_work["estimates"] += 1
                continue
            require(owner in directory, "unresolved earlier estimate owner")
            if current_owner is None:
                detached.discard(owner)
            if owner != current_owner:
                counts["held_estimate_parents"] += 1
            elif signature != estimate_signature(row):
                counts["changed_estimates"] += 1
            else:
                continue
            prior_estimates.append({"row": row, "current_sha256": current_pin})
    require(not detached, "customer parent")
    counts["earlier_estimates"] = len(seen_estimates)
    versions = []
    seen_invoices: set[str] = set()
    for n, pin in enumerate(collection["collections"]["invoices"]["page_sha256s"], 1):
        page, _ = read(old / f"raw/invoices/page-{n:04d}.json", pin)
        for invoice in page["invoices"]:
            if observe:
                observe(EARLIER, "invoices", pin, invoice)
            key, parent = invoice["id"], invoice["job_id"]
            require(
                key not in seen_invoices and key in invoices,
                "earlier Invoice membership",
            )
            seen_invoices.add(key)
            parent_job = jobs.get(sha(parent.encode()))
            original = encode(invoice)
            if parent_job is None:
                counts["earlier_invoices_without_job"] += 1
                unresolved.append(
                    {
                        "id": key,
                        "job_id": parent,
                        "row_sha256": sha(original),
                        "source_manifest_sha256": EARLIER,
                    }
                )
                continue
            prior_customer = parent_job["source_customer_id"]
            current_parent, current_pin = invoices[key]
            changed_parent = (
                current_parent != parent or owners.get(current_parent) != prior_customer
            )
            if not changed_parent and current_pin == sha(original):
                continue
            counts[
                "held_invoice_parents" if changed_parent else "changed_invoices"
            ] += 1
            body_pin = emit(
                "raw/earlier-invoices/" + sha(key.encode()) + ".json", original
            )
            versions.append(
                {
                    "id": key,
                    "job_id": parent,
                    "customer_id": prior_customer,
                    "body_sha256": body_pin,
                    "current_sha256": current_pin,
                }
            )
    counts["earlier_invoices"] = len(seen_invoices)
    prior_visits, _ = read(
        old / "relationship-appointments-manifest.json",
        earlier["appointments_manifest_sha256"],
    )
    responses = []
    failures = []
    seen.clear()
    for artifact in prior_visits["artifacts"]:
        key = artifact["job_identity_sha256"]
        require(key in job_ids and key not in seen, "earlier appointment parent")
        seen.add(key)
        job_id = job_ids[key]
        name = key + ".json"
        doc, body = read(
            old / "raw/job-appointments-2023-plus" / name, artifact["response_sha256"]
        )
        retry = artifact["effective_retry_sha256"]
        if retry:
            require(
                doc.get("http_status") == "retry_exhausted"
                and doc.get("native_job_id") == job_id
                and doc.get("response") is None,
                "retry origin mismatch",
            )
            doc, body = read(old / "raw/job-appointments-retry" / name, retry)
        if artifact["http_status"] == 400:
            require(
                doc["http_status"] == 400
                and doc["native_job_id"] == job_id
                and doc["response"] is None,
                "failure mismatch",
            )
            counts["failed_retry" if retry else "failed_direct"] += 1
            if observe:
                observe(EARLIER, "lookup", artifact["response_sha256"], artifact)
            if key in jobs:
                failures.append(dict(artifact, disposition="HELD_MISSING_REQUEST_EVIDENCE"))
            else:
                held_work["failed_lookups"] += 1
            continue
        require(
            artifact["http_status"] == 200 and isinstance(doc["appointments"], list),
            "visit status",
        )
        appointments = doc["appointments"]
        counts["earlier_visit_parents"] += 1
        counts["earlier_visits"] += len(appointments)
        if observe:
            observe(EARLIER, "visits", sha(body), {"job_id": job_id, "appointments": appointments})
        if key not in jobs:
            held_work["visit_parents"] += 1
            held_work["visits"] += len(appointments)
            continue
        entry = {k: v for k, v in jobs[key].items() if k != "body_sha256"}
        entry.update(
            response_sha256=emit("raw/earlier-appointment-snapshots/" + name, body),
            count=len(appointments),
        )
        responses.append(entry)
    require(counts == Counter(EXPECTED), "population mismatch")
    receipt = {
        "counts": dict(counts),
        **({"unassigned_earlier_work": dict(held_work)} if held_work else {}),
        "earlier_sha256": EARLIER,
        "current_sha256": CURRENT,
    }
    if authority is None:
        return receipt
    require(authority["provider_company_id"] in providers, "provider binding mismatch")
    scope = {
        key: authority[key]
        for key in ("company_id", "branch_id", "provider_company_id")
    }
    active.update(
        scope,
        families=families,
        original_source_manifest_sha256=CURRENT,
        application_sha=authority["application_sha"],
        authority_digest=sha(encode(authority)),
    )
    active["earlier_estimate_index_sha256"] = emit(
        "reconciliation/earlier-estimates.json",
        encode(
            {
                **scope,
                "contract": "hcp-earlier-estimates/v1",
                "original_source_manifest_sha256": EARLIER,
                "acquisition_cutoff": cutoff,
                "entries": prior_estimates,
            }
        ),
    )
    active["earlier_invoice_index_sha256"] = emit(
        "reconciliation/earlier-invoices.json",
        encode(
            {
                **scope,
                "contract": "hcp-earlier-invoices/v1",
                "original_source_manifest_sha256": EARLIER,
                "acquisition_cutoff": cutoff,
                "entries": versions,
            }
        ),
    )
    active["unlinked_invoice_index_sha256"] = emit(
        "reconciliation/unlinked-invoices.json", encode(unresolved)
    )
    customers = dict(
        scope,
        contract="hcp-earlier-customer-snapshot-index/v1",
        acquisition_cutoff=cutoff,
        entries=customer_entries,
        earlier_source_manifest_sha256=EARLIER,
    )
    active["earlier_customer_snapshot_index_sha256"] = emit(
        "reconciliation/earlier-customer-snapshot-index.json", encode(customers)
    )
    for kind, field, entries in (
        ("job", "jobs", list(jobs.values())),
        ("appointment", "responses", responses),
    ):
        prefix = f"reconciliation/earlier-{kind}"
        origin = dict(scope, original_source_manifest_sha256=EARLIER)
        source = dict(
            origin,
            contract=f"hcp-earlier-{kind}-source-manifest/v1",
            acquisition_cutoff=cutoff,
        )
        source[field] = entries
        source_pin = emit(prefix + "-source-manifest.json", encode(source))
        index = dict(
            origin,
            contract=f"hcp-earlier-{kind}-snapshot-index/v1",
            entries=entries,
            earlier_acquisition_cutoff=cutoff,
            earlier_source_manifest_sha256=source_pin,
        )
        active[f"earlier_{kind}_snapshot_index_sha256"] = emit(
            prefix + "-snapshot-index.json", encode(index)
        )
    active["held_earlier_appointment_failures_sha256"] = emit(
        "reconciliation/held-earlier-appointment-failures.json", encode(failures)
    )
    active["manifest_sha256"] = sha(encode(active))
    receipt["derived_sha256"] = emit("current-source-manifest.json", encode(active))
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--earlier", required=True, type=Path)
    parser.add_argument("--current", required=True, type=Path)
    parser.add_argument("--authority", type=Path)
    parser.add_argument("--authority-sha256")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output is None:
        require(
            not args.authority and not args.authority_sha256,
            "check mode takes source paths only",
        )
        result = stage(args.earlier, args.current)
    else:
        require(
            args.authority and args.authority_sha256,
            "authority and independent digest required",
        )
        authority = scope_authority(args.authority, args.authority_sha256)
        output = args.output.absolute()
        parent = output.parent
        require(
            output == output.resolve()
            and not output.exists()
            and parent.is_dir()
            and not stat.S_IMODE(parent.stat().st_mode) & 0o077,
            "private fresh output required",
        )
        for root in (args.earlier, args.current, Path(__file__).resolve().parents[1]):
            require(
                not output.is_relative_to(root.resolve()),
                "output inside input or repository",
            )
        from app.operational_migration.hcp_customer_source_history import (
            search_customer_source_history,
        )

        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            staged = Path(tmp) / "projection"
            staged.mkdir(mode=0o700)
            result = stage(args.earlier, args.current, staged, authority)
            check = search_customer_source_history(
                staged,
                expected_company_id=authority["company_id"],
                limit=1,
            )
            require(
                check["match_count"]
                == EXPECTED["customers"] + EXPECTED["earlier_customers"]
                and check["source_manifest_sha256"] == result["derived_sha256"],
                "application readback",
            )
            require(
                not output.exists() and not output.is_symlink(), "output already exists"
            )
            staged.rename(output)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    try:
        raise SystemExit(main())
    except (
        OSError,
        KeyError,
        ValueError,
        TypeError,
        subprocess.SubprocessError,
    ) as error:
        print(json.dumps({"status": "held", "reason": type(error).__name__}))
        raise SystemExit(1) from None
