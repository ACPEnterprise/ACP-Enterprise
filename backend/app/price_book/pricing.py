from decimal import ROUND_HALF_EVEN, Decimal

from pydantic import BaseModel, ConfigDict, Field

MONEY = Decimal("0.01")


class PricingCalculationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pricing_method: str = Field(pattern="^(enter|calculate)$")
    selling_price: Decimal | None = Field(default=None, ge=0)
    material_cost_total: Decimal | None = Field(default=None, ge=0)
    material_markup_percent: Decimal | None = Field(default=None, ge=0)
    estimated_labor_hours: Decimal | None = Field(default=None, ge=0)
    labor_recovery_rate: Decimal | None = Field(default=None, ge=0)
    other_direct_cost: Decimal | None = Field(default=None, ge=0)
    minimum_service_charge: Decimal | None = Field(default=None, ge=0)
    rounding_method: str = Field(default="nearest_cent", pattern="^(nearest_cent|nearest_dollar|nearest_five_dollars)$")


class PricingCalculationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pricing_method: str
    material_selling_price: Decimal
    labor_recovery: Decimal
    recommended_selling_price: Decimal
    estimated_direct_cost: Decimal
    gross_profit_before_unentered_labor_burden: Decimal
    contribution_toward_overhead: Decimal
    net_profit: Decimal | None
    pricing_status: str
    rounding_method: str
    limitations: tuple[str, ...]


def calculate_pricing(
    request: PricingCalculationRequest,
) -> PricingCalculationResult:
    material_cost = request.material_cost_total or Decimal(0)
    markup_percent = request.material_markup_percent or Decimal(0)
    labor_hours = request.estimated_labor_hours or Decimal(0)
    labor_rate = request.labor_recovery_rate or Decimal(0)
    other_direct_cost = request.other_direct_cost or Decimal(0)
    def round_price(value: Decimal) -> Decimal:
        quantum = {
            "nearest_cent": MONEY,
            "nearest_dollar": Decimal(1),
            "nearest_five_dollars": Decimal(5),
        }[request.rounding_method]
        return value.quantize(quantum, rounding=ROUND_HALF_EVEN)

    if request.pricing_method == "enter":
        if request.selling_price is None:
            raise ValueError("Enter a selling price to use this pricing method.")
        material_selling_price = material_cost.quantize(
            MONEY, rounding=ROUND_HALF_EVEN
        )
        labor_recovery = (
            labor_hours * labor_rate
        ).quantize(MONEY, rounding=ROUND_HALF_EVEN)
        recommended = round_price(request.selling_price)
    else:
        if (
            request.material_cost_total is None
            and request.estimated_labor_hours is None
            and request.other_direct_cost is None
        ):
            raise ValueError(
                "Provide verified material, labor, or other direct cost inputs before calculating a selling price."
            )
        if material_cost > 0 and request.material_markup_percent is None:
            raise ValueError("Provide the approved material markup before calculating.")
        if labor_hours > 0 and request.labor_recovery_rate is None:
            raise ValueError("Provide the approved labor recovery rate before calculating.")
        material_selling_price = (
            material_cost * (Decimal(1) + markup_percent / Decimal(100))
        ).quantize(MONEY, rounding=ROUND_HALF_EVEN)
        labor_recovery = (
            labor_hours * labor_rate
        ).quantize(MONEY, rounding=ROUND_HALF_EVEN)
        recommended = (
            material_selling_price + labor_recovery + other_direct_cost
        )
        if request.minimum_service_charge is not None:
            recommended = max(recommended, request.minimum_service_charge)
        recommended = round_price(recommended)

    direct_cost = (material_cost + other_direct_cost).quantize(
        MONEY, rounding=ROUND_HALF_EVEN
    )
    gross_profit = (recommended - direct_cost).quantize(
        MONEY, rounding=ROUND_HALF_EVEN
    )
    return PricingCalculationResult(
        pricing_method=request.pricing_method,
        material_selling_price=material_selling_price,
        labor_recovery=labor_recovery,
        recommended_selling_price=recommended,
        estimated_direct_cost=direct_cost,
        gross_profit_before_unentered_labor_burden=gross_profit,
        contribution_toward_overhead=gross_profit,
        net_profit=None,
        pricing_status="CALCULATED" if request.pricing_method == "calculate" else "ENTERED",
        rounding_method=request.rounding_method,
        limitations=(
            "Net profit remains unavailable until approved company overhead allocation and labor burden are supplied.",
            "Gross profit excludes labor burden when no direct labor cost rate is supplied.",
        ),
    )
