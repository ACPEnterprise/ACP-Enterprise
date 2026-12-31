"""Shared dynamic estimate adapter for Estimates and LIA.

This module is deliberately pure.  It turns the active-catalog pricing
contract into the existing Estimate pricing lines, so quantity, crew,
duration, policy, discount, and tax changes are replayable without reading or
writing protected records.  Tax is applied only by ``estimates.pricing``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid5

from app.estimates.pricing import PricingLine, PricingResult, calculate
from app.pricing_intelligence.catalog_contract import (
    CatalogEstimateResult,
    LaborSellingRate,
    MaterialMarkupPolicy,
    MaterialOverride,
    MaterialReference,
    ServiceCatalogEntry,
    calculate_catalog_estimate,
)


@dataclass(frozen=True, slots=True)
class DynamicEstimateRequest:
    service: ServiceCatalogEntry
    labor_rates: tuple[LaborSellingRate, ...]
    materials: tuple[MaterialReference, ...]
    markup_policy: MaterialMarkupPolicy
    crew_size: Decimal = Decimal("1")
    labor_duration_multiplier: Decimal = Decimal("1")
    service_quantity: Decimal = Decimal("1")
    overrides: tuple[MaterialOverride, ...] = ()
    diagnostic_charge: Decimal = Decimal("0")
    discount_type: str | None = None
    discount_value: Decimal | None = None
    tax_rate_basis_points: int = 0
    taxable: bool = False
    tax_policy_id: UUID | None = None
    tax_policy_version: int | None = None

    def __post_init__(self) -> None:
        for name, value in (
            ("crew_size", self.crew_size),
            ("labor_duration_multiplier", self.labor_duration_multiplier),
            ("service_quantity", self.service_quantity),
        ):
            if value <= 0:
                raise ValueError(f"{name} must be greater than zero")
        if self.tax_rate_basis_points < 0:
            raise ValueError("tax rate cannot be negative")


@dataclass(frozen=True, slots=True)
class DynamicEstimateResult:
    catalog: CatalogEstimateResult
    pricing: PricingResult | None
    lines: tuple[PricingLine, ...]
    labor_hours: Decimal | None


def _key(service_code: str, component: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"twelvehats:dynamic-estimate:{service_code}:{component}")


def price_dynamic_estimate(request: DynamicEstimateRequest) -> DynamicEstimateResult:
    """Price one active-catalog service and return Estimate-compatible lines.

    ``crew_size`` scales labor only; ``service_quantity`` scales the service's
    material and labor requirements.  A duration multiplier scales labor hours
    and never material quantities.  Missing source inputs remain incomplete.
    """
    service = request.service
    labor_hours = (
        service.labor_hours
        * request.crew_size
        * request.service_quantity
        * request.labor_duration_multiplier
        if service.labor_hours is not None
        else None
    )
    scaled_materials = tuple(
        type(requirement)(
            material_code=requirement.material_code,
            quantity=requirement.quantity * request.service_quantity,
        )
        for requirement in service.materials
    )
    scaled_service = type(service)(
        code=service.code,
        name=service.name,
        labor_classification=service.labor_classification,
        labor_hours=(
            service.labor_hours
            * request.crew_size
            * request.service_quantity
            * request.labor_duration_multiplier
            if service.labor_hours is not None
            else None
        ),
        materials=scaled_materials,
    )
    # The catalog contract computes pre-tax selling components.  Discount is
    # intentionally applied below by the existing Estimate calculator to avoid
    # a second tax or discount application.
    catalog = calculate_catalog_estimate(
        service=scaled_service,
        labor_rates=request.labor_rates,
        materials=request.materials,
        markup_policy=request.markup_policy,
        overrides=request.overrides,
        diagnostic_charge=request.diagnostic_charge,
        discount_rate=Decimal("0"),
        wholesale_discount_rate=Decimal("0"),
    )
    if catalog.status != "draft":
        return DynamicEstimateResult(catalog, None, (), labor_hours)

    lines: list[PricingLine] = []
    if catalog.labor_selling_total:
        lines.append(
            PricingLine(
                key=_key(service.code, "labor"),
                amount=catalog.labor_selling_total,
                taxable=request.taxable,
                rate_basis_points=request.tax_rate_basis_points,
                tax_policy_id=request.tax_policy_id,
                tax_policy_version=request.tax_policy_version,
            )
        )
    for material in catalog.material_lines:
        lines.append(
            PricingLine(
                key=_key(service.code, f"material:{material['code']}"),
                amount=Decimal(material["extended"]),
                taxable=request.taxable,
                rate_basis_points=request.tax_rate_basis_points,
                tax_policy_id=request.tax_policy_id,
                tax_policy_version=request.tax_policy_version,
            )
        )
    if request.diagnostic_charge:
        lines.append(
            PricingLine(
                key=_key(service.code, "diagnostic"),
                amount=request.diagnostic_charge,
                taxable=request.taxable,
                rate_basis_points=request.tax_rate_basis_points,
                tax_policy_id=request.tax_policy_id,
                tax_policy_version=request.tax_policy_version,
            )
        )

    # Represent minimums as explicit lines so the existing calculator and its
    # audit evidence retain the full pre-tax basis.
    base_material = catalog.material_selling_total or Decimal("0")
    if (
        request.markup_policy.minimum_material_charge is not None
        and base_material < request.markup_policy.minimum_material_charge
    ):
        lines.append(
            PricingLine(
                key=_key(service.code, "minimum-material"),
                amount=request.markup_policy.minimum_material_charge - base_material,
                taxable=request.taxable,
                rate_basis_points=request.tax_rate_basis_points,
                tax_policy_id=request.tax_policy_id,
                tax_policy_version=request.tax_policy_version,
            )
        )
    minimum_service = request.markup_policy.minimum_service_charge
    subtotal = sum((line.amount for line in lines), Decimal("0"))
    if minimum_service is not None and subtotal < minimum_service:
        lines.append(
            PricingLine(
                key=_key(service.code, "minimum-service"),
                amount=minimum_service - subtotal,
                taxable=request.taxable,
                rate_basis_points=request.tax_rate_basis_points,
                tax_policy_id=request.tax_policy_id,
                tax_policy_version=request.tax_policy_version,
            )
        )
    pricing = calculate(tuple(lines), request.discount_type, request.discount_value)
    return DynamicEstimateResult(catalog, pricing, tuple(lines), labor_hours)
