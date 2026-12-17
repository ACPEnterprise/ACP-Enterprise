"""Resolve CRM Intelligence case evidence to zero-based positions in pinned acquisitions.

Run offline beside hcp_crm_exceptions.py. This private companion never admits a
source, acknowledges delivery, changes a disposition, or reads financial pages.
"""

import argparse
import os
import re
import stat
from collections import Counter, defaultdict
from pathlib import Path

if __package__:
    from . import hcp_crm_exceptions as export
else:
    import hcp_crm_exceptions as export

source = export.source
require = source.require
REASONS = {
    "MISSING_APPOINTMENT_IDENTITY",
    "CONFLICTING_APPOINTMENT_IDENTITY",
    "APPOINTMENT_CUSTOMER_UNVERIFIED",
    "APPOINTMENT_LOOKUP_FAILED",
    "APPOINTMENT_PARENT_CHANGED",
    "CONTACT_CHANGED",
    "CUSTOMER_ADDRESS_INCOMPLETE",
    "CUSTOMER_NAME_MISSING",
    "CUSTOMER_CHANNELS_ABSENT",
    "CUSTOMER_PHONE_REPEATED_DIGIT",
    "CUSTOMER_PARENT_CHANGED",
    "JOB_ADDRESS_INCOMPLETE",
    "JOB_LOCATION_ID_MISSING",
    "LOCATION_MULTIPLE_CUSTOMERS",
    "LOCATION_NOT_OBSERVED_LATER",
    "LOCATION_PARENT_CHANGED",
    "MISSING_CURRENT_CUSTOMER",
    "MISSING_CURRENT_PARENT",
    "MISSING_WORK_CUSTOMER_IDENTITY",
    "SHARED_CONTACT_REVIEW",
}
OTHER = {"INVOICE_JOB_MISSING", "INVOICE_PARENT_CHANGED"}


def pinned(path, pin):
    return source.read(path, pin)[0]


def crm_cases(path, pin):
    require(
        stat.S_IMODE(path.stat().st_mode) == 0o400, "private sealed packet required"
    )
    packet = pinned(path, pin)
    require(
        packet["contract"] == "twelvehats.crm.source-exceptions/v1"
        and packet["mutation_authority"] == "none"
        and packet["recipients"] == ["Beacon", "Luminary", "LIA"]
        and packet["scope"] == "All County"
        and packet["source"]["earlier_sha256"] == source.EARLIER
        and packet["source"]["current_sha256"] == source.CURRENT,
        "unexpected packet",
    )
    cases = packet["cases"]
    require(
        len({item["case_id"] for item in cases}) == len(cases)
        and dict(Counter(item["reason"] for item in cases)) == packet["counts"],
        "case inventory mismatch",
    )
    for case in cases:
        reason = case["reason"]
        require(
            reason in REASONS | OTHER
            and case["authority"] == "REVIEW_ONLY"
            and case["status"] == "OPEN"
            and case["blocks_ordinary_crm"] is False
            and case["evidence"]
            and case["case_id"]
            == export.digest([reason, case["evidence"], case["facts"]]),
            "invalid case",
        )
    return [case for case in cases if case["reason"] in REASONS], len(cases)


def current_work(current, latest, cases, providers, *, single):
    """Link only explicit current customer IDs to verified missing-profile cases."""
    owners = {}
    unassigned = set()
    for case in cases:
        if case["reason"] == "MISSING_WORK_CUSTOMER_IDENTITY":
            (ref,) = case["evidence"]
            if ref["acquisition_sha256"] == source.CURRENT:
                unassigned.add(export.digest(ref))
            continue
        if case["reason"] != "MISSING_CURRENT_CUSTOMER":
            continue
        (ref,) = case["evidence"]
        key = ref["record_id"]
        require(
            ref["record_type"] in ("customers", "unlisted")
            and ref["acquisition_sha256"] == source.EARLIER
            and key not in owners,
            "ambiguous missing customer",
        )
        owners[key] = case["case_id"]
    links = {key: [] for key in owners.values()}
    if single and not owners:
        return links
    listed = set()
    resolver = export.Exceptions()
    for family in ("customers", "jobs", "estimates"):
        info = latest["families"][family]
        require(
            info["method"] == "GET" and info["complete_pagination"] is True
            and info["page_count"] == len(info["pages"]),
            "incomplete current work inventory",
        )
        seen = set()
        for entry, page in enumerate(info["pages"]):
            name = f"page-{entry + 1:04d}.json"
            require(
                Path(page["file"]).name == name and page["status"] == 200,
                "unexpected current work page",
            )
            artifact = page["sha256"]
            rows = pinned(current / "raw" / family / name, artifact)[family]
            require(len(rows) == page["count"], "current work page count")
            for index, row in enumerate(rows):
                providers.add(row["company_id"])
                key = row["id"]
                require(
                    isinstance(key, str) and key.strip() and key not in seen,
                    "ambiguous current work identity",
                )
                seen.add(key)
                if family == "customers":
                    listed.add(source.sha(key.encode()))
                    continue
                parent = source.work_customer_id(row)
                if parent is None:
                    if not single:
                        evidence = export.digest(resolver.ref(source.CURRENT, family, key, artifact, row))
                        require(evidence in unassigned, "missing unassigned work evidence")
                        unassigned.remove(evidence)
                    continue
                owner = source.sha(parent.encode())
                if owner in listed:
                    continue
                if single and owner not in owners:
                    continue
                require(owner in owners, "unlisted work parent missing from packet")
                links[owners[owner]].append({
                    **resolver.ref(source.CURRENT, family, key, artifact, row),
                    "manifest_entry": entry,
                    "row": index,
                    "customer_id_sha256": owner,
                })
        require(
            len(seen) == info["object_count"] == source.EXPECTED[family],
            "current work inventory mismatch",
        )
    require(single or not unassigned, "unexpected unassigned work evidence")
    require(not listed.intersection(owners), "missing customer is listed")
    require(len(providers) == 1 and all(providers), "provider mismatch")
    return links


def build(old, current, packet, pin, *, selected_case=None, include_current_work=False):
    cases, total = crm_cases(packet, pin)
    excluded = total - len(cases)
    if selected_case is not None:
        cases = [case for case in cases if case["case_id"] == selected_case]
        require(len(cases) == 1, "unknown CRM case")
    earlier = pinned(old / "acquisition-package-manifest.json", source.EARLIER)
    latest = pinned(current / "current-source-manifest.json", source.CURRENT)
    require(
        earlier["request_methods"] == ["GET"] and latest["policy"] == "GET_ONLY",
        "read-only acquisitions required",
    )
    collection = pinned(
        old / "collection-manifest.json", earlier["collection_manifest_sha256"]
    )
    closure = pinned(
        old / "reconciliation/referenced-customer-closure-safe.json",
        earlier["referenced_customer_closure_sha256"],
    )
    visits = pinned(
        old / "relationship-appointments-manifest.json",
        earlier["appointments_manifest_sha256"],
    )
    wanted = defaultdict(set)
    failures = {}
    for case in cases:
        for ref in case["evidence"]:
            key = (
                ref["acquisition_sha256"],
                ref["record_type"],
                ref["artifact_sha256"],
            )
            wanted[key].add(export.digest(ref))
        if case["reason"] == "APPOINTMENT_LOOKUP_FAILED":
            (ref,) = case["evidence"]
            require(
                ref["acquisition_sha256"] == source.EARLIER
                and ref["record_type"] == "jobs"
                and ref["record_id"] not in failures,
                "invalid lookup evidence",
            )
            failures[ref["record_id"]] = case

    providers = set()
    positions = {}
    lookups = {}
    resolver = export.Exceptions()

    def locate(acquisition, family, artifact, path, entry):
        selected = wanted.get((acquisition, family, artifact))
        if not selected:
            return
        document = pinned(path, artifact)
        if family == "unlisted":
            rows = [document]
        elif family == "appointment":
            rows = document["appointments"]
        else:
            rows = document[family]
        refs = (
            (ref for _, ref in resolver.visit_refs(acquisition, artifact, rows))
            if family == "appointment"
            else (resolver.ref(acquisition, family, row["id"], artifact, row) for row in rows)
        )
        for index, ref in enumerate(refs):
            identity = export.digest(ref)
            if identity in selected:
                if include_current_work and family in ("customers", "unlisted"):
                    providers.add(rows[index]["company_id"])
                require(identity not in positions, "ambiguous evidence")
                positions[identity] = {
                    **ref,
                    "manifest_entry": entry,
                    "row": index,
                }

    for family in ("customers", "jobs", "estimates"):
        for index, artifact in enumerate(
            collection["collections"][family]["page_sha256s"]
        ):
            locate(
                source.EARLIER,
                family,
                artifact,
                old / f"raw/{family}/page-{index + 1:04d}.json",
                index,
            )
        for index, item in enumerate(latest["families"][family]["pages"]):
            locate(
                source.CURRENT,
                family,
                item["sha256"],
                current / f"raw/{family}/page-{index + 1:04d}.json",
                index,
            )
    for index, item in enumerate(closure["results"]):
        key = item["customer_native_id_sha256"]
        require(re.fullmatch("[0-9a-f]{64}", key), "invalid detail identity")
        path = old / f"raw/customer-details-referenced-not-listed/{key}.json"
        locate(source.EARLIER, "unlisted", item["response_sha256"], path, index)
    for index, item in enumerate(latest["families"]["appointments"]["results"]):
        name = Path(item["file"]).name
        locate(
            source.CURRENT,
            "appointment",
            item["sha256"],
            current / "raw/appointments" / name,
            index,
        )
    for index, item in enumerate(visits["artifacts"]):
        key = item["job_identity_sha256"]
        require(re.fullmatch("[0-9a-f]{64}", key), "invalid appointment identity")
        original = old / f"raw/job-appointments-2023-plus/{key}.json"
        retry = item["effective_retry_sha256"]
        response = item["response_sha256"]
        if key not in failures:
            if retry and (source.EARLIER, "appointment", retry) in wanted:
                origin = pinned(original, response)
                require(
                    item["http_status"] == 200 and origin.get("http_status") == "retry_exhausted"
                    and source.sha(origin["native_job_id"].encode()) == key and origin.get("response") is None,
                    "appointment retry origin mismatch",
                )
                locate(source.EARLIER, "appointment", retry, old / "raw/job-appointments-retry" / original.name, index)
            elif not retry:
                locate(source.EARLIER, "appointment", response, original, index)
            continue
        case = failures[key]
        require(
            case["case_id"] not in lookups
            and item["http_status"] == 400
            and case["facts"]
            == {
                "http_status": 400,
                "request_timestamp": None,
                "response_sha256": response,
                "retry_sha256": retry,
            },
            "lookup manifest mismatch",
        )
        attempts = [(original, response, "retry_exhausted" if retry else 400)]
        if retry:
            attempts.append(
                (old / f"raw/job-appointments-retry/{key}.json", retry, 400)
            )
        for path, expected, status in attempts:
            doc = pinned(path, expected)
            require(
                source.sha(doc["native_job_id"].encode()) == key
                and doc["http_status"] == status
                and doc["response"] is None,
                "lookup identity mismatch",
            )
        lookups[case["case_id"]] = {
            "manifest_entry": index,
            "response_sha256": response,
            "retry_sha256": retry,
            "request_timestamp": None,
        }
    require(len(lookups) == len(failures), "missing lookup")
    require(len(positions) == sum(map(len, wanted.values())), "missing evidence")
    result = {
        "contract": "twelvehats.crm.source-case-index/v1",
        "packet_sha256": pin,
        "earlier_sha256": source.EARLIER,
        "current_sha256": source.CURRENT,
        "mutation_authority": "none",
        "blocks_ordinary_crm": False,
        "recipients": ["Beacon", "Luminary", "LIA"],
        "index_base": 0,
        "packet_cases": total,
        "excluded_non_crm": excluded,
        "selection": "single" if selected_case is not None else "all_crm",
        "cases": {
            case["case_id"]: {
                "reason": case["reason"],
                "references": [export.digest(ref) for ref in case["evidence"]],
            }
            for case in cases
        },
        "references": positions,
        "failed_lookups": lookups,
    }
    if include_current_work:
        result["current_work_by_case"] = current_work(
            current, latest, cases, providers, single=selected_case is not None
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("packet", "earlier", "current", "output"):
        parser.add_argument("--" + key, required=True, type=Path)
    parser.add_argument("--packet-sha256", required=True)
    parser.add_argument("--case-id", help="Verify and locate a single CRM case")
    parser.add_argument(
        "--include-current-work", action="store_true",
        help="Locate current jobs and estimates for missing customer cases",
    )
    args = parser.parse_args()
    for root in (args.earlier, args.current, Path(__file__).resolve().parents[1]):
        require(
            not args.output.resolve().is_relative_to(root.resolve()),
            "unsafe destination",
        )
    index = build(
        args.earlier,
        args.current,
        args.packet,
        args.packet_sha256,
        selected_case=args.case_id,
        include_current_work=args.include_current_work,
    )
    print(
        source.encode(
            {
                "sha256": export.publish(index, args.output),
                "crm_cases": len(index["cases"]),
                "references": len(index["references"]),
                "failed_lookups": len(index["failed_lookups"]),
                "excluded_non_crm": index["excluded_non_crm"],
            }
        ).decode()
    )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, AttributeError):
        raise SystemExit("Could not verify CRM evidence positions.") from None
