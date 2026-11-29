#!/usr/bin/env python3
"""Reconcile All County Build 1 candidates with read-only HCP exports.

The report is evidence only. It never creates catalog identities, selects a
controlling price, or changes a source file.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

SCHEMA = "twelvehats.pricebook-foundation-reconciliation.v1"
CENT = Decimal("0.01")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalized(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    return re.sub(r"[^a-z0-9]+", "", text)


def _money(value: object) -> Decimal | None:
    text = str(value or "").replace("$", "").replace(",", "").strip()
    if not text:
        return None
    try:
        return Decimal(text).quantize(CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation as error:
        raise ValueError(f"invalid monetary source value: {value!r}") from error


def _read_csv(path: Path, required: set[str]) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        headers = set(reader.fieldnames or ())
        missing = sorted(required.difference(headers))
        if missing:
            raise ValueError(f"{path.name} is missing required columns: {missing}")
        return list(reader)


def _unique_index(
    rows: list[dict[str, str]], fields: tuple[str, ...]
) -> dict[str, tuple[int, ...]]:
    index: dict[str, list[int]] = defaultdict(list)
    for position, row in enumerate(rows):
        for field in fields:
            key = _normalized(row.get(field))
            if key and position not in index[key]:
                index[key].append(position)
    return {key: tuple(positions) for key, positions in index.items()}


def _service_review_links(
    candidates: list[dict[str, Any]], hcp_rows: list[dict[str, str]]
) -> tuple[dict[int, int], dict[str, int]]:
    code_index = _unique_index(hcp_rows, ("task_code",))
    text_index = _unique_index(hcp_rows, ("name", "description"))
    links: dict[int, int] = {}
    methods: dict[str, int] = defaultdict(int)
    ambiguous = 0
    for position, candidate in enumerate(candidates):
        code = _normalized(candidate.get("service_code"))
        code_matches = code_index.get(code, ()) if code else ()
        if len(code_matches) == 1:
            links[position] = code_matches[0]
            methods["exact_code"] += 1
            continue
        text_matches: set[int] = set()
        for field in ("name", "customer_description"):
            key = _normalized(candidate.get(field))
            if key:
                text_matches.update(text_index.get(key, ()))
        if len(text_matches) == 1:
            links[position] = next(iter(text_matches))
            methods["exact_normalized_text"] += 1
        elif len(text_matches) > 1 or len(code_matches) > 1:
            ambiguous += 1
    methods["ambiguous"] = ambiguous
    return links, dict(sorted(methods.items()))


def _material_review_links(
    candidates: list[dict[str, Any]], hcp_rows: list[dict[str, str]]
) -> tuple[dict[int, int], int]:
    signatures: dict[tuple[str, str], list[int]] = defaultdict(list)
    for position, row in enumerate(hcp_rows):
        part = _normalized(row.get("part_number"))
        names = {
            key
            for key in (
                _normalized(row.get("name")),
                _normalized(row.get("description")),
            )
            if key
        }
        for name in names:
            if part and position not in signatures[(part, name)]:
                signatures[(part, name)].append(position)

    links: dict[int, int] = {}
    ambiguous = 0
    for position, candidate in enumerate(candidates):
        part = _normalized(candidate.get("vendor_sku"))
        description = _normalized(candidate.get("description"))
        matches = signatures.get((part, description), ())
        if len(matches) == 1:
            links[position] = matches[0]
        elif len(matches) > 1:
            ambiguous += 1
    return links, ambiguous


def reconcile(
    *,
    build_packet_path: Path,
    hcp_services_path: Path,
    hcp_services_corroboration_path: Path | None,
    hcp_materials_path: Path,
    observed_at: str,
) -> dict[str, object]:
    packet = json.loads(build_packet_path.read_text(encoding="utf-8"))
    build_services = packet["service_candidates"]
    build_materials = packet["vendor_material_import"]["candidates"]
    hcp_services = _read_csv(
        hcp_services_path,
        {"uuid", "name", "description", "price", "cost", "task_code"},
    )
    corroborating_services = None
    if hcp_services_corroboration_path is not None:
        corroborating_services = _read_csv(
            hcp_services_corroboration_path,
            {"uuid", "name", "description", "price", "cost", "task_code"},
        )
    hcp_materials = _read_csv(
        hcp_materials_path,
        {"uuid", "name", "description", "part_number", "price", "cost"},
    )

    service_links, service_methods = _service_review_links(
        build_services, hcp_services
    )
    service_price_equal = 0
    service_price_different = 0
    service_price_unavailable = 0
    for build_position, hcp_position in service_links.items():
        build_price = _money(
            build_services[build_position]["price_candidates"].get("standard")
        )
        hcp_price = _money(hcp_services[hcp_position].get("price"))
        if build_price is None or hcp_price is None:
            service_price_unavailable += 1
        elif build_price == hcp_price:
            service_price_equal += 1
        else:
            service_price_different += 1

    material_links, material_ambiguous = _material_review_links(
        build_materials, hcp_materials
    )
    material_cost_equal = 0
    material_cost_different = 0
    material_cost_unavailable = 0
    for build_position, hcp_position in material_links.items():
        build_cost = _money(build_materials[build_position].get("cost_evidence"))
        hcp_cost = _money(hcp_materials[hcp_position].get("cost"))
        if build_cost is None or hcp_cost is None:
            material_cost_unavailable += 1
        elif build_cost == hcp_cost:
            material_cost_equal += 1
        else:
            material_cost_different += 1

    source_registrations = [
        {
            "source_key": source["source_key"],
            "observed_identity": source["observed_identity"],
            "sha256": source["sha256"],
            "bytes": source["bytes"],
            "authority_classification": source["authority_classification"],
        }
        for source in packet["source_registrations"]
    ]
    linked_hcp_services = set(service_links.values())
    linked_hcp_materials = set(material_links.values())
    duplicate_material_rows = len(build_materials) - int(
        packet["vendor_material_import"]["unique_candidate_identity_count"]
    )
    source_custody: dict[str, object] = {
        "build_packet": {
            "observed_identity": build_packet_path.name,
            "bytes": build_packet_path.stat().st_size,
            "sha256": _sha256(build_packet_path),
        },
        "build_1_registrations": source_registrations,
        "hcp_services": {
            "observed_identity": hcp_services_path.name,
            "bytes": hcp_services_path.stat().st_size,
            "sha256": _sha256(hcp_services_path),
        },
        "hcp_materials": {
            "observed_identity": hcp_materials_path.name,
            "bytes": hcp_materials_path.stat().st_size,
            "sha256": _sha256(hcp_materials_path),
        },
    }
    if (
        hcp_services_corroboration_path is not None
        and corroborating_services is not None
    ):
        commercial_fields = (
            "uuid",
            "category",
            "name",
            "description",
            "price",
            "cost",
            "taxable",
            "unit_of_measure",
            "task_code",
        )
        primary_projection = sorted(
            tuple(row.get(field, "") for field in commercial_fields)
            for row in hcp_services
        )
        corroborating_projection = sorted(
            tuple(row.get(field, "") for field in commercial_fields)
            for row in corroborating_services
        )
        source_custody["hcp_services_corroboration"] = {
            "observed_identity": hcp_services_corroboration_path.name,
            "bytes": hcp_services_corroboration_path.stat().st_size,
            "sha256": _sha256(hcp_services_corroboration_path),
            "commercial_projection_equal": (
                primary_projection == corroborating_projection
            ),
        }

    return {
        "schema": SCHEMA,
        "observed_at": observed_at,
        "mode": "READ_ONLY_EVIDENCE_RECONCILIATION",
        "boundaries": {
            "catalog_items_created": 0,
            "prices_selected_or_activated": 0,
            "source_files_modified": 0,
            "protected_records_mutated": 0,
            "name_only_auto_merge_allowed": False,
            "hcp_prices_authoritative": False,
        },
        "source_custody": source_custody,
        "inventory": {
            "build_1_services": len(build_services),
            "build_1_formula_prices": sum(
                item.get("price_derivation") != "OWNER_OVERRIDE"
                for item in build_services
            ),
            "build_1_explicit_overrides": sum(
                item.get("price_derivation") == "OWNER_OVERRIDE"
                for item in build_services
            ),
            "build_1_material_rows": len(build_materials),
            "build_1_unique_material_identities": int(
                packet["vendor_material_import"]["unique_candidate_identity_count"]
            ),
            "hcp_services": len(hcp_services),
            "hcp_materials": len(hcp_materials),
        },
        "service_reconciliation": {
            "exact_review_links": len(service_links),
            "link_methods": service_methods,
            "build_1_services_requiring_semantic_review": len(build_services)
            - len(service_links),
            "hcp_services_without_exact_build_1_link": len(hcp_services)
            - len(linked_hcp_services),
            "selling_price_equal_on_exact_links": service_price_equal,
            "selling_price_different_on_exact_links": service_price_different,
            "selling_price_unavailable_on_exact_links": service_price_unavailable,
            "disposition": "NO_AUTOMATIC_SERVICE_IDENTITY_MERGE",
        },
        "material_reconciliation": {
            "exact_part_and_description_review_links": len(material_links),
            "unique_hcp_materials_linked": len(linked_hcp_materials),
            "duplicate_build_1_source_rows": duplicate_material_rows,
            "ambiguous_links": material_ambiguous,
            "build_1_rows_without_exact_link": len(build_materials)
            - len(material_links),
            "hcp_materials_without_exact_build_1_link": len(hcp_materials)
            - len(linked_hcp_materials),
            "cost_equal_to_cent": material_cost_equal,
            "cost_different_to_cent": material_cost_different,
            "cost_unavailable": material_cost_unavailable,
            "build_1_customer_prices_present": sum(
                item.get("customer_price") is not None for item in build_materials
            ),
            "disposition": "REUSE_SOURCE_IDENTITY_AFTER_GOVERNED_REVIEW_NO_DUPLICATE_ITEM",
        },
        "authority_disposition": {
            "build_1_service_prices": "OWNER_SOURCE_CANDIDATES_NOT_ACTIVATED",
            "build_1_pricing_policies": "OWNER_REVIEW_REQUIRED",
            "build_1_material_costs": "SOURCE_EVIDENCE_VENDOR_AND_EFFECTIVE_DATE_REQUIRED",
            "hcp_service_prices": "REFERENCE_EVIDENCE_NOT_CONTROLLING_PRICE",
            "hcp_material_prices": "REFERENCE_EVIDENCE_NOT_CONTROLLING_PRICE",
            "missing_cost_rule": "UNKNOWN_NEVER_ZERO",
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-packet", type=Path, required=True)
    parser.add_argument("--hcp-services", type=Path, required=True)
    parser.add_argument("--hcp-services-corroboration", type=Path)
    parser.add_argument("--hcp-materials", type=Path, required=True)
    parser.add_argument("--observed-at", required=True)
    args = parser.parse_args()
    report = reconcile(
        build_packet_path=args.build_packet,
        hcp_services_path=args.hcp_services,
        hcp_services_corroboration_path=args.hcp_services_corroboration,
        hcp_materials_path=args.hcp_materials,
        observed_at=args.observed_at,
    )
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
