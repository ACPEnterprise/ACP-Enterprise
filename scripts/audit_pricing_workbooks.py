"""Read-only OOXML formula and custody audit for owner pricing workbooks.

The script writes nothing and uses only Python's standard library.  Its JSON
output includes every formula coordinate/text, named range, cached value and
dependency reference without copying the proprietary workbook into Git.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"m": MAIN, "r": REL}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def audit(path: Path) -> dict[str, object]:
    stat = path.stat()
    with ZipFile(path) as archive:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {node.attrib["Id"]: node.attrib["Target"] for node in relationships}
        names_node = workbook.find("m:definedNames", NS)
        names = [
            {"name": node.attrib["name"], "reference": node.text}
            for node in (() if names_node is None else names_node)
        ]
        sheets: list[dict[str, object]] = []
        formula_count = 0
        for sheet in workbook.findall(".//m:sheets/m:sheet", NS):
            target = targets[sheet.attrib[f"{{{REL}}}id"]]
            target = (
                target.lstrip("/")
                if target.startswith("/")
                else f"xl/{target.lstrip('/')}"
            )
            root = ET.fromstring(archive.read(target))
            formulas: list[dict[str, object]] = []
            for cell in root.findall(".//m:sheetData/m:row/m:c", NS):
                formula = cell.find("m:f", NS)
                if formula is None:
                    continue
                cached = cell.find("m:v", NS)
                formula_text = formula.text or ""
                formulas.append(
                    {
                        "cell": cell.attrib["r"],
                        "formula": formula_text,
                        "cached_value": cached.text if cached is not None else None,
                        "dependencies": sorted(
                            set(
                                re.findall(
                                    r"(?:'[^']+'|[A-Za-z][A-Za-z0-9 &_-]*)?!?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?",
                                    formula_text,
                                )
                            )
                        ),
                    }
                )
            formula_count += len(formulas)
            dimension = root.find("m:dimension", NS)
            sheets.append(
                {
                    "name": sheet.attrib["name"],
                    "range": dimension.attrib.get("ref")
                    if dimension is not None
                    else None,
                    "formula_count": len(formulas),
                    "formulas": formulas,
                }
            )
    return {
        "filename": path.name,
        "byte_size": stat.st_size,
        "sha256": sha256(path),
        "modified_at": datetime.fromtimestamp(
            stat.st_mtime, tz=timezone.utc
        ).isoformat(),
        "defined_names": names,
        "formula_count": formula_count,
        "sheets": sheets,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("workbooks", nargs="+", type=Path)
    args = parser.parse_args()
    reports = []
    for workbook in args.workbooks:
        if not workbook.is_file():
            parser.error(f"not a file: {workbook}")
        reports.append(audit(workbook))
    print(json.dumps({"schema_version": 1, "workbooks": reports}, indent=2))


if __name__ == "__main__":
    main()
