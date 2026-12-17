"""Produce a private, read-only Intelligence handoff from pinned evidence."""

from __future__ import annotations

import argparse
import os
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

if __package__:
    from . import hcp_customer_history_stage as source
else:
    import hcp_customer_history_stage as source


def digest(value):
    return source.sha(source.encode(value))


class Exceptions:
    def __init__(self):
        self.rows = {}
        self.current = source.CURRENT
        self.earlier = source.EARLIER
        self.contacts = {}
        self.candidates = defaultdict(set)
        self.owners = {}
        self.invoices = {}
        self.visits = defaultdict(list)
        self.jobs = {}
        self.customers = {}
        self.lookup = []
        self.addresses = defaultdict(dict)
        self.missing_job_sites = defaultdict(list)

    def ref(self, acquisition, kind, key, page, row):
        return {
            "source_domain": "housecall_pro",
            "record_type": kind,
            "record_id": source.sha(key.encode()),
            "digest": digest(row),
            "acquisition_sha256": acquisition,
            "artifact_sha256": page,
        }

    def visit_refs(self, acquisition, page, rows):
        # Use a positional identity only where the provider key cannot locate one row.
        keys = [
            row["id"] if isinstance(row, dict) and isinstance(row.get("id"), str)
            and row["id"].strip() else None
            for row in rows
        ]
        counts = Counter(keys)
        for position, (key, row) in enumerate(zip(keys, rows, strict=True)):
            ref = self.ref(acquisition, "appointment", key or "", page, row)
            if key is None or counts[key] > 1:
                ref["record_id"] = digest(["appointment", page, position])
            yield key, ref

    def add(self, code, refs, **facts):
        refs = sorted(
            refs,
            key=lambda ref: (
                ref["acquisition_sha256"],
                ref["record_type"],
                ref["record_id"],
            ),
        )
        identity = digest([code, refs, facts])
        self.rows[identity] = {
            "case_id": identity,
            "reason": code,
            "evidence": refs,
            "facts": facts,
            "status": "OPEN",
            "authority": "REVIEW_ONLY",
            "blocks_ordinary_crm": False,
        }

    def contact_gaps(self, row, ref):
        phones = ("mobile_number", "home_number", "work_number", "phone")
        # An omitted column in a partial export cannot establish absence.
        if all(key in row for key in (*phones[:3], "email")) and all(
            row.get(key) is None or (isinstance(row[key], str) and not row[key].strip())
            for key in (*phones, "email")
        ):
            self.add("CUSTOMER_CHANNELS_ABSENT", [ref])
        repeated = []
        for key in phones:
            value = row.get(key)
            if not isinstance(value, str):
                continue
            digits = "".join(c for c in value if c.isdecimal())
            if len(digits) >= 7 and len(set(digits)) == 1:
                repeated.append(key)
        if repeated:
            self.add("CUSTOMER_PHONE_REPEATED_DIGIT", [ref], fields=sorted(repeated))

    def address_gap(self, code, address, ref):
        # An incomplete service address is review evidence only. Do not infer
        # the original job site from the customer's other properties.
        missing = [
            field for field, value in (
                ("street", address.get("street") or address.get("address")),
                ("city", address.get("city")),
            )
            if not isinstance(value, str) or not value.strip()
        ]
        if missing:
            location = address.get("id")
            facts = {"location_sha256": source.sha(str(location).encode())} if location else {}
            self.add(code, [ref], missing=missing, **facts)

    def observe(self, acq, family, pin, row):
        now = acq == self.current
        if family == "lookup":
            self.lookup.append(row)
            return
        if family == "visits":
            for key, ref in self.visit_refs(acq, pin, row["appointments"]):
                self.visits[acq, key].append((row["job_id"], ref))
            return
        key = row["id"]
        ref = self.ref(acq, family, key, pin, row)
        if family in ("jobs", "estimates"):
            owner = source.work_customer_id(row)
            if owner is None:
                self.add("MISSING_WORK_CUSTOMER_IDENTITY", [ref])
            self.owners[acq, family, key] = (owner, ref)
            if family == "jobs":
                self.jobs[acq, source.sha(key.encode())] = ref
            address = row.get("address")
            if not isinstance(address, dict):
                address = {}
            if now and family == "jobs":
                self.address_gap("JOB_ADDRESS_INCOMPLETE", address, ref)
            loc = address.get("id")
            if isinstance(loc, str) and loc and loc == loc.strip():
                if owner is not None:
                    self.addresses[acq, loc].setdefault(owner, ref)
            elif family == "jobs":
                self.missing_job_sites[key].append(ref)
        elif family == "invoices":
            self.invoices[acq, key] = (row["job_id"], ref)
        elif family in ("customers", "unlisted"):
            self.customers[acq, key] = ref
            fields = (
                "first_name",
                "last_name",
                "company",
                "company_name",
                "customer_number",
                "display_name",
                "mobile_number",
                "work_number",
                "home_number",
                "email",
                "phone",
            )
            self.contacts[acq, key] = {k: row[k] for k in fields if row.get(k)}
            addresses = row.get("addresses")
            for address in addresses if isinstance(addresses, list) else []:
                if not isinstance(address, dict):
                    continue
                if now:
                    self.address_gap("CUSTOMER_ADDRESS_INCOMPLETE", address, ref)
                loc = address.get("id")
                if isinstance(loc, str) and loc and loc == loc.strip():
                    self.addresses[acq, loc].setdefault(key, ref)
            if now:
                self.contact_gaps(row, ref)
                # Provider company_name is shared across the whole HCP account.
                if row.get("company_id") and not any(
                    isinstance(row.get(field), str) and row[field].strip()
                    for field in ("display_name", "first_name", "last_name", "company")
                ):
                    self.add("CUSTOMER_NAME_MISSING", [ref])
                for field, value in self.contacts[acq, key].items():
                    value = str(value).strip().casefold()
                    if field == "email" and "@" in value:
                        self.candidates["email", value].add(key)
                    elif field in (
                        "mobile_number",
                        "home_number",
                        "work_number",
                        "phone",
                    ):
                        digits = "".join(c for c in value if c.isdecimal())
                        if len(digits) == 11 and digits.startswith("1"):
                            digits = digits[1:]
                        if len(digits) >= 7:
                            self.candidates["phone", digits].add(key)

    def finish(self):
        old, new = self.earlier, self.current
        for (acq, key), ref in self.customers.items():
            if acq != old:
                continue
            current = self.customers.get((new, key))
            if not current:
                self.add("MISSING_CURRENT_CUSTOMER", [ref])
                continue
            changed = sorted(
                k
                for k, v in self.contacts[old, key].items()
                if self.contacts[new, key].get(k) != v
            )
            if changed:
                self.add("CONTACT_CHANGED", [ref, current], fields=changed)
        for (channel, _), ids in self.candidates.items():
            if len(ids) > 1:
                self.add(
                    "SHARED_CONTACT_REVIEW",
                    [self.customers[new, i] for i in ids],
                    channel=channel,
                )
        for refs in self.missing_job_sites.values():
            self.add("JOB_LOCATION_ID_MISSING", refs)
        for (acq, location), claims in self.addresses.items():
            if len(claims) > 1:
                self.add(
                    "LOCATION_MULTIPLE_CUSTOMERS",
                    list(claims.values()),
                    location_sha256=source.sha(location.encode()),
                )
            if acq != old:
                continue
            later_claims = self.addresses.get((new, location))
            if not later_claims:
                self.add(
                    "LOCATION_NOT_OBSERVED_LATER",
                    list(claims.values()),
                    location_sha256=source.sha(location.encode()),
                    compared_acquisition_sha256=new,
                )
            elif claims.keys() != later_claims.keys():
                self.add(
                    "LOCATION_PARENT_CHANGED",
                    [*claims.values(), *later_claims.values()],
                    location_sha256=source.sha(location.encode()),
                )
        for (acq, family, key), (owner, ref) in self.owners.items():
            if acq != old:
                continue
            current = self.owners.get((new, family, key))
            if not current:
                self.add("MISSING_CURRENT_PARENT", [ref])
            elif current[0] is not None and owner is not None and current[0] != owner:
                self.add("CUSTOMER_PARENT_CHANGED", [ref, current[1]])
        for (acq, key), (job, ref) in self.invoices.items():
            parent = self.owners.get((acq, "jobs", job))
            if not parent:
                self.add(
                    "INVOICE_JOB_MISSING", [ref], job_sha256=source.sha(job.encode())
                )
            elif acq == old:
                later_job, later = self.invoices[new, key]
                current = self.owners.get((new, "jobs", later_job))
                if later_job != job or not current or current[0] != parent[0]:
                    self.add(
                        "INVOICE_PARENT_CHANGED",
                        [ref, later, parent[1]] + ([current[1]] if current else []),
                    )
        for (acq, key), claims in self.visits.items():
            if key is None:
                for _, ref in claims:
                    self.add("MISSING_APPOINTMENT_IDENTITY", [ref])
            elif len(claims) > 1:
                self.add("CONFLICTING_APPOINTMENT_IDENTITY", [ref for _, ref in claims])
            if acq != old:
                continue
            later = self.visits.get((new, key), [])
            for job, ref in claims:
                earlier = self.owners[old, "jobs", job]
                current = self.owners.get((new, "jobs", job))
                if earlier[0] is None:
                    self.add("APPOINTMENT_CUSTOMER_UNVERIFIED", [ref, earlier[1]])
                elif key is not None and len(claims) == 1 and len(later) <= 1 and (
                    not current or earlier[0] != current[0] or (later and later[0][0] != job)
                ):
                    self.add(
                        "APPOINTMENT_PARENT_CHANGED",
                        [ref, earlier[1]]
                        + ([current[1]] if current else [])
                        + ([later[0][1]] if later else []),
                    )
        for item in self.lookup:
            self.add(
                "APPOINTMENT_LOOKUP_FAILED",
                [self.jobs[old, item["job_identity_sha256"]]],
                http_status=400,
                response_sha256=item["response_sha256"],
                retry_sha256=item["effective_retry_sha256"],
                request_timestamp=None,
            )
        return [self.rows[k] for k in sorted(self.rows)]


def build(earlier, current):
    issues = Exceptions()
    receipt = source.stage(earlier, current, observe=issues.observe)
    cases = issues.finish()
    counts = Counter(row["reason"] for row in cases)
    controls = receipt["counts"]
    held = receipt.get("unassigned_earlier_work", {})
    missing = Counter(
        case["evidence"][0]["record_type"] for case in cases
        if case["reason"] == "MISSING_WORK_CUSTOMER_IDENTITY"
        and case["evidence"][0]["acquisition_sha256"] == source.EARLIER
    )
    source.require(
        all(missing[family] == held.get(family, 0) for family in ("jobs", "estimates"))
        and counts["APPOINTMENT_CUSTOMER_UNVERIFIED"] == held.get("visits", 0),
        "unassigned earlier work inventory mismatch",
    )
    for code, fields in {
        "CONTACT_CHANGED": ["changed_contacts"],
        "MISSING_CURRENT_CUSTOMER": ["earlier_customers"],
        "INVOICE_JOB_MISSING": ["invoices_without_job", "earlier_invoices_without_job"],
        "INVOICE_PARENT_CHANGED": ["held_invoice_parents"],
        "APPOINTMENT_LOOKUP_FAILED": ["failed_direct", "failed_retry"],
    }.items():
        source.require(
            counts[code] == sum(controls.get(field, 0) for field in fields),
            "exception control mismatch",
        )
    return {
        "contract": "twelvehats.crm.source-exceptions/v1",
        "source": receipt,
        "recipients": ["Beacon", "Luminary", "LIA"],
        "scope": "All County",
        "mutation_authority": "none",
        "counts": dict(counts),
        "cases": cases,
    }


def directory_conflicts(root, company_id):
    """Use PYTHONPATH=backend for this separate, sealed-directory export."""
    from app.operational_migration.hcp_customer_source_history import (
        directory_conflict_evidence,
    )

    pin, conflicts, jobs, visits, estimates, locations = directory_conflict_evidence(
        root, expected_company_id=company_id
    )
    queue = Exceptions()
    for family, records in (
        ("customers", conflicts), ("locations", locations), ("jobs", jobs), ("appointments", visits), ("estimates", estimates),
    ):
        for identity, rows in records.items():
            queue.add(rows[0].get("reason", "CONFLICTING_CUSTOMER_PAYLOAD"), [
                {
                    "source_domain": "housecall_pro",
                    "record_type": family,
                    "record_id": identity,
                    "digest": row["digest"],
                    "acquisition_sha256": pin,
                }
                for row in rows
            ])
    cases = sorted(queue.rows.values(), key=lambda row: row["case_id"])
    return {
        "contract": "twelvehats.crm.directory-conflicts/v1",
        "source_manifest_sha256": pin,
        "recipients": ["Beacon", "Luminary", "LIA"],
        "scope": {"company_id": company_id},
        "mutation_authority": "none",
        "counts": dict(Counter(row["reason"] for row in cases)),
        "cases": cases,
    }


def attachment_conflicts(root, company_id, custody, custody_pin):
    """Use PYTHONPATH=backend and a separately pinned custody manifest."""
    from app.operational_migration.hcp_customer_source_history import (
        attachment_conflict_evidence,
    )

    pin, conflicts = attachment_conflict_evidence(
        root, custody, expected_company_id=company_id, custody_pin=custody_pin,
    )
    queue = Exceptions()
    for identity, reason in conflicts.items():
        queue.add(reason, [{
            "source_domain": "housecall_pro",
            "record_type": "attachments",
            "record_id": identity,
            "acquisition_sha256": pin,
            "artifact_sha256": custody_pin,
        }])
    cases = sorted(queue.rows.values(), key=lambda row: row["case_id"])
    return {
        "contract": "twelvehats.crm.attachment-conflicts/v1",
        "source_manifest_sha256": pin,
        "custody_manifest_sha256": custody_pin,
        "recipients": ["Beacon", "Luminary", "LIA"],
        "scope": {"company_id": company_id},
        "mutation_authority": "none",
        "counts": dict(Counter(row["reason"] for row in cases)),
        "cases": cases,
    }


def publish(packet, output):
    output = output.absolute()
    source.require(
        output.resolve() == output
        and not output.exists()
        and output.parent.stat().st_mode & 0o077 == 0,
        "private fresh destination required",
    )
    body = source.encode(packet)
    with tempfile.NamedTemporaryFile(dir=output.parent) as temp:
        temp.write(body)
        temp.flush()
        os.fsync(temp.fileno())
        os.fchmod(temp.fileno(), 0o400)
        os.link(temp.name, output)
    return source.sha(body)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--earlier", type=Path)
    mode.add_argument("--directory-company-id", help="Export sealed customer, job, appointment and estimate conflicts")
    mode.add_argument("--attachment-company-id", help="Verify custody and export held file references")
    parser.add_argument("--custody", type=Path)
    parser.add_argument("--custody-sha256")
    for arg in ("current", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    if args.attachment_company_id is not None:
        if not args.custody or not args.custody_sha256:
            parser.error("Attachment reconciliation requires --custody and --custody-sha256")
    elif args.custody or args.custody_sha256:
        parser.error("Custody options require --attachment-company-id")
    for folder in (args.current, args.earlier, args.custody, Path(__file__).resolve().parents[1]):
        if folder is None:
            continue
        source.require(
            not args.output.resolve().is_relative_to(folder.resolve()),
            "output overlaps input",
        )
    if args.earlier is not None:
        packet = build(args.earlier, args.current)
    elif args.attachment_company_id is not None:
        packet = attachment_conflicts(
            args.current, args.attachment_company_id, args.custody, args.custody_sha256,
        )
    else:
        packet = directory_conflicts(args.current, args.directory_company_id)
    print(
        source.encode(
            {"sha256": publish(packet, args.output), "counts": packet["counts"]}
        ).decode()
    )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, AttributeError):
        raise SystemExit("Unable to verify or publish source exceptions.")
