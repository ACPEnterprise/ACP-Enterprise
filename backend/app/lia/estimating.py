from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.luminary.planning import current_assessment
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import PriceBookPermission
from app.price_book.pricing import PricingCalculationRequest, calculate_pricing
from app.price_book.candidate_admission import material_candidate_review_page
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
    recommended_selling_price: Decimal | None = Field(default=None, ge=0)
    material_selling_price: Decimal | None = Field(default=None, ge=0)
    labor_recovery: Decimal | None = Field(default=None, ge=0)
    pricing_policy_reference: str | None = None
    pricing_explanation: str | None = None
    material_markup_percent: Decimal | None = Field(default=None, ge=0)
    material_markup_method: Literal["fixed_percentage", "tiered_cost"] = "fixed_percentage"
    material_markup_tiers: tuple[dict[str, Any], ...] = ()
    material_key: str | None = None
    material_category: str | None = None
    material_specific_markup_percent: Decimal | None = Field(default=None, ge=0)
    material_category_markup_percent: Decimal | None = Field(default=None, ge=0)
    minimum_material_selling_price: Decimal | None = Field(default=None, ge=0)
    labor_recovery_rate: Decimal | None = Field(default=None, ge=0)
    minimum_service_charge: Decimal | None = Field(default=None, ge=0)
    rounding_method: str | None = None


class EstimateAssistantResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: UUID
    interpretation: str
    lines: tuple[EstimateAssistantLine, ...]
    questions: tuple[str, ...]
    matched_price_book_items: tuple[dict[str, str], ...]
    pricing_policy: dict[str, Any] | None = None
    pricing_policy_status: Literal["active", "missing", "incomplete"] = "missing"
    pricing_policy_message: str | None = None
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
_MATERIAL_KEY = re.compile(
    r"(?:material\s+(?:code|sku|key)|sku|part\s+(?:number|no)|assembly\s+(?:code|key))\s*[:#]?\s*([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)


def _decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


async def _approved_pricing_policy(
    session: AsyncSession, context: AuthorizationContext
) -> tuple[str, dict[str, Any], str] | None:
    try:
        assessment = await current_assessment(session, context)
    except (AttributeError, TypeError, ValueError):
        # Estimating remains usable as a governed scope assistant when the
        # optional Luminary policy read is unavailable; it must then ask for
        # policy rather than inventing a price.
        return None
    if assessment.get("status") == "approved":
        policy_id = assessment.get("assessment_id")
        inputs = assessment.get("inputs")
    else:
        approved = assessment.get("approved_policy")
        policy_id = approved.get("assessment_id") if isinstance(approved, dict) else None
        inputs = approved.get("inputs") if isinstance(approved, dict) else None
    if not policy_id or not isinstance(inputs, dict):
        return None
    policy = {
        "labor_recovery_rate": str(inputs.get("labor_recovery_rate")) if inputs.get("labor_recovery_rate") is not None else None,
        "material_markup_percent": str(inputs.get("material_markup_percent")) if inputs.get("material_markup_percent") is not None else None,
        "standard_diagnostic_fee": str(inputs.get("standard_diagnostic_fee")) if inputs.get("standard_diagnostic_fee") is not None else None,
        "minimum_service_charge": str(inputs.get("minimum_service_charge")) if inputs.get("minimum_service_charge") is not None else None,
        "rounding_method": str(inputs.get("rounding_method") or "nearest_cent"),
        "material_markup_method": str(inputs.get("material_markup_method") or "fixed_percentage"),
        "material_markup_tiers": inputs.get("material_markup_tiers") or [],
        "material_specific_markup_overrides": inputs.get("material_specific_markup_overrides") or {},
        "material_category_markup_overrides": inputs.get("material_category_markup_overrides") or {},
        "minimum_material_selling_price": str(inputs.get("minimum_material_selling_price")) if inputs.get("minimum_material_selling_price") is not None else None,
    }
    markup_missing = (
        not policy["material_markup_tiers"]
        if policy["material_markup_method"] == "tiered_cost"
        else policy.get("material_markup_percent") in (None, "")
    )
    if policy.get("labor_recovery_rate") in (None, "") or markup_missing:
        return str(policy_id), policy, "incomplete"
    return str(policy_id), policy, "active"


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
    requested_material_key = (
        _MATERIAL_KEY.search(text).group(1).rstrip(".,;:")
        if _MATERIAL_KEY.search(text)
        else None
    )
    if material_cost is None and requested_material_key:
        material_candidates = await material_candidate_review_page(
            session,
            company_id=context.company.id,
            search=requested_material_key,
            review_flag=None,
            limit=5,
            offset=0,
            costs_visible=context.has_permission(PriceBookPermission.MANAGE),
        )
        exact_materials = tuple(
            item
            for item in material_candidates["items"]
            if str(item.get("vendor_sku", "")).casefold()
            == requested_material_key.casefold()
        )
        if len(exact_materials) == 1:
            # Standard-cost estimating is governed by the owner-authorized
            # workbook reference, never by an optional acquisition-cost field.
            evidence = exact_materials[0].get("standard_cost_evidence")
            if isinstance(evidence, dict) and evidence.get("amount") is not None:
                material_cost = _decimal(evidence["amount"])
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
        material_key: str | None = None,
        material_category: str | None = None,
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
                material_key=material_key,
                material_category=material_category,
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
            material_key=requested_material_key or "electric-water-heater-rebuild",
            material_category="water-heater",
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
            material_key=requested_material_key or "utility-sink-replacement",
            material_category="plumbing",
            missing=("Verified sink material cost", "Estimated installation labor hours"),
        )
        add_line(
            "Faucet installation",
            "Supply and install the selected faucet for the utility sink.",
            material_key=requested_material_key or "utility-faucet-installation",
            material_category="plumbing",
            missing=("Verified faucet material cost", "Estimated installation labor hours"),
        )
        if "hot water" in lower or "supply line" in lower:
            add_line(
                "New hot water supply line",
                "Supply and install a new hot water supply line for the utility sink.",
                missing=("Verified supply-line material cost", "Estimated installation labor hours"),
                material_key=requested_material_key or "hot-water-supply-line",
                material_category="plumbing",
            )
        questions.append("What fixture and connection conditions should the estimate allow for?")
    elif "drain" in lower:
        add_line(
            "Drain cleaning service",
            "Diagnose and clear the affected drain using the approved service method.",
            material_key=requested_material_key or "drain-cleaning",
            material_category="plumbing",
            missing=("Estimated labor hours or approved service price",),
        )
        questions.append("Which drain is affected and how accessible is it?")
    elif "toilet" in lower and ("replace" in lower or "install" in lower):
        add_line(
            "Toilet replacement",
            "Remove the existing toilet and install the selected replacement with required connections.",
            material_key=requested_material_key or "toilet-replacement",
            material_category="plumbing",
            missing=("Verified toilet material cost", "Estimated installation labor hours"),
        )
        questions.append("Is the replacement toilet already selected or should the estimate include a fixture allowance?")
    elif "water service" in lower or "service line" in lower:
        add_line(
            "Water service repair",
            "Inspect and repair the water service issue after the repair scope is confirmed.",
            material_key=requested_material_key or "water-service-repair",
            material_category="plumbing",
            missing=("Repair material cost", "Estimated labor hours", "Access or excavation requirements"),
        )
        questions.append("Where is the service failure located and is excavation required?")
    else:
        add_line(
            "Custom service",
            "Provide the requested service after confirming the scope, materials, and labor with the customer.",
            material_key=requested_material_key or "custom-service",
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
    policy_record = await _approved_pricing_policy(session, context)
    policy_reference = policy_record[0] if policy_record else None
    policy_status = policy_record[2] if policy_record else "missing"
    policy = policy_record[1] if policy_record and policy_status == "active" else None
    if policy_status == "incomplete":
        pricing_policy_message = "An approved pricing policy exists, but its hourly labor pricing basis and material markup methodology are incomplete. Open Luminary, complete both fields, save the policy, and approve the new policy version."
    elif policy_status == "missing":
        pricing_policy_message = "No complete approved company pricing policy is active. Open Luminary and approve both the hourly labor pricing basis and material markup before calculating an estimate."
    else:
        pricing_policy_message = "The active approved company pricing policy was retrieved and used by the deterministic pricing engine."
    priced_lines: list[EstimateAssistantLine] = []
    for line in lines:
        missing = list(line.missing_inputs)
        recommended: Decimal | None = None
        material_selling: Decimal | None = None
        labor_recovery: Decimal | None = None
        explanation: str | None = None
        calculation = None
        title_is_diagnostic = "diagnostic" in line.title.lower()
        if policy is None:
            missing = [
                item for item in missing
                if "approved material markup" not in item.lower()
                and "labor recovery rate" not in item.lower()
                and "approved company pricing policy" not in item.lower()
            ]
            if policy_status == "incomplete":
                missing.extend(("An approved hourly labor pricing basis", "An approved material markup methodology"))
            else:
                missing.append("A complete approved company pricing policy")
        elif title_is_diagnostic and policy.get("standard_diagnostic_fee") is not None:
            missing = [
                item for item in missing
                if "diagnostic fee" not in item.lower() and "diagnostic time" not in item.lower()
            ]
            recommended = _decimal(policy["standard_diagnostic_fee"])
            explanation = "Applied the approved company diagnostic fee."
        elif line.material_cost_total is not None or line.estimated_labor_hours is not None:
            markup = _decimal(policy.get("material_markup_percent"))
            rate = _decimal(policy.get("labor_recovery_rate"))
            missing = [
                item for item in missing
                if "approved material markup" not in item.lower()
                and "labor recovery rate" not in item.lower()
            ]
            tiered_markup_missing = policy.get("material_markup_method") == "tiered_cost" and not policy.get("material_markup_tiers")
            if line.material_cost_total is not None and markup is None and tiered_markup_missing:
                missing.append("An approved material markup")
            if line.estimated_labor_hours is not None and rate is None:
                missing.append("An approved labor recovery rate")
            if not missing:
                try:
                    calculation = calculate_pricing(
                        PricingCalculationRequest(
                            pricing_method="calculate",
                            material_cost_total=line.material_cost_total,
                            material_markup_percent=markup,
                            material_markup_method=str(policy.get("material_markup_method") or "fixed_percentage"),
                            material_markup_tiers=policy.get("material_markup_tiers") or [],
                            material_key=line.material_key,
                            material_category=line.material_category,
                            material_specific_markup_percent=(policy.get("material_specific_markup_overrides") or {}).get(line.material_key) if line.material_key else None,
                            material_category_markup_percent=(policy.get("material_category_markup_overrides") or {}).get(line.material_category) if line.material_category else None,
                            minimum_material_selling_price=_decimal(policy.get("minimum_material_selling_price")),
                            estimated_labor_hours=line.estimated_labor_hours,
                            labor_recovery_rate=rate,
                            minimum_service_charge=_decimal(policy.get("minimum_service_charge")),
                            rounding_method=str(policy.get("rounding_method") or "nearest_cent"),
                        )
                    )
                    recommended = calculation.recommended_selling_price
                    material_selling = calculation.material_selling_price
                    labor_recovery = calculation.labor_recovery
                    explanation = "Applied the approved company labor rate, material markup, minimum service charge, and rounding method."
                except ValueError as error:
                    missing.append(str(error))
        missing = list(dict.fromkeys(missing))
        priced_lines.append(
            line.model_copy(
                update={
                    "missing_inputs": tuple(missing),
                    "pricing_status": "READY" if recommended is not None and not missing else "PENDING_PRICING",
                    "recommended_selling_price": recommended,
                    "material_selling_price": material_selling,
                    "labor_recovery": labor_recovery,
                    "pricing_policy_reference": policy_reference,
                    "pricing_explanation": explanation,
                    "material_markup_percent": (calculation.applied_material_markup_percent if calculation is not None else _decimal(policy.get("material_markup_percent"))) if policy else None,
                    "material_markup_method": str(policy.get("material_markup_method") or "fixed_percentage") if policy else "fixed_percentage",
                    "material_markup_tiers": tuple(policy.get("material_markup_tiers") or ()) if policy else (),
                    "material_key": line.material_key,
                    "material_category": line.material_category,
                    "material_specific_markup_percent": _decimal((policy.get("material_specific_markup_overrides") or {}).get(line.material_key)) if policy and line.material_key else None,
                    "material_category_markup_percent": _decimal((policy.get("material_category_markup_overrides") or {}).get(line.material_category)) if policy and line.material_category else None,
                    "minimum_material_selling_price": _decimal(policy.get("minimum_material_selling_price")) if policy else None,
                    "labor_recovery_rate": _decimal(policy.get("labor_recovery_rate")) if policy else None,
                    "minimum_service_charge": _decimal(policy.get("minimum_service_charge")) if policy else None,
                    "rounding_method": policy.get("rounding_method") if policy else None,
                }
            )
        )
    lines = priced_lines
    policy_application_incomplete = policy is not None and any(
        line.pricing_status == "PENDING_PRICING" for line in lines
    )
    if policy is not None:
        questions = [
            question for question in questions
            if "approved material markup" not in question.lower()
            and "approved diagnostic fee" not in question.lower()
        ]
        if any(line.pricing_status == "PENDING_PRICING" for line in lines):
            questions.append("Provide the remaining cost or labor detail shown on the affected service.")
        if policy_application_incomplete:
            pricing_policy_message = "The active approved company pricing policy was retrieved, but one or more services still need a covered material tier or another required cost input."
    return EstimateAssistantResponse(
        conversation_id=request.conversation_id or uuid4(),
        interpretation=(
            "I organized the requested work and retrieved the active approved company pricing policy, but one or more services still need pricing inputs."
            if policy_application_incomplete
            else "I organized the requested work, applied the active approved company pricing policy, and prepared reviewable priced services."
            if policy is not None
            else f"I organized the requested work into reviewable estimate services. {pricing_policy_message}"
        ),
        lines=tuple(lines),
        questions=tuple(dict.fromkeys(questions)),
        matched_price_book_items=matched,
        pricing_policy=policy,
        pricing_policy_status=policy_status,
        pricing_policy_message=pricing_policy_message,
        limitations=(
            "This is deterministic estimate assistance; no generative provider was used.",
            "Missing costs and policies are shown as questions and are never converted to zero prices.",
        ),
    )
