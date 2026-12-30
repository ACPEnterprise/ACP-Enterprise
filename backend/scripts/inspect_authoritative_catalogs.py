"""Inspect the owner-authorized XLSX catalog sources without importing data.

This deliberately uses only the XLSX ZIP/XML format from the standard library.
It emits custody hashes, row counts, identifiers, and unresolved-price IDs so a
qualification environment can build a governed import manifest without adding
the proprietary workbooks to Git or treating missing values as zero.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _cell_value(cell: ElementTree.Element) -> str:
    value = cell.find("m:v", NS)
    if value is not None:
        return value.text or ""
    inline = cell.find("m:is", NS)
    if inline is None:
        return ""
    return "".join(text.text or "" for text in inline.findall(".//m:t", NS))


def _rows(path: Path, sheet_number: int) -> list[dict[str, str]]:
    with ZipFile(path) as archive:
        root = ElementTree.fromstring(
            archive.read(f"xl/worksheets/sheet{sheet_number}.xml")
        )
    rows: list[dict[str, str]] = []
    for row in root.findall(".//m:sheetData/m:row", NS):
        if int(row.attrib.get("r", "0")) < 5:
            continue
        values: dict[str, str] = {}
        for cell in row.findall("m:c", NS):
            reference = cell.attrib.get("r", "")
            if reference:
                values[reference.rstrip("0123456789")] = _cell_value(cell)
        rows.append(values)
    return rows


def inspect(path: Path, *, kind: str, sheet_number: int) -> dict[str, object]:
    rows = _rows(path, sheet_number)
    data = [row for row in rows if row.get("A")]
    record_ids = [row["A"] for row in data]
    result: dict[str, object] = {
        "filename": path.name,
        "source_path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "bytes": path.stat().st_size,
        "kind": kind,
        "record_count": len(data),
        "record_id_count": len(set(record_ids)),
        "duplicate_record_ids": sorted(
            {record_id for record_id in record_ids if record_ids.count(record_id) > 1}
        ),
        "record_id_first": record_ids[0] if record_ids else None,
        "record_id_last": record_ids[-1] if record_ids else None,
    }
    if kind == "materials":
        unresolved = [row for row in data if row.get("L") == "Needs price"]
        result["unresolved_price_count"] = len(unresolved)
        result["unresolved_price_ids"] = [row["A"] for row in unresolved]
        result["priced_reference_count"] = len(data) - len(unresolved)
        result["active_source_policy"] = "owner_authorized_standard_reference_cost_only"
    else:
        result["active_source_policy"] = "owner_authorized_service_catalog"
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--materials", type=Path, required=True)
    parser.add_argument("--services", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    manifest = {
        "schema_version": "om1b.authoritative-catalog-manifest.v1",
        "catalog_policy": {
            "active_sources": [args.materials.name, args.services.name],
            "hcp_catalogs": "historical_evidence_only",
            "missing_prices": "unresolved_and_never_zero",
            "selling_prices": "draft_only_until_management_approval",
            "acquisition_cost": "separate_from_standard_reference_cost",
        },
        "catalogs": [
            inspect(args.materials, kind="materials", sheet_number=2),
            inspect(args.services, kind="services", sheet_number=1),
        ],
    }
    rendered = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")


if __name__ == "__main__":
    main()
