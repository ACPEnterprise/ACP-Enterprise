from __future__ import annotations

import re
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.permissions.authorization import AuthorizationContext
from app.price_book.service import price_book_service


class EstimateAssistantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: UUID
    job_description: str = Field(min_length=3, max_length=2000)
    conversation_id: UUID | None = None


class EstimateAssistantLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_line_id: UUID
    title: str
    customer_description: str
    quantity: Decimal = Field(gt=0)
    unit: str
    material_cost_total: Decimal | None = Field(default=None, ge=0)
    estimated_labor_hours: Decimal | None = Field(default=None, ge=0)
    missing_inputs: tuple[str, ...] = ()
    pricing_status: Literal["READY", "PENDING_PRICING"]
    matched_price_book_item_id: UUID | None = None


class EstimateAssistantResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: UUID
    interpretation: str
    lines: tuple[EstimateAssistantLine, ...]
    questions: tuple[str, ...]
    matched_price_book_items: tuple[dict[str, str], ...]
    provider: str = "deterministic_estimate_assistant"
    limitations: tuple[str, ...]


_MONEY = re.compile(
    r"(?:material(?:s)?\s*(?:cost)?|cost)\D*\$?([0-9,]+(?:\.[0-9]{1,2})?)",
    re.IGNORECASE,
)
_HOURS = re.compile(
    r"(?:labor|repair labor|estimated labor)\D*(\d+(?:\.\d+)?|one|two|three|four|five)\s*hours?",
    re.IGNORECASE,
)


def _amount(match: re.Match[str] | None) -> Decimal | None:
    if match is None:
        return None
    value = match.group(1).replace(",", "").lower()
    words = {
        "one": Decimal(1),
        "two": Decimal(2),
        "three": Decimal(3),
        "four": Decimal(4),
        "five": Decimal(5),
    }
    return words[value] if value in words else Decimal(value)


async def build_estimate_assistance(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    request: EstimateAssistantRequest,
) -> EstimateAssistantResponse:
    if request.branch_id not in context.authorized_branch_ids:
        raise ValueError("Estimate branch access is denied.")
    text = " ".join(request.job_description.split())
    lower = text.lower()
    material_cost = _amount(_MONEY.search(text))
    labor_hours = _amount(_HOURS.search(text))
    lines: list[EstimateAssistantLine] = []
    questions: list[str] = []

    def add_line(
        title: str,
        description: str,
        *,
        quantity: Decimal = Decimal(1),
        material: Decimal | None = None,
        hours: Decimal | None = None,
        missing: tuple[str, ...] = (),
    ) -> None:
        lines.append(
            EstimateAssistantLine(
                proposal_line_id=uuid4(),
                title=title,
                customer_description=description,
                quantity=quantity,
                unit="each",
                material_cost_total=material,
                estimated_labor_hours=hours,
                missing_inputs=missing,
                pricing_status="READY" if not missing else "PENDING_PRICING",
            )
        )

    if "water heater" in lower and ("element" in lower or "anode" in lower):
        add_line(
            "Electric water heater diagnostic and evaluation",
            "Diagnose and evaluate the existing electric water heater before repair.",
            missing=("Diagnostic time or an approved diagnostic fee",),
        )
        repair_missing = (
            ("Approved material markup and labor recovery rate",)
            if material_cost is not None and labor_hours is not None
            else (
                "Material cost for the replacement elements and anode rod",
                "Estimated repair labor hours",
                "Approved material markup and labor recovery rate",
            )
        )
        add_line(
            "Replace upper and lower heating elements and anode rod",
            "Remove the failed heating elements and sacrificial anode rod and install approved replacements.",
            quantity=Decimal(1),
            material=material_cost,
            hours=labor_hours,
            missing=repair_missing,
        )
        if material_cost is None:
            questions.append("What is the verified material cost for the elements and anode rod?")
        if labor_hours is None:
            questions.append("How many repair labor hours should I use?")
        questions.append("Which approved material markup and labor recovery rate should I use?")
        questions.append("What approved diagnostic fee or diagnostic time should be included?")
    elif "utility sink" in lower or ("sink" in lower and "faucet" in lower):
        add_line(
            "Utility sink replacement",
            "Supply and replace the utility sink at the customer location.",
            missing=("Verified sink material cost", "Estimated installation labor hours"),
        )
        add_line(
            "Faucet installation",
            "Supply and install the selected faucet for the utility sink.",
            missing=("Verified faucet material cost", "Estimated installation labor hours"),
        )
        if "hot water" in lower or "supply line" in lower:
            add_line(
                "New hot water supply line",
                "Supply and install a new hot water supply line for the utility sink.",
                missing=("Verified supply-line material cost", "Estimated installation labor hours"),
            )
        questions.append("What fixture and connection conditions should the estimate allow for?")
    elif "drain" in lower:
        add_line(
            "Drain cleaning service",
            "Diagnose and clear the affected drain using the approved service method.",
            missing=("Estimated labor hours or approved service price",),
        )
        questions.append("Which drain is affected and how accessible is it?")
    elif "toilet" in lower and ("replace" in lower or "install" in lower):
        add_line(
            "Toilet replacement",
            "Remove the existing toilet and install the selected replacement with required connections.",
            missing=("Verified toilet material cost", "Estimated installation labor hours"),
        )
        questions.append("Is the replacement toilet already selected or should the estimate include a fixture allowance?")
    elif "water service" in lower or "service line" in lower:
        add_line(
            "Water service repair",
            "Inspect and repair the water service issue after the repair scope is confirmed.",
            missing=("Repair material cost", "Estimated labor hours", "Access or excavation requirements"),
        )
        questions.append("Where is the service failure located and is excavation required?")
    else:
        add_line(
            "Custom service",
            "Provide the requested service after confirming the scope, materials, and labor with the customer.",
            missing=("Service materials", "Estimated labor hours", "Approved selling price or pricing inputs"),
        )
        questions.append("What materials and labor scope should be included?")

    catalog = await price_book_service.catalog(
        session,
        context=context,
        branch_id=request.branch_id,
        search=text,
        sellable_only=True,
        limit=8,
    )
    matched = tuple(
        {"id": str(item.id), "name": item.name, "description": item.customer_description}
        for item in catalog.service_items
    )
    if matched:
        lines = [
            line.model_copy(
                update={
                    "matched_price_book_item_id": UUID(matched[0]["id"])
                    if index == 0
                    else line.matched_price_book_item_id
                }
            )
            for index, line in enumerate(lines)
        ]
    return EstimateAssistantResponse(
        conversation_id=request.conversation_id or uuid4(),
        interpretation="I organized the requested work into reviewable estimate services. Prices remain pending until verified costs and approved pricing inputs are supplied.",
        lines=tuple(lines),
        questions=tuple(dict.fromkeys(questions)),
        matched_price_book_items=matched,
        limitations=(
            "This is deterministic estimate assistance; no generative provider was used.",
            "Missing costs and policies are shown as questions and are never converted to zero prices.",
        ),
    )
