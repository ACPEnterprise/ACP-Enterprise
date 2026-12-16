"""Plan and durably apply retained HCP Customer/Location identity bindings."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from app import main as application_main  # noqa: F401
from app.customer_migration.models import (
    CustomerSourceIdentity,
    ServiceLocationSourceIdentity,
)
from app.customers.models import Customer, CustomerContact, ServiceLocation
from app.database.session import AsyncSessionFactory
from app.operational_migration.hcp_historical_identity_application import (
    APPLICATION_CONTRACT,
    HistoricalIdentityBridgeApplication,
)
from app.operational_migration.hcp_historical_identity_bridge import (
    AddressEvidence,
    BridgeDisposition,
    CanonicalCustomerEvidence,
    CanonicalLocationEvidence,
    CustomerBridgeDecision,
    HistoricalIdentityBridgePlan,
    LocationBridgeDecision,
    SourceCustomerEvidence,
    classify_customer_claims,
)
from app.operational_migration.hcp_historical_identity_bridge import (
    _address as normalized_address,
)
from app.operational_migration.hcp_historical_identity_bridge import (
    _digest as bridge_digest,
)
from app.operational_migration.hcp_historical_identity_bridge import (
    _email as normalized_email,
)
from app.operational_migration.hcp_historical_identity_bridge import (
    _phone as normalized_phone,
)
from app.operational_migration.hcp_historical_identity_bridge import (
    _text as normalized_text,
)
from app.operational_migration.models import (
    HcpMigrationMasterRun,
    HcpSource4NativeBindingEvidence,
)
from app.platform.company.models import Company  # noqa: F401
from sqlalchemy import select

AUTHORITY_CONTRACT = "hcp-historical-identity-bridge-authority/v1"


@dataclass(frozen=True, slots=True)
class BridgeAuthority:
    contract: str
    master_run_id: str
    company_id: str
    branch_id: str
    package_digest: str
    acquisition_cutoff: str
    source_root_digest: str
    digest: str

    @classmethod
    def load(
        cls,
        path: Path,
        *,
        source_root: Path,
        expected_digest: str,
    ) -> BridgeAuthority:
        root = _trusted_directory(source_root)
        authority_path = _trusted_file(path)
        value = json.loads(authority_path.read_bytes())
        if not isinstance(value, dict):
            raise TypeError("identity bridge authority must be an object")
        authority = cls(**value)
        payload = asdict(authority)
        observed = payload.pop("digest")
        calculated = bridge_digest(payload)
        if (
            authority.contract != AUTHORITY_CONTRACT
            or observed != calculated
            or observed != expected_digest
        ):
            raise ValueError("identity bridge authority digest mismatch")
        if authority.source_root_digest != _source_root_digest(root):
            raise ValueError("identity bridge source root digest mismatch")
        try:
            cutoff = datetime.fromisoformat(
                authority.acquisition_cutoff.replace("Z", "+00:00")
            )
        except ValueError as error:
            raise ValueError("identity bridge acquisition cutoff is invalid") from error
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise ValueError("identity bridge acquisition cutoff is invalid")
        return authority


def _trusted_directory(path: Path) -> Path:
    if path.is_symlink():
        raise ValueError("identity bridge source root must not be a symlink")
    resolved = path.resolve(strict=True)
    if not resolved.is_dir():
        raise ValueError("identity bridge source root must be a directory")
    return resolved


def _trusted_file(path: Path) -> Path:
    if path.is_symlink():
        raise ValueError("identity bridge evidence must not be a symlink")
    resolved = path.resolve(strict=True)
    if not resolved.is_file():
        raise ValueError("identity bridge evidence must be a regular file")
    return resolved


def _source_files(root: Path) -> tuple[Path, ...]:
    raw = root / "raw"
    if raw.is_symlink() or not raw.is_dir():
        raise ValueError("identity bridge raw source directory is unavailable")
    files: list[Path] = []
    for path in sorted(raw.glob("*/*.json")):
        trusted = _trusted_file(path)
        if not trusted.is_relative_to(root):
            raise ValueError("identity bridge source file escapes the source root")
        files.append(trusted)
    if not files:
        raise ValueError("identity bridge source root contains no JSON evidence")
    return tuple(files)


def _source_root_digest(root: Path) -> str:
    root = _trusted_directory(root)
    digest = hashlib.sha256()
    for path in _source_files(root):
        relative = path.relative_to(root).as_posix().encode()
        body = path.read_bytes()
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(len(body).to_bytes(8, "big"))
        digest.update(body)
    return digest.hexdigest()


def _rows(root: Path, family: str) -> Iterator[dict[str, Any]]:
    for path in sorted((root / "raw" / family).glob("*.json")):
        trusted = _trusted_file(path)
        if not trusted.is_relative_to(root):
            raise ValueError("identity bridge source file escapes the source root")
        payload = json.loads(trusted.read_bytes())
        if not isinstance(payload, dict) or not isinstance(payload.get(family), list):
            raise TypeError(f"identity bridge {family} evidence is malformed")
        for row in payload.get(family, []):
            if not isinstance(row, dict):
                raise TypeError(f"identity bridge {family} row is malformed")
            if family == "appointments" and path.stem.startswith("job-"):
                row = {**row, "_parent_job_id": path.stem.removeprefix("job-")}
            yield row


def _address(row: dict[str, Any], identity: str) -> AddressEvidence:
    return AddressEvidence(
        identity,
        str(row.get("street") or row.get("address_line_1") or ""),
        row.get("street_line_2") or row.get("address_line_2"),
        str(row.get("city") or ""),
        str(row.get("state") or ""),
        str(row.get("zip") or row.get("postal_code") or ""),
    )


def _identity_evidence_digest(
    source: SourceCustomerEvidence,
    candidates: tuple[CanonicalCustomerEvidence, ...],
) -> str:
    return bridge_digest(
        {
            "source": asdict(source),
            "canonical_candidates": tuple(asdict(item) for item in candidates),
        }
    )


def _strong_dimensions(
    source: SourceCustomerEvidence,
    target: CanonicalCustomerEvidence,
) -> set[str]:
    dimensions: set[str] = set()
    source_name = normalized_text(source.display_name)
    target_name = normalized_text(target.display_name)
    if source_name and target_name and source_name == target_name:
        dimensions.add("name")
    source_email = normalized_email(source.email)
    target_email = normalized_email(target.email)
    if source_email and target_email and source_email == target_email:
        dimensions.add("email")
    source_phones = {
        normalized_phone(item)
        for item in source.phones
        if len(normalized_phone(item)) >= 7
    }
    target_phones = {
        normalized_phone(item)
        for item in target.phones
        if len(normalized_phone(item)) >= 7
    }
    if source_phones & target_phones:
        dimensions.add("phone")
    source_addresses = {
        normalized_address(item)
        for item in source.locations
        if _meaningful_address(item)
    }
    target_addresses = {
        normalized_address(item.address)
        for item in target.locations
        if _meaningful_address(item.address)
    }
    if source_addresses & target_addresses:
        dimensions.add("address")
    return dimensions


def _meaningful_address(value: AddressEvidence) -> bool:
    return bool(
        normalized_text(value.line1)
        and normalized_text(value.city)
        and normalized_text(value.state)
        and normalized_text(value.postal_code)
    )


def _strongly_qualified(dimensions: set[str]) -> bool:
    return ("address" in dimensions and bool(dimensions & {"email", "phone"})) or {
        "email",
        "phone",
    }.issubset(dimensions)


def _held_decision(
    source: SourceCustomerEvidence,
    candidates: tuple[CanonicalCustomerEvidence, ...],
    *,
    disposition: BridgeDisposition,
    reason: str,
    dimensions: tuple[str, ...] = (),
) -> CustomerBridgeDecision:
    evidence_digest = _identity_evidence_digest(source, candidates)
    return CustomerBridgeDecision(
        source_customer_id=source.source_customer_id,
        native_customer_id=None,
        disposition=disposition,
        evidence_dimensions=dimensions,
        candidate_native_ids=tuple(
            sorted(item.native_customer_id for item in candidates)
        ),
        locations=(),
        reason=f"{reason}; identity_evidence_sha256={evidence_digest}",
    )


def _seal_decision_evidence(
    decision: CustomerBridgeDecision,
    source: SourceCustomerEvidence,
    candidates: tuple[CanonicalCustomerEvidence, ...],
) -> CustomerBridgeDecision:
    evidence_digest = _identity_evidence_digest(source, candidates)
    return replace(
        decision,
        reason=f"{decision.reason}; identity_evidence_sha256={evidence_digest}",
    )


def _harden_location_decisions(
    decision: CustomerBridgeDecision,
    source: SourceCustomerEvidence,
    target: CanonicalCustomerEvidence | None,
    reserved_locations: dict[str, str],
) -> CustomerBridgeDecision:
    if target is None or not decision.locations:
        return decision
    source_locations = {item.source_location_id: item for item in source.locations}
    target_locations = {item.native_location_id: item for item in target.locations}
    hardened: list[LocationBridgeDecision] = []
    for item in decision.locations:
        source_location = source_locations[item.source_location_id]
        target_location = target_locations.get(item.native_location_id or "")
        reserved_customer = reserved_locations.get(item.source_location_id)
        if reserved_customer and reserved_customer != target.native_customer_id:
            item = replace(
                item,
                native_location_id=None,
                disposition=BridgeDisposition.AMBIGUOUS,
                reason="SOURCE.4 Location identity is reserved by another Customer",
            )
        elif item.disposition is BridgeDisposition.CORROBORATED_EXACT and (
            not _meaningful_address(source_location)
            or target_location is None
            or not _meaningful_address(target_location.address)
        ):
            item = replace(
                item,
                native_location_id=None,
                disposition=BridgeDisposition.QUARANTINED,
                reason="blank Location address cannot corroborate identity",
            )
        hardened.append(item)
    return replace(decision, locations=tuple(hardened))


def _harden_plan(
    *,
    source: tuple[SourceCustomerEvidence, ...],
    canonical: tuple[CanonicalCustomerEvidence, ...],
) -> HistoricalIdentityBridgePlan:
    """Fail closed on collisions before the legacy application can mutate state."""
    source_ids = [item.source_customer_id for item in source]
    if any(not item.strip() for item in source_ids):
        raise ValueError("source Customer identities must not be blank")
    if len(source_ids) != len(set(source_ids)):
        raise ValueError("source Customer identities must be unique")
    by_source = {item.source_customer_id: item for item in source}
    by_native = {item.native_customer_id: item for item in canonical}
    if any(not item.strip() for item in by_native):
        raise ValueError("canonical Customer identities must not be blank")
    if len(by_native) != len(canonical):
        raise ValueError("canonical Customer identities must be unique")
    native_location_owners: defaultdict[str, list[str]] = defaultdict(list)
    for customer in canonical:
        for location in customer.locations:
            if not location.native_location_id.strip():
                raise ValueError(
                    "canonical native Location identities must not be blank"
                )
            native_location_owners[location.native_location_id].append(
                customer.native_customer_id
            )
    if any(len(owners) > 1 for owners in native_location_owners.values()):
        raise ValueError("canonical native Location identities must be globally unique")
    source_location_owners: defaultdict[str, list[str]] = defaultdict(list)
    for customer in source:
        for location in customer.locations:
            if not location.source_location_id.strip():
                raise ValueError("source Location identities must not be blank")
            source_location_owners[location.source_location_id].append(
                customer.source_customer_id
            )
    shared_source_locations = {
        location_id
        for location_id, owners in source_location_owners.items()
        if len(owners) > 1
    }
    reserved_location_owners: defaultdict[str, list[str]] = defaultdict(list)
    for customer in canonical:
        for location in customer.locations:
            for source_id in location.existing_source_ids:
                if not source_id.strip():
                    raise ValueError(
                        "canonical Location source identities must not be blank"
                    )
                reserved_location_owners[source_id].append(customer.native_customer_id)
    conflicting_reservations = {
        source_id
        for source_id, owners in reserved_location_owners.items()
        if len(set(owners)) > 1 or len(owners) > 1
    }
    reserved_locations = {
        source_id: owners[0]
        for source_id, owners in reserved_location_owners.items()
        if source_id not in conflicting_reservations
    }
    held_location_sources = shared_source_locations | conflicting_reservations
    held_source_customers = {
        customer.source_customer_id
        for customer in source
        if any(
            location.source_location_id in held_location_sources
            for location in customer.locations
        )
    }
    individual: dict[str, CustomerBridgeDecision] = {}
    for decision in classify_customer_claims(source=source, canonical=canonical):
        item = by_source[decision.source_customer_id]
        candidates = tuple(
            by_native[candidate]
            for candidate in decision.candidate_native_ids
            if candidate in by_native
        )
        if decision.disposition is BridgeDisposition.CORROBORATED_EXACT:
            target = by_native.get(decision.native_customer_id or "")
            dimensions = _strong_dimensions(item, target) if target else set()
            if target is None or not _strongly_qualified(dimensions):
                decision = _held_decision(
                    item,
                    candidates,
                    disposition=BridgeDisposition.QUARANTINED,
                    reason="candidate lacks two strong independent exact dimensions",
                    dimensions=tuple(sorted(dimensions)),
                )
            else:
                decision = replace(
                    decision, evidence_dimensions=tuple(sorted(dimensions))
                )
        if item.source_customer_id in held_source_customers:
            decision = _held_decision(
                item,
                candidates,
                disposition=BridgeDisposition.AMBIGUOUS,
                reason="source Location identity is duplicated or inconsistently reserved",
                dimensions=decision.evidence_dimensions,
            )
        target = by_native.get(decision.native_customer_id or "")
        decision = _harden_location_decisions(
            decision, item, target, reserved_locations
        )
        individual[item.source_customer_id] = decision

    claimants: defaultdict[str, list[str]] = defaultdict(list)
    for source_id, decision in individual.items():
        for target in decision.candidate_native_ids:
            claimants[target].append(source_id)

    hardened: list[CustomerBridgeDecision] = []
    duplicates_prevented = 0
    for source_id in sorted(individual):
        item = by_source[source_id]
        decision = individual[source_id]
        collision_targets = tuple(
            target
            for target in decision.candidate_native_ids
            if len(claimants[target]) > 1
            or (
                decision.disposition is not BridgeDisposition.ALREADY_BOUND
                and bool(by_native[target].existing_source_ids)
            )
        )
        if collision_targets and decision.disposition not in {
            BridgeDisposition.ALREADY_BOUND,
        }:
            duplicates_prevented += 1
            candidates = tuple(by_native[target] for target in collision_targets)
            decision = _held_decision(
                item,
                candidates,
                disposition=BridgeDisposition.AMBIGUOUS,
                reason="multiple retained Customers claim one canonical Customer",
                dimensions=decision.evidence_dimensions,
            )
        else:
            candidates = tuple(
                by_native[target]
                for target in decision.candidate_native_ids
                if target in by_native
            )
            decision = _seal_decision_evidence(decision, item, candidates)
        hardened.append(decision)

    counts = Counter(item.disposition for item in hardened)
    bridged = sum(
        counts[item]
        for item in (
            BridgeDisposition.EXACT_LINEAGE,
            BridgeDisposition.CORROBORATED_EXACT,
            BridgeDisposition.ALREADY_BOUND,
        )
    )
    payload = {
        "contract": "hcp-historical-identity-bridge/v1",
        "source_count": len(hardened),
        "bridged": bridged,
        "quarantined": counts[BridgeDisposition.QUARANTINED],
        "ambiguous": counts[BridgeDisposition.AMBIGUOUS],
        "duplicates_prevented": duplicates_prevented,
        "unexplained": 0,
        "decisions": tuple(hardened),
    }
    plan = HistoricalIdentityBridgePlan(**payload, digest=bridge_digest(payload))
    plan.verify()
    return plan


async def run(
    root: Path,
    *,
    apply: bool,
    master_run_id: UUID,
    authority_manifest: Path,
    expected_authority_digest: str,
) -> dict[str, object]:
    root = _trusted_directory(root)
    authority = BridgeAuthority.load(
        authority_manifest,
        source_root=root,
        expected_digest=expected_authority_digest,
    )
    if authority.master_run_id != str(master_run_id):
        raise ValueError("identity bridge authority master run mismatch")
    source_jobs = list(_rows(root, "jobs"))
    job_addresses: defaultdict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for job in source_jobs:
        customer_id = str((job.get("customer") or {}).get("id") or "")
        address = job.get("address") or {}
        if customer_id and address.get("id"):
            job_addresses[customer_id][str(address["id"])] = address
    source = tuple(
        SourceCustomerEvidence(
            str(row["id"]),
            " ".join(
                part for part in (row.get("first_name"), row.get("last_name")) if part
            )
            or str(row.get("company") or ""),
            row.get("email"),
            tuple(
                str(value)
                for value in (
                    row.get("mobile_number"),
                    row.get("home_number"),
                    row.get("work_number"),
                )
                if value
            ),
            tuple(
                _address(item, identity)
                for identity, item in {
                    **job_addresses[str(row["id"])],
                    **{
                        str(item["id"]): item
                        for item in row.get("addresses") or []
                        if item.get("id")
                    },
                }.items()
            ),
        )
        for row in _rows(root, "customers")
    )
    async with AsyncSessionFactory() as session:
        master = await session.scalar(
            select(HcpMigrationMasterRun).where(
                HcpMigrationMasterRun.id == master_run_id
            )
        )
        if master is None:
            raise RuntimeError("HCP master run is unavailable")
        if (
            authority.company_id != str(master.company_id)
            or authority.branch_id != str(master.branch_id)
            or authority.package_digest != master.package_digest
        ):
            raise ValueError("identity bridge authority does not bind the master run")
        customers = (
            await session.scalars(
                select(Customer)
                .join(
                    CustomerSourceIdentity,
                    (CustomerSourceIdentity.customer_id == Customer.id)
                    & CustomerSourceIdentity.source_system.in_(
                        ("housecall_pro", "housecall_pro_source4")
                    ),
                )
                .where(
                    Customer.company_id == master.company_id,
                    CustomerSourceIdentity.company_id == master.company_id,
                    CustomerSourceIdentity.branch_id == master.branch_id,
                )
                .distinct()
            )
        ).all()
        customer_ids = [row.id for row in customers]
        contacts = (
            await session.scalars(
                select(CustomerContact).where(
                    CustomerContact.customer_id.in_(customer_ids)
                )
            )
        ).all()
        locations = (
            await session.scalars(
                select(ServiceLocation).where(
                    ServiceLocation.customer_id.in_(customer_ids)
                )
            )
        ).all()
        location_ids = [row.id for row in locations]
        location_identities = (
            await session.scalars(
                select(ServiceLocationSourceIdentity).where(
                    ServiceLocationSourceIdentity.company_id == master.company_id,
                    ServiceLocationSourceIdentity.branch_id == master.branch_id,
                    ServiceLocationSourceIdentity.service_location_id.in_(location_ids),
                    ServiceLocationSourceIdentity.source_system
                    == "housecall_pro_source4",
                )
            )
        ).all()
        identities = (
            await session.scalars(
                select(CustomerSourceIdentity).where(
                    CustomerSourceIdentity.company_id == master.company_id,
                    CustomerSourceIdentity.branch_id == master.branch_id,
                    CustomerSourceIdentity.customer_id.in_(customer_ids),
                )
            )
        ).all()
        by_contact: defaultdict[UUID, list[CustomerContact]] = defaultdict(list)
        by_location: defaultdict[UUID, list[ServiceLocation]] = defaultdict(list)
        by_identity: defaultdict[UUID, list[str]] = defaultdict(list)
        by_location_identity: defaultdict[UUID, list[str]] = defaultdict(list)
        for contact in contacts:
            by_contact[contact.customer_id].append(contact)
        for location in locations:
            by_location[location.customer_id].append(location)
        for identity in identities:
            if identity.source_system == "housecall_pro_source4":
                by_identity[identity.customer_id].append(identity.source_customer_id)
        for location_identity in location_identities:
            by_location_identity[location_identity.service_location_id].append(
                location_identity.source_location_id
            )
        canonical = tuple(
            CanonicalCustomerEvidence(
                str(customer.id),
                customer.display_name,
                customer.email
                or next(
                    (item.email for item in by_contact[customer.id] if item.email),
                    None,
                ),
                tuple(
                    value
                    for value in (
                        customer.primary_phone,
                        customer.secondary_phone,
                        *(item.mobile_phone for item in by_contact[customer.id]),
                        *(item.office_phone for item in by_contact[customer.id]),
                    )
                    if value
                ),
                tuple(
                    CanonicalLocationEvidence(
                        str(item.id),
                        AddressEvidence(
                            "",
                            item.address,
                            item.address_line_2,
                            item.city,
                            item.state,
                            item.postal_code,
                        ),
                        tuple(by_location_identity[item.id]),
                    )
                    for item in by_location[customer.id]
                ),
                tuple(by_identity[customer.id]),
            )
            for customer in customers
        )
        plan = _harden_plan(source=source, canonical=canonical)
        result = None
        if apply:
            from app.customer_migration.models import CustomerMigrationRun

            customer_run = await session.scalar(
                select(CustomerMigrationRun).where(
                    CustomerMigrationRun.master_run_id == master.id,
                    CustomerMigrationRun.company_id == master.company_id,
                    CustomerMigrationRun.branch_id == master.branch_id,
                )
            )
            if customer_run is None:
                raise RuntimeError("SOURCE.4 Customer run is unavailable")
            application = HistoricalIdentityBridgeApplication(
                company_id=master.company_id,
                branch_id=master.branch_id,
                master_run_id=master.id,
                customer_run_id=customer_run.id,
                package_digest=master.package_digest,
            )
            async with session.begin_nested():
                result = await application.apply(session, plan)
            await session.commit()
        dispositions: defaultdict[str, int] = defaultdict(int)
        for item in plan.decisions:
            dispositions[item.disposition.value] += 1
        richard = [
            item
            for item in plan.decisions
            if item.source_customer_id == "cus_4c14fc784bea4c2692995823a75c8deb"
        ]
        new_customer_ids = set(
            (
                await session.scalars(
                    select(HcpSource4NativeBindingEvidence.source4_source_id).where(
                        HcpSource4NativeBindingEvidence.company_id == master.company_id,
                        HcpSource4NativeBindingEvidence.branch_id == master.branch_id,
                        HcpSource4NativeBindingEvidence.master_run_id == master.id,
                        HcpSource4NativeBindingEvidence.package_digest == master.package_digest,
                        HcpSource4NativeBindingEvidence.domain == "customer",
                        HcpSource4NativeBindingEvidence.evidence["contract"].astext
                        == APPLICATION_CONTRACT,
                    )
                )
            ).all()
        )
        category: dict[str, str] = {}
        for item in plan.decisions:
            category[item.source_customer_id] = (
                "newly_bound"
                if item.source_customer_id in new_customer_ids
                else "already_bound"
                if item.native_customer_id
                else "ambiguous"
                if item.disposition.value == "AMBIGUOUS"
                else "unmatched"
            )
        source_by_id = {item.source_customer_id: item for item in source}
        domains: dict[str, dict[str, int]] = {}
        new_location_ids = set(
            (
                await session.scalars(
                    select(HcpSource4NativeBindingEvidence.source4_source_id).where(
                        HcpSource4NativeBindingEvidence.company_id == master.company_id,
                        HcpSource4NativeBindingEvidence.branch_id == master.branch_id,
                        HcpSource4NativeBindingEvidence.master_run_id == master.id,
                        HcpSource4NativeBindingEvidence.package_digest == master.package_digest,
                        HcpSource4NativeBindingEvidence.domain == "service_location",
                        HcpSource4NativeBindingEvidence.evidence["contract"].astext
                        == APPLICATION_CONTRACT,
                    )
                )
            ).all()
        )
        location_counts: defaultdict[str, int] = defaultdict(int)
        for item in plan.decisions:
            source_locations = source_by_id[item.source_customer_id].locations
            if category[item.source_customer_id] in {"ambiguous", "unmatched"}:
                location_counts[category[item.source_customer_id]] += len(
                    source_locations
                )
                continue
            for location_decision in item.locations:
                if location_decision.native_location_id is None:
                    location_counts[
                        "ambiguous"
                        if location_decision.disposition.value == "AMBIGUOUS"
                        else "unmatched"
                    ] += 1
                elif location_decision.source_location_id in new_location_ids:
                    location_counts["newly_bound"] += 1
                else:
                    location_counts["already_bound"] += 1
        location_source = sum(len(item.locations) for item in source)
        domains["locations"] = {
            "source": location_source,
            "already_bound": location_counts["already_bound"],
            "newly_bound": location_counts["newly_bound"],
            "ambiguous": location_counts["ambiguous"],
            "quarantined": 0,
            "unmatched": location_counts["unmatched"],
            "duplicates_prevented": 0,
            "unexplained": location_source - sum(location_counts.values()),
        }
        jobs = source_jobs
        job_customer = {
            str(item["id"]): str((item.get("customer") or {}).get("id") or "")
            for item in jobs
        }
        domain_rows: dict[str, list[str]] = {
            "jobs": [job_customer.get(str(item.get("id")), "") for item in jobs],
            "appointments": [
                job_customer.get(
                    str(
                        item.get("_parent_job_id")
                        or item.get("job_id")
                        or (item.get("job") or {}).get("id")
                    ),
                    "",
                )
                for item in _rows(root, "appointments")
            ],
            "estimates": [
                str((item.get("customer") or {}).get("id") or "")
                for item in _rows(root, "estimates")
            ],
        }
        invoices = list(_rows(root, "invoices"))
        domain_rows["invoices"] = [
            job_customer.get(str(item.get("job_id")), "") for item in invoices
        ]
        domain_rows["payments"] = [
            job_customer.get(str(item.get("job_id")), "")
            for item in invoices
            for _payment in item.get("payments") or []
        ]
        domain_rows["refunds"] = [
            job_customer.get(str(item.get("job_id")), "")
            for item in invoices
            for _refund in item.get("refunds") or []
        ]
        for domain, parents in domain_rows.items():
            counts: defaultdict[str, int] = defaultdict(int)
            for parent in parents:
                counts[category.get(parent, "unmatched")] += 1
            domains[domain] = {
                "source": len(parents),
                "already_bound": counts["already_bound"],
                "newly_bound": counts["newly_bound"],
                "ambiguous": counts["ambiguous"],
                "quarantined": 0,
                "unmatched": counts["unmatched"],
                "duplicates_prevented": 0,
                "unexplained": len(parents) - sum(counts.values()),
            }
        metrics = {domain: Counter(parents) for domain, parents in domain_rows.items()}
        native_status = {str(item.id): item.status for item in customers}
        decision_by_id = {item.source_customer_id: item for item in plan.decisions}
        selected: list[str] = ["cus_4c14fc784bea4c2692995823a75c8deb"]

        def add_best(predicate) -> None:
            options = [
                item
                for item in plan.decisions
                if item.source_customer_id not in selected and predicate(item)
            ]
            if options:
                selected.append(
                    max(
                        options,
                        key=lambda item: (
                            metrics["jobs"][item.source_customer_id]
                            + metrics["estimates"][item.source_customer_id]
                            + metrics["invoices"][item.source_customer_id]
                            + metrics["payments"][item.source_customer_id],
                            item.source_customer_id,
                        ),
                    ).source_customer_id
                )

        add_best(lambda item: item.disposition.value == "AMBIGUOUS")
        add_best(lambda item: item.disposition.value == "QUARANTINED")
        add_best(
            lambda item: (
                len(source_by_id[item.source_customer_id].locations) > 1
                and item.native_customer_id is not None
            )
        )
        add_best(
            lambda item: (
                metrics["jobs"][item.source_customer_id] >= 5
                and item.native_customer_id is not None
            )
        )
        add_best(
            lambda item: (
                metrics["estimates"][item.source_customer_id] > 0
                and item.native_customer_id is not None
            )
        )
        add_best(
            lambda item: (
                metrics["invoices"][item.source_customer_id] > 0
                and item.native_customer_id is not None
            )
        )
        add_best(
            lambda item: (
                metrics["payments"][item.source_customer_id] > 0
                and item.native_customer_id is not None
            )
        )
        add_best(
            lambda item: (
                item.native_customer_id is not None
                and native_status.get(item.native_customer_id) == "inactive"
            )
        )
        for item in plan.decisions:
            if len(selected) >= 20:
                break
            if item.source_customer_id not in selected and item.native_customer_id:
                selected.append(item.source_customer_id)
        cohort = []
        for source_id in selected:
            item = decision_by_id[source_id]
            evidence = source_by_id[source_id]
            cohort.append(
                {
                    "source_customer_id": source_id,
                    "name": evidence.display_name,
                    "disposition": category[source_id],
                    "locations": len(evidence.locations),
                    "jobs": metrics["jobs"][source_id],
                    "estimates": metrics["estimates"][source_id],
                    "invoices": metrics["invoices"][source_id],
                    "payments": metrics["payments"][source_id],
                    "canonical_status": native_status.get(
                        item.native_customer_id or ""
                    ),
                }
            )
        return {
            "plan_digest": plan.digest,
            "source": plan.source_count,
            "dispositions": dict(sorted(dispositions.items())),
            "duplicates_prevented": plan.duplicates_prevented,
            "unexplained": plan.unexplained,
            "application": (
                {
                    "customers": asdict(result.customers),
                    "locations": asdict(result.locations),
                }
                if result
                else None
            ),
            "domains": domains,
            "acceptance_cohort": cohort,
            "richard_ratliff": [
                {
                    "disposition": item.disposition.value,
                    "native_customer_id": item.native_customer_id,
                    "evidence_dimensions": item.evidence_dimensions,
                    "locations": len(
                        [
                            location
                            for location in item.locations
                            if location.native_location_id
                        ]
                    ),
                }
                for item in richard
            ],
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--master-run-id", type=UUID, required=True)
    parser.add_argument("--authority-manifest", type=Path, required=True)
    parser.add_argument("--expected-authority-digest", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            asyncio.run(
                run(
                    args.source,
                    apply=args.apply,
                    master_run_id=args.master_run_id,
                    authority_manifest=args.authority_manifest,
                    expected_authority_digest=args.expected_authority_digest,
                )
            ),
            indent=2,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
