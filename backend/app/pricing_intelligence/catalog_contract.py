"""Universal, draft-only catalog pricing contracts.

These pure functions are shared by Price Book, Estimates, LIA, Luminary and
Beacon adapters. They deliberately require every cost/rate needed for a result;
an absent value is an explicit incomplete estimate, never zero.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

CENT = Decimal("0.01")


@dataclass(frozen=True)
class MaterialReference:
    code: str
    name: str
    unit: str
    standard_reference_cost: Decimal | None
    source: Literal["active_catalog"] = "active_catalog"


@dataclass(frozen=True)
class MaterialRequirement:
    material_code: str
    quantity: Decimal

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError("material quantity must be greater than zero")


@dataclass(frozen=True)
class ServiceCatalogEntry:
    code: str
    name: str
    labor_classification: str
    labor_hours: Decimal | None
    materials: tuple[MaterialRequirement, ...] = ()


@dataclass(frozen=True)
class LaborSellingRate:
    classification: str
    selling_rate: Decimal

    def __post_init__(self) -> None:
        if self.selling_rate < 0:
            raise ValueError("labor selling rate cannot be negative")


@dataclass(frozen=True)
class MarkupTier:
    minimum_cost: Decimal
    multiplier: Decimal

    def __post_init__(self) -> None:
        if self.minimum_cost < 0 or self.multiplier < 0:
            raise ValueError("markup tier values cannot be negative")


@dataclass(frozen=True)
class MaterialOverride:
    material_code: str
    unit_selling_price: Decimal | None = None
    markup_multiplier: Decimal | None = None

    def __post_init__(self) -> None:
        if self.unit_selling_price is not None and self.unit_selling_price < 0:
            raise ValueError("material override price cannot be negative")
        if self.markup_multiplier is not None and self.markup_multiplier < 0:
            raise ValueError("material override multiplier cannot be negative")
        if self.unit_selling_price is None and self.markup_multiplier is None:
            raise ValueError("material override must specify a price or multiplier")


@dataclass(frozen=True)
class MaterialMarkupPolicy:
    tiers: tuple[MarkupTier, ...]
    rounding_increment: Decimal = Decimal("0.01")
    minimum_service_charge: Decimal | None = None
    minimum_material_charge: Decimal | None = None

    def __post_init__(self) -> None:
        if not self.tiers:
            raise ValueError("at least one markup tier is required")
        if self.rounding_increment <= 0:
            raise ValueError("rounding increment must be greater than zero")
        if self.minimum_service_charge is not None and self.minimum_service_charge < 0:
            raise ValueError("minimum service charge cannot be negative")
        if self.minimum_material_charge is not None and self.minimum_material_charge < 0:
            raise ValueError("minimum material charge cannot be negative")


@dataclass(frozen=True)
class CatalogEstimateResult:
    status: Literal["draft", "incomplete"]
    selling_price: Decimal | None
    labor_selling_total: Decimal | None
    material_selling_total: Decimal | None
    missing_inputs: tuple[str, ...]
    material_lines: tuple[dict[str, str], ...]
    retail_price: Decimal | None = None
    discounted_price: Decimal | None = None
    wholesale_price: Decimal | None = None
    diagnostic_charge: Decimal = Decimal("0.00")


def _round(value: Decimal, increment: Decimal) -> Decimal:
    return (value / increment).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * increment


def _multiplier(cost: Decimal, policy: MaterialMarkupPolicy) -> Decimal | None:
    eligible = [tier for tier in policy.tiers if cost >= tier.minimum_cost]
    return max(eligible, key=lambda tier: tier.minimum_cost).multiplier if eligible else None


def calculate_catalog_estimate(
    *,
    service: ServiceCatalogEntry,
    labor_rates: tuple[LaborSellingRate, ...],
    materials: tuple[MaterialReference, ...],
    markup_policy: MaterialMarkupPolicy,
    overrides: tuple[MaterialOverride, ...] = (),
    diagnostic_charge: Decimal = Decimal("0"),
    discount_rate: Decimal = Decimal("0"),
    wholesale_discount_rate: Decimal = Decimal("0"),
) -> CatalogEstimateResult:
    """Calculate a draft estimate from active catalog identities only."""
    missing: list[str] = []
    if diagnostic_charge < 0:
        raise ValueError("diagnostic charge cannot be negative")
    if not 0 <= discount_rate < 1 or not 0 <= wholesale_discount_rate < 1:
        raise ValueError("discount rates must be between zero and one")
    rates = {rate.classification: rate.selling_rate for rate in labor_rates}
    references = {material.code: material for material in materials}
    override_map = {override.material_code: override for override in overrides}
    labor_rate = rates.get(service.labor_classification)
    if service.labor_hours is None:
        missing.append(f"service:{service.code}:labor_hours")
    if labor_rate is None:
        missing.append(f"labor_classification:{service.labor_classification}:selling_rate")

    material_lines: list[dict[str, str]] = []
    material_total = Decimal("0")
    for requirement in service.materials:
        reference = references.get(requirement.material_code)
        if reference is None:
            missing.append(f"material:{requirement.material_code}:catalog_reference")
            continue
        if reference.source != "active_catalog":
            missing.append(f"material:{reference.code}:inactive_source")
            continue
        if reference.standard_reference_cost is None:
            missing.append(f"material:{reference.code}:standard_reference_cost")
            continue
        override = override_map.get(reference.code)
        multiplier = override.markup_multiplier if override and override.markup_multiplier is not None else _multiplier(reference.standard_reference_cost, markup_policy)
        if override and override.unit_selling_price is not None:
            unit_price = override.unit_selling_price
        elif multiplier is None:
            missing.append(f"material:{reference.code}:markup_tier")
            continue
        else:
            unit_price = reference.standard_reference_cost * multiplier
        extended = (unit_price * requirement.quantity).quantize(CENT)
        material_total += extended
        material_lines.append({"code": reference.code, "quantity": str(requirement.quantity), "unit_price": str(unit_price.quantize(CENT)), "extended": str(extended)})

    if missing:
        return CatalogEstimateResult("incomplete", None, None, None, tuple(sorted(set(missing))), tuple(material_lines), diagnostic_charge=diagnostic_charge.quantize(CENT))
    assert service.labor_hours is not None and labor_rate is not None
    labor_total = (service.labor_hours * labor_rate).quantize(CENT)
    if markup_policy.minimum_material_charge is not None:
        material_total = max(material_total, markup_policy.minimum_material_charge.quantize(CENT))
    raw = labor_total + material_total
    raw += diagnostic_charge
    if markup_policy.minimum_service_charge is not None:
        raw = max(raw, markup_policy.minimum_service_charge)
    retail = _round(raw, markup_policy.rounding_increment).quantize(CENT)
    discounted = _round(retail * (Decimal("1") - discount_rate), markup_policy.rounding_increment).quantize(CENT)
    wholesale = _round(retail * (Decimal("1") - wholesale_discount_rate), markup_policy.rounding_increment).quantize(CENT)
    return CatalogEstimateResult("draft", retail, labor_total, material_total, (), tuple(material_lines), retail, discounted, wholesale, diagnostic_charge.quantize(CENT))


def can_activate_pricing_policy(*, status: str, approved_by: str | None, effective_date: str | None) -> bool:
    """Activation gate; callers must persist approvals and effective date."""
    return status == "approved" and bool(approved_by) and bool(effective_date)
