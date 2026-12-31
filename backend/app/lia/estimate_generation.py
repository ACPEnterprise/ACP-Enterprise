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
    components = [
        {
            "type": component.component_type,
            "label": component.label,
            "quantity": str(component.quantity),
        }
        for component in version.components
    ]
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
                "unit_price": str(Decimal(version.unit_price)),
                "components": components,
            }
        ],
        "policy": {
            "source": "native-price-book",
            "snapshot_required_before_save": True,
            "historical_hcp_prices_used": False,
            "unresolved_catalog_prices_fabricated": False,
        },
    }
