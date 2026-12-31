"""Pure, draft-only pricing contract shared by LIA and Estimates.

The contract intentionally requires explicit inputs.  It never reads legacy
selling prices or mutates Price Book/Estimate records, so every draft can be
replayed and reviewed before persistence.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


@dataclass(frozen=True)
class CatalogLine:
    code: str
    label: str
    kind: str  # labor | material
    unit_rate: Decimal
    quantity: Decimal

    def __post_init__(self) -> None:
        if self.kind not in {"labor", "material"}:
            raise ValueError("line kind must be labor or material")
        if self.unit_rate < 0 or self.quantity <= 0:
            raise ValueError("line rate must be non-negative and quantity positive")


@dataclass(frozen=True)
class PricingPolicy:
    material_markup: Decimal = Decimal("1")
    minimum_service_charge: Decimal | None = None
    discount_rate: Decimal = Decimal("0")
    tax_rate: Decimal = Decimal("0")

    def __post_init__(self) -> None:
        if self.material_markup < 0:
            raise ValueError("material markup cannot be negative")
        if not 0 <= self.discount_rate < 1 or not 0 <= self.tax_rate < 1:
            raise ValueError("discount and tax rates must be between zero and one")


@dataclass(frozen=True)
class DynamicEstimate:
    labor_total: Decimal
    material_total: Decimal
    subtotal: Decimal
    discount: Decimal
    tax: Decimal
    total: Decimal
    crew_size: Decimal
    labor_hours: Decimal


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def calculate_dynamic_estimate(
    lines: tuple[CatalogLine, ...],
    *,
    policy: PricingPolicy,
    crew_size: Decimal = Decimal("1"),
    labor_duration_multiplier: Decimal = Decimal("1"),
) -> DynamicEstimate:
    """Calculate a draft from explicit quantities, duration, crew and policy."""
    if crew_size <= 0 or labor_duration_multiplier <= 0:
        raise ValueError("crew size and labor duration multiplier must be positive")
    labor = Decimal("0")
    materials = Decimal("0")
    hours = Decimal("0")
    for line in lines:
        quantity = line.quantity
        if line.kind == "labor":
            quantity *= crew_size * labor_duration_multiplier
            hours += quantity
            labor += line.unit_rate * quantity
        else:
            materials += line.unit_rate * quantity * policy.material_markup
    labor = _money(labor)
    materials = _money(materials)
    subtotal = _money(labor + materials)
    if policy.minimum_service_charge is not None:
        subtotal = max(subtotal, _money(policy.minimum_service_charge))
    discount = _money(subtotal * policy.discount_rate)
    taxable = _money(subtotal - discount)
    tax = _money(taxable * policy.tax_rate)
    return DynamicEstimate(
        labor_total=labor,
        material_total=materials,
        subtotal=subtotal,
        discount=discount,
        tax=tax,
        total=_money(taxable + tax),
        crew_size=crew_size,
        labor_hours=hours,
    )
