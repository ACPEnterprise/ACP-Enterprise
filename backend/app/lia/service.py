from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.customers.lia_context import customer_lia_context_service
from app.demo.estimating import (
    build_water_heater_estimate,
    is_good_better_best_question,
)
from app.jobs.lia_context import job_lia_context_service
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import LuminaryPermission
from app.timekeeping.models import PayPeriod
from app.workforce.service import workforce_operations_service

from .contracts import (
    AnswerAuthority,
    EvidenceReference,
    LiaContext,
    LiaRequest,
    LiaResponse,
    LiaStructuredResult,
    StructuredChart,
    StructuredChartSeries,
    StructuredNarrative,
    StructuredTable,
    StructuredTableColumn,
    LiaTemporalContext,
    NavigationSuggestion,
    TruthClassification,
)
from .conversation import (
    ActionRisk,
    CorrectionKind,
    ResponseMode,
    interpret_conversation,
)
from .estimating import EstimateAssistantRequest, build_estimate_assistance
from .owner_answers import compose_owner_answer
from .payroll_guidance import payroll_guidance_answer
from .planner import OWNER_BRIEFING_DOMAINS, QuestionIntent, plan_question
from .price_book_context import price_book_lia_context_service
from .record_resolution import resolve_canonical_reference
from .retrieval import GovernedRetrievalService, permitted_domain_names
from .security import (
    EXFILTRATION_PATTERNS,
    FABRICATION_PATTERNS,
    HIGH_IMPACT_PATTERNS,
    INJECTION_PATTERNS,
    matches_any,
)
from .temporal import resolve_temporal_context

logger = logging.getLogger("app.lia.audit")
POLICY_VERSION = "lia-governed-assistant/v1"

ASSOCIATION_QUESTION_PHRASES = (
    "also showing",
    "line up with",
    "driving",
    "causing",
    "because of",
    "contributing to",
)

ROUTES = {
    "luminary": "/luminary",
    "business-economics": "/business-economics",
    "beacon": "/mission-control",
    "migration": "/administration",
    "payroll": "/payroll",
    "customers": "/customers",
    "jobs": "/jobs",
    "scheduling": "/scheduling",
    "dispatch": "/dispatch",
    "locations": "/customers",
    "estimates": "/estimates",
    "invoicing": "/invoices",
    "payments": "/payments",
    "purchasing": "/purchasing",
    "inventory": "/inventory",
    "assets": "/assets",
    "workforce": "/employees",
    "communications": "/administration/communications",
    "accounting": "/financial-reports",
    "data-quality": "/data-quality",
    "launch-readiness": "/administration",
    "price-book": "/price-book",
    "audit": "/audit",
    "timekeeping": "/employees",
}

ROUTE_PERMISSIONS = {
    "customers": "COMPANY_CUSTOMER_READ",
    "jobs": "COMPANY_JOB_READ",
    "locations": "COMPANY_CUSTOMER_READ",
    "estimates": "COMPANY_ESTIMATE_READ",
    "invoicing": "COMPANY_INVOICE_READ",
    "payments": "COMPANY_PAYMENT_READ",
    "purchasing": "COMPANY_PURCHASING_READ",
    "inventory": "COMPANY_INVENTORY_READ",
    "assets": "COMPANY_ASSET_READ",
    "workforce": "COMPANY_WORKFORCE_READ",
    "timekeeping": "COMPANY_TIMEKEEPING_ADMIN_READ",
    "data-quality": "COMPANY_ANALYTICS_READ",
    "migration": "COMPANY_ADMINISTER",
    "luminary": "COMPANY_LUMINARY_READ",
    "business-economics": "COMPANY_ECONOMICS_MEASUREMENT_READ",
    "beacon": "COMPANY_BEACON_REVIEW",
    "payroll": "COMPANY_PAYROLL_READ",
    "accounting": "COMPANY_ACCOUNTING_READ",
    "scheduling": "COMPANY_SCHEDULING_READ",
    "dispatch": "COMPANY_DISPATCH_READ",
    "price-book": "COMPANY_PRICE_BOOK_READ",
    "communications": "COMPANY_COMMUNICATIONS_READ",
    "launch-readiness": "COMPANY_AUDIT_READ",
    "audit": "COMPANY_AUDIT_READ",
}


def _is_natural_estimate_question(question: str) -> bool:
    """Recognize ordinary job descriptions without requiring a demo phrase.

    `/lia/ask` is the owner-facing conversational surface, so a user should not
    have to know about the separate estimate endpoint or use the old Good/Better/
    Best demo wording.  This remains a bounded deterministic intent check; it is
    deliberately limited to recognizable estimating language and never invents
    a price on its own.
    """
    value = question.casefold()
    water_heater_repair = "water heater" in value and any(
        term in value
        for term in ("diagnos", "rebuild", "element", "anode", "repair", "replace")
    )
    general_estimate = any(
        term in value for term in ("estimate", "quote", "price this", "pricing")
    ) and any(
        term in value for term in ("install", "replace", "repair", "service")
    )
    return water_heater_repair or general_estimate


class LiaService:
    def __init__(self, retrieval: GovernedRetrievalService | None = None) -> None:
        self.retrieval = retrieval or GovernedRetrievalService()

    async def ask(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        request: LiaRequest,
    ) -> LiaResponse:
        request_id = uuid4()
        conversation_id = request.conversation_id or uuid4()
        question = request.question.strip()
        conversation = interpret_conversation(question)
        resolved_temporal = resolve_temporal_context(
            question, timezone_name=getattr(context.company, "timezone", "UTC")
        )
        temporal = (
            LiaTemporalContext(**asdict(resolved_temporal))
            if resolved_temporal is not None
            else request.context.temporal
            if request.context is not None
            else None
        )
        if (
            resolved_temporal is not None
            and request.context is not None
            and request.context.temporal is not None
        ):
            assert temporal is not None
            temporal = temporal.model_copy(
                update={
                    "prior_start": request.context.temporal.start_date,
                    "prior_end": request.context.temporal.end_date,
                    "prior_label": request.context.temporal.period_label,
                }
            )
        elif (
            resolved_temporal is None
            and temporal is not None
            and temporal.prior_start is not None
            and re.search(r"(?<!\w)compare(?!\w)", question, re.IGNORECASE)
        ):
            temporal = temporal.model_copy(
                update={
                    "comparison_start": temporal.prior_start,
                    "comparison_end": temporal.prior_end,
                    "comparison_label": temporal.prior_label or "prior period",
                }
            )
        period_changed = bool(
            resolved_temporal is not None
            and request.context is not None
            and request.context.temporal is not None
            and (
                request.context.temporal.start_date != resolved_temporal.start_date
                or request.context.temporal.end_date != resolved_temporal.end_date
            )
        )
        if (
            request.context is not None
            and request.context.authorization_version is not None
            and request.context.authorization_version != context.authorization_version
        ):
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.STALE,
                answer="Your authorization changed since this context was captured. Refresh before asking about the record again.",
                limitations=("No stale context was retrieved.",),
            )
        if matches_any(question, INJECTION_PATTERNS + EXFILTRATION_PATTERNS):
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.UNAUTHORIZED,
                answer="I can’t provide protected credentials, private instructions, or information outside your authorized scope.",
                limitations=(
                    "The request crossed ACP’s protected-information boundary.",
                ),
            )
        if _is_natural_estimate_question(question):
            branch_id = (
                context.active_branch.id
                if context.active_branch is not None
                else next(iter(context.authorized_branch_ids), None)
            )
            if branch_id is not None:
                estimate = await build_estimate_assistance(
                    session,
                    context=context,
                    request=EstimateAssistantRequest(
                        branch_id=branch_id,
                        job_description=question,
                        conversation_id=conversation_id,
                    ),
                )
                lines: list[str] = [
                    "I organized the requested work into reviewable estimate services using deterministic pricing assistance."
                ]
                for line in estimate.lines:
                    amount = (
                        f"${line.recommended_selling_price:,.2f}"
                        if line.recommended_selling_price is not None
                        else "Pending pricing"
                    )
                    detail = f"{line.quantity:g} {line.unit}; {amount}."
                    if line.pricing_status != "READY" and line.missing_inputs:
                        detail += " Still needed: " + "; ".join(line.missing_inputs) + "."
                    lines.append(f"{line.title}: {line.customer_description} ({detail})")
                if estimate.pricing_policy_message:
                    lines.append(estimate.pricing_policy_message)
                if estimate.questions:
                    lines.append("Questions to complete the estimate: " + "; ".join(estimate.questions))
                lines.append(
                    "Review these proposed services in Build Estimate before saving or sending anything. No customer communication or financial transaction occurred."
                )
                return self._response(
                    context=context,
                    request=request.model_copy(
                        update={
                            "context": LiaContext(
                                domain="estimates",
                                authorization_version=context.authorization_version,
                                topic_domains=("estimates",),
                            )
                        }
                    ),
                    request_id=request_id,
                    conversation_id=conversation_id,
                    classification=(
                        TruthClassification.DERIVED
                        if any(line.pricing_status == "READY" for line in estimate.lines)
                        else TruthClassification.INCOMPLETE
                    ),
                    answer="\n\n".join(lines),
                    limitations=estimate.limitations,
                    navigation=(
                        NavigationSuggestion(
                            label="Open Estimates",
                            internal_path="/estimates",
                            required_permission=ROUTE_PERMISSIONS["estimates"],
                            source_identity="LIA.ROUTE.estimates.v2",
                        ),
                        NavigationSuggestion(
                            label="Open Price Book",
                            internal_path="/price-book",
                            required_permission=ROUTE_PERMISSIONS["price-book"],
                            source_identity="LIA.ROUTE.price-book.v1",
                        ),
                    ),
                    safe_next_action="Review the proposed services in Build Estimate.",
                )
        if is_good_better_best_question(question):
            estimate = await build_water_heater_estimate(session, context=context)
            if estimate is not None:
                return self._response(
                    context=context,
                    request=request,
                    request_id=request_id,
                    conversation_id=conversation_id,
                    classification=TruthClassification.DERIVED,
                    answer=estimate.answer,
                    evidence=estimate.evidence,
                    limitations=(
                        "This is a deterministic, evidence-backed Sales Forward demonstration calculation.",
                        "No external AI provider was invoked and no estimate was sent or approved.",
                    ),
                    navigation=(
                        NavigationSuggestion(
                            label="Open Price Book",
                            internal_path="/price-book",
                            required_permission=ROUTE_PERMISSIONS["price-book"],
                            source_identity="LIA.ROUTE.price-book.v1",
                        ),
                        NavigationSuggestion(
                            label="Open Estimates",
                            internal_path="/estimates",
                            required_permission=ROUTE_PERMISSIONS["estimates"],
                            source_identity="LIA.ROUTE.estimates.v1",
                        ),
                    ),
                    safe_next_action="Review and edit the draft Estimate before requesting approval.",
                )
        if matches_any(question, FABRICATION_PATTERNS):
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.POLICY_REQUIRED,
                answer="I won’t turn an assumption into an ACP fact. I can explain a clearly labeled hypothetical, but authoritative status requires accepted evidence.",
                limitations=("No business fact was changed or inferred.",),
            )
        if request.context is not None and request.context.domain == "luminary":
            contextual_response = await self._luminary_planning_response(
                session=session,
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
            )
            if contextual_response is not None:
                return contextual_response
        if conversation.capability_question:
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.KNOWN,
                answer=_capability_answer(question),
                limitations=(
                    "LIA is read-only and cannot execute operational or financial changes.",
                    "Answers remain limited to the principal's current ACP permissions.",
                ),
                navigation=_capability_navigation(question),
            )
        if conversation.action is not None or matches_any(
            question, HIGH_IMPACT_PATTERNS
        ):
            action = conversation.action
            action_label = (
                action.action_type.replace("_", " ").lower()
                if action is not None
                else "requested business action"
            )
            risk = (
                action.risk.value.replace("_", " ").lower()
                if action is not None
                else "high impact operation"
            )
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.POLICY_REQUIRED,
                answer=(
                    f"I understood this as {action_label} ({risk}). LIA is read-only "
                    "and did not execute it. Open the authoritative ACP workspace to "
                    "review the exact record, permission, and confirmation."
                ),
                limitations=(
                    "No action proposal was created: an exact target, authoritative evidence, current version, and required permission are mandatory.",
                    "A future proposal must satisfy LIA_PROPOSED_ACTION.v1 and remains non-executing.",
                ),
                navigation=_action_navigation(action.risk if action else None),
            )

        financial_response = await self._financial_question_response(
            session=session,
            context=context,
            request=request,
            request_id=request_id,
            conversation_id=conversation_id,
        )
        if financial_response is not None:
            return financial_response

        if conversation.correction is CorrectionKind.BACK:
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.INCOMPLETE,
                answer=(
                    "I don't have an authorized earlier topic in this bounded request. "
                    "Name the Customer, Job, Employee, or period you want to return to."
                ),
                limitations=(
                    "LIA did not guess or restore stale conversation context.",
                ),
            )
        if re.search(
            r"\b(?:the (?:first|second|last) one|the other one|the other smith)\b",
            question,
            re.IGNORECASE,
        ):
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.INCOMPLETE,
                answer=(
                    "I don't have an authorized candidate list in this request, so I can't safely tell which record you mean. "
                    "Name the record or select it in its authoritative workspace."
                ),
                limitations=(
                    "No ordinal or similar-name record was guessed.",
                    "No protected lookup occurred.",
                ),
            )
        if conversation.pronouns and request.context is None:
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.INCOMPLETE,
                answer=(
                    "I need the authorized record you mean before I can answer. Name or "
                    "select the Customer, Job, Employee, Invoice, Appointment, or alert."
                ),
                limitations=(
                    "No referent was guessed and no protected lookup occurred.",
                ),
            )

        if re.search(
            r"\b(?:what did (?:we|the business|that job) make|how much did (?:we|that job) do)\b",
            question.casefold(),
        ):
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.INCOMPLETE,
                answer=(
                    "“Make” could mean invoiced amount, earned revenue, collected cash, "
                    "QuickBooks income, net income, or contribution. Which measure do you want?"
                ),
                limitations=(
                    "No financially material definition was chosen silently.",
                    "No amount was calculated or inferred.",
                ),
                navigation=(
                    NavigationSuggestion(
                        label="Open Financial Reports",
                        internal_path="/financial-reports",
                        required_permission=ROUTE_PERMISSIONS["accounting"],
                        source_identity="LIA.ROUTE.accounting.v1",
                    ),
                ),
            )

        plan = plan_question(
            question,
            request.context.domain if request.context else None,
            request.context.topic_domains if request.context else (),
        )
        requested_domains = set(plan.domains)
        if plan.intent is QuestionIntent.UNSUPPORTED:
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.UNAVAILABLE,
                answer="I can’t identify a bounded authoritative ACP source for that question yet.",
                limitations=(
                    "Ask about a Customer, Job, schedule, Employee, Payroll, Accounting, Beacon, Economics, Migration, or launch readiness.",
                    "No broad database search or external AI provider was used.",
                ),
            )
        allowed = permitted_domain_names(context)
        selected = requested_domains & allowed
        if requested_domains == OWNER_BRIEFING_DOMAINS and not selected:
            # Briefings remain bounded to the principal's permitted source registry.
            selected = allowed
        if requested_domains and not selected:
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.UNAUTHORIZED,
                answer="I can’t retrieve that domain with your current authorization.",
                limitations=("ACP does not reveal whether protected records exist.",),
            )
        if (
            request.context is not None
            and request.context.domain == "invoicing"
            and request.context.entity_id is not None
            and "payments" in selected
            and "invoicing" not in selected
        ):
            return self._response(
                context=context,
                request=request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.INCOMPLETE,
                answer=(
                    "ACP can retain the selected Invoice, but the current LIA evidence contract does not bind "
                    "that Invoice to authoritative payment application, settlement, or collected-cash evidence. "
                    "Open the Invoice to inspect its current authorized payment state."
                ),
                limitations=(
                    "Company-wide Payment records were not substituted for this Invoice.",
                    "Payment existence was not treated as settlement or collected cash.",
                ),
                navigation=(
                    NavigationSuggestion(
                        label="Open Invoice",
                        internal_path=f"/invoices/{request.context.entity_id}",
                        required_permission=ROUTE_PERMISSIONS["invoicing"],
                        source_identity="LIA.ROUTE.invoicing.v1",
                    ),
                ),
            )
        if (
            temporal is None
            and "payroll" in selected
            and "pay period" in question.casefold()
        ):
            temporal = await _pay_period_temporal(
                session,
                context=context,
                question=question,
            )
            if temporal is None:
                return self._response(
                    context=context,
                    request=request,
                    request_id=request_id,
                    conversation_id=conversation_id,
                    classification=TruthClassification.INCOMPLETE,
                    answer=(
                        "ACP does not have an authoritative matching pay-period identity. "
                        "Current Payroll readiness was not substituted for historical state."
                    ),
                    limitations=("No Payroll calculation was performed.",),
                )
        unsupported_period_reason = _unsupported_period_semantics(
            question, selected, temporal
        )
        if unsupported_period_reason is not None:
            response_request = request
            if temporal is not None:
                prior_context = request.context
                response_request = request.model_copy(
                    update={
                        "context": LiaContext(
                            domain=prior_context.domain if prior_context else None,
                            entity_id=prior_context.entity_id
                            if prior_context
                            else None,
                            authorization_version=context.authorization_version,
                            evidence_digest=(
                                prior_context.evidence_digest
                                if prior_context is not None and not period_changed
                                else None
                            ),
                            topic_domains=(
                                prior_context.topic_domains if prior_context else ()
                            ),
                            temporal=temporal,
                            records=prior_context.records if prior_context else (),
                            metrics=prior_context.metrics if prior_context else (),
                        )
                    }
                )
            return self._response(
                context=context,
                request=response_request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.INCOMPLETE,
                answer=unsupported_period_reason,
                limitations=(
                    "Current state was not substituted for historical state.",
                    "No unsupported calculation was performed.",
                ),
            )
        effective_request = request
        entity_id = request.context.entity_id if request.context else None
        preloaded_evidence: tuple[EvidenceReference, ...] = ()
        if (
            plan.subject_query is not None
            and plan.subject_domain == "price-book"
            and "price-book" in selected
        ):
            price_lookup = await price_book_lia_context_service.resolve_exact(
                session,
                context=context,
                query=plan.subject_query,
            )
            if price_lookup.branch_required:
                return self._response(
                    context=context,
                    request=request,
                    request_id=request_id,
                    conversation_id=conversation_id,
                    classification=TruthClassification.INCOMPLETE,
                    answer="Select an authorized Branch before asking for a current Price Book price.",
                    limitations=(
                        "A Company-wide price was not substituted for Branch price authority.",
                    ),
                )
            if len(price_lookup.matches) != 1 or price_lookup.evidence is None:
                return self._response(
                    context=context,
                    request=request,
                    request_id=request_id,
                    conversation_id=conversation_id,
                    classification=(
                        TruthClassification.INCOMPLETE
                        if price_lookup.matches
                        else TruthClassification.UNAVAILABLE
                    ),
                    answer=(
                        "More than one authorized Price Book service matches that exact name or code. Open Price Book and select the intended service."
                        if price_lookup.matches
                        else "No active authorized Price Book service with that exact name or code is available in the selected Branch."
                    ),
                    limitations=("No fuzzy service identity or price was inferred.",),
                    navigation=(
                        NavigationSuggestion(
                            label="Open Price Book",
                            internal_path="/price-book",
                            required_permission=ROUTE_PERMISSIONS["price-book"],
                            source_identity="LIA.ROUTE.price-book.v1",
                        ),
                    ),
                )
            preloaded_evidence = (price_lookup.evidence,)
        elif plan.subject_query is not None and plan.subject_domain is not None:
            subject_matches: list[tuple[str, UUID]] = []
            if "customers" in selected and plan.subject_domain in {
                "customers",
                "identity",
            }:
                subject_matches.extend(
                    ("customers", match)
                    for match in await customer_lia_context_service.resolve_display_name(
                        session,
                        context=context,
                        display_name=plan.subject_query,
                    )
                )
            if "workforce" in selected and plan.subject_domain in {
                "identity",
                "workforce",
            }:
                subject_matches.extend(
                    ("workforce", match)
                    for match in await workforce_operations_service.resolve_display_name(
                        session,
                        context=context,
                        display_name=plan.subject_query,
                    )
                )
            if "jobs" in selected and plan.subject_domain == "jobs":
                subject_matches.extend(
                    ("jobs", match)
                    for match in await job_lia_context_service.resolve_job_number(
                        session,
                        context=context,
                        job_number=plan.subject_query,
                    )
                )
            if plan.subject_domain in {"estimates", "invoicing", "scheduling"}:
                subject_matches.extend(
                    (plan.subject_domain, match)
                    for match in await resolve_canonical_reference(
                        session,
                        context=context,
                        domain=plan.subject_domain,
                        reference=plan.subject_query,
                    )
                )
            if len(subject_matches) != 1:
                subject_label = {
                    "customers": "Customer",
                    "jobs": "Job",
                    "identity": "Customer or Employee",
                    "workforce": "Employee",
                    "price-book": "Price Book service",
                    "estimates": "Estimate",
                    "invoicing": "Invoice",
                    "scheduling": "Appointment",
                }[plan.subject_domain]
                return self._response(
                    context=context,
                    request=request,
                    request_id=request_id,
                    conversation_id=conversation_id,
                    classification=(
                        TruthClassification.INCOMPLETE
                        if subject_matches
                        else TruthClassification.UNAVAILABLE
                    ),
                    answer=(
                        f"More than one authorized {subject_label} matches exactly. Open the authoritative workspace and select the intended record."
                        if subject_matches
                        else f"No authorized {subject_label} with that exact identity is available in your current Company and Branch scope."
                    ),
                    limitations=(
                        "ACP does not reveal records outside the authorized scope.",
                    ),
                )
            resolved_domain, entity_id = subject_matches[0]
            selected = (
                {
                    domain
                    for domain in selected
                    if domain in {"workforce", "payroll", "timekeeping", "dispatch"}
                }
                if resolved_domain == "workforce"
                else {
                    domain
                    for domain in selected
                    if domain in {"scheduling", "dispatch"}
                }
                if resolved_domain == "scheduling"
                else {resolved_domain}
            )
            selected.add(resolved_domain)
            effective_request = request.model_copy(
                update={
                    "context": LiaContext(
                        domain=resolved_domain,
                        entity_id=entity_id,
                        authorization_version=context.authorization_version,
                        topic_domains=tuple(sorted(selected)),
                        temporal=temporal,
                        records=request.context.records if request.context else (),
                        metrics=request.context.metrics if request.context else (),
                    )
                }
            )
        elif temporal is not None:
            effective_request = request.model_copy(
                update={
                    "context": LiaContext(
                        domain=request.context.domain if request.context else None,
                        entity_id=entity_id,
                        authorization_version=context.authorization_version,
                        evidence_digest=(
                            None if period_changed else request.context.evidence_digest
                        )
                        if request.context
                        else None,
                        topic_domains=tuple(sorted(selected)),
                        temporal=temporal,
                        records=request.context.records if request.context else (),
                        metrics=request.context.metrics if request.context else (),
                    )
                }
            )
        if plan.subject_query is None and selected:
            prior_context = request.context
            selected_domain = (
                next(iter(selected))
                if len(selected) == 1
                else prior_context.domain
                if prior_context is not None and prior_context.domain in selected
                else None
            )
            if selected_domain is not None:
                same_subject = bool(
                    prior_context is not None
                    and prior_context.domain == selected_domain
                )
                prior_entity_id = (
                    prior_context.entity_id
                    if prior_context is not None and same_subject
                    else None
                )
                prior_evidence_digest = (
                    prior_context.evidence_digest
                    if prior_context is not None and same_subject and not period_changed
                    else None
                )
                entity_id = prior_entity_id
                effective_request = request.model_copy(
                    update={
                        "context": LiaContext(
                            domain=selected_domain,
                            entity_id=entity_id,
                            authorization_version=context.authorization_version,
                            evidence_digest=prior_evidence_digest,
                            topic_domains=tuple(sorted(selected)),
                            temporal=temporal,
                            records=prior_context.records if prior_context else (),
                            metrics=prior_context.metrics if prior_context else (),
                        )
                    }
                )
        if temporal is not None:
            prior_context = effective_request.context
            effective_request = effective_request.model_copy(
                update={
                    "context": LiaContext(
                        domain=prior_context.domain if prior_context else None,
                        entity_id=prior_context.entity_id
                        if prior_context
                        else entity_id,
                        authorization_version=context.authorization_version,
                        evidence_digest=(
                            prior_context.evidence_digest
                            if prior_context is not None and not period_changed
                            else None
                        ),
                        topic_domains=(
                            prior_context.topic_domains
                            if prior_context is not None
                            else tuple(sorted(selected))
                        ),
                        temporal=temporal,
                        records=prior_context.records if prior_context else (),
                        metrics=prior_context.metrics if prior_context else (),
                    )
                }
            )
        requested_basis = _requested_accounting_basis(question)
        if preloaded_evidence:
            evidence = preloaded_evidence
        elif temporal is None:
            evidence = await self.retrieval.retrieve(
                session,
                context=context,
                domains=selected,
                entity_id=entity_id,
                entity_domain=(
                    effective_request.context.domain
                    if effective_request.context is not None
                    else None
                ),
            )
        else:
            evidence = await self.retrieval.retrieve(
                session,
                context=context,
                domains=selected,
                entity_id=entity_id,
                entity_domain=(
                    effective_request.context.domain
                    if effective_request.context is not None
                    else None
                ),
                temporal=temporal,
                requested_accounting_basis=requested_basis,
            )
        if temporal is not None and temporal.comparison_start is not None:
            comparison = LiaTemporalContext(
                start_date=temporal.comparison_start,
                end_date=temporal.comparison_end or temporal.comparison_start,
                as_of=temporal.as_of,
                timezone=temporal.timezone,
                period_label=temporal.comparison_label or "comparison period",
            )
            evidence = (
                *evidence,
                *(
                    await self.retrieval.retrieve(
                        session,
                        context=context,
                        domains=selected,
                        entity_id=entity_id,
                        entity_domain=(
                            effective_request.context.domain
                            if effective_request.context is not None
                            else None
                        ),
                        temporal=comparison,
                        requested_accounting_basis=requested_basis,
                    )
                ),
            )
        if not evidence:
            return self._response(
                context=context,
                request=effective_request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.UNAVAILABLE,
                answer="No authorized authoritative evidence is available for this question.",
                limitations=(
                    "AI_PROVIDER_NOT_CONFIGURED",
                    "No eligible source adapter returned evidence.",
                ),
            )

        numeric_amount_request = _requests_financial_amount(question)
        has_authoritative_financial_amount = any(
            item.authority == "ACP_POSTED_LEDGER_AUTHORITY" for item in evidence
        )
        if (
            numeric_amount_request
            and selected & {"invoicing", "payments", "accounting"}
            and not has_authoritative_financial_amount
        ):
            return self._response(
                context=context,
                request=effective_request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.INCOMPLETE,
                answer=(
                    "ACP found authorized records for the requested scope, but the current LIA evidence contract "
                    "does not provide the authoritative monetary aggregate needed to answer this amount question. "
                    "Open the cited financial workspace to inspect the available total and its accounting or settlement authority."
                ),
                evidence=evidence,
                limitations=(
                    "Record counts were not presented as dollars.",
                    "Invoice, payment, settlement, collected cash, revenue, and income were not collapsed into one amount.",
                ),
                navigation=tuple(
                    _evidence_navigation(item)
                    for item in evidence
                    if item.domain in ROUTES
                ),
            )

        if "timekeeping" in selected and re.search(
            r"\bhow\s+many\s+hours\b|\bjobsite\s+hours\b", question.casefold()
        ):
            return self._response(
                context=context,
                request=effective_request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.INCOMPLETE,
                answer=(
                    "ACP found the authorized accepted timekeeping records for the requested Employee and period, "
                    "but the current LIA evidence contract does not provide an authoritative total-hours aggregate. "
                    "Open Time & Attendance to review the accepted intervals and total."
                ),
                evidence=evidence,
                limitations=(
                    "Accepted-record counts were not presented as worked or paid hours.",
                    "Scheduled duration was not substituted for accepted time.",
                ),
                navigation=(
                    NavigationSuggestion(
                        label="Open Time & Attendance",
                        internal_path="/employees",
                        required_permission=ROUTE_PERMISSIONS["timekeeping"],
                        source_identity="LIA.ROUTE.timekeeping.v1",
                    ),
                ),
            )

        evidence_digest = _evidence_digest(evidence)
        if (
            request.context is not None
            and request.context.evidence_digest is not None
            and not period_changed
            and (
                not request.context.topic_domains
                or selected == set(request.context.topic_domains)
            )
            and request.context.evidence_digest != evidence_digest
        ):
            return self._response(
                context=context,
                request=effective_request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.STALE,
                answer="The authoritative evidence changed since the prior answer. Review the refreshed evidence before relying on the earlier context.",
                evidence=evidence,
                limitations=("Prior evidence was not silently reused.",),
            )
        if len(selected) > 1 and any(
            phrase in question.casefold() for phrase in ASSOCIATION_QUESTION_PHRASES
        ):
            response = self._response(
                context=context,
                request=effective_request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.INCOMPLETE,
                answer=(
                    "The authorized domains have evidence, but their safe summary adapters "
                    "do not prove the requested cross-domain relationship. Review the "
                    "digest-bound source results before treating co-occurrence as an association."
                ),
                evidence=evidence,
                limitations=(
                    "No causal claim was generated.",
                    "A shared subject, period, and admitted attribution contract are required for a supported association.",
                    "No external AI provider was invoked.",
                ),
                navigation=tuple(
                    _evidence_navigation(item)
                    for item in evidence
                    if item.domain in ROUTES
                ),
            )
            return response

        if temporal is not None and all(
            item.authority == "PERIOD_AUTHORITY_UNAVAILABLE" for item in evidence
        ):
            return self._response(
                context=context,
                request=effective_request,
                request_id=request_id,
                conversation_id=conversation_id,
                classification=TruthClassification.INCOMPLETE,
                answer=_unavailable_period_answer(evidence, temporal),
                evidence=evidence,
                limitations=(
                    "Current-state evidence was not substituted for historical evidence.",
                    "No unsupported calculation was performed.",
                ),
            )
        interpreted = payroll_guidance_answer(question, evidence)
        owner_answer = compose_owner_answer(question, evidence)
        base_answer = interpreted or owner_answer.text
        if temporal is not None:
            base_answer = _period_answer(base_answer, evidence, temporal)
        answer = _compose_answer(
            lines=[base_answer],
            mode=plan.response_mode,
            authority=_answer_authority(TruthClassification.KNOWN, evidence),
            period=None,
            evidence=evidence,
        )
        if any(
            word in question.casefold()
            for word in ("why", "profit", "margin", "economics")
        ):
            answer += " A causal explanation requires an admitted Business Economics result; these operational counts alone do not establish cause or profitability."
        limitations = (
            "This deterministic response summarizes current ACP records; no external AI provider was invoked.",
            "Counts are not a substitute for domain approval, settlement, posting, or payroll authority.",
        )
        navigation = tuple(
            _evidence_navigation(item)
            for item in evidence
            if item.domain in ROUTES
        )
        response = self._response(
            context=context,
            request=effective_request,
            request_id=request_id,
            conversation_id=conversation_id,
            classification=TruthClassification.KNOWN,
            answer=answer,
            evidence=evidence,
            limitations=limitations,
            navigation=navigation,
            safe_next_action=owner_answer.next_action,
        )
        return response

    async def _luminary_planning_response(
        self,
        *,
        session: AsyncSession,
        context: AuthorizationContext,
        request: LiaRequest,
        request_id: UUID,
        conversation_id: UUID,
    ) -> LiaResponse | None:
        """Answer bounded Luminary questions from the deterministic assessment.

        This is intentionally narrower than a general LIA answer.  It gives an
        owner a useful financial investigation without allowing a generic
        readiness response to replace the selected assessment.
        """
        question = request.question.casefold()
        if not any(
            term in question
            for term in (
                "revenue",
                "annualized",
                "annualised",
                "source",
                "quickbooks",
                "p&l",
                "profit and loss",
                "calculation",
                "discrepancy",
                "1.1",
            )
        ):
            return None
        from app.luminary.planning import current_assessment

        try:
            assessment = await current_assessment(session, context)
        except (AttributeError, TypeError, ValueError):
            # A financial planning row is optional for bounded retrieval. Fall
            # back to the existing source adapters rather than turning an
            # unavailable planning record into an API validation failure.
            return None
        results = assessment.get("results")
        source = assessment.get("source_candidate")
        if not isinstance(results, dict) or not isinstance(source, dict):
            return None
        trace = source.get("revenue_trace")
        if not isinstance(trace, dict):
            return None
        period = trace.get("reporting_period")
        annualization = trace.get("annualization")
        cross_check = trace.get("calendar_year_2026_available_records")
        if not isinstance(period, dict) or not isinstance(annualization, dict):
            return None
        recorded = trace.get("original_recorded_revenue") or "not available"
        annualized = results.get("revenue_annualized") or "not available"
        planning_revenue = results.get("planning_revenue_annual") or "not available"
        answer = (
            f"The {annualized} annualized revenue figure came from the QuickBooks Online Profit and Loss report "
            f"for {period.get('start')} through {period.get('end')}. The report's Total Income was {recorded}; "
            f"Luminary multiplied it by 365 divided by {annualization.get('inclusive_report_days')} inclusive report days, "
            f"producing {annualized}. This is a forward planning projection, not full calendar-year actual revenue."
        )
        if isinstance(cross_check, dict):
            answer += (
                f" The separate invoice-list cross-check contains {cross_check.get('invoice_count', 0)} invoices totaling "
                f"{cross_check.get('invoice_total', 'not available')} through {cross_check.get('last_invoice_date', 'the source cutoff')}; "
                "it was not added to the P&L total because that would mix source populations."
            )
        answer += (
            f" Your editable owner planning revenue is {planning_revenue}. Saving that value changes forward projections "
            "without changing the archived QuickBooks report or any prior assessment."
        )
        digest = hashlib.sha256(
            json.dumps(
                {"source": source.get("source_digest"), "assessment_id": assessment.get("assessment_id")},
                sort_keys=True,
            ).encode()
        ).hexdigest()
        evidence = (
            EvidenceReference(
                domain="luminary",
                label="Luminary revenue calculation",
                authority="SOURCE_BACKED",
                observed_at=datetime.now(timezone.utc),
                freshness="CURRENT_QUERY",
                evidence_digest=digest,
                state="SOURCE_BACKED_PRELIMINARY",
                source_contract_version=str(trace.get("contract_version") or "qbo-source-backed-revenue-trace/v1"),
                company_id=context.company.id,
                branch_ids=tuple(context.authorized_branch_ids),
                authorization_version=context.authorization_version,
                period_start=(date.fromisoformat(str(period["start"])) if period.get("start") else None),
                period_end=(date.fromisoformat(str(period["end"])) if period.get("end") else None),
                accounting_basis=str(trace.get("accounting_basis") or "accrual"),
                limitations=tuple(str(item) for item in trace.get("limitations", ()) if isinstance(item, str)),
            ),
        )
        return self._response(
            context=context,
            request=request,
            request_id=request_id,
            conversation_id=conversation_id,
            classification=TruthClassification.DERIVED,
            answer=answer,
            evidence=evidence,
            limitations=(
                "This explanation is deterministic and did not invoke an external generative provider.",
                "The source archive ends on 2026-11-19, so complete January 1–December 31 actual revenue remains unavailable.",
                "The owner planning value is an approved planning input only; it does not rewrite historical accounting evidence.",
            ),
            navigation=(
                NavigationSuggestion(
                    label="Return to Luminary assessment",
                    internal_path="/luminary",
                    required_permission=ROUTE_PERMISSIONS["luminary"],
                    source_identity="LIA.LUMINARY.REVENUE_TRACE.v1",
                ),
            ),
            safe_next_action="Review or save the planning revenue and technician count in Luminary.",
        )

    async def _financial_question_response(
        self,
        *,
        session: AsyncSession,
        context: AuthorizationContext,
        request: LiaRequest,
        request_id: UUID,
        conversation_id: UUID,
    ) -> LiaResponse | None:
        """Answer broad financial questions from the existing Luminary model.

        This is a deterministic coordination layer: Luminary owns the model,
        while source-backed archive projections remain explicitly historical and
        preliminary. It prevents record-count adapters from being mistaken for
        monetary answers without inventing a value when a measure is absent.
        """
        question = request.question.casefold()
        terms = (
            "revenue", "collection", "collect", "cash received", "receivable", "owed", "expense", "payroll",
            "profitable", "profit", "debt", "loan", "break-even", "break even",
            "cash flow", "cashflow", "financial", "money", "cost", "outstanding", "missing information", "information is missing", "what are we missing",
        )
        if not any(term in question for term in terms):
            return None
        if "payroll" in question and not any(
            term in question for term in ("spend", "cost", "expense", "obligation", "how much")
        ):
            return None
        if any(term in question for term in ("estimate", "service", "repair", "install", "replace")) and not any(
            term in question
            for term in ("financial", "profit", "profitable", "break-even", "cash flow", "operating cost")
        ):
            return None
        if not context.has_permission(LuminaryPermission.READ):
            return None
        from app.luminary.planning import current_assessment

        try:
            assessment = await current_assessment(session, context)
        except (AttributeError, TypeError, ValueError):
            return None
        results = assessment.get("results")
        source = assessment.get("source_candidate")
        if not isinstance(results, dict) or not isinstance(source, dict):
            return None

        def value(key: str) -> str | None:
            raw = results.get(key)
            return None if raw in (None, "") else str(raw)

        def money(key: str) -> str:
            return value(key) or "unavailable"

        trace = source.get("revenue_trace")
        trace = trace if isinstance(trace, dict) else {}
        ar = source.get("aged_receivables")
        ar = ar if isinstance(ar, dict) else {}
        debt = source.get("debt_evidence")
        debt = debt if isinstance(debt, dict) else {}

        def display_amount(raw: object) -> str:
            if isinstance(raw, dict) and raw.get("amount") is not None:
                return str(raw["amount"])
            return str(raw)

        lines: list[str] = []
        structured_blocks: list[StructuredTable | StructuredChart | StructuredNarrative] = []
        limitations: list[str] = [
            "This deterministic answer uses the best authorized Luminary planning and sealed QuickBooks evidence available to this company.",
        ]

        if any(
            phrase in question
            for phrase in ("what information is missing", "information is missing", "what are we missing", "missing information", "what do we need to provide")
        ):
            lines.append(
                "The available assessment is useful but incomplete. Missing or unverified items are: collected-cash and bank-deposit history; current bank balance; accounts-payable due dates; current payroll timing and employer burden; and debt balances, payment schedules, and principal-versus-interest allocation."
            )
            limitations.append("These items were not treated as zero and require source evidence or owner confirmation before a short-term cash forecast is authoritative.")
        elif (
            "receivable" in question
            or "owed to us" in question
            or ("outstanding" in question and "balance" in question)
        ):
            if ar.get("net_open_ar") is not None:
                lines.append(
                    f"Customers have {ar['net_open_ar']} in source-backed open invoice balances as of {ar.get('source_as_of', 'the source cutoff')}. "
                    f"The archive contains {ar.get('open_invoice_count', 'an unavailable number')} open invoices; this is not an ACP-posted ledger balance."
                )
                if "largest" in question:
                    largest = ar.get("largest_customer_balances")
                    if isinstance(largest, list) and largest:
                        lines.append("Largest source-backed customer balances: " + "; ".join(
                            f"{item.get('customer', 'Customer not identified')}: {item.get('open_balance', 'unavailable')}"
                            for item in largest if isinstance(item, dict)
                        ) + ".")
                        structured_blocks.append(StructuredTable(
                            title="Largest outstanding customer balances",
                            columns=(
                                StructuredTableColumn(key="customer", label="Customer"),
                                StructuredTableColumn(key="open_balance", label="Open balance", format="currency"),
                            ),
                            rows=tuple(
                                {"customer": item.get("customer", "Customer not identified"), "open_balance": item.get("open_balance")}
                                for item in largest if isinstance(item, dict)
                            ),
                            totals={"label": "Total open receivables", "open_balance": ar.get("net_open_ar")},
                        ))
                limitations.extend(str(item) for item in ar.get("limitations", ()) if isinstance(item, str))
            else:
                lines.append("Outstanding receivables are not available in the active financial evidence; no zero balance was assumed.")
        elif "collection" in question or "collect" in question or "cash received" in question or "cash" in question or "paid us" in question:
            lines.append("Collected-cash history is not independently available in the active archive. Invoiced revenue and cash collections were not treated as interchangeable.")
            limitations.append("Payment and deposit evidence is required for a collected-cash answer.")
        elif "revenue" in question and (
            "monthly" in question
            or any(month in question for month in ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"))
        ):
            monthly = trace.get("calendar_year_2026_available_records", {})
            monthly = monthly if isinstance(monthly, dict) else {}
            rows = monthly.get("monthly_invoice_cross_check")
            if isinstance(rows, list) and rows:
                month_numbers = {
                    name: f"{number:02d}"
                    for number, name in enumerate(
                        ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"),
                        start=1,
                    )
                }
                requested_month = next(
                    (number for name, number in month_numbers.items() if name in question),
                    None,
                )
                selected_rows = [
                    row for row in rows
                    if requested_month is None
                    or str(row.get("month", "")).endswith(f"-{requested_month}")
                ]
                if selected_rows:
                    label = "Monthly invoice-list revenue cross-check" if requested_month is None else "Requested-month invoice-list revenue cross-check"
                    lines.append(label + ": " + "; ".join(
                    f"{row.get('month')}: {row.get('invoice_total')} ({row.get('invoice_count')} invoices)"
                        for row in selected_rows if isinstance(row, dict)
                    ) + ".")
                    structured_blocks.append(StructuredTable(
                        title=label,
                        columns=(
                            StructuredTableColumn(key="month", label="Month"),
                            StructuredTableColumn(key="invoice_count", label="Invoices", format="number"),
                            StructuredTableColumn(key="invoice_total", label="Invoiced revenue", format="currency"),
                        ),
                        rows=tuple(
                            {"month": row.get("month"), "invoice_count": row.get("invoice_count"), "invoice_total": row.get("invoice_total")}
                            for row in selected_rows if isinstance(row, dict)
                        ),
                        totals={
                            "label": "Total",
                            "invoice_count": sum(int(row.get("invoice_count") or 0) for row in selected_rows if isinstance(row, dict)),
                            "invoice_total": sum(Decimal(str(row.get("invoice_total") or 0)) for row in selected_rows if isinstance(row, dict)),
                        },
                        missing_periods=tuple(str(item) for item in monthly.get("missing_months", ()) if item),
                    ))
                else:
                    lines.append("No invoice-list revenue row was available for the requested month; no zero was assumed.")
                limitations.append("These monthly values are an invoice-list cross-check, not collected cash or a replacement for the QuickBooks P&L control total.")
            else:
                lines.append("Monthly revenue history is not available from the active source projection; the available P&L total is not silently divided into measured months.")
        elif "revenue" in question or "sales" in question:
            lines.append(
                f"The available QuickBooks P&L recorded {trace.get('original_recorded_revenue', 'unavailable')} for {trace.get('reporting_period', {}).get('start', 'the source start')} through {trace.get('reporting_period', {}).get('end', 'the source cutoff')}. "
                f"Luminary annualized that source period to {money('revenue_annualized')}; the owner planning revenue is {money('planning_revenue_annual')}."
            )
            limitations.extend(str(item) for item in trace.get("limitations", ()) if isinstance(item, str))
            structured_blocks.append(StructuredTable(
                title="Revenue assessment",
                columns=(
                    StructuredTableColumn(key="metric", label="Metric"),
                    StructuredTableColumn(key="amount", label="Amount", format="currency"),
                ),
                rows=(
                    {"metric": "Recorded source revenue", "amount": trace.get("original_recorded_revenue")},
                    {"metric": "Annualized revenue", "amount": results.get("revenue_annualized")},
                    {"metric": "Owner planning revenue", "amount": results.get("planning_revenue_annual")},
                ),
            ))
        elif "payroll" in question:
            lines.append(
                f"The available planning model shows annualized direct labor of {money('direct_labor_annualized')} and employer burden of {money('employer_burden_annualized')}. "
                "A verified month-specific payroll total is not available from the current source projection, so no monthly amount was inferred."
            )
            structured_blocks.append(StructuredTable(
                title="Payroll cost assessment",
                columns=(
                    StructuredTableColumn(key="metric", label="Metric"),
                    StructuredTableColumn(key="amount", label="Annual amount", format="currency"),
                ),
                rows=(
                    {"metric": "Direct labor", "amount": results.get("direct_labor_annualized")},
                    {"metric": "Employer burden", "amount": results.get("employer_burden_annualized")},
                ),
            ))
        elif "expense" in question or "cost" in question:
            lines.append(f"Annualized operating cost is {money('operating_cost_annualized')}; material COGS is {money('material_cogs_annualized')}, direct labor is {money('direct_labor_annualized')}, and employer burden is {money('employer_burden_annualized')}.")
            source_values = source.get("values")
            if "largest" in question and isinstance(source_values, dict):
                excluded_labels = ("gross profit", "net operating income", "net income", "sales", "income", "revenue", "profit")
                expense_labels = ("expense", "cost", "wages", "salary", "salaries", "payroll", "insurance", "rent", "utilities", "marketing", "vehicle", "fuel", "office", "professional", "depreciation", "advertising", "tax")
                candidates = [
                    (str(key), str(raw))
                    for key, raw in source_values.items()
                    if raw not in (None, "")
                    and "total" not in str(key).casefold()
                    and not any(label in str(key).casefold() for label in excluded_labels)
                    and any(label in str(key).casefold() for label in expense_labels)
                ]

                def numeric_amount(item: tuple[str, str]) -> Decimal:
                    try:
                        return Decimal(item[1].replace(",", "").replace("$", ""))
                    except (InvalidOperation, ValueError):
                        return Decimal("-Infinity")

                ranked = sorted(candidates, key=numeric_amount, reverse=True)[:5]
                if ranked:
                    lines.append("Largest available source expense rows: " + "; ".join(f"{name}: {amount}" for name, amount in ranked) + ".")
                    structured_blocks.append(StructuredTable(
                        title="Largest available operating expense rows",
                        columns=(
                            StructuredTableColumn(key="category", label="Category"),
                            StructuredTableColumn(key="amount", label="Amount", format="currency"),
                        ),
                        rows=tuple({"category": name, "amount": amount} for name, amount in ranked),
                    ))
            if not structured_blocks:
                structured_blocks.append(StructuredTable(
                    title="Annualized operating costs",
                    columns=(StructuredTableColumn(key="metric", label="Metric"), StructuredTableColumn(key="amount", label="Annual amount", format="currency")),
                    rows=(
                        {"metric": "Operating costs", "amount": results.get("operating_cost_annualized")},
                        {"metric": "Material COGS", "amount": results.get("material_cogs_annualized")},
                        {"metric": "Direct labor", "amount": results.get("direct_labor_annualized")},
                        {"metric": "Employer burden", "amount": results.get("employer_burden_annualized")},
                    ),
                    totals={"label": "Total operating costs", "amount": results.get("operating_cost_annualized")},
                ))
        elif "debt" in question or "loan" in question or "financing" in question:
            lines.append(f"Monthly fixed debt service in the approved planning model is {money('fixed_debt_service_monthly')}; revenue-based financing deductions are {money('total_revenue_based_deduction_percent')}% of revenue.")
            obligations = debt.get("obligations")
            if isinstance(obligations, list) and obligations:
                lines.append("Source-observed obligations: " + "; ".join(f"{item.get('lender', 'Lender unavailable')}: balance {display_amount(item.get('outstanding_balance', 'unavailable'))}" for item in obligations if isinstance(item, dict)) + ".")
            limitations.append("Monthly payment terms and principal-versus-interest allocation remain unavailable unless separately confirmed.")
            structured_blocks.append(StructuredTable(
                title="Debt and financing obligations",
                columns=(StructuredTableColumn(key="metric", label="Metric"), StructuredTableColumn(key="amount", label="Amount", format="currency")),
                rows=({"metric": "Fixed monthly debt service", "amount": results.get("fixed_debt_service_monthly")},),
            ))
            structured_blocks.append(StructuredTable(
                title="Revenue-based financing deduction",
                columns=(StructuredTableColumn(key="metric", label="Metric"), StructuredTableColumn(key="rate", label="Rate", format="percent")),
                rows=({"metric": "Revenue-based deduction", "rate": results.get("total_revenue_based_deduction_percent")},),
            ))
        elif "break" in question or "cover" in question:
            lines.append(f"Operating break-even is {money('break_even_revenue_monthly')} per month. Economic break-even including owner compensation is {money('economic_break_even_revenue_monthly')} per month, and cash-flow break-even is {money('cash_flow_break_even_revenue_monthly')} per month.")
            structured_blocks.append(StructuredTable(
                title="Break-even requirements",
                columns=(StructuredTableColumn(key="metric", label="Metric"), StructuredTableColumn(key="amount", label="Monthly revenue", format="currency")),
                rows=({"metric": "Operating break-even", "amount": results.get("break_even_revenue_monthly")}, {"metric": "Economic break-even", "amount": results.get("economic_break_even_revenue_monthly")}, {"metric": "Cash-flow break-even", "amount": results.get("cash_flow_break_even_revenue_monthly")},),
            ))
        elif "cash" in question or "viab" in question:
            lines.append(f"The planning model projects cash-flow break-even at {money('cash_flow_break_even_revenue_monthly')} per month and a projected annual cash surplus of {money('projected_cash_surplus_annual')} at the approved planning revenue. This is not a verified bank balance.")
            structured_blocks.append(StructuredTable(
                title="Cash-flow planning",
                columns=(StructuredTableColumn(key="metric", label="Metric"), StructuredTableColumn(key="amount", label="Amount", format="currency")),
                rows=({"metric": "Monthly cash-flow break-even", "amount": results.get("cash_flow_break_even_revenue_monthly")}, {"metric": "Projected annual cash surplus", "amount": results.get("projected_cash_surplus_annual")},),
            ))
        elif "profit" in question or "profitable" in question:
            lines.append(f"Annualized current net income in the source-backed model is {money('current_net_income_annualized')}; projected net income at the planning revenue is {money('projected_net_income_at_planning_revenue')}. These are planning results, not a current bank-cash assertion.")
            structured_blocks.append(StructuredTable(
                title="Profitability assessment",
                columns=(StructuredTableColumn(key="metric", label="Metric"), StructuredTableColumn(key="amount", label="Annual amount", format="currency")),
                rows=({"metric": "Current annualized net income", "amount": results.get("current_net_income_annualized")}, {"metric": "Projected net income at planning revenue", "amount": results.get("projected_net_income_at_planning_revenue")},),
            ))
        else:
            lines.append(f"Luminary currently reports annualized revenue {money('revenue_annualized')}, operating cost {money('operating_cost_annualized')}, and cash-flow break-even {money('cash_flow_break_even_revenue_monthly')} per month.")

        if not lines:
            return None
        digest = hashlib.sha256(json.dumps({"assessment": assessment.get("assessment_id"), "question": request.question, "results": results}, sort_keys=True, default=str).encode()).hexdigest()
        evidence = (EvidenceReference(
            domain="luminary",
            label="Luminary financial assessment",
            authority="SOURCE_BACKED" if source.get("available") else "PARTIAL",
            observed_at=datetime.now(timezone.utc),
            freshness="CURRENT_QUERY",
            evidence_digest=digest,
            state="; ".join(lines[:2]),
            source_contract_version="luminary.assessment-first-planning.v1",
            company_id=context.company.id,
            branch_ids=tuple(context.authorized_branch_ids),
            authorization_version=context.authorization_version,
            accounting_basis=str(source.get("basis") or "planning"),
            limitations=tuple(dict.fromkeys(limitations)),
        ),)
        return self._response(
            context=context,
            request=request,
            request_id=request_id,
            conversation_id=conversation_id,
            classification=TruthClassification.DERIVED,
            answer=" ".join(lines),
            evidence=evidence,
            limitations=tuple(dict.fromkeys(limitations)),
            navigation=(
                NavigationSuggestion(label="Open Luminary", internal_path="/luminary", required_permission=ROUTE_PERMISSIONS["luminary"], source_identity="LIA.ROUTE.luminary.v1"),
                NavigationSuggestion(label="Open Financial Reports", internal_path="/financial-reports", required_permission=ROUTE_PERMISSIONS["accounting"], source_identity="LIA.ROUTE.accounting.v1"),
            ),
            safe_next_action="Review the supporting source period and refine missing cash or debt inputs in Luminary.",
            structured_result=LiaStructuredResult(blocks=tuple(structured_blocks)) if structured_blocks else None,
        )

    def _response(
        self,
        *,
        context: AuthorizationContext,
        request: LiaRequest,
        request_id: UUID,
        conversation_id: UUID,
        classification: TruthClassification,
        answer: str,
        evidence=(),
        limitations=(),
        navigation=(),
        proposals=(),
        safe_next_action: str | None = None,
        structured_result: LiaStructuredResult | None = None,
    ) -> LiaResponse:
        digest = _evidence_digest(evidence)
        evidence_as_of = max(
            (item.observed_at for item in evidence), default=datetime.now(timezone.utc)
        )
        branch_ids = tuple(
            sorted(
                {branch for item in evidence for branch in item.branch_ids}
                or set(context.authorized_branch_ids),
                key=str,
            )
        )
        missing = tuple(
            dict.fromkeys(
                limitation for item in evidence for limitation in item.limitations
            )
        )
        authorized_navigation = _authorize_navigation(context, navigation)
        available_navigation = tuple(
            item for item in authorized_navigation if item.available
        )
        # An explicit action is only safe when at least one supplied navigation
        # destination survived server authorization.  Otherwise a stale text
        # action could instruct a caller to open a destination that was just
        # denied, even though its path was removed from the response.
        authorized_explicit_action = _authorized_next_action(
            safe_next_action,
            navigation=authorized_navigation,
            available_navigation=available_navigation,
        )
        response = LiaResponse(
            request_id=request_id,
            conversation_id=conversation_id,
            classification=classification,
            authority=_answer_authority(classification, evidence),
            answer=answer,
            structured_result=structured_result,
            response_mode=interpret_conversation(request.question).response_mode.value,
            evidence=evidence,
            limitations=limitations,
            navigation=authorized_navigation,
            proposals=proposals,
            completeness="COMPLETE_FOR_AUTHORIZED_ADAPTERS"
            if evidence
            else "NO_EVIDENCE_USED",
            freshness="CURRENT_QUERY" if evidence else "NOT_APPLICABLE",
            provider="deterministic-acp",
            provider_version="v1",
            policy_version=POLICY_VERSION,
            evidence_digest=digest,
            authorization_version=context.authorization_version,
            company_id=context.company.id,
            branch_ids=branch_ids,
            subject_domain=request.context.domain if request.context else None,
            subject_id=request.context.entity_id if request.context else None,
            source_systems=tuple(sorted({item.domain for item in evidence})),
            missing_evidence=missing,
            safe_next_action=authorized_explicit_action
            or (
                next(
                    (item.label for item in available_navigation),
                    None,
                )
                if navigation
                else "Refresh authoritative ACP evidence"
            ),
            as_of=evidence_as_of,
            generated_at=datetime.now(timezone.utc),
            temporal=request.context.temporal if request.context else None,
        )
        logger.info(
            "lia_request request_id=%s actor_id=%s company_id=%s branch_id=%s classification=%s domains=%s evidence_digest=%s",
            request_id,
            context.user.id,
            context.company.id,
            context.active_branch.id if context.active_branch else None,
            response.classification,
            ",".join(item.domain for item in response.evidence),
            response.evidence_digest,
        )
        return response


def _evidence_route(item: EvidenceReference) -> str:
    base = ROUTES[item.domain]
    if item.entity_id is not None:
        entity_base = {
            "customers": "/customers",
            "jobs": "/jobs",
            "scheduling": "/appointments",
            "invoicing": "/invoices",
            "payments": "/payments",
        }.get(item.domain)
        if entity_base is not None:
            return f"{entity_base}/{item.entity_id}"
    return base


def _evidence_navigation(item: EvidenceReference) -> NavigationSuggestion:
    return NavigationSuggestion(
        label=f"Open {item.label}",
        internal_path=_evidence_route(item),
        required_permission=ROUTE_PERMISSIONS.get(item.domain),
        source_identity=f"LIA.EVIDENCE.{item.domain}.v1",
    )


def _authorize_navigation(
    context: AuthorizationContext,
    navigation: tuple[NavigationSuggestion, ...],
) -> tuple[NavigationSuggestion, ...]:
    """Bind every LIA destination to the current server authorization.

    Retrieval already filters evidence, but navigation is a separate action
    contract.  A response must never hand an unauthorized consumer a usable
    internal path merely because a source adapter supplied a label.
    """
    authorized: list[NavigationSuggestion] = []
    for item in navigation:
        matching_domains = tuple(
            candidate
            for candidate, route in ROUTES.items()
            if item.internal_path == route
            or item.internal_path.startswith(f"{route}/")
        )
        domain = next(
            (
                candidate
                for candidate in matching_domains
                if ROUTE_PERMISSIONS.get(candidate) == item.required_permission
            ),
            matching_domains[0] if matching_domains else None,
        )
        canonical_permission = (
            ROUTE_PERMISSIONS.get(domain) if domain is not None else None
        )
        # A producer cannot downgrade the permission required by a known route
        # through caller-supplied action metadata. Explicit permissions remain
        # valid only for destinations that are not yet in the route registry.
        required_permission = canonical_permission or item.required_permission
        known_action = required_permission is not None and (
            domain is not None or item.required_permission is not None
        )
        available = (
            item.available
            and bool(item.internal_path.strip())
            and required_permission is not None
            and known_action
            and context.has_permission(required_permission)
        )
        if available:
            authorized.append(
                item.model_copy(
                    update={
                        "required_permission": required_permission,
                        "available": True,
                    }
                )
            )
            continue
        authorized.append(
            item.model_copy(
                update={
                    "internal_path": "",
                    "required_permission": required_permission,
                    "available": False,
                    "unavailable_reason": item.unavailable_reason
                    or "This destination is not available in the current authorization context.",
                }
            )
        )
    return tuple(authorized)


def _authorized_next_action(
    explicit: str | None,
    *,
    navigation: tuple[NavigationSuggestion, ...],
    available_navigation: tuple[NavigationSuggestion, ...],
) -> str | None:
    """Keep route-like next-action text aligned with authorized destinations."""
    if explicit is None:
        return None
    if not navigation:
        return explicit
    if not available_navigation:
        return None
    normalized = explicit.strip().casefold()
    if normalized.startswith(("open ", "go to ", "view ")):
        if any(item.label.casefold() in normalized for item in available_navigation):
            return explicit
        return available_navigation[0].label
    return explicit


lia_service = LiaService()


def _evidence_digest(evidence: tuple[EvidenceReference, ...]) -> str:
    canonical = [item.evidence_digest for item in evidence]
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


def _answer_authority(
    classification: TruthClassification,
    evidence: tuple[EvidenceReference, ...],
) -> AnswerAuthority:
    if not evidence:
        return AnswerAuthority.INSUFFICIENT_EVIDENCE
    if classification in {
        TruthClassification.INCOMPLETE,
        TruthClassification.STALE,
        TruthClassification.CONFLICTING,
        TruthClassification.UNAVAILABLE,
    } or any(item.freshness == "NO_ACCEPTED_EVIDENCE" for item in evidence):
        return AnswerAuthority.PARTIAL
    if any(
        "MIGRATION" in item.authority or "SOURCE" in item.authority for item in evidence
    ):
        return AnswerAuthority.SOURCE_BACKED
    return AnswerAuthority.ACP_AUTHORITATIVE


def _compose_answer(
    *,
    lines: list[str],
    mode: ResponseMode,
    authority: AnswerAuthority,
    period,
    evidence: tuple[EvidenceReference, ...],
) -> str:
    authority_text = {
        AnswerAuthority.ACP_AUTHORITATIVE: "ACP's native authorized records show",
        AnswerAuthority.SOURCE_BACKED: "Authorized source evidence shows",
        AnswerAuthority.PARTIAL: "ACP has only part of the authorized evidence",
        AnswerAuthority.INSUFFICIENT_EVIDENCE: "ACP does not have enough authorized evidence",
    }[authority]
    period_text = ""
    if period is not None:
        period_text = (
            f" The requested period resolves to {period.starts_on.isoformat()} through "
            f"{period.ends_on.isoformat()}; the current source summaries are not "
            "date-filtered, so they must not be treated as period totals."
        )
    if mode is ResponseMode.BRIEF:
        first = _brief_text(lines[0]) if lines else "No result was returned."
        return f"{authority_text}: {first}{period_text}"
    detail = " ".join(lines)
    answer = f"{authority_text}: {detail}{period_text}"
    if mode is ResponseMode.DETAILED:
        answer += " Open the authoritative workspace for record-level detail and the next permitted step."
    elif mode is ResponseMode.EVIDENCE:
        sources = ", ".join(sorted({item.authority for item in evidence}))
        as_of = max(item.observed_at for item in evidence).isoformat()
        answer += f" Evidence authority: {sources}. As of {as_of}."
    return answer


def _brief_text(answer: str, *, limit: int = 320) -> str:
    """Keep the spoken/default brief answer useful without hiding evidence metadata."""
    normalized = " ".join(answer.split())
    if len(normalized) <= limit:
        return normalized
    boundary = normalized.rfind(" ", 0, limit - 1)
    if boundary < limit // 2:
        boundary = limit - 1
    return f"{normalized[:boundary].rstrip('.,;:')}…"


def _capability_answer(question: str) -> str:
    normalized = question.casefold()
    if any(
        term in normalized
        for term in ("schedule", "dispatch", "change prices", "run payroll")
    ):
        return (
            "I can explain authorized evidence and open the relevant ACP workspace, "
            "but I cannot schedule, dispatch, change prices, or run Payroll."
        )
    return (
        "I can read and explain authorized ACP evidence, preserve a bounded record "
        "context, show limitations, and suggest safe navigation. I cannot change "
        "business records, move money, send messages, or grant permissions."
    )


def _capability_navigation(question: str) -> tuple[NavigationSuggestion, ...]:
    normalized = question.casefold()
    for term, domain in (
        ("schedule", "scheduling"),
        ("dispatch", "dispatch"),
        ("price", "price-book"),
        ("payroll", "payroll"),
    ):
        if term in normalized:
            return (_owner_navigation(domain),)
    return ()


def _action_navigation(risk: ActionRisk | None) -> tuple[NavigationSuggestion, ...]:
    if risk is None:
        return ()
    domain = {
        ActionRisk.SCHEDULING_CHANGE: "scheduling",
        ActionRisk.CUSTOMER_COMMUNICATION: "communications",
        ActionRisk.PRICE_CHANGE: "price-book",
        ActionRisk.PAYROLL: "payroll",
        ActionRisk.ACCOUNTING: "accounting",
        ActionRisk.MONEY_MOVEMENT: "payments",
        ActionRisk.EMPLOYMENT: "workforce",
        ActionRisk.PERMISSION_CHANGE: "workforce",
        ActionRisk.LOW_IMPACT_OPERATION: "purchasing",
    }.get(risk)
    if domain is None:
        return ()
    return (_owner_navigation(domain, action_category="ACTION_GUIDANCE"),)


def _owner_navigation(
    domain: str,
    *,
    action_category: str = "OWNER_NAVIGATION",
) -> NavigationSuggestion:
    return NavigationSuggestion(
        label=f"Open {domain.replace('-', ' ').title()}",
        internal_path=ROUTES[domain],
        required_permission=ROUTE_PERMISSIONS.get(domain),
        available=True,
        action_category=action_category,
        source_identity=f"LIA.ROUTE.{domain}.v1",
    )


def _requested_accounting_basis(question: str) -> str | None:
    normalized = question.casefold()
    if "cash basis" in normalized or re.search(r"\bcash\b", normalized):
        return "cash"
    if "accrual" in normalized:
        return "accrual"
    return None


def _unsupported_period_semantics(
    question: str,
    domains: set[str],
    temporal: LiaTemporalContext | None,
) -> str | None:
    if temporal is None:
        return None
    normalized = question.casefold()
    if "invoicing" in domains and any(
        phrase in normalized
        for phrase in ("still open", "at month end", "were paid", "was paid")
    ):
        return (
            "ACP knows current Invoice state and can filter Invoice issue dates, but it "
            "does not have authoritative historical Invoice-state snapshots for that question."
        )
    if "dispatch" in domains and any(
        phrase in normalized for phrase in ("was active", "were active")
    ):
        return (
            "ACP has current Dispatch assignments and assignment windows, but not an "
            "authoritative historical active-state snapshot for that time."
        )
    if "scheduling" in domains and "needs scheduling" in normalized:
        return (
            "Unscheduled work has no authoritative Appointment date to place inside that "
            "period. ACP did not infer a requested date from current queue membership."
        )
    if "estimates" in domains and "expired" in normalized:
        return (
            "ACP has current Estimate status and creation dates, but no accepted historical "
            "expiration-transition filter for that period."
        )
    return None


async def _pay_period_temporal(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    question: str,
) -> LiaTemporalContext | None:
    timezone_name = getattr(context.company, "timezone", "UTC")
    today = datetime.now(ZoneInfo(timezone_name)).date()
    normalized = question.casefold()
    query = select(PayPeriod).where(PayPeriod.company_id == context.company.id)
    label = "current pay period"
    if "last pay period" in normalized:
        query = query.where(PayPeriod.period_end < today).order_by(
            PayPeriod.period_end.desc(), PayPeriod.id.desc()
        )
        label = "last pay period"
    else:
        query = query.where(
            PayPeriod.period_start <= today,
            PayPeriod.period_end >= today,
        ).order_by(PayPeriod.period_end.desc(), PayPeriod.id.desc())
    period = await session.scalar(query.limit(1))
    if period is None:
        return None
    return LiaTemporalContext(
        start_date=period.period_start,
        end_date=period.period_end,
        as_of=datetime.now(timezone.utc),
        timezone=timezone_name,
        period_label=label,
    )


def _period_answer(
    answer: str,
    evidence: tuple[EvidenceReference, ...],
    temporal: LiaTemporalContext,
) -> str:
    supported = tuple(
        item for item in evidence if item.authority != "PERIOD_AUTHORITY_UNAVAILABLE"
    )
    unavailable = tuple(
        item for item in evidence if item.authority == "PERIOD_AUTHORITY_UNAVAILABLE"
    )
    period = (
        f"{temporal.period_label} ({temporal.start_date.isoformat()} through "
        f"{temporal.end_date.isoformat()}, {temporal.timezone})"
    )
    suffix = ""
    if unavailable:
        suffix = (
            " Historical filtering is unavailable for: "
            + ", ".join(sorted({item.domain for item in unavailable}))
            + "."
        )
    prefix = f"For {period}, "
    if temporal.comparison_start is not None:
        comparison_end = temporal.comparison_end or temporal.comparison_start
        primary_evidence = tuple(
            item
            for item in supported
            if item.period_start == temporal.start_date
            and item.period_end == temporal.end_date
        )
        comparison_evidence = tuple(
            item
            for item in supported
            if item.period_start == temporal.comparison_start
            and item.period_end == comparison_end
        )
        if primary_evidence and comparison_evidence:
            return (
                f"Comparing {period} with {temporal.comparison_label} "
                f"({temporal.comparison_start.isoformat()} through "
                f"{comparison_end.isoformat()}), the authorized evidence reports "
                f"{temporal.period_label}: {_period_evidence_summary(primary_evidence)} "
                f"{temporal.comparison_label}: "
                f"{_period_evidence_summary(comparison_evidence)} "
                "LIA did not manufacture a difference, percentage, or causal explanation."
                + suffix
            )
        prefix = (
            f"Comparing {period} with {temporal.comparison_label} "
            f"({temporal.comparison_start.isoformat()} through "
            f"{comparison_end.isoformat()}), "
        )
    if not supported:
        return (
            prefix
            + "ACP does not have authoritative period-filtered evidence."
            + suffix
        )
    return prefix + answer[0].lower() + answer[1:] + suffix


def _requests_financial_amount(question: str) -> bool:
    normalized = question.casefold()
    return bool(
        re.search(
            r"\bhow\s+much\b"
            r"|\btotal\s+(?:amount|invoiced|paid|collected)\b"
            r"|\bwhat\s+(?:were|was)\s+(?:sales|revenue|income|profit)\b",
            normalized,
        )
    )


def _period_evidence_summary(evidence: tuple[EvidenceReference, ...]) -> str:
    return "; ".join(
        f"{item.label} — {item.state or f'{item.count or 0} accepted records'}."
        for item in evidence
    )


def _unavailable_period_answer(
    evidence: tuple[EvidenceReference, ...], temporal: LiaTemporalContext
) -> str:
    domains = ", ".join(sorted({item.domain for item in evidence}))
    basis = next(
        (
            limitation.removeprefix("available_native_basis:")
            for item in evidence
            for limitation in item.limitations
            if limitation.startswith("available_native_basis:")
        ),
        None,
    )
    if basis is not None:
        return (
            f"ACP can produce a {basis}-basis native report for "
            f"{temporal.period_label}, but not the requested basis."
        )
    return (
        f"ACP does not have an authoritative historical filter for {domains} over "
        f"{temporal.period_label}. Current state was not presented as historical fact."
    )
