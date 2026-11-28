"""Produce a secret-free Price Book recovery inventory from preserved evidence.

The inventory never copies source rows or mutates HCP. It records sealed source
digests, field population counts, unresolved acquisition requirements, and an
optional normalized comparison with a newly located Numbers material source.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any


def file_digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def populated(rows: list[dict[str, Any]], field: str) -> int:
    return sum(row.get(field) not in (None, "", []) for row in rows)


def decimal_total(values: list[object]) -> str:
    return str(sum((Decimal(str(value)) for value in values), start=Decimal(0)))


def normalized_material_projection(rows: list[dict[str, Any]]) -> dict[str, object]:
    fields = (
        "source_name",
        "description",
        "cost_evidence",
        "customer_price",
        "taxable_source_value",
        "unit",
        "material_markup_enabled_source_value",
    )
    return {
        f"{row['candidate_identity']}:{row['source']['row']}": [
            row.get(field) for field in fields
        ]
        for row in rows
    }


def build_inventory(
    configuration: dict[str, Any],
    readiness: dict[str, Any],
    *,
    successor_material_source: Path | None = None,
) -> dict[str, object]:
    services: list[dict[str, Any]] = configuration["service_candidates"]
    materials: list[dict[str, Any]] = configuration["vendor_material_import"][
        "candidates"
    ]
    registrations = configuration["source_registrations"]
    audits = readiness["service_audits"]
    if len(services) != 218 or len(materials) != 361 or len(audits) != 218:
        raise ValueError("Preserved Price Book packet is incomplete.")
    successor: dict[str, object] | None = None
    if successor_material_source is not None:
        # Keep the optional Numbers dependency at the CLI boundary. The preserved
        # packet inventory remains usable in backend qualification without adding
        # the repository's command directory to application import paths.
        from pricebook_allcounty_build import vendor_material_candidates

        parsed = vendor_material_candidates(successor_material_source)
        successor_rows = parsed["candidates"]
        successor = {
            "identity": successor_material_source.name,
            "sha256": file_digest(successor_material_source),
            "bytes": successor_material_source.stat().st_size,
            "row_count": len(successor_rows),
            "unique_candidate_identities": parsed["unique_candidate_identity_count"],
            "duplicate_candidate_identities": parsed["duplicate_candidate_identities"],
            "normalized_projection_matches_preserved": normalized_material_projection(
                successor_rows
            )
            == normalized_material_projection(materials),
            "vendor_identity_admitted": False,
            "disposition": "OWNER_CONFIRMATION_REQUIRED",
        }
    return {
        "contract": "twelvehats.pricebook.source-recovery-inventory.v1",
        "configuration_version": configuration["candidate_configuration_version"],
        "activation_status": configuration["activation_status"],
        "source_registrations": [
            {
                "source_key": row["source_key"],
                "observed_identity": row["observed_identity"],
                "sha256": row["sha256"],
                "bytes": row["bytes"],
                "authority_classification": row["authority_classification"],
            }
            for row in registrations
        ],
        "recovered": {
            "categories": len(configuration["categories"]),
            "services": len(services),
            "service_codes": populated(services, "service_code"),
            "service_names": populated(services, "name"),
            "service_descriptions": populated(services, "customer_description"),
            "service_standard_prices": sum(
                row.get("price_candidates", {}).get("standard") is not None
                for row in services
            ),
            "service_labor_allowances": sum(
                row.get("labor", {}).get("hours") is not None for row in services
            ),
            "service_aggregate_material_costs": sum(
                row.get("material_cost_evidence", {}).get("amount") not in (None, "")
                for row in services
            ),
            "service_tax_classifications_certified": 0,
            "service_tax_reviews_required": len(services),
            "services_safe_for_draft_admission": sum(
                not audit["gates"]["SOURCE_CONFLICT"] for audit in audits
            ),
            "services_held_for_source_conflict": sum(
                audit["gates"]["SOURCE_CONFLICT"] for audit in audits
            ),
            "materials": len(materials),
            "material_unique_source_identities": configuration[
                "vendor_material_import"
            ]["unique_candidate_identity_count"],
            "material_names": populated(materials, "source_name"),
            "material_descriptions": populated(materials, "description"),
            "material_costs": populated(materials, "cost_evidence"),
            "material_customer_prices": populated(materials, "customer_price"),
            "material_tax_flags": sum(
                row.get("taxable_source_value") is not None for row in materials
            ),
            "material_units": populated(materials, "unit"),
            "material_duplicate_rows": sum(
                row.get("review_state") == "DUPLICATE_CANDIDATE" for row in materials
            ),
            "equipment_records": 0,
            "photograph_references": 0,
            "hcp_native_active_inactive_statuses": 0,
        },
        "financial_evidence_totals": {
            "currency": "USD",
            "service_standard_prices": decimal_total(
                [row["price_candidates"]["standard"] for row in services]
            ),
            "service_essential_member_prices": decimal_total(
                [row["price_candidates"]["essential_member"] for row in services]
            ),
            "service_plus_member_prices": decimal_total(
                [row["price_candidates"]["plus_member"] for row in services]
            ),
            "service_premier_member_prices": decimal_total(
                [row["price_candidates"]["premier_member"] for row in services]
            ),
            "service_after_hours_prices": decimal_total(
                [row["price_candidates"]["after_hours"] for row in services]
            ),
            "configured_labor_hours": decimal_total(
                [row["labor"]["hours"] for row in services]
            ),
            "service_aggregate_material_costs": decimal_total(
                [row["material_cost_evidence"]["amount"] for row in services]
            ),
            "service_nonzero_material_cost_records": sum(
                Decimal(str(row["material_cost_evidence"]["amount"])) != 0
                for row in services
            ),
            "vendor_material_costs": decimal_total(
                [row["cost_evidence"] for row in materials]
            ),
        },
        "successor_material_source": successor,
        "hcp_acquisition": {
            "preserved_hcp_pricebook_records": 0,
            "public_api_pricebook_endpoint_documented": False,
            "supported_read_only_method": "AUTHORIZED_HCP_UI_CSV_EXPORT",
            "services_export_required": True,
            "materials_export_required": True,
            "owner_action_required": True,
            "provider_write_authorized": False,
            "reference": "https://help.housecallpro.com/en/articles/7173129-price-book-import-or-export-services-and-materials",
        },
        "unresolved_without_fresh_authorized_source": [
            "HCP-native service and material UUIDs",
            "HCP active/inactive states",
            "HCP item photographs",
            "HCP-only categories or subcategories",
            "equipment records not present in the preserved packet",
            "certified tax classifications",
            "vendor identity for the 361 material rows",
        ],
        "boundaries": {
            "prices_invented": False,
            "costs_invented": False,
            "hcp_mutated": False,
            "protected_financial_records_mutated": False,
            "activation_authorized": False,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration", type=Path, required=True)
    parser.add_argument("--readiness", type=Path, required=True)
    parser.add_argument("--successor-material-source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    inventory = build_inventory(
        json.loads(args.configuration.read_text()),
        json.loads(args.readiness.read_text()),
        successor_material_source=args.successor_material_source,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(inventory, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
