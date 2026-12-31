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
    CatalogLine,
    PricingPolicy,
    calculate_dynamic_estimate,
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
    component_lines: list[CatalogLine] = []
    for component in version.components:
        unit_cost = getattr(component, "unit_cost", None)
        if unit_cost is None or component.component_type not in {"labor", "material"}:
            continue
        component_lines.append(
            CatalogLine(
                code=str(getattr(component, "code", None) or component.label),
                label=component.label,
                kind=component.component_type,
                unit_rate=Decimal(str(unit_cost)),
                quantity=Decimal(str(component.quantity)),
            )
        )
    dynamic: dict[str, str] | None = None
    if component_lines:
        requested_quantity = _request_number(
            question,
            r"(?:quantity|qty|units?)\s*(?:of|=|:)\s*(\d+(?:\.\d+)?)",
            Decimal("1"),
        )
        if requested_quantity != 1:
            component_lines = [
                CatalogLine(
                    code=line.code,
                    label=line.label,
                    kind=line.kind,
                    unit_rate=line.unit_rate,
                    quantity=line.quantity * requested_quantity,
                )
                for line in component_lines
            ]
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
        tax_rate = _request_number(
            question,
            r"(?:tax)\s*(?:of|=|:)\s*(\d+(?:\.\d+)?)",
            Decimal("0"),
        )
        if tax_rate > 1:
            tax_rate /= Decimal("100")
        estimate = calculate_dynamic_estimate(
            tuple(component_lines),
            policy=PricingPolicy(
                material_markup=material_markup,
                discount_rate=discount_rate,
                tax_rate=tax_rate,
            ),
            crew_size=crew_size,
            labor_duration_multiplier=duration,
        )
        dynamic = {
            "mode": "authoritative-pricing-engine",
            "labor_total": str(estimate.labor_total),
            "material_total": str(estimate.material_total),
            "subtotal": str(estimate.subtotal),
            "total": str(estimate.total),
            "crew_size": str(estimate.crew_size),
            "labor_hours": str(estimate.labor_hours),
        }
    components = [
        {
            "type": component.component_type,
            "label": component.label,
            "quantity": str(component.quantity),
        }
        for component in version.components
    ]
    line_price = dynamic["total"] if dynamic is not None else str(Decimal(version.unit_price))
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
