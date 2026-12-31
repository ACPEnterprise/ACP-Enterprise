"""Deterministic estimate planning over the shared native Price Book.

This module only prepares an editable proposal. It never activates catalog data,
posts money, or creates an Estimate; persistence remains the governed Estimate
workflow after the operator reviews the proposal.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import PriceBookPermission
from app.price_book.service import price_book_service
from app.pricing_intelligence.catalog_contract import (
    LaborSellingRate,
    MarkupTier,
    MaterialMarkupPolicy,
    MaterialReference,
    MaterialRequirement,
    ServiceCatalogEntry,
    calculate_catalog_estimate,
)


def _request_kind(question: str) -> str | None:
    normalized = question.casefold()
    if "estimate" not in normalized and "quote" not in normalized and "proposal" not in normalized:
        return None
    if "water heater" in normalized:
        return "water heater"
    if "toilet" in normalized:
        return "toilet"
    if "faucet" in normalized:
        return "faucet"
    return None


def _request_number(question: str, pattern: str, default: Decimal) -> Decimal:
    match = re.search(pattern, question.casefold())
    return Decimal(match.group(1)) if match else default


async def prepare_estimate_draft(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    question: str,
    customer_id: UUID | None = None,
) -> dict[str, Any] | None:
    kind = _request_kind(question)
    if kind is None:
        return None
    if not context.has_permission(PriceBookPermission.READ) or context.active_branch is None:
        return {
            "state": "BLOCKED",
            "reason": "An authorized Branch and Price Book read permission are required.",
            "lines": [],
        }

    catalog = await price_book_service.catalog(
        session,
        context=context,
        branch_id=context.active_branch.id,
        item_status="active",
        version_status="active",
        sellable_only=True,
        limit=250,
    )
    tokens = tuple(token for token in re.findall(r"[a-z0-9]+", kind) if len(token) > 2)
    ranked: list[tuple[int, Any, Any]] = []
    for item in catalog.service_items:
        version = next(
            (
                value
                for value in catalog.versions
                if value.id == item.current_version_id and value.status == "active"
            ),
            None,
        )
        if version is None:
            continue
        haystack = f"{item.name} {item.code} {item.customer_description}".casefold()
        score = sum(token in haystack for token in tokens)
        if score == len(tokens):
            ranked.append((score, item, version))
    ranked.sort(key=lambda row: (row[1].name.casefold(), str(row[1].id)))
    if not ranked:
        return {
            "state": "NEEDS_CLARIFICATION",
            "reason": f"No active authorized Price Book service matched {kind!r}. No price was fabricated.",
            "lines": [],
        }
    _, item, version = ranked[0]
    # When the active catalog exposes explicit component costs, calculate the
    # draft from those inputs.  The version's unit_price remains only the
    # governed fallback for legacy entries without cost evidence; it is never
    # used to claim dynamic pricing.
    priced_components: list[tuple[Any, Decimal]] = []
    for component in version.components:
        unit_cost = getattr(component, "unit_cost", None)
        if unit_cost is None or component.component_type not in {"labor", "material"}:
            continue
        priced_components.append((component, Decimal(str(unit_cost))))
    dynamic: dict[str, str] | None = None
    if priced_components:
        requested_quantity = _request_number(
            question,
            r"(?:quantity|qty|units?)\s*(?:of|=|:)\s*(\d+(?:\.\d+)?)",
            Decimal("1"),
        )
        crew_size = _request_number(
            question,
            r"(?:crew(?:\s+size)?|technicians?|techs?)\s*(?:of|:)?\s*(\d+(?:\.\d+)?)",
            Decimal("1"),
        )
        duration = _request_number(
            question,
            r"(?:for|duration|lasting)\s*(\d+(?:\.\d+)?)\s*(?:hours?|hrs?)",
            Decimal("1"),
        )
        material_markup = _request_number(
            question,
            r"(?:material\s+markup|markup)\s*(?:of|=|:)\s*(\d+(?:\.\d+)?)",
            Decimal("1"),
        )
        discount_rate = _request_number(
            question,
            r"(?:discount)\s*(?:of|=|:)\s*(\d+(?:\.\d+)?)",
            Decimal("0"),
        )
        if discount_rate > 1:
            discount_rate /= Decimal("100")
        labor = [
            (component, rate)
            for component, rate in priced_components
            if component.component_type == "labor"
        ]
        material = [
            (component, rate)
            for component, rate in priced_components
            if component.component_type == "material"
        ]
        labor_hours = sum(
            (
                Decimal(str(component.quantity))
                * requested_quantity
                * crew_size
                * duration
                for component, _ in labor
            ),
            Decimal("0"),
        )
        labor_cost = sum(
            (
                Decimal(str(component.quantity))
                * requested_quantity
                * crew_size
                * duration
                * rate
                for component, rate in labor
            ),
            Decimal("0"),
        )
        blended_labor_rate = labor_cost / labor_hours if labor_hours else Decimal("0")
        service = ServiceCatalogEntry(
            code=item.code,
            name=item.name,
            labor_classification="lia",
            labor_hours=labor_hours,
            materials=tuple(
                MaterialRequirement(
                    str(getattr(component, "code", None) or component.label),
                    Decimal(str(component.quantity)) * requested_quantity,
                )
                for component, _ in material
            ),
        )
        materials = tuple(
            MaterialReference(
                str(getattr(component, "code", None) or component.label),
                component.label,
                "unit",
                rate,
            )
            for component, rate in material
        )
        estimate = calculate_catalog_estimate(
            service=service,
            labor_rates=(LaborSellingRate("lia", blended_labor_rate),),
            materials=materials,
            markup_policy=MaterialMarkupPolicy(
                tiers=(MarkupTier(Decimal("0"), material_markup),),
            ),
            discount_rate=discount_rate,
        )
        if estimate.status != "draft":
            raise ValueError(f"dynamic estimate inputs incomplete: {estimate.missing_inputs}")
        dynamic = {
            "mode": "authoritative-pricing-engine",
            "labor_total": str(estimate.labor_selling_total),
            "material_total": str(estimate.material_selling_total),
            "subtotal": str(estimate.selling_price),
            "discounted_total": str(estimate.discounted_price),
            "crew_size": str(crew_size),
            "labor_hours": str(labor_hours),
        }
    components = [
        {
            "type": component.component_type,
            "label": component.label,
            "quantity": str(component.quantity),
        }
        for component in version.components
    ]
    line_price = dynamic["discounted_total"] if dynamic is not None else str(Decimal(version.unit_price))
    return {
        "state": "READY_FOR_ESTIMATE_WORKFLOW",
        "currency": version.currency,
        "branch_id": str(context.active_branch.id),
        "customer_id": str(customer_id) if customer_id is not None else None,
        "service_item_id": str(item.id),
        "price_version_id": str(version.id),
        "proposal_title": item.name,
        "lines": [
            {
                "service_item_id": str(item.id),
                "price_version_id": str(version.id),
                "title": item.name,
                "description": item.customer_description,
                "quantity": "1",
                "unit_price": line_price,
                "components": components,
            }
        ],
        "policy": {
            "source": "native-price-book",
            "snapshot_required_before_save": True,
            "historical_hcp_prices_used": False,
            "unresolved_catalog_prices_fabricated": False,
            "calculation_mode": dynamic["mode"] if dynamic is not None else "native-price-book-snapshot",
            "dynamic_calculation": dynamic,
        },
    }
