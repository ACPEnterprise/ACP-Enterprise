"""Governed CSV interchange for the operational Price Book.

Imports are create-only, draft-only, transactionally applied, and idempotent.
They never activate prices or reinterpret a blank cost as zero. Exports omit
internal descriptions and costs unless the caller has Price Book MANAGE.
"""

from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import PriceBookPermission

from .errors import PriceBookConflict, PriceBookValidation
from .interchange_contract import HEADERS
from .models import (
    PriceBookAuditEntry,
    PriceBookCategory,
    PriceBookComponent,
    PriceBookPriceVersion,
    PriceBookServiceItem,
    PriceBookSpreadsheetImport,
    PriceBookTaxClassification,
)
from .schemas import SpreadsheetImportIssue, SpreadsheetImportResult

REQUIRED = {
    "category_code",
    "category_name",
    "item_type",
    "item_code",
    "item_name",
    "customer_description",
    "pricing_method",
    "unit_of_measure",
}


@dataclass(frozen=True, slots=True)
class ImportRow:
    source_row: int
    category_code: str
    category_name: str
    parent_category_code: str | None
    item_type: str
    item_code: str
    item_name: str
    customer_description: str
    internal_description: str | None
    pricing_method: str
    unit_of_measure: str
    image_reference: str | None
    tax_code: str | None
    currency: str | None
    unit_price: Decimal | None
    effective_at: datetime | None
    labor_hours: Decimal | None
    labor_hourly_cost: Decimal | None
    material_cost: Decimal | None
    equipment_cost: Decimal | None
    aggregate_direct_cost: Decimal | None


def _digest(csv_text: str) -> str:
    return hashlib.sha256(csv_text.encode()).hexdigest()


def _result_count(result: dict[str, object], key: str) -> int:
    value = result.get(key)
    if not isinstance(value, int):
        raise PriceBookConflict("Spreadsheet import receipt is invalid.")
    return value


def _decimal(
    value: str | None, *, row: int, field: str, issues: list[SpreadsheetImportIssue]
) -> Decimal | None:
    if value is None or not value.strip():
        return None
    try:
        resolved = Decimal(value.strip())
    except InvalidOperation:
        issues.append(
            SpreadsheetImportIssue(
                row=row, field=field, message="Must be a decimal number."
            )
        )
        return None
    if resolved < 0:
        issues.append(
            SpreadsheetImportIssue(
                row=row, field=field, message="Must be zero or greater."
            )
        )
        return None
    return resolved


def parse_spreadsheet(
    csv_text: str,
) -> tuple[tuple[ImportRow, ...], tuple[SpreadsheetImportIssue, ...]]:
    issues: list[SpreadsheetImportIssue] = []
    try:
        reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
        fieldnames = tuple(reader.fieldnames or ())
        missing = sorted(REQUIRED.difference(fieldnames))
        for field in missing:
            issues.append(
                SpreadsheetImportIssue(
                    row=1, field=field, message="Required column is missing."
                )
            )
        if missing:
            return (), tuple(issues)
        raw_rows = list(reader)
    except csv.Error as error:
        return (), (
            SpreadsheetImportIssue(
                row=1, field="csv", message=f"CSV could not be parsed: {error}"
            ),
        )
    if not raw_rows:
        issues.append(
            SpreadsheetImportIssue(
                row=2, field="csv", message="At least one data row is required."
            )
        )
    if len(raw_rows) > 5000:
        issues.append(
            SpreadsheetImportIssue(
                row=1,
                field="csv",
                message="At most 5,000 rows may be imported at once.",
            )
        )

    rows: list[ImportRow] = []
    seen_items: set[str] = set()
    category_definitions: dict[str, tuple[str, str | None]] = {}
    for source_row, raw in enumerate(raw_rows[:5000], 2):
        # Optional columns may be absent from older exports.  Resolve against the
        # governed schema rather than only the supplied header so additive
        # interchange fields remain backwards compatible.
        value = {key: (raw.get(key) or "").strip() for key in HEADERS}
        category_code = value["category_code"].upper()
        category_name = value["category_name"]
        parent_code = value["parent_category_code"].upper() or None
        item_type = value["item_type"].lower()
        item_code = value["item_code"].upper()
        item_name = value["item_name"]
        description = value["customer_description"]
        pricing_method = value["pricing_method"].lower()
        unit = value["unit_of_measure"].lower()
        image_reference = value["image_reference"] or None
        for field, required_value in (
            ("category_code", category_code),
            ("category_name", category_name),
            ("item_code", item_code),
            ("item_name", item_name),
            ("customer_description", description),
            ("unit_of_measure", unit),
        ):
            if not required_value:
                issues.append(
                    SpreadsheetImportIssue(
                        row=source_row, field=field, message="Value is required."
                    )
                )
        for field, field_value, maximum in (
            ("category_code", category_code, 80),
            ("category_name", category_name, 200),
            ("parent_category_code", parent_code or "", 80),
            ("item_code", item_code, 80),
            ("item_name", item_name, 240),
            ("customer_description", description, 4000),
            ("internal_description", value["internal_description"], 4000),
            ("unit_of_measure", unit, 40),
            ("image_reference", image_reference or "", 1000),
        ):
            if len(field_value) > maximum:
                issues.append(
                    SpreadsheetImportIssue(
                        row=source_row,
                        field=field,
                        message=f"Value may not exceed {maximum} characters.",
                    )
                )
        if item_type not in {"service", "material", "equipment"}:
            issues.append(
                SpreadsheetImportIssue(
                    row=source_row,
                    field="item_type",
                    message="Use service, material, or equipment.",
                )
            )
        if pricing_method not in {"flat_rate", "custom"}:
            issues.append(
                SpreadsheetImportIssue(
                    row=source_row,
                    field="pricing_method",
                    message="Use flat_rate or custom.",
                )
            )
        if image_reference and (
            not image_reference.startswith("/") or image_reference.startswith("//")
        ):
            issues.append(
                SpreadsheetImportIssue(
                    row=source_row,
                    field="image_reference",
                    message="Use a same-origin absolute path.",
                )
            )
        if item_code in seen_items:
            issues.append(
                SpreadsheetImportIssue(
                    row=source_row,
                    field="item_code",
                    message="Item code is duplicated in this file.",
                )
            )
        seen_items.add(item_code)
        category_definition = (category_name, parent_code)
        if (
            category_code in category_definitions
            and category_definitions[category_code] != category_definition
        ):
            issues.append(
                SpreadsheetImportIssue(
                    row=source_row,
                    field="category_code",
                    message="Category definition conflicts with an earlier row.",
                )
            )
        category_definitions[category_code] = category_definition

        unit_price = _decimal(
            value["unit_price"], row=source_row, field="unit_price", issues=issues
        )
        labor_hours = _decimal(
            value["labor_hours"], row=source_row, field="labor_hours", issues=issues
        )
        labor_cost = _decimal(
            value["labor_hourly_cost"],
            row=source_row,
            field="labor_hourly_cost",
            issues=issues,
        )
        material_cost = _decimal(
            value["material_cost"], row=source_row, field="material_cost", issues=issues
        )
        equipment_cost = _decimal(
            value["equipment_cost"],
            row=source_row,
            field="equipment_cost",
            issues=issues,
        )
        aggregate_direct_cost = _decimal(
            value["aggregate_direct_cost"],
            row=source_row,
            field="aggregate_direct_cost",
            issues=issues,
        )
        if aggregate_direct_cost is not None and any(
            value is not None for value in (labor_cost, material_cost, equipment_cost)
        ):
            issues.append(
                SpreadsheetImportIssue(
                    row=source_row,
                    field="aggregate_direct_cost",
                    message=(
                        "Aggregate direct cost cannot be combined with classified "
                        "labor, material, or equipment costs."
                    ),
                )
            )
        effective_at: datetime | None = None
        effective_text = value["effective_at"]
        if effective_text:
            try:
                effective_at = datetime.fromisoformat(
                    effective_text.replace("Z", "+00:00")
                )
                if effective_at.tzinfo is None:
                    raise ValueError
            except ValueError:
                issues.append(
                    SpreadsheetImportIssue(
                        row=source_row,
                        field="effective_at",
                        message="Use an ISO-8601 timestamp with timezone.",
                    )
                )
        if unit_price is not None:
            if not value["tax_code"]:
                issues.append(
                    SpreadsheetImportIssue(
                        row=source_row,
                        field="tax_code",
                        message="Tax code is required when a price is supplied.",
                    )
                )
            if len(value["currency"]) != 3 or not value["currency"].isalpha():
                issues.append(
                    SpreadsheetImportIssue(
                        row=source_row,
                        field="currency",
                        message="Three-letter currency is required when a price is supplied.",
                    )
                )
            if effective_at is None:
                issues.append(
                    SpreadsheetImportIssue(
                        row=source_row,
                        field="effective_at",
                        message="Effective time is required when a price is supplied.",
                    )
                )
        if labor_cost is not None and (labor_hours is None or labor_hours <= 0):
            issues.append(
                SpreadsheetImportIssue(
                    row=source_row,
                    field="labor_hours",
                    message="Positive labor hours are required with labor cost.",
                )
            )
        if value["item_status"] not in {"", "draft"}:
            issues.append(
                SpreadsheetImportIssue(
                    row=source_row,
                    field="item_status",
                    message="Imports may create draft items only.",
                )
            )
        if value["price_status"] not in {"", "draft"}:
            issues.append(
                SpreadsheetImportIssue(
                    row=source_row,
                    field="price_status",
                    message="Imports may create draft prices only.",
                )
            )
        rows.append(
            ImportRow(
                source_row=source_row,
                category_code=category_code,
                category_name=category_name,
                parent_category_code=parent_code,
                item_type=item_type,
                item_code=item_code,
                item_name=item_name,
                customer_description=description,
                internal_description=value["internal_description"] or None,
                pricing_method=pricing_method,
                unit_of_measure=unit,
                image_reference=image_reference,
                tax_code=value["tax_code"].upper() or None,
                currency=value["currency"].upper() or None,
                unit_price=unit_price,
                effective_at=effective_at,
                labor_hours=labor_hours,
                labor_hourly_cost=labor_cost,
                material_cost=material_cost,
                equipment_cost=equipment_cost,
                aggregate_direct_cost=aggregate_direct_cost,
            )
        )
    return tuple(rows), tuple(issues)


async def _analyze(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    rows: tuple[ImportRow, ...],
    parse_issues: tuple[SpreadsheetImportIssue, ...],
) -> tuple[
    list[SpreadsheetImportIssue],
    dict[str, PriceBookCategory],
    dict[str, PriceBookServiceItem],
    dict[str, PriceBookTaxClassification],
]:
    issues = list(parse_issues)
    categories = {
        row.code: row
        for row in (
            await session.scalars(
                select(PriceBookCategory).where(
                    PriceBookCategory.company_id == context.company.id
                )
            )
        ).all()
    }
    items = {
        row.code: row
        for row in (
            await session.scalars(
                select(PriceBookServiceItem).where(
                    PriceBookServiceItem.company_id == context.company.id
                )
            )
        ).all()
    }
    taxes = {
        row.code: row
        for row in (
            await session.scalars(
                select(PriceBookTaxClassification).where(
                    PriceBookTaxClassification.company_id == context.company.id,
                    PriceBookTaxClassification.status == "active",
                )
            )
        ).all()
    }
    category_codes_by_id = {row.id: row.code for row in categories.values()}
    file_categories = {row.category_code for row in rows}
    for row in rows:
        existing_category = categories.get(row.category_code)
        if existing_category and existing_category.name != row.category_name:
            issues.append(
                SpreadsheetImportIssue(
                    row=row.source_row,
                    field="category_name",
                    message="Existing category has a different name.",
                )
            )
        if existing_category:
            observed_parent_code = (
                category_codes_by_id.get(existing_category.parent_id)
                if existing_category.parent_id
                else None
            )
            if observed_parent_code != row.parent_category_code:
                issues.append(
                    SpreadsheetImportIssue(
                        row=row.source_row,
                        field="parent_category_code",
                        message="Existing category has a different parent.",
                    )
                )
        if (
            row.parent_category_code
            and row.parent_category_code not in categories
            and row.parent_category_code not in file_categories
        ):
            issues.append(
                SpreadsheetImportIssue(
                    row=row.source_row,
                    field="parent_category_code",
                    message="Parent category is not present or included in this file.",
                )
            )
        existing_item = items.get(row.item_code)
        if existing_item is not None:
            expected = (
                categories[row.category_code].id
                if row.category_code in categories
                else None,
                row.item_name,
                row.customer_description,
                row.internal_description,
                row.item_type,
                row.pricing_method,
                row.unit_of_measure,
                row.image_reference,
            )
            observed = (
                existing_item.category_id,
                existing_item.name,
                existing_item.customer_description,
                existing_item.internal_description,
                existing_item.item_type,
                existing_item.pricing_method,
                existing_item.unit_of_measure,
                existing_item.image_reference,
            )
            if expected != observed:
                issues.append(
                    SpreadsheetImportIssue(
                        row=row.source_row,
                        field="item_code",
                        message="Existing item identity conflicts with this row.",
                    )
                )
            if row.unit_price is not None:
                version_count = int(
                    await session.scalar(
                        select(func.count())
                        .select_from(PriceBookPriceVersion)
                        .where(
                            PriceBookPriceVersion.company_id == context.company.id,
                            PriceBookPriceVersion.service_item_id == existing_item.id,
                        )
                    )
                    or 0
                )
                if version_count:
                    issues.append(
                        SpreadsheetImportIssue(
                            row=row.source_row,
                            field="unit_price",
                            message="Existing item already has price history; use the Price Book revision workflow.",
                        )
                    )
        if row.tax_code and row.tax_code not in taxes:
            issues.append(
                SpreadsheetImportIssue(
                    row=row.source_row,
                    field="tax_code",
                    message="Active tax classification was not found.",
                )
            )
    return issues, categories, items, taxes


async def import_spreadsheet(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    csv_text: str,
    mode: str,
    idempotency_key: str,
) -> SpreadsheetImportResult:
    rows, parse_issues = parse_spreadsheet(csv_text)
    payload_digest = _digest(csv_text)
    async with session.begin():
        existing_receipt = await session.scalar(
            select(PriceBookSpreadsheetImport).where(
                PriceBookSpreadsheetImport.company_id == context.company.id,
                PriceBookSpreadsheetImport.idempotency_key == idempotency_key,
            )
        )
        if existing_receipt is not None:
            if existing_receipt.payload_digest != payload_digest:
                raise PriceBookConflict(
                    "Spreadsheet idempotency key was reused for different content."
                )
            counts = existing_receipt.result_counts
            return SpreadsheetImportResult(
                mode=mode,
                valid=True,
                payload_digest=payload_digest,
                row_count=existing_receipt.row_count,
                create_categories=_result_count(counts, "created_categories"),
                create_items=_result_count(counts, "created_items"),
                create_price_versions=_result_count(counts, "created_price_versions"),
                replayed=True,
                issues=(),
            )
        issues, categories, items, taxes = await _analyze(
            session, context=context, rows=rows, parse_issues=parse_issues
        )
        file_category_codes = {row.category_code for row in rows}
        create_categories = len(file_category_codes.difference(categories))
        create_items = sum(row.item_code not in items for row in rows)
        create_versions = sum(row.unit_price is not None for row in rows)
        if mode == "preview" or issues:
            if mode == "apply" and issues:
                raise PriceBookValidation(
                    "Spreadsheet contains unresolved validation issues."
                )
            return SpreadsheetImportResult(
                mode=mode,
                valid=not issues,
                payload_digest=payload_digest,
                row_count=len(rows),
                create_categories=create_categories,
                create_items=create_items,
                create_price_versions=create_versions,
                replayed=False,
                issues=tuple(issues[:200]),
            )

        pending = {
            row.category_code: row
            for row in rows
            if row.category_code not in categories
        }
        while pending:
            progress = False
            for code, row in tuple(pending.items()):
                if (
                    row.parent_category_code
                    and row.parent_category_code not in categories
                ):
                    continue
                category = PriceBookCategory(
                    company_id=context.company.id,
                    parent_id=categories[row.parent_category_code].id
                    if row.parent_category_code
                    else None,
                    code=code,
                    name=row.category_name,
                    description="Created from governed Price Book spreadsheet import.",
                    status="draft",
                    created_by_user_id=context.user.id,
                )
                session.add(category)
                await session.flush()
                categories[code] = category
                del pending[code]
                progress = True
            if not progress:
                raise PriceBookValidation(
                    "Spreadsheet category hierarchy contains a cycle."
                )

        created_items = created_versions = 0
        for row in rows:
            item = items.get(row.item_code)
            if item is None:
                item = PriceBookServiceItem(
                    company_id=context.company.id,
                    branch_id=None,
                    category_id=categories[row.category_code].id,
                    code=row.item_code,
                    name=row.item_name,
                    customer_description=row.customer_description,
                    internal_description=row.internal_description,
                    item_type=row.item_type,
                    pricing_method=row.pricing_method,
                    unit_of_measure=row.unit_of_measure,
                    image_reference=row.image_reference,
                    status="draft",
                    created_by_user_id=context.user.id,
                )
                session.add(item)
                await session.flush()
                items[row.item_code] = item
                created_items += 1
            if row.unit_price is None:
                continue
            revision = (
                int(
                    await session.scalar(
                        select(
                            func.coalesce(func.max(PriceBookPriceVersion.revision), 0)
                        ).where(
                            PriceBookPriceVersion.company_id == context.company.id,
                            PriceBookPriceVersion.service_item_id == item.id,
                        )
                    )
                    or 0
                )
                + 1
            )
            version = PriceBookPriceVersion(
                company_id=context.company.id,
                service_item_id=item.id,
                branch_id=None,
                tax_classification_id=taxes[row.tax_code].id,  # type: ignore[index]
                revision=revision,
                currency=row.currency,
                unit_price=row.unit_price,
                effective_at=row.effective_at,
                status="draft",
                created_by_user_id=context.user.id,
            )
            session.add(version)
            await session.flush()
            components: list[tuple[str, str, Decimal, Decimal | None]] = []
            if row.labor_hours is not None:
                components.append(
                    (
                        "labor",
                        "Configured labor",
                        row.labor_hours,
                        row.labor_hourly_cost,
                    )
                )
            if row.material_cost is not None:
                components.append(
                    (
                        "material",
                        "Aggregate material evidence",
                        Decimal(1),
                        row.material_cost,
                    )
                )
            if row.equipment_cost is not None:
                components.append(
                    (
                        "other_direct",
                        "Equipment/direct cost evidence",
                        Decimal(1),
                        row.equipment_cost,
                    )
                )
            if row.aggregate_direct_cost is not None:
                components.append(
                    (
                        "other_direct",
                        "Aggregate direct cost evidence",
                        Decimal(1),
                        row.aggregate_direct_cost,
                    )
                )
            for position, (kind, label, quantity, cost) in enumerate(components, 1):
                session.add(
                    PriceBookComponent(
                        company_id=context.company.id,
                        price_version_id=version.id,
                        component_type=kind,
                        code=None,
                        label=label,
                        quantity=quantity,
                        unit_cost=cost,
                        position=position,
                    )
                )
            created_versions += 1
        result_counts: dict[str, object] = {
            "created_categories": create_categories,
            "created_items": created_items,
            "created_price_versions": created_versions,
            "activated_prices": 0,
        }
        receipt = PriceBookSpreadsheetImport(
            company_id=context.company.id,
            idempotency_key=idempotency_key,
            payload_digest=payload_digest,
            row_count=len(rows),
            result_counts=result_counts,
            created_by_user_id=context.user.id,
        )
        session.add(receipt)
        await session.flush()
        session.add(
            PriceBookAuditEntry(
                company_id=context.company.id,
                entity_type="price_book_spreadsheet_import",
                entity_id=receipt.id,
                action="drafts_imported",
                actor_user_id=context.user.id,
                prior_state=None,
                new_state={"payload_digest": payload_digest, **result_counts},
                reason="Governed spreadsheet import created draft authority only.",
                version=1,
            )
        )
        return SpreadsheetImportResult(
            mode=mode,
            valid=True,
            payload_digest=payload_digest,
            row_count=len(rows),
            create_categories=create_categories,
            create_items=created_items,
            create_price_versions=created_versions,
            replayed=False,
            issues=(),
        )


async def export_spreadsheet(
    session: AsyncSession, *, context: AuthorizationContext
) -> str:
    costs_visible = context.has_permission(PriceBookPermission.MANAGE)
    categories = {
        row.id: row
        for row in (
            await session.scalars(
                select(PriceBookCategory)
                .where(PriceBookCategory.company_id == context.company.id)
                .order_by(
                    PriceBookCategory.position.asc().nullslast(), PriceBookCategory.code
                )
            )
        ).all()
    }
    items = tuple(
        (
            await session.scalars(
                select(PriceBookServiceItem)
                .where(PriceBookServiceItem.company_id == context.company.id)
                .order_by(PriceBookServiceItem.code)
            )
        ).all()
    )
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=HEADERS, lineterminator="\n")
    writer.writeheader()
    for item in items:
        category = categories[item.category_id]
        version = None
        if item.current_version_id is not None:
            version = await session.get(PriceBookPriceVersion, item.current_version_id)
        if version is None:
            version = await session.scalar(
                select(PriceBookPriceVersion)
                .where(
                    PriceBookPriceVersion.company_id == context.company.id,
                    PriceBookPriceVersion.service_item_id == item.id,
                )
                .order_by(PriceBookPriceVersion.revision.desc())
                .limit(1)
            )
        component_values = {
            "labor_hours": "",
            "labor_hourly_cost": "",
            "material_cost": "",
            "equipment_cost": "",
            "aggregate_direct_cost": "",
        }
        if version is not None and costs_visible:
            components = tuple(
                (
                    await session.scalars(
                        select(PriceBookComponent)
                        .where(
                            PriceBookComponent.company_id == context.company.id,
                            PriceBookComponent.price_version_id == version.id,
                        )
                        .order_by(PriceBookComponent.position)
                    )
                ).all()
            )
            for component in components:
                if component.component_type == "labor":
                    component_values["labor_hours"] = str(component.quantity)
                    component_values["labor_hourly_cost"] = (
                        "" if component.unit_cost is None else str(component.unit_cost)
                    )
                elif (
                    component.component_type == "material"
                    and component.unit_cost is not None
                ):
                    component_values["material_cost"] = str(
                        component.quantity * component.unit_cost
                    )
                elif (
                    component.component_type == "other_direct"
                    and component.label == "Aggregate direct cost evidence"
                ):
                    component_values["aggregate_direct_cost"] = (
                        "" if component.unit_cost is None else str(component.unit_cost)
                    )
                elif (
                    component.component_type == "other_direct"
                    and component.unit_cost is not None
                ):
                    component_values["equipment_cost"] = str(
                        component.quantity * component.unit_cost
                    )
        tax = (
            await session.get(PriceBookTaxClassification, version.tax_classification_id)
            if version
            else None
        )
        writer.writerow(
            {
                "category_code": category.code,
                "category_name": category.name,
                "parent_category_code": categories[category.parent_id].code
                if category.parent_id
                else "",
                "item_type": item.item_type,
                "item_code": item.code,
                "item_name": item.name,
                "customer_description": item.customer_description,
                "internal_description": item.internal_description
                if costs_visible
                else "",
                "pricing_method": item.pricing_method,
                "unit_of_measure": item.unit_of_measure,
                "image_reference": item.image_reference or "",
                "tax_code": tax.code if tax else "",
                "currency": version.currency if version else "",
                "unit_price": str(version.unit_price) if version else "",
                "effective_at": version.effective_at.isoformat() if version else "",
                **component_values,
                "item_status": item.status,
                "price_status": version.status if version else "",
            }
        )
    return output.getvalue()
