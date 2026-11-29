import hashlib
import json
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.permissions.authorization import AuthorizationContext
from app.price_book.models import PriceBookComponent, PriceBookServiceItem

from .engine import (
    FinancialInputs,
    MaterialMarkupTier,
    SensitivityScenario,
    calculate_financial_requirements,
    calculate_price_sensitivity,
    calculate_service_price_band,
    workbook_break_even_rate,
    workbook_flat_rate_candidate,
)
from .models import (
    PricingBenchmarkObservation,
    PricingCalculationRun,
    PricingFinancialObjective,
)
from .schemas import BenchmarkCreate, ObjectiveCreate, PreviewRequest


def _canonical(value: object) -> tuple[dict[str, Any], str]:
    payload = jsonable_encoder(value)
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return payload, hashlib.sha256(encoded).hexdigest()


def _decimal(value: object | None) -> Decimal | None:
    return None if value is None else Decimal(str(value))


class PricingIntelligenceService:
    async def list_objectives(
        self, session: AsyncSession, *, context: AuthorizationContext
    ) -> list[PricingFinancialObjective]:
        result = await session.scalars(
            select(PricingFinancialObjective)
            .where(PricingFinancialObjective.company_id == context.company.id)
            .order_by(PricingFinancialObjective.revision.desc())
        )
        return list(result)

    async def create_objective(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        payload: ObjectiveCreate,
    ) -> PricingFinancialObjective:
        latest = await session.scalar(
            select(PricingFinancialObjective)
            .where(PricingFinancialObjective.company_id == context.company.id)
            .order_by(PricingFinancialObjective.revision.desc())
            .limit(1)
        )
        assumptions = dict(latest.advanced_assumptions) if latest else {}
        if payload.advanced_assumptions is not None:
            assumptions.update(
                payload.advanced_assumptions.model_dump(
                    mode="json", exclude_none=True, exclude_defaults=True
                )
            )
        objective = PricingFinancialObjective(
            company_id=context.company.id,
            revision=(latest.revision + 1) if latest else 1,
            desired_owner_salary=payload.desired_owner_salary,
            target_net_operating_margin=payload.target_net_operating_margin,
            currency=payload.currency,
            advanced_assumptions=assumptions,
            methodology_classification=payload.methodology_classification,
            methodology_notes=payload.methodology_notes,
            status="draft",
            version=1,
            supersedes_objective_id=latest.id if latest else None,
            created_by_user_id=context.user.id,
        )
        session.add(objective)
        await session.commit()
        await session.refresh(objective)
        return objective

    async def approve_objective(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        objective_id: UUID,
        expected_version: int,
        reason: str,
    ) -> PricingFinancialObjective:
        objective = await session.scalar(
            select(PricingFinancialObjective).where(
                PricingFinancialObjective.id == objective_id,
                PricingFinancialObjective.company_id == context.company.id,
            )
        )
        if objective is None:
            raise LookupError("objective not found")
        if objective.status != "draft" or objective.version != expected_version:
            raise RuntimeError("objective changed or is not a draft")
        approved = list(
            await session.scalars(
                select(PricingFinancialObjective).where(
                    PricingFinancialObjective.company_id == context.company.id,
                    PricingFinancialObjective.status == "approved",
                )
            )
        )
        for prior in approved:
            prior.status = "superseded"
            prior.version += 1
        await session.flush()
        objective.status = "approved"
        objective.version += 1
        objective.approved_by_user_id = context.user.id
        objective.approved_at = datetime.now(timezone.utc)
        objective.approval_reason = reason
        await session.commit()
        await session.refresh(objective)
        return objective

    async def list_benchmarks(
        self, session: AsyncSession, *, context: AuthorizationContext
    ) -> list[PricingBenchmarkObservation]:
        result = await session.scalars(
            select(PricingBenchmarkObservation)
            .where(PricingBenchmarkObservation.company_id == context.company.id)
            .order_by(PricingBenchmarkObservation.created_at.desc())
        )
        return list(result)

    async def create_benchmark(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        payload: BenchmarkCreate,
    ) -> PricingBenchmarkObservation:
        observation = PricingBenchmarkObservation(
            company_id=context.company.id,
            metric_key=payload.metric_key,
            value=payload.value,
            unit=payload.unit,
            source_title=payload.source_title,
            publisher=payload.publisher,
            source_uri=payload.source_uri,
            source_digest=payload.source_digest,
            published_on=payload.published_on,
            retrieved_on=payload.retrieved_on,
            definition=payload.definition,
            methodology=payload.methodology,
            applicability={
                "trade": payload.trade,
                "geography": payload.geography,
                "company_size": payload.company_size,
                "business_segment": payload.business_segment,
                "service_mix": payload.service_mix,
            },
            status="draft",
            created_by_user_id=context.user.id,
        )
        session.add(observation)
        await session.commit()
        await session.refresh(observation)
        return observation

    async def approve_benchmark(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        benchmark_id: UUID,
    ) -> PricingBenchmarkObservation:
        benchmark = await session.scalar(
            select(PricingBenchmarkObservation).where(
                PricingBenchmarkObservation.id == benchmark_id,
                PricingBenchmarkObservation.company_id == context.company.id,
            )
        )
        if benchmark is None:
            raise LookupError("benchmark not found")
        if benchmark.status != "draft":
            raise RuntimeError("benchmark is not a draft")
        benchmark.status = "approved"
        benchmark.approved_by_user_id = context.user.id
        await session.commit()
        await session.refresh(benchmark)
        return benchmark

    async def preview(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        payload: PreviewRequest,
    ) -> PricingCalculationRun:
        objective = await session.scalar(
            select(PricingFinancialObjective).where(
                PricingFinancialObjective.id == payload.objective_id,
                PricingFinancialObjective.company_id == context.company.id,
            )
        )
        if objective is None:
            raise LookupError("objective not found")
        assumptions = objective.advanced_assumptions
        financial = calculate_financial_requirements(
            FinancialInputs(
                desired_owner_salary=Decimal(str(objective.desired_owner_salary)),
                target_net_operating_margin=Decimal(
                    str(objective.target_net_operating_margin)
                ),
                annual_operating_overhead=_decimal(
                    assumptions.get("annual_operating_overhead")
                ),
                owner_salary_burden_rate=_decimal(
                    assumptions.get("owner_salary_burden_rate")
                ),
                direct_cost_ratio=_decimal(assumptions.get("direct_cost_ratio")),
                payment_processing_ratio=_decimal(
                    assumptions.get("payment_processing_ratio")
                ),
                annual_productive_hours=_decimal(
                    assumptions.get("annual_productive_hours")
                ),
                historical_revenue_per_productive_hour=_decimal(
                    assumptions.get("historical_revenue_per_productive_hour")
                ),
                non_operating_cash_requirement=_decimal(
                    assumptions.get("non_operating_cash_requirement")
                ),
                overhead_excludes_owner_compensation=assumptions.get(
                    "overhead_excludes_owner_compensation"
                ),
            )
        )
        historical_break_even = workbook_break_even_rate(
            annual_direct_labor_per_technician=_decimal(
                assumptions.get("annual_direct_labor_per_technician")
            ),
            annual_truck_cost_per_technician=_decimal(
                assumptions.get("annual_truck_cost_per_technician")
            ),
            annual_shared_overhead_excluding_owner_compensation=_decimal(
                assumptions.get("annual_shared_overhead_excluding_owner_compensation")
            ),
            desired_annual_owner_salary=Decimal(str(objective.desired_owner_salary)),
            technician_count=_decimal(assumptions.get("technician_count")),
            annual_billable_hours_per_technician=_decimal(
                assumptions.get("annual_billable_hours_per_technician")
            ),
        )
        service_result: dict[str, object] | None = None
        workbook_candidate: dict[str, Decimal | str] | None = None
        service_name: str | None = None
        service_evidence: dict[str, object] | None = None
        if payload.service_item_id is not None:
            service = await session.scalar(
                select(PriceBookServiceItem).where(
                    PriceBookServiceItem.id == payload.service_item_id,
                    PriceBookServiceItem.company_id == context.company.id,
                )
            )
            if service is None:
                raise LookupError("service item not found")
            service_name = service.name
            costs: Decimal | None = None
            labor_hours: Decimal | None = None
            material_cost = Decimal(0)
            missing_components: list[str] = []
            if service.current_version_id is not None:
                components = list(
                    await session.scalars(
                        select(PriceBookComponent).where(
                            PriceBookComponent.company_id == context.company.id,
                            PriceBookComponent.price_version_id
                            == service.current_version_id,
                        )
                    )
                )
                if components:
                    costs = Decimal(0)
                    labor_hours = Decimal(0)
                    for component in components:
                        if component.unit_cost is None:
                            missing_components.append(component.label)
                            costs = None
                        elif costs is not None:
                            costs += Decimal(str(component.quantity)) * Decimal(
                                str(component.unit_cost)
                            )
                        if component.component_type == "labor":
                            labor_hours += Decimal(str(component.quantity))
                        elif (
                            component.component_type == "material"
                            and component.unit_cost is not None
                        ):
                            material_cost += Decimal(str(component.quantity)) * Decimal(
                                str(component.unit_cost)
                            )
                else:
                    missing_components.append("price book cost components")
            else:
                components = []
                missing_components.append("current price book version")
            service_evidence = {
                "service_item_id": str(service.id),
                "service_code": service.code,
                "service_name": service.name,
                "current_version_id": (
                    str(service.current_version_id)
                    if service.current_version_id is not None
                    else None
                ),
                "components": [
                    {
                        "component_id": str(component.id),
                        "component_type": component.component_type,
                        "code": component.code,
                        "label": component.label,
                        "quantity": component.quantity,
                        "unit_cost": component.unit_cost,
                    }
                    for component in components
                ],
                "missing_evidence": missing_components,
                "historical_selling_price_consumed": False,
            }
            service_result = calculate_service_price_band(
                explicit_direct_cost=costs if not missing_components else None,
                labor_hours=labor_hours if not missing_components else None,
                annual_fixed_requirement=financial.fixed_accounting_requirement,
                annual_productive_hours=_decimal(
                    assumptions.get("annual_productive_hours")
                ),
                payment_processing_ratio=_decimal(
                    assumptions.get("payment_processing_ratio")
                ),
                target_margin=Decimal(str(objective.target_net_operating_margin)),
                market_supported_upper_price=payload.market_supported_upper_price,
            )
            if missing_components:
                service_result["missing_price_book_evidence"] = missing_components
            historical_margin = _decimal(
                assumptions.get("historical_pricing_gross_margin")
            )
            minimum_job = _decimal(assumptions.get("minimum_job_charge"))
            rounding = _decimal(assumptions.get("rounding_increment"))
            tiers = assumptions.get("material_markup_tiers") or []
            break_even_rate = historical_break_even.get("break_even_labor_rate")
            if (
                not missing_components
                and labor_hours is not None
                and isinstance(break_even_rate, Decimal)
                and historical_margin is not None
                and minimum_job is not None
                and rounding is not None
                and tiers
            ):
                workbook_candidate = workbook_flat_rate_candidate(
                    labor_hours=labor_hours,
                    aggregate_material_cost=material_cost,
                    break_even_labor_rate=break_even_rate,
                    pricing_gross_margin=historical_margin,
                    markup_tiers=tuple(
                        MaterialMarkupTier(
                            minimum_cost=Decimal(str(item["minimum_cost"])),
                            multiplier=Decimal(str(item["multiplier"])),
                        )
                        for item in tiers
                    ),
                    minimum_job_charge=minimum_job,
                    rounding_increment=rounding,
                )

        sensitivity: dict[str, object] | None = None
        if payload.sensitivity is not None:
            value = payload.sensitivity
            sensitivity = calculate_price_sensitivity(
                baseline_price=value.baseline_price,
                proposed_price=value.proposed_price,
                variable_cost_per_job=value.variable_cost_per_job,
                baseline_acceptance_rate=value.baseline_acceptance_rate,
                scenarios=tuple(
                    SensitivityScenario(
                        name=item.name,
                        qualified_estimate_volume=item.qualified_estimate_volume,
                        acceptance_rate=item.acceptance_rate,
                    )
                    for item in value.scenarios
                ),
            )
            sensitivity["evidence_reference"] = value.evidence_reference

        approved_benchmarks = list(
            await session.scalars(
                select(PricingBenchmarkObservation).where(
                    PricingBenchmarkObservation.company_id == context.company.id,
                    PricingBenchmarkObservation.status == "approved",
                )
            )
        )
        company_metrics: dict[str, Decimal | None] = {
            "annual_revenue": financial.required_annual_revenue,
            "revenue_per_productive_hour": financial.required_revenue_per_productive_hour,
            "net_operating_margin": Decimal(str(objective.target_net_operating_margin)),
            "direct_cost_ratio": _decimal(assumptions.get("direct_cost_ratio")),
        }
        benchmark_comparisons: list[dict[str, object]] = []
        for benchmark in approved_benchmarks:
            company_value = company_metrics.get(benchmark.metric_key)
            if company_value is None:
                continue
            benchmark_value = Decimal(str(benchmark.value))
            benchmark_comparisons.append(
                {
                    "metric_key": benchmark.metric_key,
                    "company_value": company_value,
                    "benchmark_value": benchmark_value,
                    "variance": company_value - benchmark_value,
                    "unit": benchmark.unit,
                    "source_title": benchmark.source_title,
                    "source_digest": benchmark.source_digest,
                    "published_on": benchmark.published_on,
                    "applicability": benchmark.applicability,
                }
            )

        input_snapshot, input_digest = _canonical(
            {
                "objective": {
                    "id": str(objective.id),
                    "revision": objective.revision,
                    "desired_owner_salary": objective.desired_owner_salary,
                    "target_net_operating_margin": objective.target_net_operating_margin,
                    "currency": objective.currency,
                    "advanced_assumptions": objective.advanced_assumptions,
                    "methodology_classification": objective.methodology_classification,
                    "methodology_notes": objective.methodology_notes,
                },
                "service_item_id": str(payload.service_item_id)
                if payload.service_item_id
                else None,
                "service_evidence": service_evidence,
                "market_supported_upper_price": payload.market_supported_upper_price,
                "market_evidence_reference": payload.market_evidence_reference,
                "sensitivity": payload.sensitivity,
            }
        )
        result_snapshot, result_digest = _canonical(
            {
                "financial": asdict(financial),
                "historical_workbook_break_even": historical_break_even,
                "service_name": service_name,
                "service_price_band": service_result,
                "historical_workbook_candidate": workbook_candidate,
                "sensitivity": sensitivity,
                "benchmark_comparisons": benchmark_comparisons,
                "methodology_classification": objective.methodology_classification,
                "publication_authority": "none_draft_only",
            }
        )
        status = (
            "incomplete"
            if financial.missing_inputs
            or (service_result and service_result.get("status") == "incomplete")
            else "draft_only"
        )
        run = PricingCalculationRun(
            company_id=context.company.id,
            objective_id=objective.id,
            service_item_id=payload.service_item_id,
            input_snapshot=input_snapshot,
            result_snapshot=result_snapshot,
            input_digest=input_digest,
            result_digest=result_digest,
            status=status,
            created_by_user_id=context.user.id,
        )
        session.add(run)
        await session.commit()
        await session.refresh(run)
        return run

    async def list_runs(
        self, session: AsyncSession, *, context: AuthorizationContext
    ) -> list[PricingCalculationRun]:
        result = await session.scalars(
            select(PricingCalculationRun)
            .where(PricingCalculationRun.company_id == context.company.id)
            .order_by(PricingCalculationRun.created_at.desc())
            .limit(100)
        )
        return list(result)


pricing_intelligence_service = PricingIntelligenceService()
