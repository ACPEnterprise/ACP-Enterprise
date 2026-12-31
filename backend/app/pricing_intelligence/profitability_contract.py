"""Read-only actual-material COGS and job-profitability evidence contract."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class ActualMaterialConsumption:
    material_code: str
    quantity: Decimal
    acquisition_unit_cost: Decimal | None
    currency: str = "USD"

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError("consumed quantity must be greater than zero")
        if self.acquisition_unit_cost is not None and self.acquisition_unit_cost < 0:
            raise ValueError("acquisition cost cannot be negative")


@dataclass(frozen=True, slots=True)
class JobProfitabilityResult:
    status: str
    selling_total: Decimal
    actual_material_cogs: Decimal | None
    gross_profit: Decimal | None
    gross_margin: Decimal | None
    missing_inputs: tuple[str, ...]


def calculate_job_profitability(
    *,
    selling_total: Decimal,
    material_consumption: tuple[ActualMaterialConsumption, ...],
    actual_labor_cost: Decimal | None = None,
    other_direct_cost: Decimal | None = None,
) -> JobProfitabilityResult:
    """Compare realized selling price to actual issued costs without mutation.

    Missing acquisition costs remain unknown; they are never converted to zero
    and prevent a false profitability claim.
    """
    if selling_total < 0:
        raise ValueError("selling total cannot be negative")
    if actual_labor_cost is not None and actual_labor_cost < 0:
        raise ValueError("actual labor cost cannot be negative")
    if other_direct_cost is not None and other_direct_cost < 0:
        raise ValueError("other direct cost cannot be negative")
    missing = tuple(
        f"material:{row.material_code}:acquisition_unit_cost"
        for row in material_consumption
        if row.acquisition_unit_cost is None
    )
    material_cogs = (
        sum(
            (row.quantity * row.acquisition_unit_cost for row in material_consumption),
            Decimal("0"),
        ).quantize(CENT, rounding=ROUND_HALF_UP)
        if not missing
        else None
    )
    if material_cogs is None or actual_labor_cost is None or other_direct_cost is None:
        return JobProfitabilityResult(
            status="incomplete",
            selling_total=selling_total.quantize(CENT),
            actual_material_cogs=material_cogs,
            gross_profit=None,
            gross_margin=None,
            missing_inputs=tuple(
                sorted(
                    set(
                        missing
                        + (() if actual_labor_cost is not None else ("actual_labor_cost",))
                        + (() if other_direct_cost is not None else ("other_direct_cost",))
                    )
                )
            ),
        )
    total_cost = material_cogs + actual_labor_cost + other_direct_cost
    gross_profit = (selling_total - total_cost).quantize(CENT, rounding=ROUND_HALF_UP)
    margin = (
        (gross_profit / selling_total).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if selling_total
        else None
    )
    return JobProfitabilityResult(
        status="complete",
        selling_total=selling_total.quantize(CENT),
        actual_material_cogs=material_cogs,
        gross_profit=gross_profit,
        gross_margin=margin,
        missing_inputs=(),
    )
