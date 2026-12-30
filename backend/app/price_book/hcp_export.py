"""Read-only Housecall Pro Price Book export admission.

The adapter preserves HCP UUIDs and commercial values, emits the governed
TwelveHats spreadsheet contract, and never assigns lifecycle authority that is
not present in the export.  Generated rows are drafts only.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

from .errors import PriceBookValidation
from .interchange_contract import HEADERS

DatasetKind = Literal["service", "material"]

SERVICE_CORE_HEADERS = (
    "industry",
    "industry_uuid",
    "category",
    "uuid",
    "name",
    "description",
    "price",
    "cost",
    "taxable",
    "unit_of_measure",
    "task_code",
    "online_booking_enabled",
)
MATERIAL_HEADERS = (
    "category",
    "uuid",
    "name",
    "description",
    "part_number",
    "price",
    "cost",
    "taxable",
    "unit_of_measure",
    "material_markup_enabled",
)
# Historical context only.  These values are never used to validate, select,
# price, or activate a current subscriber catalog.
HISTORICAL_PRIOR_RECOVERY = {
    "service_rows": 218,
    "material_rows": 361,
    "material_unique_candidates": 360,
}


@dataclass(frozen=True, slots=True)
class HcpExportItem:
    dataset: DatasetKind
    source_record: int
    source_uuid: str
    category: str
    name: str
    description: str
    price: Decimal
    cost: Decimal
    taxable: bool
    unit_of_measure: str
    source_unit_of_measure: str | None
    external_code: str | None
    industry: str | None
    industry_uuid: str | None
    online_booking_enabled: bool | None
    material_markup_enabled: bool | None
    labor_allowances: tuple[dict[str, str], ...]
    material_allowances: tuple[dict[str, str], ...]
    limitations: tuple[str, ...]
    evidence_digest: str


@dataclass(frozen=True, slots=True)
class HcpParsedExport:
    dataset: DatasetKind
    source_sha256: str
    items: tuple[HcpExportItem, ...]
    projection_digest: str
    headers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HcpImportBundle:
    normalized_csv: str
    receipt: dict[str, object]


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def parse_hcp_export(payload: bytes, *, dataset: DatasetKind) -> HcpParsedExport:
    source_sha = sha256_bytes(payload)
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise PriceBookValidation("HCP export must be UTF-8 CSV.") from error
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
        headers = tuple(reader.fieldnames or ())
        required = set(
            SERVICE_CORE_HEADERS if dataset == "service" else MATERIAL_HEADERS
        )
        missing = sorted(required.difference(headers))
        if missing:
            raise PriceBookValidation(
                f"HCP {dataset} export is missing columns: {', '.join(missing)}."
            )
        raw_rows = list(reader)
    except csv.Error as error:
        raise PriceBookValidation("HCP export CSV is malformed.") from error

    items: list[HcpExportItem] = []
    identities: set[str] = set()
    for source_record, raw in enumerate(raw_rows, start=2):
        if not any((value or "").strip() for value in raw.values()):
            continue
        source_uuid = _required(raw, "uuid", source_record)
        if source_uuid in identities:
            raise PriceBookValidation(
                f"HCP {dataset} UUID is duplicated at source record {source_record}."
            )
        identities.add(source_uuid)
        category = _required(raw, "category", source_record)
        name = _required(raw, "name", source_record)
        description = (raw.get("description") or "").strip()
        source_unit = (raw.get("unit_of_measure") or "").strip() or None
        unit, unit_known = _unit(source_unit)
        limitations = ["active_status_not_exported", "image_not_exported"]
        if not description:
            description = name
            limitations.append("description_missing_name_used_for_draft")
        if source_unit is None:
            limitations.append("unit_of_measure_missing")
        elif not unit_known:
            limitations.append("unit_of_measure_unrecognized_preserved_verbatim")
        taxable = _boolean(raw.get("taxable"), source_record, "taxable")
        external_field = "task_code" if dataset == "service" else "part_number"
        external_code = (raw.get(external_field) or "").strip() or None
        if external_code is None:
            limitations.append(f"{external_field}_missing")
        online_booking = (
            _optional_boolean(
                raw.get("online_booking_enabled"),
                source_record,
                "online_booking_enabled",
            )
            if dataset == "service"
            else None
        )
        markup = (
            _optional_boolean(
                raw.get("material_markup_enabled"),
                source_record,
                "material_markup_enabled",
            )
            if dataset == "material"
            else None
        )
        labor = tuple(
            parsed
            for key in sorted(
                (key for key in headers if key.startswith("labor_rate_")),
                key=_numbered_header,
            )
            if (parsed := _allowance(raw.get(key), "number_of_hours")) is not None
        )
        materials = tuple(
            parsed
            for key in sorted(
                (key for key in headers if key.startswith("material_")),
                key=_numbered_header,
            )
            if key != "material_markup_enabled"
            and (parsed := _allowance(raw.get(key), "quantity")) is not None
        )
        evidence = {
            "dataset": dataset,
            "source_uuid": source_uuid,
            "category": category,
            "name": name,
            "description": description,
            "price": str(_money(raw.get("price"), source_record, "price")),
            "cost": str(_money(raw.get("cost"), source_record, "cost")),
            "taxable": taxable,
            "unit_of_measure": source_unit,
            "external_code": external_code,
            "industry": (raw.get("industry") or "").strip() or None,
            "industry_uuid": (raw.get("industry_uuid") or "").strip() or None,
            "online_booking_enabled": online_booking,
            "material_markup_enabled": markup,
            "labor_allowances": labor,
            "material_allowances": materials,
        }
        items.append(
            HcpExportItem(
                dataset=dataset,
                source_record=source_record,
                source_uuid=source_uuid,
                category=category,
                name=name,
                description=description,
                price=_money(raw.get("price"), source_record, "price"),
                cost=_money(raw.get("cost"), source_record, "cost"),
                taxable=taxable,
                unit_of_measure=unit,
                source_unit_of_measure=source_unit,
                external_code=external_code,
                industry=(raw.get("industry") or "").strip() or None,
                industry_uuid=(raw.get("industry_uuid") or "").strip() or None,
                online_booking_enabled=online_booking,
                material_markup_enabled=markup,
                labor_allowances=labor,
                material_allowances=materials,
                limitations=tuple(sorted(limitations)),
                evidence_digest=_digest(evidence),
            )
        )
    if not items:
        raise PriceBookValidation(f"HCP {dataset} export contains no item records.")
    projection = tuple(
        _commercial_projection(item)
        for item in sorted(items, key=lambda row: row.source_uuid)
    )
    return HcpParsedExport(
        dataset=dataset,
        source_sha256=source_sha,
        items=tuple(items),
        projection_digest=_digest(projection),
        headers=headers,
    )


def build_hcp_import_bundle(
    *,
    services: bytes,
    materials: bytes,
    draft_effective_at: datetime,
    corroborating_services: bytes | None = None,
) -> HcpImportBundle:
    """Normalize owner-exported HCP records into replay-safe draft rows."""
    if draft_effective_at.tzinfo is None:
        raise PriceBookValidation("Draft effective time must include a timezone.")
    service_source = parse_hcp_export(services, dataset="service")
    material_source = parse_hcp_export(materials, dataset="material")
    corroboration = (
        parse_hcp_export(corroborating_services, dataset="service")
        if corroborating_services is not None
        else None
    )
    if (
        corroboration is not None
        and corroboration.projection_digest != service_source.projection_digest
    ):
        raise PriceBookValidation(
            "HCP service exports disagree on shared commercial fields."
        )

    combined = service_source.items + material_source.items
    item_codes = [_item_code(item) for item in combined]
    if len(item_codes) != len(set(item_codes)):
        raise PriceBookValidation("Normalized HCP item identities are not unique.")
    category_variants: dict[str, Counter[str]] = defaultdict(Counter)
    for item in combined:
        category_key = _normalized(item.category)
        category_variants[category_key][item.category] += 1
    category_names = {
        key: min(values.items(), key=lambda item: (-item[1], item[0]))[0]
        for key, values in category_variants.items()
    }
    category_codes = {key: _category_code(name) for key, name in category_names.items()}

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=HEADERS, lineterminator="\n")
    writer.writeheader()
    for item in combined:
        metadata = {
            "authority": "OWNER_AUTHORIZED_HCP_EXPORT",
            "source_dataset": item.dataset,
            "source_category": item.category,
            "source_uuid": item.source_uuid,
            "source_record": item.source_record,
            "source_sha256": service_source.source_sha256
            if item.dataset == "service"
            else material_source.source_sha256,
            "evidence_digest": item.evidence_digest,
            "external_code": item.external_code,
            "industry": item.industry,
            "industry_uuid": item.industry_uuid,
            "online_booking_enabled": item.online_booking_enabled,
            "material_markup_enabled": item.material_markup_enabled,
            "labor_allowances": item.labor_allowances,
            "material_allowances": item.material_allowances,
            "source_unit_of_measure": item.source_unit_of_measure,
            "limitations": item.limitations,
        }
        internal = json.dumps(metadata, sort_keys=True, separators=(",", ":"))
        if len(internal) > 4000:
            raise PriceBookValidation(
                f"HCP source metadata exceeds the item limit at record {item.source_record}."
            )
        writer.writerow(
            {
                "category_code": category_codes[_normalized(item.category)],
                "category_name": category_names[_normalized(item.category)],
                "parent_category_code": "",
                "item_type": item.dataset,
                "item_code": _item_code(item),
                "item_name": item.name,
                "customer_description": item.description,
                "internal_description": internal,
                "pricing_method": "flat_rate",
                "unit_of_measure": item.unit_of_measure,
                "image_reference": "",
                "tax_code": "HCP-TAXABLE" if item.taxable else "HCP-NONTAXABLE",
                "currency": "USD",
                "unit_price": str(item.price),
                "effective_at": draft_effective_at.isoformat(),
                "labor_hours": "",
                "labor_hourly_cost": "",
                "material_cost": str(item.cost) if item.dataset == "material" else "",
                "equipment_cost": "",
                "aggregate_direct_cost": str(item.cost)
                if item.dataset == "service"
                else "",
                "item_status": "draft",
                "price_status": "draft",
            }
        )
    normalized = output.getvalue()
    receipt = _receipt(
        service_source,
        material_source,
        corroboration,
        combined,
        category_names,
        normalized,
        draft_effective_at,
    )
    return HcpImportBundle(normalized_csv=normalized, receipt=receipt)


def _receipt(
    services: HcpParsedExport,
    materials: HcpParsedExport,
    corroboration: HcpParsedExport | None,
    combined: tuple[HcpExportItem, ...],
    categories: dict[str, str],
    normalized_csv: str,
    draft_effective_at: datetime,
) -> dict[str, object]:
    service_items = tuple(item for item in combined if item.dataset == "service")
    material_items = tuple(item for item in combined if item.dataset == "material")
    limitations = {
        limitation: sum(limitation in item.limitations for item in combined)
        for limitation in sorted(
            {value for item in combined for value in item.limitations}
        )
    }
    return {
        "schema": "twelvehats.hcp-pricebook-reconciliation.v1",
        "authority": "OWNER_AUTHORIZED_HCP_UI_EXPORT",
        "sources": {
            "services": {
                "sha256": services.source_sha256,
                "records": len(service_items),
                "projection_digest": services.projection_digest,
            },
            "services_corroboration": (
                {
                    "sha256": corroboration.source_sha256,
                    "records": len(corroboration.items),
                    "projection_digest": corroboration.projection_digest,
                    "commercial_fields_match": True,
                }
                if corroboration is not None
                else None
            ),
            "materials": {
                "sha256": materials.source_sha256,
                "records": len(material_items),
                "projection_digest": materials.projection_digest,
            },
        },
        "counts": {
            "categories": len(categories),
            "services": len(service_items),
            "materials": len(material_items),
            "equipment": 0,
            "total_items": len(combined),
            "duplicate_source_uuids": 0,
            "normalized_item_code_duplicates": 0,
        },
        "classifications": {
            "categories": sorted(
                categories.values(), key=lambda value: value.casefold()
            ),
            "service_industries": dict(
                sorted(
                    Counter(
                        item.industry or "UNSPECIFIED" for item in service_items
                    ).items()
                )
            ),
            "service_taxable": dict(
                sorted(
                    Counter(str(item.taxable).lower() for item in service_items).items()
                )
            ),
            "material_taxable": dict(
                sorted(
                    Counter(
                        str(item.taxable).lower() for item in material_items
                    ).items()
                )
            ),
            "service_online_booking": dict(
                sorted(
                    Counter(
                        "unspecified"
                        if item.online_booking_enabled is None
                        else str(item.online_booking_enabled).lower()
                        for item in service_items
                    ).items()
                )
            ),
            "material_markup": dict(
                sorted(
                    Counter(
                        "unspecified"
                        if item.material_markup_enabled is None
                        else str(item.material_markup_enabled).lower()
                        for item in material_items
                    ).items()
                )
            ),
        },
        "historical_prior_recovery": {
            **HISTORICAL_PRIOR_RECOVERY,
            "additional_services": len(service_items)
            - HISTORICAL_PRIOR_RECOVERY["service_rows"],
            "additional_material_rows": len(material_items)
            - HISTORICAL_PRIOR_RECOVERY["material_rows"],
            "additional_unique_materials": len(material_items)
            - HISTORICAL_PRIOR_RECOVERY["material_unique_candidates"],
        },
        "financial_reconciliation": {
            "currency": "USD",
            "service_price_total": str(
                sum((item.price for item in service_items), Decimal())
            ),
            "service_cost_total": str(
                sum((item.cost for item in service_items), Decimal())
            ),
            "material_price_total": str(
                sum((item.price for item in material_items), Decimal())
            ),
            "material_cost_total": str(
                sum((item.cost for item in material_items), Decimal())
            ),
            "service_zero_price_records": sum(
                item.price == 0 for item in service_items
            ),
            "service_zero_cost_records": sum(item.cost == 0 for item in service_items),
            "material_zero_price_records": sum(
                item.price == 0 for item in material_items
            ),
            "material_zero_cost_records": sum(
                item.cost == 0 for item in material_items
            ),
        },
        "source_completeness": {
            "limitations": limitations,
            "service_labor_allowance_records": sum(
                bool(item.labor_allowances) for item in service_items
            ),
            "service_material_allowance_records": sum(
                bool(item.material_allowances) for item in service_items
            ),
            "active_inactive_status_available": False,
            "photographs_available": False,
            "equipment_dataset_available": False,
        },
        "normalization": {
            "sha256": hashlib.sha256(normalized_csv.encode()).hexdigest(),
            "draft_effective_at": draft_effective_at.isoformat(),
            "lifecycle": "DRAFT_ONLY",
            "prices_invented": False,
            "costs_invented": False,
            "activation_authorized": False,
        },
    }


def _commercial_projection(item: HcpExportItem) -> dict[str, object]:
    return {
        "source_uuid": item.source_uuid,
        "category": item.category,
        "name": item.name,
        "description": item.description,
        "price": str(item.price),
        "cost": str(item.cost),
        "taxable": item.taxable,
        "unit_of_measure": item.source_unit_of_measure,
        "external_code": item.external_code,
        "industry": item.industry,
        "industry_uuid": item.industry_uuid,
        "online_booking_enabled": item.online_booking_enabled,
    }


def _required(raw: dict[str, str | None], field: str, row: int) -> str:
    value = (raw.get(field) or "").strip()
    if not value:
        raise PriceBookValidation(f"HCP {field} is missing at source record {row}.")
    return value


def _money(value: str | None, row: int, field: str) -> Decimal:
    normalized = (value or "").strip().replace("$", "").replace(",", "")
    if not normalized:
        raise PriceBookValidation(f"HCP {field} is missing at source record {row}.")
    try:
        amount = Decimal(normalized)
    except InvalidOperation as error:
        raise PriceBookValidation(
            f"HCP {field} is invalid at source record {row}."
        ) from error
    if amount < 0:
        raise PriceBookValidation(
            f"HCP {field} cannot be negative at source record {row}."
        )
    return amount


def _boolean(value: str | None, row: int, field: str) -> bool:
    normalized = (value or "").strip().casefold()
    if normalized not in {"true", "false"}:
        raise PriceBookValidation(f"HCP {field} is invalid at source record {row}.")
    return normalized == "true"


def _optional_boolean(value: str | None, row: int, field: str) -> bool | None:
    if not (value or "").strip():
        return None
    return _boolean(value, row, field)


def _unit(value: str | None) -> tuple[str, bool]:
    if value is None:
        return "unspecified", False
    aliases = {
        "each": "each",
        "lft.": "linear_foot",
        "sq. ft.": "square_foot",
    }
    normalized = value.casefold()
    if normalized in aliases:
        return aliases[normalized], True
    return value[:40], False


def _allowance(value: str | None, quantity_key: str) -> dict[str, str] | None:
    if not (value or "").strip():
        return None
    result: dict[str, str] = {}
    for part in str(value).split(" | "):
        key, separator, item = part.partition(":")
        if separator:
            result[key.strip()] = item.strip()
    if "name" not in result or quantity_key not in result:
        raise PriceBookValidation("HCP component allowance is malformed.")
    try:
        quantity = Decimal(result[quantity_key])
    except InvalidOperation as error:
        raise PriceBookValidation("HCP component quantity is invalid.") from error
    if quantity <= 0:
        raise PriceBookValidation("HCP component quantity must be positive.")
    return result


def _numbered_header(value: str) -> tuple[str, int]:
    match = re.search(r"_(\d+)$", value)
    return value, int(match.group(1)) if match else 0


def _category_code(name: str) -> str:
    normalized = _normalized(name)
    slug = re.sub(r"[^A-Z0-9]+", "-", name.upper()).strip("-") or "CATEGORY"
    suffix = hashlib.sha256(normalized.encode()).hexdigest()[:8].upper()
    return f"HCP-{slug[:66]}-{suffix}"[:80]


def _item_code(item: HcpExportItem) -> str:
    prefix = "HCP-SVC" if item.dataset == "service" else "HCP-MAT"
    return f"{prefix}-{item.source_uuid}".upper()[:80]


def _normalized(value: str) -> str:
    return " ".join(value.casefold().split())


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
