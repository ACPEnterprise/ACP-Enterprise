from decimal import ROUND_HALF_EVEN, Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MONEY = Decimal("0.01")


class MaterialMarkupTier(BaseModel):
    """An approval-gated cost band from the recovered Price Book methodology.

    ``multiplier`` is deliberately distinct from a percentage: a multiplier of
    3.0 means cost x 3.0 (a 200% markup), matching the preserved workbook
    candidate.  The final tier may omit ``cost_to``.
    """

    model_config = ConfigDict(extra="forbid")

    cost_from: Decimal = Field(default=Decimal("0"), ge=0)
    cost_to: Decimal | None = Field(default=None, ge=0)
    multiplier: Decimal = Field(gt=0)

    @field_validator("cost_to", mode="before")
    @classmethod
    def blank_upper_bound_is_open_ended(cls, value: object) -> object:
        return None if value == "" else value


def validate_material_markup_tiers(tiers: list[MaterialMarkupTier]) -> list[MaterialMarkupTier]:
    if not tiers:
        raise ValueError("Provide at least one material markup tier.")
    ordered = sorted(tiers, key=lambda item: item.cost_from)
    if ordered[0].cost_from > MONEY:
        raise ValueError("The first material markup tier must start at $0.01 or lower.")
    for previous, current in zip(ordered, ordered[1:]):
        if previous.cost_to is None:
            raise ValueError("Only the final material markup tier may have no upper limit.")
        if current.cost_from <= previous.cost_to:
            raise ValueError("Material markup tiers cannot overlap.")
        if current.cost_from > previous.cost_to + MONEY:
            raise ValueError("Material markup tiers cannot leave an uncovered acquisition-cost range.")
    if ordered[-1].cost_to is not None:
        raise ValueError("The final material markup tier must have no upper limit.")
    return ordered


def _tier_multiplier(cost: Decimal, tiers: list[MaterialMarkupTier]) -> Decimal | None:
    for tier in validate_material_markup_tiers(tiers):
        if cost < tier.cost_from:
            continue
        if tier.cost_to is None or cost <= tier.cost_to:
            return tier.multiplier
    return None


class PricingCalculationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pricing_method: str = Field(pattern="^(enter|calculate)$")
    selling_price: Decimal | None = Field(default=None, ge=0)
    material_cost_total: Decimal | None = Field(default=None, ge=0)
    material_markup_percent: Decimal | None = Field(default=None, ge=0)
    material_markup_method: str = Field(default="fixed_percentage", pattern="^(fixed_percentage|tiered_cost)$")
    material_markup_tiers: list[MaterialMarkupTier] = Field(default_factory=list, max_length=50)
    material_key: str | None = Field(default=None, max_length=160)
    material_category: str | None = Field(default=None, max_length=160)
    material_specific_markup_percent: Decimal | None = Field(default=None, ge=0)
    material_category_markup_percent: Decimal | None = Field(default=None, ge=0)
    minimum_material_selling_price: Decimal | None = Field(default=None, ge=0)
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
    applied_material_markup_percent: Decimal | None
    applied_material_multiplier: Decimal | None
    limitations: tuple[str, ...]


def calculate_pricing(
    request: PricingCalculationRequest,
) -> PricingCalculationResult:
    material_cost = request.material_cost_total or Decimal(0)
    markup_percent = request.material_markup_percent
    multiplier: Decimal | None = None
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
        if material_cost > 0:
            if request.material_specific_markup_percent is not None:
                markup_percent = request.material_specific_markup_percent
            elif request.material_category_markup_percent is not None:
                markup_percent = request.material_category_markup_percent
            elif request.material_markup_method == "tiered_cost":
                multiplier = _tier_multiplier(material_cost, request.material_markup_tiers)
                if multiplier is None:
                    raise ValueError("Provide an approved material markup tier covering the acquisition cost.")
                markup_percent = (multiplier - Decimal(1)) * Decimal(100)
            elif markup_percent is None:
                raise ValueError("Provide the approved material markup before calculating.")
        if labor_hours > 0 and request.labor_recovery_rate is None:
            raise ValueError("Provide the approved labor recovery rate before calculating.")
        material_selling_price = material_cost * (Decimal(1) + (markup_percent or Decimal(0)) / Decimal(100))
        if request.minimum_material_selling_price is not None:
            material_selling_price = max(material_selling_price, request.minimum_material_selling_price)
        material_selling_price = material_selling_price.quantize(MONEY, rounding=ROUND_HALF_EVEN)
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
        applied_material_markup_percent=markup_percent,
        applied_material_multiplier=multiplier,
        limitations=(
            "Net profit remains unavailable until approved company overhead allocation and labor burden are supplied.",
            "Gross profit excludes labor burden when no direct labor cost rate is supplied.",
        ),
    )
