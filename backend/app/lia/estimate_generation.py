"""Read-only LIA estimate drafts backed by the authoritative catalog contract.

This adapter deliberately does not use a persisted selling price as a dynamic
calculation fallback.  An estimate is only priced when active catalog
components and an approved pricing policy provide every required input.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.luminary.planning import current_assessment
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
    if not any(term in normalized for term in ("estimate", "quote", "proposal")):
        return None
    for kind in ("water heater", "toilet", "faucet", "drain"):
        if kind in normalized:
            return kind
    return None


def _decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _rounding_increment(method: object) -> Decimal:
    return {
        "nearest_dollar": Decimal(1),
        "nearest_five_dollars": Decimal(5),
    }.get(str(method or "nearest_cent"), Decimal("0.01"))


def _policy_inputs(
    inputs: dict[str, Any],
) -> tuple[MaterialMarkupPolicy | None, Decimal | None, tuple[str, ...]]:
    missing: list[str] = []
    labor_rate = _decimal(inputs.get("labor_recovery_rate"))
    if labor_rate is None:
        missing.append("approved_pricing_policy:labor_recovery_rate")

    tiers: list[MarkupTier] = []
    if inputs.get("material_markup_method") == "tiered_cost":
        raw_tiers = inputs.get("material_markup_tiers") or []
        if not raw_tiers:
            missing.append("approved_pricing_policy:material_markup_tiers")
        for index, raw in enumerate(raw_tiers):
            if not isinstance(raw, dict):
                missing.append(
                    f"approved_pricing_policy:material_markup_tiers[{index}]"
                )
                continue
            minimum = _decimal(raw.get("cost_from", raw.get("minimum_cost")))
            multiplier = _decimal(raw.get("multiplier"))
            if minimum is None or multiplier is None:
                missing.append(
                    f"approved_pricing_policy:material_markup_tiers[{index}]"
                )
                continue
            tiers.append(MarkupTier(minimum, multiplier))
    else:
        percentage = _decimal(inputs.get("material_markup_percent"))
        if percentage is None:
            missing.append("approved_pricing_policy:material_markup_percent")
        else:
            tiers.append(MarkupTier(Decimal(0), Decimal(1) + percentage / Decimal(100)))

    if missing:
        return None, labor_rate, tuple(dict.fromkeys(missing))

    try:
        policy = MaterialMarkupPolicy(
            tuple(tiers),
            rounding_increment=_rounding_increment(inputs.get("rounding_method")),
            minimum_service_charge=_decimal(inputs.get("minimum_service_charge")),
        )
    except ValueError as error:
        return None, labor_rate, (f"approved_pricing_policy:{error}",)
    return policy, labor_rate, ()


async def _approved_policy(
    session: AsyncSession, context: AuthorizationContext
) -> tuple[str | None, dict[str, Any] | None, tuple[str, ...]]:
    assessment = await current_assessment(session, context)
    if assessment.get("status") == "approved":
        record = assessment
    else:
        record = assessment.get("approved_policy")
        if not isinstance(record, dict):
            return None, None, ("approved_pricing_policy",)
    policy_id = record.get("assessment_id")
    inputs = record.get("inputs")
    if not policy_id or not isinstance(inputs, dict):
        return None, None, ("approved_pricing_policy",)
    policy, labor_rate, missing = _policy_inputs(inputs)
    if missing or policy is None:
        return str(policy_id), None, missing
    return (
        str(policy_id),
        {
            "contract": policy,
            "labor_rate": labor_rate,
            "inputs": inputs,
        },
        (),
    )


def _catalog_contract_inputs(
    item: Any, version: Any
) -> tuple[
    ServiceCatalogEntry,
    tuple[LaborSellingRate, ...],
    tuple[MaterialReference, ...],
    tuple[str, ...],
]:
    components = tuple(getattr(version, "components", ()) or ())
    labor_components = tuple(
        component for component in components if component.component_type == "labor"
    )
    material_components = tuple(
        component for component in components if component.component_type == "material"
    )
    missing: list[str] = []

    labor_classifications = {
        str(getattr(component, "code", None) or component.label).strip()
        for component in labor_components
    }
    if not labor_components:
        missing.append(f"service:{item.code}:labor_component")
        labor_classification = f"unresolved:{item.code}"
        labor_hours = None
    elif len(labor_classifications) != 1:
        missing.append(f"service:{item.code}:single_labor_classification")
        labor_classification = "unresolved:multiple_labor_classifications"
        labor_hours = None
    else:
        labor_classification = next(iter(labor_classifications))
        labor_hours = sum(
            (Decimal(str(component.quantity)) for component in labor_components),
            Decimal(0),
        )

    requirements: list[MaterialRequirement] = []
    references: list[MaterialReference] = []
    for index, component in enumerate(material_components):
        code = str(getattr(component, "code", None) or "").strip()
        if not code:
            code = f"unresolved-material-{index}"
            missing.append(f"service:{item.code}:material_component_code:{index}")
        requirements.append(MaterialRequirement(code, Decimal(str(component.quantity))))
        references.append(
            MaterialReference(
                code=code,
                name=str(component.label),
                unit=str(getattr(item, "unit_of_measure", None) or "each"),
                standard_reference_cost=_decimal(getattr(component, "unit_cost", None)),
            )
        )

    service = ServiceCatalogEntry(
        code=str(item.code),
        name=str(item.name),
        labor_classification=labor_classification,
        labor_hours=labor_hours,
        materials=tuple(requirements),
    )
    return service, (), tuple(references), tuple(missing)


async def prepare_estimate_draft(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    question: str,
    customer_id: UUID | None = None,
) -> dict[str, Any] | None:
    """Prepare a reviewable draft; never creates or updates an Estimate."""
    kind = _request_kind(question)
    if kind is None:
        return None
    if (
        not context.has_permission(PriceBookPermission.READ)
        or context.active_branch is None
    ):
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
    policy_id, pricing_policy, policy_missing = await _approved_policy(session, context)
    service, _, materials, contract_missing = _catalog_contract_inputs(item, version)
    missing = list(policy_missing) + list(contract_missing)
    if pricing_policy is None:
        labor_rates: tuple[LaborSellingRate, ...] = ()
        markup_policy = None
    else:
        rate = pricing_policy["labor_rate"]
        labor_rates = (
            (LaborSellingRate(service.labor_classification, rate),)
            if rate is not None
            else ()
        )
        markup_policy = pricing_policy["contract"]

    calculation = None
    if markup_policy is not None:
        calculation = calculate_catalog_estimate(
            service=service,
            labor_rates=labor_rates,
            materials=materials,
            markup_policy=markup_policy,
        )
        missing.extend(calculation.missing_inputs)

    components = tuple(
        {
            "type": component.component_type,
            "label": component.label,
            "quantity": str(component.quantity),
        }
        for component in (getattr(version, "components", ()) or ())
    )
    line: dict[str, Any] = {
        "service_item_id": str(item.id),
        "price_version_id": str(version.id),
        "title": item.name,
        "description": item.customer_description,
        "quantity": "1",
        "unit_price": str(calculation.selling_price)
        if calculation and calculation.selling_price is not None and not missing
        else None,
        "components": components,
    }
    unique_missing = tuple(dict.fromkeys(missing))
    if unique_missing:
        return {
            "state": "NEEDS_CLARIFICATION",
            "reason": "The active catalog or approved pricing policy is incomplete. No selling price was fabricated.",
            "currency": version.currency,
            "branch_id": str(context.active_branch.id),
            "customer_id": str(customer_id) if customer_id is not None else None,
            "service_item_id": str(item.id),
            "price_version_id": str(version.id),
            "proposal_title": item.name,
            "lines": [line],
            "policy": {
                "source": "active-catalog-contract",
                "pricing_policy_reference": policy_id,
                "missing_inputs": unique_missing,
                "historical_hcp_prices_used": False,
                "unresolved_catalog_prices_fabricated": False,
            },
        }

    assert calculation is not None and calculation.selling_price is not None
    line["unit_price"] = str(calculation.selling_price)
    return {
        "state": "READY_FOR_ESTIMATE_WORKFLOW",
        "currency": version.currency,
        "branch_id": str(context.active_branch.id),
        "customer_id": str(customer_id) if customer_id is not None else None,
        "service_item_id": str(item.id),
        "price_version_id": str(version.id),
        "proposal_title": item.name,
        "lines": [line],
        "policy": {
            "source": "active-catalog-contract",
            "pricing_policy_reference": policy_id,
            "calculation_mode": "calculate_catalog_estimate",
            "labor_selling_total": str(calculation.labor_selling_total),
            "material_selling_total": str(calculation.material_selling_total),
            "historical_hcp_prices_used": False,
            "unresolved_catalog_prices_fabricated": False,
        },
    }
