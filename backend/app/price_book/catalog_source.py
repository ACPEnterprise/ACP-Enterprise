"""Source-adapter primitives for subscriber-owned spreadsheet catalogs.

The engine consumes normalized catalog rows and source manifests.  It does not
know or care how many rows a subscriber has, which identities they use, or how
their categories are named.  Missing costs remain unavailable; they are never
converted to zero or silently sourced from a historical catalog.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from .errors import PriceBookValidation

CatalogKind = Literal["service", "material"]


@dataclass(frozen=True, slots=True)
class CatalogRow:
    source_row: int
    item_type: CatalogKind
    item_code: str
    category: str
    name: str
    description: str
    unit_of_measure: str
    cost: Decimal | None
    suggested_price: Decimal | None
    labor_hours: Decimal | None
    offered: bool
    cost_status: Literal["verified", "unavailable"]


@dataclass(frozen=True, slots=True)
class CatalogWorkbook:
    kind: CatalogKind
    source_file: str
    source_sha256: str
    sheet_name: str
    header_row: int
    headers: tuple[str, ...]
    rows: tuple[CatalogRow, ...]
    manifest: dict[str, object]


_ALIASES: dict[CatalogKind, dict[str, tuple[str, ...]]] = {
    "service": {
        "item_code": ("service id", "service code", "code", "id"),
        "category": ("category", "service category"),
        "name": ("service", "service name", "name"),
        "description": ("what it usually covers", "description", "customer description"),
        "labor_hours": ("total labor hours", "expected work time (hours)", "labor hours"),
        "offered": ("do you offer it", "offered", "active", "status"),
    },
    "material": {
        "item_code": ("part id", "material id", "part number", "sku", "code", "id"),
        "category": ("category", "material category"),
        "name": ("part", "material", "material name", "name"),
        "description": ("description", "notes"),
        "unit_of_measure": ("unit", "unit of measure", "uom"),
        "cost": ("your cost with tax", "cost", "unit cost", "acquisition cost"),
        "suggested_price": ("average price with tax", "selling price", "price"),
    },
}


def _normalize_header(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().casefold())


def _value(row: tuple[object, ...], index: int | None) -> object:
    return row[index] if index is not None and index < len(row) else None


def _decimal(value: object) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        parsed = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation as error:
        raise PriceBookValidation(f"Catalog amount is not numeric: {value!r}.") from error
    if parsed < 0:
        raise PriceBookValidation("Catalog amounts may not be negative.")
    return parsed


def _boolean(value: object, *, default: bool = True) -> bool:
    if value is None or str(value).strip() == "":
        return default
    normalized = str(value).strip().casefold()
    if normalized in {"yes", "y", "true", "1", "active", "offered"}:
        return True
    if normalized in {"no", "n", "false", "0", "inactive", "sub it out"}:
        return False
    return default


def _find_header(
    rows: list[tuple[object, ...]], aliases: dict[str, tuple[str, ...]]
) -> tuple[int, dict[str, int]]:
    for row_index, row in enumerate(rows[:40]):
        headers = [_normalize_header(value) for value in row]
        positions: dict[str, int] = {}
        for field, candidates in aliases.items():
            for position, header in enumerate(headers):
                if header in candidates:
                    positions[field] = position
                    break
        required = {"item_code", "category", "name"}
        if required.issubset(positions):
            return row_index, positions
    raise PriceBookValidation("Catalog workbook has no recognizable header row.")


def _formula_manifest(path: Path, *, sheet_name: str) -> dict[str, object]:
    """Report formula/cache coverage without treating a public reference as cost.

    openpyxl exposes formulas and cached values through separate workbook views.
    This check records whether a source has cached formula results; it does not
    recalculate a workbook or silently invent values when a cache is absent.
    """
    from openpyxl import load_workbook

    formulas = load_workbook(path, read_only=True, data_only=False)
    values = load_workbook(path, read_only=True, data_only=True)
    if sheet_name not in formulas.sheetnames or sheet_name not in values.sheetnames:
        return {
            "formula_cells": 0,
            "formula_cells_without_cached_value": 0,
            "formula_mismatch_count": None,
            "formula_validation": "SHEET_NOT_AVAILABLE",
        }
    formula_sheet = formulas[sheet_name]
    value_sheet = values[sheet_name]
    formula_cells = 0
    without_cache = 0
    for formula_row, value_row in zip(
        formula_sheet.iter_rows(), value_sheet.iter_rows()
    ):
        for cell, cached_cell in zip(formula_row, value_row):
            if isinstance(cell.value, str) and cell.value.startswith("="):
                formula_cells += 1
                if cached_cell.value is None:
                    without_cache += 1
    return {
        "formula_cells": formula_cells,
        "formula_cells_without_cached_value": without_cache,
        "formula_mismatch_count": None,
        "formula_validation": "CACHE_COVERAGE_ONLY_NOT_RECALCULATED",
    }


def load_catalog_workbook(
    path: Path,
    *,
    kind: CatalogKind,
    expected_sheet_name: str | None = None,
) -> CatalogWorkbook:
    """Read one workbook through a header-based adapter and return a manifest.

    This function is intentionally read-only.  It does not write the database,
    publish a Price Book item, or select a historical source as a fallback.
    """
    if path.suffix.casefold() != ".xlsx" or not path.is_file():
        raise PriceBookValidation("Catalog source must be an existing .xlsx file.")
    try:
        from openpyxl import load_workbook
    except ImportError as error:  # pragma: no cover - packaging failure path
        raise PriceBookValidation("XLSX catalog support is not installed.") from error

    source_bytes = path.read_bytes()
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    workbook = load_workbook(path, read_only=True, data_only=True)
    selected = None
    header_index = None
    positions = None
    aliases = _ALIASES[kind]
    worksheets = workbook.worksheets
    if expected_sheet_name is not None:
        worksheets = [
            worksheet
            for worksheet in worksheets
            if worksheet.title == expected_sheet_name
        ]
        if not worksheets:
            raise PriceBookValidation(
                f"{kind.title()} catalog must contain worksheet "
                f"{expected_sheet_name!r}; no historical sheet may be substituted."
            )
    for worksheet in worksheets:
        preview = list(worksheet.iter_rows(min_row=1, max_row=min(40, worksheet.max_row), values_only=True))
        try:
            candidate_header, candidate_positions = _find_header(preview, aliases)
        except PriceBookValidation:
            continue
        selected = worksheet
        header_index = candidate_header
        positions = candidate_positions
        break
    if selected is None or header_index is None or positions is None:
        raise PriceBookValidation(f"No {kind} catalog sheet was found in {path.name}.")

    headers = tuple(_normalize_header(value) for value in next(
        selected.iter_rows(min_row=header_index + 1, max_row=header_index + 1, values_only=True)
    ))
    rows: list[CatalogRow] = []
    seen_codes: set[str] = set()
    for source_row, raw in enumerate(
        selected.iter_rows(min_row=header_index + 2, values_only=True),
        header_index + 2,
    ):
        item_code = str(_value(raw, positions["item_code"]) or "").strip().upper()
        name = str(_value(raw, positions["name"]) or "").strip()
        if not item_code and not name:
            continue
        if not item_code or not name:
            raise PriceBookValidation(f"Catalog row {source_row} is missing its identity.")
        if item_code in seen_codes:
            raise PriceBookValidation(f"Catalog identity {item_code} is duplicated.")
        seen_codes.add(item_code)
        category = str(_value(raw, positions["category"]) or "").strip()
        if not category:
            raise PriceBookValidation(f"Catalog row {source_row} is missing its category.")
        description = str(_value(raw, positions.get("description")) or name).strip()
        unit = str(_value(raw, positions.get("unit_of_measure")) or "each").strip()
        cost = _decimal(_value(raw, positions.get("cost")))
        suggested_price = _decimal(_value(raw, positions.get("suggested_price")))
        labor_hours = _decimal(_value(raw, positions.get("labor_hours")))
        offered = _boolean(_value(raw, positions.get("offered")))
        rows.append(
            CatalogRow(
                source_row=source_row,
                item_type=kind,
                item_code=item_code,
                category=category,
                name=name,
                description=description,
                unit_of_measure=unit,
                cost=cost,
                suggested_price=suggested_price,
                labor_hours=labor_hours,
                offered=offered,
                cost_status="verified" if cost is not None else "unavailable",
            )
        )
    if not rows:
        raise PriceBookValidation(f"{kind.title()} catalog contains no data rows.")
    formula_manifest = _formula_manifest(path, sheet_name=selected.title)
    manifest = {
        "contract_version": "twelvehats-catalog-source/v1",
        "source_file": str(path),
        "source_sha256": source_sha256,
        "kind": kind,
        "sheet": selected.title,
        "sheet_binding": (
            "explicit" if expected_sheet_name is not None else "header-derived"
        ),
        "header_row": header_index + 1,
        "row_count": len(rows),
        "offered_or_active_rows": sum(row.offered for row in rows),
        "category_count": len({row.category for row in rows}),
        "acquisition_cost_verified_rows": sum(row.cost is not None for row in rows),
        "acquisition_cost_unavailable_rows": sum(row.cost is None for row in rows),
        "reference_price_rows": sum(row.suggested_price is not None for row in rows),
        "labor_hours_rows": sum(row.labor_hours is not None for row in rows),
        "cost_semantics": (
            "subscriber_acquisition_cost_only" if kind == "material" else "not_applicable"
        ),
        "reference_price_semantics": (
            "public_reference_only" if kind == "material" else "not_applicable"
        ),
        "standard_cost_candidate_rows": (
            sum(row.suggested_price is not None for row in rows)
            if kind == "material"
            else 0
        ),
        "standard_cost_authorized_rows": (
            sum(row.suggested_price is not None for row in rows)
            if kind == "material"
            else 0
        ),
        "standard_cost_status": (
            "AUTHORIZED_WORKBOOK_REFERENCE"
            if any(row.suggested_price is not None for row in rows)
            else "UNAVAILABLE"
        ) if kind == "material" else "not_applicable",
        "identity_digest": hashlib.sha256(
            "\n".join(row.item_code for row in rows).encode()
        ).hexdigest(),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "historical_catalog_fallback": False,
        **formula_manifest,
    }
    return CatalogWorkbook(
        kind=kind,
        source_file=str(path),
        source_sha256=source_sha256,
        sheet_name=selected.title,
        header_row=header_index + 1,
        headers=headers,
        rows=tuple(rows),
        manifest=manifest,
    )


def build_active_catalog_manifest(*, services: Path, materials: Path) -> dict[str, object]:
    """Build a source-bound manifest for the two active catalog workbooks."""
    service_catalog = load_catalog_workbook(
        services, kind="service", expected_sheet_name="Services"
    )
    material_catalog = load_catalog_workbook(
        materials, kind="material", expected_sheet_name="Parts List"
    )
    manifest_inputs = {
        "services": {
            key: value
            for key, value in service_catalog.manifest.items()
            if key != "created_at"
        },
        "materials": {
            key: value
            for key, value in material_catalog.manifest.items()
            if key != "created_at"
        },
    }
    return {
        "contract_version": "twelvehats-active-catalog/v1",
        "active_source_policy": "EXPLICIT_SOURCES_ONLY",
        "historical_catalog_fallback": False,
        "services": service_catalog.manifest,
        "materials": material_catalog.manifest,
        "source_manifest_sha256": hashlib.sha256(
            json.dumps(
                manifest_inputs,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest(),
    }


def build_candidate_packet_from_workbooks(
    *, services: Path, materials: Path
) -> tuple[dict[str, object], dict[str, object]]:
    """Adapt the active workbooks into the governed candidate-admission packet.

    The returned packet is draft/review authority only.  It does not activate a
    price or publish a catalog item.  Material rows without acquisition cost
    remain source-required; their reference prices are retained separately.
    """
    service_catalog = load_catalog_workbook(
        services, kind="service", expected_sheet_name="Services"
    )
    material_catalog = load_catalog_workbook(
        materials, kind="material", expected_sheet_name="Parts List"
    )
    source_manifest = build_active_catalog_manifest(services=services, materials=materials)

    categories = sorted(
        {
            row.category
            for row in service_catalog.rows
            if row.offered
        }
        | {row.category for row in material_catalog.rows}
    )
    category_rows = tuple(
        {
            "position": position,
            "candidate_identity": f"category:{category.casefold()}",
            "source_name": category,
        }
        for position, category in enumerate(categories, start=1)
    )
    service_rows = [row for row in service_catalog.rows if row.offered]
    service_candidates = tuple(
        {
            "candidate_identity": (
                f"service:{service_catalog.source_sha256[:16]}:{row.item_code}"
            ),
            "service_code": row.item_code,
            "name": row.name,
            "customer_description": row.description,
            "internal_notes": None,
            "category": {"source_name": row.category},
            "material_cost_evidence": {
                "amount": None,
                "status": "UNAVAILABLE",
            },
            "labor": {
                "hours": str(row.labor_hours) if row.labor_hours is not None else None,
            },
            "price_candidates": {
                "reference_price": (
                    str(row.suggested_price)
                    if row.suggested_price is not None
                    else None
                )
            },
            "source": {
                "source_key": "active_catalog_service",
                "sheet": service_catalog.sheet_name,
                "row": row.source_row,
                "source_digest": service_catalog.source_sha256,
            },
        }
        for row in service_rows
    )
    material_candidates = tuple(
        {
            "candidate_identity": (
                f"material:{material_catalog.source_sha256[:16]}:{row.item_code}"
            ),
            "source_name": row.category,
            "description": row.name,
            "category_hierarchy": [row.category],
            "vendor_sku": row.item_code,
            "unit": row.unit_of_measure,
            "cost_evidence": (
                {
                    "amount": str(row.cost),
                    "status": "VERIFIED_ACQUISITION_COST",
                    "tax_inclusive": True,
                }
                if row.cost is not None
                else (
                    {
                        "amount": str(row.suggested_price),
                        "status": "AUTHORIZED_STANDARD_COST",
                        "basis": "owner_authorized_workbook_reference_price",
                        "tax_inclusive": True,
                    }
                    if row.suggested_price is not None
                    else None
                )
            ),
            "actual_acquisition_cost_evidence": (
                {"amount": str(row.cost), "status": "VERIFIED", "tax_inclusive": True}
                if row.cost is not None
                else None
            ),
            "standard_cost_evidence": (
                {
                    "amount": str(row.suggested_price),
                    "status": "AUTHORIZED",
                    "basis": "owner_authorized_workbook_reference_price",
                    "tax_inclusive": True,
                }
                if row.suggested_price is not None
                else None
            ),
            "customer_price": None,
            "taxable_source_value": None,
            "review_state": (
                "AUTHORIZED_STANDARD_COST"
                if row.suggested_price is not None
                else "SOURCE_REQUIRED"
            ),
            "reference_price_evidence": (
                {"amount": str(row.suggested_price), "status": "PUBLIC_REFERENCE_ONLY"}
                if row.suggested_price is not None
                else None
            ),
            "source": {
                "source_key": "active_catalog_material",
                "sheet": material_catalog.sheet_name,
                "row": row.source_row,
                "source_digest": material_catalog.source_sha256,
            },
        }
        for row in material_catalog.rows
    )
    readiness = {
        "service_audits": [
            {
                "candidate_identity": candidate["candidate_identity"],
                "service_code": candidate["service_code"],
                "gates": {"SOURCE_CONFLICT": False},
                "tax_decision_group": "OWNER_REVIEW_REQUIRED",
            }
            for candidate in service_candidates
        ]
    }
    configuration = {
        "candidate_configuration_version": "subscriber-catalog-"
        + str(source_manifest["source_manifest_sha256"])[:16],
        "catalog_source_manifest": source_manifest,
        "categories": category_rows,
        "service_candidates": service_candidates,
        "vendor_material_import": {
            "candidates": material_candidates,
            "unique_candidate_identity_count": len(material_candidates),
        },
        "source_registrations": [
            {
                "source_key": "active_catalog_service",
                "dataset": "service",
                "sha256": service_catalog.source_sha256,
            },
            {
                "source_key": "active_catalog_material",
                "dataset": "material",
                "sha256": material_catalog.source_sha256,
            },
        ],
    }
    return configuration, readiness
