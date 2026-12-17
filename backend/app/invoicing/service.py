import hashlib
import json
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import cast as type_cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import String, and_, cast, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.business_calendar import company_zone
from app.accounting.operational_holds import active_operational_hold
from app.customer_migration.models import CustomerMigrationRun, CustomerSourceIdentity
from app.customers.models import Customer, ServiceLocation
from app.estimates.models import (
    Estimate,
    EstimateCommercialSnapshotReference,
    EstimateJobConversion,
    EstimateLineItem,
    EstimateRevision,
)
from app.estimates.pricing import PricingLine, calculate
from app.events.models import BusinessEvent
from app.events.schemas import BusinessEventCreate
from app.events.service import BusinessEventService
from app.events.types import EventType
from app.invoicing.ar_aging import (
    ARInvoiceFact,
    ARLedgerFact,
    ARReconstructionDisposition,
    reconstruct_ar_balance,
)
from app.invoicing.contracts import (
    AmountMutation,
    CreateDirectInvoice,
    CreateFromEstimate,
    InvoiceMutation,
    PaymentApplication,
    PaymentReceiptFact,
    PostingReceiptFact,
    RecordManualPayment,
)
from app.invoicing.errors import InvoiceConflict, InvoiceNotFound, InvoiceValidation
from app.invoicing.models import (
    AccountingPostingReceipt,
    ARLedgerEntry,
    Invoice,
    InvoiceIdempotency,
    InvoiceLine,
    InvoiceNumberSequence,
    ManualPaymentReceipt,
    PaymentReceiptEvidence,
)
from app.invoicing.source_classification import (
    historical_source_evidence,
    native_evidence,
    unavailable_source_evidence,
)
from app.jobs.models import Job
from app.payments.models import PaymentReceipt
from app.price_book.models import PriceBookTaxClassification
from app.tax_policy.models import OperationalTaxPolicy

CENT = Decimal("0.01")


def aging_bucket(due_date: date, as_of: date, open_amount: Decimal) -> tuple[int, str]:
    if open_amount <= 0:
        return 0, "paid"
    days = max((as_of - due_date).days, 0)
    if days == 0:
        return 0, "current"
    if days <= 30:
        return days, "1_30"
    if days <= 60:
        return days, "31_60"
    if days <= 90:
        return days, "61_90"
    return days, "91_plus"


def command_center_aging_bucket(due_date: date, as_of: date) -> str:
    if due_date > as_of:
        return "not_due"
    if due_date == as_of:
        return "due_today"
    days = (as_of - due_date).days
    if days <= 15:
        return "past_due_1_15"
    if days <= 30:
        return "past_due_16_30"
    return "past_due_31_plus"


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


class InvoiceService:
    async def create_direct(
        self, session: AsyncSession, spec: CreateDirectInvoice
    ) -> Invoice:
        """Create a native draft without fabricating Estimate or Job authority."""
        canonical_lines = tuple(
            {
                "line_type": line.line_type,
                "pricing_method": line.pricing_method,
                "title": line.title.strip(),
                "description": line.description.strip(),
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "taxable": line.taxable,
                "tax_classification_id": line.tax_classification_id,
            }
            for line in spec.lines
        )
        request = _digest(
            {
                "operation": "create_direct",
                **{
                    key: value
                    for key, value in asdict(spec).items()
                    if key not in {"actor_user_id", "lines"}
                },
                "lines": canonical_lines,
            }
        )
        async with session.begin():
            replay = await self._replay(
                session, spec.company_id, spec.idempotency_key, "create_direct", request
            )
            if replay:
                return replay
            customer = await session.scalar(
                select(Customer).where(
                    Customer.company_id == spec.company_id,
                    Customer.id == spec.customer_id,
                )
            )
            location = await session.scalar(
                select(ServiceLocation).where(
                    ServiceLocation.id == spec.service_location_id,
                    ServiceLocation.customer_id == spec.customer_id,
                )
            )
            if customer is None or location is None:
                raise InvoiceNotFound("Customer service location was not found.")
            job: Job | None = None
            if spec.job_id is not None:
                job = await session.scalar(
                    select(Job).where(
                        Job.company_id == spec.company_id,
                        Job.branch_id == spec.branch_id,
                        Job.id == spec.job_id,
                        Job.customer_id == spec.customer_id,
                        Job.service_location_id == spec.service_location_id,
                    )
                )
                if job is None:
                    raise InvoiceNotFound("Related Job was not found.")
            parent: Invoice | None = None
            if spec.parent_invoice_id is not None:
                parent = await session.scalar(
                    select(Invoice).where(
                        Invoice.company_id == spec.company_id,
                        Invoice.branch_id == spec.branch_id,
                        Invoice.id == spec.parent_invoice_id,
                        Invoice.customer_id == spec.customer_id,
                        Invoice.service_location_id == spec.service_location_id,
                    )
                )
                if parent is None:
                    raise InvoiceNotFound("Parent Invoice was not found.")
            if spec.billing_type == "change_order" and parent is None:
                raise InvoiceValidation("A change order requires a parent Invoice.")
            if spec.billing_type in {"progress", "final", "change_order"} and (
                not spec.contract_reference or spec.billing_sequence is None
            ):
                raise InvoiceValidation(
                    "Progress, final, and change-order billing require contract and sequence evidence."
                )
            if spec.contract_reference and spec.billing_sequence is not None:
                existing_stage = await session.scalar(
                    select(Invoice).where(
                        Invoice.company_id == spec.company_id,
                        Invoice.contract_reference == spec.contract_reference.strip(),
                        Invoice.billing_sequence == spec.billing_sequence,
                    )
                )
                if existing_stage is not None:
                    raise InvoiceConflict(
                        "Contract billing sequence already has Invoice authority."
                    )
            if not spec.lines or any(
                not line.title.strip()
                or not line.description.strip()
                or line.quantity <= 0
                or line.unit_price < 0
                or (line.pricing_method == "flat_rate" and line.quantity != Decimal(1))
                or (line.taxable != (line.tax_classification_id is not None))
                for line in spec.lines
            ):
                raise InvoiceValidation("Direct Invoice line authority is invalid.")
            zone = await company_zone(session, spec.company_id, InvoiceValidation)
            effective_at = datetime.now(timezone.utc)
            issue_date = effective_at.astimezone(zone).date()
            expected_days = {
                "due_on_receipt": 0,
                "net_15": 15,
                "net_30": 30,
                "net_45": 45,
                "net_60": 60,
            }.get(spec.payment_terms_code)
            if spec.due_date < issue_date or (
                expected_days is not None
                and spec.due_date != issue_date + timedelta(days=expected_days)
            ):
                raise InvoiceValidation(
                    "Due date conflicts with selected payment terms."
                )
            resolved_policies: list[OperationalTaxPolicy | None] = []
            pricing_lines: list[PricingLine] = []
            for position, line in enumerate(spec.lines, start=1):
                policy: OperationalTaxPolicy | None = None
                if line.taxable and line.tax_classification_id is not None:
                    classification = await session.scalar(
                        select(PriceBookTaxClassification).where(
                            PriceBookTaxClassification.company_id == spec.company_id,
                            PriceBookTaxClassification.id == line.tax_classification_id,
                            PriceBookTaxClassification.taxable.is_(True),
                            PriceBookTaxClassification.status == "active",
                        )
                    )
                    if classification is None:
                        raise InvoiceValidation(
                            "Taxable custom lines require an active tenant-scoped tax classification."
                        )
                    candidates = tuple(
                        (
                            await session.scalars(
                                select(OperationalTaxPolicy)
                                .where(
                                    OperationalTaxPolicy.company_id == spec.company_id,
                                    OperationalTaxPolicy.tax_classification_id
                                    == line.tax_classification_id,
                                    OperationalTaxPolicy.currency == spec.currency,
                                    OperationalTaxPolicy.effective_at <= effective_at,
                                    or_(
                                        OperationalTaxPolicy.expires_at.is_(None),
                                        OperationalTaxPolicy.expires_at > effective_at,
                                    ),
                                    or_(
                                        OperationalTaxPolicy.branch_id
                                        == spec.branch_id,
                                        OperationalTaxPolicy.branch_id.is_(None),
                                    ),
                                )
                                .order_by(
                                    OperationalTaxPolicy.branch_id.desc().nullslast(),
                                    OperationalTaxPolicy.effective_at.desc(),
                                )
                            )
                        ).all()
                    )
                    if not candidates:
                        raise InvoiceValidation(
                            "No effective operational tax policy exists for a taxable custom line."
                        )
                    preferred_branch = candidates[0].branch_id
                    same_scope = tuple(
                        candidate
                        for candidate in candidates
                        if candidate.branch_id == preferred_branch
                        and candidate.effective_at == candidates[0].effective_at
                    )
                    if len(same_scope) != 1:
                        raise InvoiceValidation("Tax policy resolution is ambiguous.")
                    policy = candidates[0]
                resolved_policies.append(policy)
                pricing_lines.append(
                    PricingLine(
                        key=UUID(
                            _digest(
                                {
                                    "position": position,
                                    "line": canonical_lines[position - 1],
                                }
                            )[:32]
                        ),
                        amount=line.quantity * line.unit_price,
                        taxable=line.taxable,
                        rate_basis_points=policy.rate_basis_points if policy else 0,
                        tax_policy_id=policy.id if policy else None,
                        tax_policy_version=policy.version if policy else None,
                    )
                )
            try:
                pricing = calculate(
                    tuple(pricing_lines), spec.discount_type, spec.discount_value
                )
            except ValueError as error:
                raise InvoiceValidation(str(error)) from error
            invoice = Invoice(
                company_id=spec.company_id,
                branch_id=spec.branch_id,
                customer_id=spec.customer_id,
                service_location_id=spec.service_location_id,
                job_id=job.id if job else None,
                estimate_id=None,
                estimate_revision_id=None,
                parent_invoice_id=parent.id if parent else None,
                source_type="direct",
                workflow_type=spec.workflow_type,
                billing_type=spec.billing_type,
                payment_terms_code=spec.payment_terms_code,
                contract_reference=spec.contract_reference.strip()
                if spec.contract_reference
                else None,
                billing_sequence=spec.billing_sequence,
                invoice_number=await self._next_number(session, spec.company_id),
                identity_origin="native",
                status="draft",
                accounting_status="pending",
                currency=spec.currency,
                issue_date=issue_date,
                due_date=spec.due_date,
                terms=spec.terms.strip(),
                subtotal_amount=pricing.subtotal,
                discount_amount=pricing.discount,
                taxable_basis=pricing.taxable_basis,
                tax_amount=pricing.tax,
                total_amount=pricing.total,
                open_amount=Decimal("0.00"),
                calculation_digest=_digest(
                    {
                        "pricing": pricing,
                        "lines": canonical_lines,
                        "authority": "operator_configured_direct_invoice_v1",
                    }
                ),
                legacy_evidence_missing=False,
                created_by_user_id=spec.actor_user_id,
                updated_by_user_id=spec.actor_user_id,
            )
            if not invoice.terms:
                raise InvoiceValidation("Invoice terms are required.")
            session.add(invoice)
            await session.flush()
            for position, (line, priced, policy) in enumerate(
                zip(spec.lines, pricing.lines, resolved_policies, strict=True), start=1
            ):
                quantity = line.quantity
                unit_price = line.unit_price
                session.add(
                    InvoiceLine(
                        company_id=spec.company_id,
                        invoice_id=invoice.id,
                        estimate_line_id=None,
                        snapshot_id=None,
                        snapshot_digest=None,
                        line_type=line.line_type,
                        pricing_method=line.pricing_method,
                        position=position,
                        title=line.title.strip(),
                        description=line.description.strip(),
                        quantity=quantity,
                        unit_price=unit_price,
                        line_total=(quantity * unit_price).quantize(CENT),
                        discount_allocation=priced.discount,
                        discounted_basis=priced.basis,
                        taxable=priced.taxable,
                        tax_classification_id=line.tax_classification_id,
                        tax_policy_id=policy.id if policy else None,
                        tax_policy_version=policy.version if policy else None,
                        tax_rate_basis_points=priced.rate_basis_points,
                        tax_amount=priced.tax,
                        currency=spec.currency,
                        evidence={
                            "authority": "operator_configured_direct_invoice_v1",
                            "line_digest": _digest(canonical_lines[position - 1]),
                            "tax_policy": "resolved_operational_tax_policy"
                            if policy
                            else "non_taxable",
                        },
                    )
                )
            self._idempotency(
                session, invoice, spec.idempotency_key, "create_direct", request
            )
            self._event(session, invoice, EventType.INVOICE_CREATED, spec.actor_user_id)
            await session.flush()
            return invoice

    async def receivables_as_of(
        self,
        session: AsyncSession,
        company_id: UUID,
        scoped_branches: frozenset[UUID],
        *,
        as_of: date,
        current_date: date,
        zone: ZoneInfo,
    ) -> tuple[list[tuple[UUID, date, Decimal, str]], list[dict[str, object]]]:
        """Reconstruct the complete scope once for summary and period close."""
        invoices = tuple(
            (
                await session.scalars(
                    select(Invoice).where(
                        Invoice.company_id == company_id,
                        Invoice.branch_id.in_(scoped_branches),
                        # Current status is not an as-of balance. Paid and voided
                        # Invoices can have had a historical open balance, so retain
                        # them and reconstruct from the immutable A/R fact stream.
                        Invoice.status.in_(
                            ("issued", "partially_paid", "adjusted", "paid", "voided")
                        ),
                        Invoice.issue_date <= as_of,
                    )
                )
            ).all()
        )
        invoice_ids = tuple(invoice.id for invoice in invoices)
        ledger_entries = (
            tuple(
                (
                    await session.scalars(
                        select(ARLedgerEntry).where(
                            ARLedgerEntry.company_id == company_id,
                            ARLedgerEntry.branch_id.in_(scoped_branches),
                            ARLedgerEntry.invoice_id.in_(invoice_ids),
                        )
                    )
                ).all()
            )
            if invoice_ids
            else ()
        )
        entries_by_invoice: dict[UUID, list[ARLedgerEntry]] = {}
        for entry in ledger_entries:
            entries_by_invoice.setdefault(entry.invoice_id, []).append(entry)
        available_rows: list[tuple[UUID, date, Decimal, str]] = []
        reconstruction_holds: list[dict[str, object]] = []
        for invoice in invoices:
            result = reconstruct_ar_balance(
                ARInvoiceFact(
                    invoice_id=invoice.id,
                    company_id=invoice.company_id,
                    branch_id=invoice.branch_id,
                    status=invoice.status,
                    issue_date=invoice.issue_date,
                    due_date=invoice.due_date,
                    issued_at=invoice.issued_at.astimezone(zone)
                    if invoice.issued_at
                    else None,
                    total_amount=invoice.total_amount,
                    current_open_amount=invoice.open_amount,
                    currency=invoice.currency,
                ),
                (
                    ARLedgerFact(
                        entry_id=entry.id,
                        company_id=entry.company_id,
                        branch_id=entry.branch_id,
                        invoice_id=entry.invoice_id,
                        entry_type=entry.entry_type,
                        amount=entry.amount,
                        currency=entry.currency,
                        source_version=entry.source_version,
                        occurred_at=entry.occurred_at.astimezone(zone),
                    )
                    for entry in entries_by_invoice.get(invoice.id, ())
                ),
                as_of=as_of,
                current_date=current_date,
            )
            if result.disposition == ARReconstructionDisposition.REVIEW_REQUIRED:
                reconstruction_holds.append(
                    {
                        "invoice_id": invoice.id,
                        "reason": result.reason or "UNAVAILABLE_HISTORICAL_EVIDENCE",
                    }
                )
                continue
            if (
                result.disposition != ARReconstructionDisposition.AVAILABLE
                or result.open_amount is None
                or result.open_amount <= 0
            ):
                continue
            available_rows.append(
                (invoice.id, invoice.due_date, result.open_amount, invoice.currency)
            )

        return available_rows, reconstruction_holds

    async def receivables_summary(
        self,
        session: AsyncSession,
        company_id: UUID,
        branches: frozenset[UUID],
        *,
        as_of: date,
        branch_id: UUID | None = None,
    ) -> dict[str, object]:
        scoped_branches = branches
        if branch_id is not None:
            scoped_branches = (
                frozenset({branch_id}) if branch_id in branches else frozenset()
            )
        keys = (
            ("not_due", "Current / Not Due"),
            ("due_today", "Due Today"),
            ("past_due_1_15", "1–15 Days Past Due"),
            ("past_due_16_30", "16–30 Days Past Due"),
            ("past_due_31_plus", "31+ Days Past Due"),
        )
        counts = {key: 0 for key, _ in keys}
        amounts = {key: Decimal("0.00") for key, _ in keys}
        currencies: set[str] = set()
        zone = await company_zone(session, company_id, InvoiceValidation)
        generated_at = datetime.now(timezone.utc)
        available_rows, reconstruction_holds = await self.receivables_as_of(
            session,
            company_id,
            scoped_branches,
            as_of=as_of,
            current_date=generated_at.astimezone(zone).date(),
            zone=zone,
        )
        for _, due_date, open_amount, currency in available_rows:
            key = command_center_aging_bucket(due_date, as_of)
            counts[key] += 1
            amounts[key] += open_amount
            currencies.add(currency)
        conflicting = len(currencies) > 1
        incomplete = bool(reconstruction_holds)
        currency = next(iter(currencies)) if len(currencies) == 1 else None
        evidence_state = (
            "REVIEW_REQUIRED"
            if incomplete
            else "CONFLICTING_CURRENCIES"
            if conflicting
            else "MEASURED_ZERO"
            if not available_rows
            else "AVAILABLE"
        )
        return {
            "as_of": as_of,
            "generated_at": generated_at,
            "branch_id": branch_id,
            "currency": currency,
            "evidence_state": evidence_state,
            "open_invoice_count": len(available_rows),
            "reconstruction_hold_count": len(reconstruction_holds),
            "reconstruction_holds": tuple(reconstruction_holds),
            "total_open_amount": None
            if conflicting or incomplete
            else sum(amounts.values(), Decimal("0.00")),
            "due_today_amount": None
            if conflicting or incomplete
            else amounts["due_today"],
            "buckets": tuple(
                {
                    "key": key,
                    "label": label,
                    "invoice_count": counts[key],
                    "amount": None if conflicting or incomplete else amounts[key],
                }
                for key, label in keys
            ),
        }

    async def candidates(
        self,
        session: AsyncSession,
        company_id: UUID,
        branch_ids: frozenset[UUID],
        *,
        limit: int = 100,
    ) -> tuple[dict[str, object], ...]:
        rows = (
            await session.execute(
                select(
                    Estimate,
                    EstimateRevision,
                    EstimateJobConversion,
                    Job,
                    Customer,
                    ServiceLocation,
                )
                .join(
                    EstimateRevision,
                    (EstimateRevision.company_id == Estimate.company_id)
                    & (EstimateRevision.id == Estimate.current_revision_id),
                )
                .join(
                    EstimateJobConversion,
                    (EstimateJobConversion.company_id == Estimate.company_id)
                    & (EstimateJobConversion.estimate_id == Estimate.id)
                    & (
                        EstimateJobConversion.estimate_revision_id
                        == Estimate.current_revision_id
                    ),
                )
                .join(
                    Job,
                    (Job.company_id == EstimateJobConversion.company_id)
                    & (Job.branch_id == EstimateJobConversion.branch_id)
                    & (Job.id == EstimateJobConversion.job_id),
                )
                .join(
                    Customer,
                    (Customer.company_id == Estimate.company_id)
                    & (Customer.id == Estimate.customer_id),
                )
                .join(
                    ServiceLocation,
                    (ServiceLocation.id == Estimate.service_location_id)
                    & (ServiceLocation.customer_id == Estimate.customer_id),
                )
                .outerjoin(
                    Invoice,
                    (Invoice.company_id == Estimate.company_id)
                    & (Invoice.estimate_revision_id == Estimate.current_revision_id),
                )
                .where(
                    Estimate.company_id == company_id,
                    Estimate.branch_id.in_(branch_ids),
                    Estimate.status.in_(("approved", "accepted")),
                    Estimate.acceptance_status.in_(("approved", "accepted")),
                    Job.status == "completed",
                    Invoice.id.is_(None),
                )
                .order_by(Job.completed_at.desc(), Job.id)
                .limit(limit)
            )
        ).all()
        return tuple(
            {
                "branch_id": estimate.branch_id,
                "estimate_id": estimate.id,
                "job_id": job.id,
                "job_number": job.job_number,
                "customer_id": customer.id,
                "customer_display_name": customer.display_name,
                "service_location_label": f"{location.address}, {location.city}, {location.state} {location.postal_code}",
                "accepted_total": revision.total_amount,
                "currency": revision.currency,
            }
            for estimate, revision, _, job, customer, location in rows
        )

    async def create_from_estimate(
        self, session: AsyncSession, spec: CreateFromEstimate
    ) -> Invoice:
        request = _digest(
            {
                "operation": "create_from_estimate",
                "branch_id": spec.branch_id,
                "estimate_id": spec.estimate_id,
                "job_id": spec.job_id,
                "due_date": spec.due_date,
                "terms": spec.terms,
            }
        )
        async with session.begin():
            replay = await self._replay(
                session, spec.company_id, spec.idempotency_key, "create", request
            )
            if replay:
                return replay
            estimate = await session.scalar(
                select(Estimate)
                .where(
                    Estimate.company_id == spec.company_id,
                    Estimate.branch_id == spec.branch_id,
                    Estimate.id == spec.estimate_id,
                )
                .with_for_update()
            )
            if (
                estimate is None
                or estimate.current_revision_id is None
                or estimate.status not in {"approved", "accepted"}
                or estimate.acceptance_status not in {"approved", "accepted"}
            ):
                raise InvoiceNotFound("Accepted Estimate was not found.")
            replay = await self._replay(
                session, spec.company_id, spec.idempotency_key, "create", request
            )
            if replay:
                return replay
            existing_invoice = await session.scalar(
                select(Invoice).where(
                    Invoice.company_id == spec.company_id,
                    Invoice.estimate_revision_id == estimate.current_revision_id,
                )
            )
            if existing_invoice is not None:
                if (
                    existing_invoice.branch_id != spec.branch_id
                    or existing_invoice.job_id != spec.job_id
                    or existing_invoice.due_date != spec.due_date
                    or existing_invoice.terms != spec.terms.strip()
                ):
                    raise InvoiceConflict(
                        "Estimate revision already has contradictory Invoice authority."
                    )
                self._idempotency(
                    session,
                    existing_invoice,
                    spec.idempotency_key,
                    "create",
                    request,
                )
                return existing_invoice
            conversion = await session.scalar(
                select(EstimateJobConversion).where(
                    EstimateJobConversion.company_id == spec.company_id,
                    EstimateJobConversion.branch_id == spec.branch_id,
                    EstimateJobConversion.estimate_id == estimate.id,
                    EstimateJobConversion.estimate_revision_id
                    == estimate.current_revision_id,
                    EstimateJobConversion.job_id == spec.job_id,
                )
            )
            job = await session.scalar(
                select(Job).where(
                    Job.company_id == spec.company_id,
                    Job.branch_id == spec.branch_id,
                    Job.id == spec.job_id,
                    Job.customer_id == estimate.customer_id,
                    Job.service_location_id == estimate.service_location_id,
                    Job.status == "completed",
                )
            )
            if (
                conversion is None
                or job is None
                or estimate.service_location_id is None
            ):
                raise InvoiceNotFound("Completed accepted work was not found.")
            revision = await session.scalar(
                select(EstimateRevision).where(
                    EstimateRevision.company_id == spec.company_id,
                    EstimateRevision.id == estimate.current_revision_id,
                )
            )
            if revision is None:
                raise InvoiceNotFound("Accepted Estimate revision was not found.")
            zone = await company_zone(session, spec.company_id, InvoiceValidation)
            issue_date = datetime.now(zone).date()
            if spec.due_date < issue_date:
                raise InvoiceValidation("Due date cannot precede the issue date.")
            rows = (
                await session.execute(
                    select(EstimateLineItem, EstimateCommercialSnapshotReference)
                    .join(
                        EstimateCommercialSnapshotReference,
                        (
                            EstimateCommercialSnapshotReference.company_id
                            == EstimateLineItem.company_id
                        )
                        & (
                            EstimateCommercialSnapshotReference.line_item_id
                            == EstimateLineItem.id
                        ),
                    )
                    .where(
                        EstimateLineItem.company_id == spec.company_id,
                        EstimateLineItem.revision_id == revision.id,
                    )
                    .order_by(EstimateLineItem.position)
                )
            ).all()
            if not rows:
                raise InvoiceValidation("Invoice requires authoritative line evidence.")
            invoice = Invoice(
                company_id=spec.company_id,
                branch_id=spec.branch_id,
                customer_id=estimate.customer_id,
                service_location_id=estimate.service_location_id,
                job_id=job.id,
                estimate_id=estimate.id,
                estimate_revision_id=revision.id,
                parent_invoice_id=None,
                source_type="estimate",
                workflow_type="residential_service",
                billing_type="standard",
                payment_terms_code="custom",
                contract_reference=None,
                billing_sequence=None,
                invoice_number=await self._next_number(session, spec.company_id),
                identity_origin="native",
                status="draft",
                accounting_status="pending",
                currency=revision.currency,
                issue_date=issue_date,
                due_date=spec.due_date,
                terms=spec.terms.strip(),
                subtotal_amount=revision.subtotal_amount,
                discount_amount=revision.discount_amount,
                taxable_basis=revision.taxable_basis,
                tax_amount=revision.tax_amount,
                total_amount=revision.total_amount,
                open_amount=Decimal("0.00"),
                calculation_digest=_digest(revision.calculation_evidence),
                legacy_evidence_missing=False,
                created_by_user_id=spec.actor_user_id,
                updated_by_user_id=spec.actor_user_id,
            )
            if not invoice.terms:
                raise InvoiceValidation("Invoice terms are required.")
            session.add(invoice)
            await session.flush()
            for line, ref in rows:
                session.add(
                    InvoiceLine(
                        company_id=spec.company_id,
                        invoice_id=invoice.id,
                        estimate_line_id=line.id,
                        snapshot_id=ref.snapshot_id,
                        snapshot_digest=ref.snapshot_digest,
                        line_type="service",
                        pricing_method="flat_rate",
                        position=line.position,
                        title=line.title,
                        description=line.description or line.title,
                        quantity=line.quantity,
                        unit_price=line.unit_price,
                        line_total=line.line_total,
                        discount_allocation=line.discount_allocation,
                        discounted_basis=line.discounted_basis,
                        taxable=line.taxable,
                        tax_classification_id=line.tax_classification_id,
                        tax_policy_id=line.tax_policy_id,
                        tax_policy_version=line.tax_policy_version,
                        tax_rate_basis_points=line.applied_rate_basis_points,
                        tax_amount=line.tax_amount,
                        currency=line.currency,
                        evidence={"estimate_revision_id": str(revision.id)},
                    )
                )
            self._idempotency(session, invoice, spec.idempotency_key, "create", request)
            self._event(session, invoice, EventType.INVOICE_CREATED, spec.actor_user_id)
            await session.flush()
            return invoice

    async def issue(self, session: AsyncSession, spec: InvoiceMutation) -> Invoice:
        async with session.begin():
            invoice = await self._required(session, spec, lock=True)
            replay = await self._mutation_replay(session, invoice, spec, "issue")
            if replay:
                return invoice
            self._version(invoice, spec.expected_version)
            if invoice.status != "draft" or invoice.total_amount <= 0:
                raise InvoiceConflict("Invoice cannot be issued in its current state.")
            zone = await company_zone(session, invoice.company_id, InvoiceValidation)
            if spec.occurred_at.tzinfo is None:
                raise InvoiceValidation("Invoice issue time requires a timezone.")
            issue_date = spec.occurred_at.astimezone(zone).date()
            if invoice.payment_terms_code != "custom":
                invoice.due_date = issue_date + (invoice.due_date - invoice.issue_date)
            elif invoice.due_date < issue_date:
                raise InvoiceValidation("Custom due date precedes issuance.")
            invoice.issue_date = issue_date
            invoice.status = "issued"
            invoice.open_amount = invoice.total_amount
            invoice.issued_at = spec.occurred_at
            self._advance(invoice, spec.actor_user_id)
            self._ar(session, invoice, "obligation", invoice.total_amount, spec)
            self._event(session, invoice, EventType.INVOICE_ISSUED, spec.actor_user_id)
            return invoice

    async def credit(self, session: AsyncSession, spec: AmountMutation) -> Invoice:
        return await self._reduction(
            session, spec, "credit_memo", EventType.INVOICE_CREDIT_MEMO_ISSUED
        )

    async def write_off(self, session: AsyncSession, spec: AmountMutation) -> Invoice:
        return await self._reduction(
            session, spec, "write_off", EventType.INVOICE_WRITE_OFF_RECORDED
        )

    async def void(self, session: AsyncSession, spec: InvoiceMutation) -> Invoice:
        async with session.begin():
            invoice = await self._required(session, spec, lock=True)
            if await self._mutation_replay(session, invoice, spec, "void"):
                return invoice
            self._version(invoice, spec.expected_version)
            applied = await session.scalar(
                select(func.coalesce(func.sum(ARLedgerEntry.amount), 0)).where(
                    ARLedgerEntry.company_id == invoice.company_id,
                    ARLedgerEntry.invoice_id == invoice.id,
                    ARLedgerEntry.entry_type.in_(
                        ("payment_application", "application_reversal")
                    ),
                )
            )
            if (
                invoice.status not in {"issued", "adjusted"}
                or (applied or Decimal(0)) != 0
            ):
                raise InvoiceConflict("Only an unpaid issued Invoice can be voided.")
            amount = invoice.open_amount
            invoice.open_amount = Decimal("0.00")
            invoice.status = "voided"
            self._advance(invoice, spec.actor_user_id)
            self._ar(session, invoice, "void", -amount, spec)
            self._event(session, invoice, EventType.INVOICE_VOIDED, spec.actor_user_id)
            return invoice

    async def register_payment_receipt(
        self, session: AsyncSession, fact: PaymentReceiptFact
    ) -> PaymentReceiptEvidence:
        async with session.begin():
            if session.get_bind().dialect.name == "postgresql":
                await session.execute(
                    text(
                        "SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"
                    ),
                    {
                        "identity": (
                            f"invoice-payment-receipt:{fact.company_id}:"
                            f"{fact.receipt_id}"
                        )
                    },
                )
            existing = await session.scalar(
                select(PaymentReceiptEvidence).where(
                    PaymentReceiptEvidence.company_id == fact.company_id,
                    PaymentReceiptEvidence.receipt_id == fact.receipt_id,
                )
            )
            if existing:
                existing_authority = (
                    existing.branch_id,
                    existing.customer_id,
                    existing.currency,
                    existing.verified_amount,
                    existing.occurred_at,
                    existing.evidence_digest,
                )
                requested_authority = (
                    fact.branch_id,
                    fact.customer_id,
                    fact.currency,
                    fact.verified_amount,
                    fact.occurred_at,
                    fact.evidence_digest,
                )
                if existing_authority != requested_authority:
                    raise InvoiceConflict(
                        "Payment receipt evidence conflicts with replay."
                    )
                return existing
            if fact.verified_amount <= 0 or len(fact.evidence_digest) != 64:
                raise InvoiceValidation("Verified payment evidence is invalid.")
            evidence = PaymentReceiptEvidence(
                **asdict(fact), available_amount=fact.verified_amount
            )
            session.add(evidence)
            await session.flush()
            return evidence

    async def apply_payment(
        self, session: AsyncSession, spec: PaymentApplication
    ) -> Invoice:
        async with session.begin():
            invoice = await self._required(session, spec, lock=True)
            if await self._mutation_replay(session, invoice, spec, "apply_payment"):
                return invoice
            self._version(invoice, spec.expected_version)
            receipt = await session.scalar(
                select(PaymentReceiptEvidence)
                .where(
                    PaymentReceiptEvidence.company_id == spec.company_id,
                    PaymentReceiptEvidence.branch_id == spec.branch_id,
                    PaymentReceiptEvidence.customer_id == invoice.customer_id,
                    PaymentReceiptEvidence.receipt_id == spec.receipt_id,
                    PaymentReceiptEvidence.currency == invoice.currency,
                )
                .with_for_update()
            )
            if receipt is None:
                raise InvoiceNotFound("Verified payment receipt was not found.")
            amount = spec.amount.quantize(CENT)
            if (
                amount <= 0
                or amount > receipt.available_amount
                or amount > invoice.open_amount
            ):
                raise InvoiceConflict(
                    "Payment application exceeds an available balance."
                )
            receipt.available_amount -= amount
            invoice.open_amount -= amount
            invoice.status = "paid" if invoice.open_amount == 0 else "partially_paid"
            self._advance(invoice, spec.actor_user_id)
            self._ar(
                session,
                invoice,
                "payment_application",
                -amount,
                spec,
                source_id=receipt.receipt_id,
            )
            self._event(
                session, invoice, EventType.INVOICE_PAYMENT_APPLIED, spec.actor_user_id
            )
            return invoice

    async def record_manual_payment(
        self, session: AsyncSession, spec: RecordManualPayment
    ) -> tuple[Invoice, ManualPaymentReceipt]:
        """Record and fully apply operator-observed payment evidence without settlement."""
        normalized_reference = " ".join(spec.reference.strip().upper().split())
        reference_digest = _digest(
            {
                "company_id": spec.company_id,
                "branch_id": spec.branch_id,
                "payment_method": spec.payment_method,
                "reference": normalized_reference,
            }
        )
        request = _digest(
            {
                "operation": "record_manual_payment",
                "branch_id": spec.branch_id,
                "invoice_id": spec.invoice_id,
                "expected_version": spec.expected_version,
                "amount": spec.amount.quantize(CENT),
                "payment_method": spec.payment_method,
                "reference_digest": reference_digest,
                "occurred_at": spec.occurred_at,
            }
        )
        async with session.begin():
            if session.get_bind().dialect.name == "postgresql":
                await session.execute(
                    text(
                        "SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"
                    ),
                    {
                        "identity": (
                            f"manual-payment-command:{spec.company_id}:"
                            f"{spec.idempotency_key}"
                        )
                    },
                )
            replay = await session.scalar(
                select(ManualPaymentReceipt).where(
                    ManualPaymentReceipt.company_id == spec.company_id,
                    ManualPaymentReceipt.idempotency_key == spec.idempotency_key,
                )
            )
            if replay is not None:
                if replay.request_digest != request:
                    raise InvoiceConflict(
                        "Manual payment command was reused for different evidence."
                    )
                invoice = await session.scalar(
                    select(Invoice).where(
                        Invoice.company_id == spec.company_id,
                        Invoice.id == replay.invoice_id,
                    )
                )
                if invoice is None:
                    raise InvoiceNotFound("Invoice was not found.")
                return invoice, replay
            invoice = await self._required(session, spec, lock=True)
            await self._assert_invoice_operation_allowed(session, invoice)
            self._version(invoice, spec.expected_version)
            amount = spec.amount.quantize(CENT)
            if invoice.status not in {"issued", "partially_paid", "adjusted"}:
                raise InvoiceConflict(
                    "Manual payment requires an issued Invoice with an open balance."
                )
            if amount <= 0 or amount > invoice.open_amount:
                raise InvoiceConflict(
                    "Manual payment exceeds the open Invoice balance."
                )
            if session.get_bind().dialect.name == "postgresql":
                await session.execute(
                    text(
                        "SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"
                    ),
                    {
                        "identity": (
                            f"manual-payment-reference:{spec.company_id}:"
                            f"{reference_digest}"
                        )
                    },
                )
            duplicate = await session.scalar(
                select(ManualPaymentReceipt).where(
                    ManualPaymentReceipt.company_id == spec.company_id,
                    ManualPaymentReceipt.reference_digest == reference_digest,
                )
            )
            if duplicate is not None:
                raise InvoiceConflict(
                    "Manual payment reference already identifies recorded evidence."
                )
            receipt_id = uuid4()
            evidence_digest = _digest(
                {
                    "receipt_id": receipt_id,
                    "company_id": spec.company_id,
                    "branch_id": spec.branch_id,
                    "customer_id": invoice.customer_id,
                    "invoice_id": invoice.id,
                    "amount": amount,
                    "currency": invoice.currency,
                    "payment_method": spec.payment_method,
                    "reference_digest": reference_digest,
                    "occurred_at": spec.occurred_at,
                }
            )
            receipt = ManualPaymentReceipt(
                id=receipt_id,
                company_id=spec.company_id,
                branch_id=spec.branch_id,
                customer_id=invoice.customer_id,
                invoice_id=invoice.id,
                payment_method=spec.payment_method,
                reference_label=f"ending {normalized_reference[-4:]}",
                reference_digest=reference_digest,
                amount=amount,
                currency=invoice.currency,
                occurred_at=spec.occurred_at,
                settlement_state="not_asserted",
                accounting_state="not_posted",
                evidence_digest=evidence_digest,
                request_digest=request,
                idempotency_key=spec.idempotency_key,
                recorded_by_user_id=spec.actor_user_id,
            )
            session.add(receipt)
            session.add(
                PaymentReceiptEvidence(
                    company_id=spec.company_id,
                    branch_id=spec.branch_id,
                    customer_id=invoice.customer_id,
                    receipt_id=receipt.id,
                    currency=invoice.currency,
                    verified_amount=amount,
                    available_amount=Decimal("0.00"),
                    occurred_at=spec.occurred_at,
                    evidence_digest=evidence_digest,
                )
            )
            invoice.open_amount -= amount
            invoice.status = "paid" if invoice.open_amount == 0 else "partially_paid"
            self._advance(invoice, spec.actor_user_id)
            self._ar(
                session,
                invoice,
                "payment_application",
                -amount,
                spec,
                source_id=receipt.id,
            )
            self._idempotency(
                session, invoice, spec.idempotency_key, "record_manual_payment", request
            )
            self._event(
                session,
                invoice,
                EventType.INVOICE_MANUAL_PAYMENT_RECORDED,
                spec.actor_user_id,
                extra_payload={
                    # Keep the invoice as the event entity for backward
                    # compatibility, but bind the payment evidence explicitly
                    # so governed accounting can trace the exact receipt.
                    "manual_payment_receipt_id": str(receipt.id),
                    "manual_payment_evidence_digest": receipt.evidence_digest,
                    "manual_payment_amount": str(receipt.amount),
                    "manual_payment_method": receipt.payment_method,
                },
            )
            return invoice, receipt

    async def manual_payment_history(
        self,
        session: AsyncSession,
        company_id: UUID,
        branch_ids: frozenset[UUID],
        invoice_id: UUID,
    ) -> tuple[ManualPaymentReceipt, ...]:
        return tuple(
            (
                await session.scalars(
                    select(ManualPaymentReceipt)
                    .where(
                        ManualPaymentReceipt.company_id == company_id,
                        ManualPaymentReceipt.branch_id.in_(branch_ids),
                        ManualPaymentReceipt.invoice_id == invoice_id,
                    )
                    .order_by(
                        ManualPaymentReceipt.occurred_at,
                        ManualPaymentReceipt.id,
                    )
                )
            ).all()
        )

    async def payment_receipt_document(
        self,
        session: AsyncSession,
        company_id: UUID,
        branches: frozenset[UUID],
        invoice_id: UUID,
        payment_id: UUID,
    ) -> dict[str, object] | None:
        row = (
            await session.execute(
                select(ManualPaymentReceipt, Invoice, Customer)
                .join(
                    Invoice,
                    and_(
                        Invoice.company_id == ManualPaymentReceipt.company_id,
                        Invoice.id == ManualPaymentReceipt.invoice_id,
                    ),
                )
                .join(
                    Customer,
                    and_(
                        Customer.company_id == ManualPaymentReceipt.company_id,
                        Customer.id == ManualPaymentReceipt.customer_id,
                    ),
                )
                .where(
                    ManualPaymentReceipt.company_id == company_id,
                    ManualPaymentReceipt.branch_id.in_(branches),
                    ManualPaymentReceipt.invoice_id == invoice_id,
                    ManualPaymentReceipt.id == payment_id,
                )
            )
        ).one_or_none()
        if row is None:
            return None
        payment, invoice, customer = row
        return {
            "document_type": "payment_receipt",
            "document_number": f"RCPT-{str(payment.id).upper()}",
            "document_digest": payment.evidence_digest,
            "invoice_id": invoice.id,
            "invoice_number": invoice.invoice_number,
            "customer_name": customer.display_name,
            "payment_method": payment.payment_method,
            "reference_label": payment.reference_label,
            "amount": payment.amount,
            "currency": payment.currency,
            "occurred_at": payment.occurred_at,
            "settlement_state": payment.settlement_state,
            "accounting_state": payment.accounting_state,
            "evidence_notice": (
                "Receipt for operator-observed payment evidence. Bank settlement "
                "and Accounting posting are not asserted."
            ),
        }

    async def reverse_payment_application(
        self, session: AsyncSession, spec: PaymentApplication
    ) -> Invoice:
        async with session.begin():
            invoice = await self._required(session, spec, lock=True)
            if await self._mutation_replay(
                session, invoice, spec, "reverse_payment_application"
            ):
                return invoice
            self._version(invoice, spec.expected_version)
            receipt = await session.scalar(
                select(PaymentReceiptEvidence)
                .where(
                    PaymentReceiptEvidence.company_id == spec.company_id,
                    PaymentReceiptEvidence.branch_id == spec.branch_id,
                    PaymentReceiptEvidence.customer_id == invoice.customer_id,
                    PaymentReceiptEvidence.receipt_id == spec.receipt_id,
                    PaymentReceiptEvidence.currency == invoice.currency,
                )
                .with_for_update()
            )
            applied = await session.scalar(
                select(func.coalesce(func.sum(ARLedgerEntry.amount), 0)).where(
                    ARLedgerEntry.company_id == spec.company_id,
                    ARLedgerEntry.invoice_id == invoice.id,
                    ARLedgerEntry.source_id == spec.receipt_id,
                    ARLedgerEntry.entry_type.in_(
                        ("payment_application", "application_reversal")
                    ),
                )
            )
            amount = spec.amount.quantize(CENT)
            if receipt is None or amount <= 0 or amount > -(applied or Decimal(0)):
                raise InvoiceConflict("Payment reversal exceeds applied evidence.")
            receipt.available_amount += amount
            invoice.open_amount += amount
            invoice.status = (
                "issued"
                if invoice.open_amount == invoice.total_amount
                else "partially_paid"
            )
            self._advance(invoice, spec.actor_user_id)
            self._ar(
                session,
                invoice,
                "application_reversal",
                amount,
                spec,
                source_id=receipt.receipt_id,
            )
            self._event(
                session,
                invoice,
                EventType.INVOICE_PAYMENT_APPLICATION_REVERSED,
                spec.actor_user_id,
            )
            return invoice

    async def record_posting_receipt(
        self, session: AsyncSession, fact: PostingReceiptFact
    ) -> Invoice:
        async with session.begin():
            invoice = await session.scalar(
                select(Invoice)
                .where(
                    Invoice.company_id == fact.company_id,
                    Invoice.branch_id == fact.branch_id,
                    Invoice.id == fact.invoice_id,
                )
                .with_for_update()
            )
            if invoice is None:
                raise InvoiceNotFound("Invoice was not found.")
            source_event = await session.scalar(
                select(BusinessEvent).where(
                    BusinessEvent.id == fact.source_event_id,
                    BusinessEvent.company_id == fact.company_id,
                    BusinessEvent.branch_id == fact.branch_id,
                    BusinessEvent.entity_type == "invoice",
                    BusinessEvent.entity_id == fact.invoice_id,
                )
            )
            if source_event is None:
                raise InvoiceConflict(
                    "Accounting receipt source is not authoritative invoice evidence."
                )
            existing = await session.scalar(
                select(AccountingPostingReceipt).where(
                    AccountingPostingReceipt.company_id == fact.company_id,
                    AccountingPostingReceipt.source_event_id == fact.source_event_id,
                )
            )
            if existing:
                existing_authority = (
                    existing.invoice_id,
                    existing.journal_id,
                    existing.journal_version,
                    existing.policy_version,
                    existing.status,
                    existing.effective_date,
                    existing.posted_at,
                )
                requested_authority = (
                    fact.invoice_id,
                    fact.journal_id,
                    fact.journal_version,
                    fact.policy_version,
                    fact.status,
                    fact.effective_date,
                    fact.posted_at,
                )
                if existing_authority != requested_authority:
                    raise InvoiceConflict("Accounting receipt conflicts with replay.")
                return invoice
            session.add(AccountingPostingReceipt(**asdict(fact)))
            invoice.accounting_status = fact.status
            invoice.version += 1
            invoice.updated_at = fact.posted_at
            await session.flush()
            return invoice

    async def get(
        self, session: AsyncSession, company_id: UUID, invoice_id: UUID
    ) -> Invoice | None:
        return await session.scalar(
            select(Invoice).where(
                Invoice.company_id == company_id, Invoice.id == invoice_id
            )
        )

    async def list(
        self,
        session: AsyncSession,
        company_id: UUID,
        branches: frozenset[UUID],
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[Invoice, ...]:
        if not 1 <= limit <= 200 or offset < 0:
            raise InvoiceValidation("Invoice page is invalid.")
        return tuple(
            (
                await session.scalars(
                    select(Invoice)
                    .where(
                        Invoice.company_id == company_id,
                        Invoice.branch_id.in_(branches),
                    )
                    .order_by(Invoice.created_at.desc(), Invoice.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        )

    async def workspace(
        self,
        session: AsyncSession,
        company_id: UUID,
        branches: frozenset[UUID],
        *,
        as_of: date,
        state: str | None = None,
        query: str | None = None,
        customer_id: UUID | None = None,
        invoice_id: UUID | None = None,
        branch_id: UUID | None = None,
        aging_bucket_filter: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[dict[str, object], ...]:
        if not 1 <= limit <= 200 or offset < 0:
            raise InvoiceValidation("Invoice workspace page is invalid.")
        scoped_branches = branches
        if branch_id is not None:
            scoped_branches = (
                frozenset({branch_id}) if branch_id in branches else frozenset()
            )

        last_activity_type = (
            select(ARLedgerEntry.entry_type)
            .where(
                ARLedgerEntry.company_id == Invoice.company_id,
                ARLedgerEntry.invoice_id == Invoice.id,
            )
            .order_by(ARLedgerEntry.occurred_at.desc(), ARLedgerEntry.id.desc())
            .limit(1)
            .correlate(Invoice)
            .scalar_subquery()
        )
        last_activity_at = (
            select(ARLedgerEntry.occurred_at)
            .where(
                ARLedgerEntry.company_id == Invoice.company_id,
                ARLedgerEntry.invoice_id == Invoice.id,
            )
            .order_by(ARLedgerEntry.occurred_at.desc(), ARLedgerEntry.id.desc())
            .limit(1)
            .correlate(Invoice)
            .scalar_subquery()
        )
        statement = (
            select(
                Invoice,
                Customer.customer_number,
                Customer.display_name,
                ServiceLocation.nickname,
                ServiceLocation.address,
                ServiceLocation.city,
                ServiceLocation.state,
                Job.job_number,
                last_activity_type.label("last_activity_type"),
                last_activity_at.label("last_activity_at"),
            )
            .join(
                Customer,
                and_(
                    Customer.company_id == Invoice.company_id,
                    Customer.id == Invoice.customer_id,
                ),
            )
            .join(ServiceLocation, ServiceLocation.id == Invoice.service_location_id)
            .outerjoin(
                Job,
                and_(
                    Job.company_id == Invoice.company_id,
                    Job.branch_id == Invoice.branch_id,
                    Job.id == Invoice.job_id,
                ),
            )
            .where(
                Invoice.company_id == company_id, Invoice.branch_id.in_(scoped_branches)
            )
        )
        if customer_id is not None:
            statement = statement.where(Invoice.customer_id == customer_id)
        if invoice_id is not None:
            statement = statement.where(Invoice.id == invoice_id)
        normalized = (query or "").strip()
        if normalized:
            term = f"%{normalized}%"
            statement = statement.where(
                or_(
                    Invoice.invoice_number.ilike(term),
                    Job.job_number.ilike(term),
                    Customer.customer_number.ilike(term),
                    Customer.display_name.ilike(term),
                    cast(Invoice.id, String).ilike(term),
                )
            )
        open_states = ("draft", "issued", "partially_paid", "adjusted")
        if state == "open":
            statement = statement.where(
                Invoice.status.in_(open_states), Invoice.open_amount > 0
            )
        elif state == "overdue":
            statement = statement.where(
                Invoice.status.in_(open_states),
                Invoice.open_amount > 0,
                Invoice.due_date < as_of,
            )
        elif state == "needs_attention":
            statement = statement.where(
                or_(
                    Invoice.accounting_status == "reconciliation_required",
                    Invoice.legacy_evidence_missing.is_(True),
                    and_(
                        Invoice.status.in_(open_states),
                        Invoice.open_amount > 0,
                        Invoice.due_date < as_of,
                    ),
                )
            )
        elif state and state != "all":
            statement = statement.where(Invoice.status == state)
        if aging_bucket_filter == "not_due":
            statement = statement.where(Invoice.due_date > as_of)
        elif aging_bucket_filter == "due_today":
            statement = statement.where(Invoice.due_date == as_of)
        elif aging_bucket_filter == "past_due_1_15":
            statement = statement.where(
                Invoice.due_date < as_of,
                Invoice.due_date >= as_of - timedelta(days=15),
            )
        elif aging_bucket_filter == "past_due_16_30":
            statement = statement.where(
                Invoice.due_date < as_of - timedelta(days=15),
                Invoice.due_date >= as_of - timedelta(days=30),
            )
        elif aging_bucket_filter == "past_due_31_plus":
            statement = statement.where(Invoice.due_date < as_of - timedelta(days=30))
        rows = (
            await session.execute(
                statement.order_by(
                    Invoice.due_date.asc(), Invoice.created_at.desc(), Invoice.id.desc()
                )
                .limit(limit)
                .offset(offset)
            )
        ).all()
        result: list[dict[str, object]] = []
        for (
            invoice,
            customer_number,
            display_name,
            nickname,
            address,
            city,
            location_state,
            job_number,
            activity_type,
            activity_at,
        ) in rows:
            age_days, bucket = aging_bucket(
                invoice.due_date, as_of, invoice.open_amount
            )
            attention: list[str] = []
            if invoice.open_amount > 0 and invoice.due_date < as_of:
                attention.append("INVOICE_OVERDUE")
            if invoice.accounting_status == "reconciliation_required":
                attention.append("ACCOUNTING_RECONCILIATION_REQUIRED")
            if invoice.legacy_evidence_missing:
                attention.append("MIGRATION_EVIDENCE_INCOMPLETE")
            result.append(
                {
                    "id": invoice.id,
                    "branch_id": invoice.branch_id,
                    "customer_id": invoice.customer_id,
                    "customer_number": customer_number,
                    "customer_display_name": display_name,
                    "service_location_id": invoice.service_location_id,
                    "service_location_label": nickname
                    or f"{address}, {city}, {location_state}",
                    "job_id": invoice.job_id,
                    "job_number": job_number or "Direct billing",
                    "estimate_id": invoice.estimate_id,
                    "invoice_number": invoice.invoice_number,
                    "status": invoice.status,
                    "accounting_status": invoice.accounting_status,
                    "currency": invoice.currency,
                    "issue_date": invoice.issue_date,
                    "due_date": invoice.due_date,
                    "terms": invoice.terms,
                    "total_amount": invoice.total_amount,
                    "open_amount": invoice.open_amount,
                    "age_days": age_days,
                    "aging_bucket": bucket,
                    "attention_reasons": tuple(attention),
                    "last_ar_activity_type": activity_type,
                    "last_ar_activity_at": activity_at,
                    "legacy_evidence_missing": invoice.legacy_evidence_missing,
                    "version": invoice.version,
                }
            )
        return tuple(result)

    async def customer_document(
        self,
        session: AsyncSession,
        company_id: UUID,
        branches: frozenset[UUID],
        invoice_id: UUID,
    ) -> dict[str, object] | None:
        row = (
            await session.execute(
                select(Invoice, Customer, ServiceLocation)
                .join(
                    Customer,
                    and_(
                        Customer.company_id == Invoice.company_id,
                        Customer.id == Invoice.customer_id,
                    ),
                )
                .join(
                    ServiceLocation,
                    ServiceLocation.id == Invoice.service_location_id,
                )
                .where(
                    Invoice.company_id == company_id,
                    Invoice.branch_id.in_(branches),
                    Invoice.id == invoice_id,
                )
            )
        ).one_or_none()
        if row is None:
            return None
        invoice, customer, location = row
        lines = tuple(
            (
                await session.scalars(
                    select(InvoiceLine)
                    .where(
                        InvoiceLine.company_id == company_id,
                        InvoiceLine.invoice_id == invoice_id,
                    )
                    .order_by(InvoiceLine.position)
                )
            ).all()
        )
        document_lines = tuple(
            {
                "position": line.position,
                "line_type": line.line_type,
                "pricing_method": line.pricing_method,
                "title": line.title,
                "description": line.description,
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "line_total": line.line_total,
                "tax_amount": line.tax_amount or Decimal("0.00"),
            }
            for line in lines
        )
        canonical = {
            "invoice_id": invoice.id,
            "version": invoice.version,
            "number": invoice.invoice_number,
            "customer_id": invoice.customer_id,
            "location_id": invoice.service_location_id,
            "status": invoice.status,
            "currency": invoice.currency,
            "issue_date": invoice.issue_date,
            "due_date": invoice.due_date,
            "terms": invoice.terms,
            "workflow_type": invoice.workflow_type,
            "billing_type": invoice.billing_type,
            "subtotal": invoice.subtotal_amount,
            "discount": invoice.discount_amount,
            "tax": invoice.tax_amount,
            "total": invoice.total_amount,
            "open": invoice.open_amount,
            "lines": document_lines,
        }
        return {
            "document_type": "invoice",
            "document_number": invoice.invoice_number,
            "document_digest": _digest(canonical),
            "generated_at": datetime.now(timezone.utc),
            "customer_name": customer.display_name,
            "service_location": location.nickname
            or f"{location.address}, {location.city}, {location.state} {location.postal_code}",
            "status": invoice.status,
            "currency": invoice.currency,
            "issue_date": invoice.issue_date,
            "due_date": invoice.due_date,
            "terms": invoice.terms,
            "workflow_type": invoice.workflow_type,
            "billing_type": invoice.billing_type,
            "subtotal_amount": invoice.subtotal_amount,
            "discount_amount": invoice.discount_amount,
            "tax_amount": invoice.tax_amount,
            "total_amount": invoice.total_amount,
            "open_amount": invoice.open_amount,
            "lines": document_lines,
            "evidence_notice": (
                "Customer-facing rendering of immutable invoice evidence. "
                "Delivery, settlement, and accounting posting are not asserted."
            ),
        }

    async def posting_preview(
        self,
        session: AsyncSession,
        company_id: UUID,
        branches: frozenset[UUID],
        invoice_id: UUID,
    ) -> dict[str, object] | None:
        invoice = await session.scalar(
            select(Invoice).where(
                Invoice.company_id == company_id,
                Invoice.branch_id.in_(branches),
                Invoice.id == invoice_id,
            )
        )
        if invoice is None:
            return None
        rows = (
            await session.execute(
                select(
                    ARLedgerEntry.entry_type,
                    func.coalesce(func.sum(ARLedgerEntry.amount), 0),
                )
                .where(
                    ARLedgerEntry.company_id == company_id,
                    ARLedgerEntry.invoice_id == invoice_id,
                )
                .group_by(ARLedgerEntry.entry_type)
            )
        ).all()
        totals = {kind: Decimal(amount) for kind, amount in rows}
        lines: list[dict[str, object]] = []
        if invoice.status != "draft":
            lines.extend(
                (
                    {
                        "account_role": "accounts_receivable_control",
                        "debit": invoice.total_amount,
                        "credit": Decimal("0.00"),
                        "source": "invoice_obligation",
                    },
                    {
                        "account_role": "sales_revenue_unmapped",
                        "debit": Decimal("0.00"),
                        "credit": invoice.subtotal_amount - invoice.discount_amount,
                        "source": "invoice_lines",
                    },
                )
            )
            if invoice.tax_amount:
                lines.append(
                    {
                        "account_role": "sales_tax_payable_unmapped",
                        "debit": Decimal("0.00"),
                        "credit": invoice.tax_amount,
                        "source": "invoice_tax_evidence",
                    }
                )
        reductions = -sum(
            (
                totals.get(kind, Decimal("0.00"))
                for kind in ("credit_memo", "write_off", "payment_application")
            ),
            Decimal("0.00"),
        ) + sum(
            (
                totals.get(kind, Decimal("0.00"))
                for kind in ("application_reversal", "write_off_reversal")
            ),
            Decimal("0.00"),
        )
        if reductions > 0:
            lines.extend(
                (
                    {
                        "account_role": "payment_or_adjustment_clearing_unmapped",
                        "debit": reductions,
                        "credit": Decimal("0.00"),
                        "source": "ar_reductions",
                    },
                    {
                        "account_role": "accounts_receivable_control",
                        "debit": Decimal("0.00"),
                        "credit": reductions,
                        "source": "ar_reductions",
                    },
                )
            )
        debit = sum(
            (type_cast(Decimal, line["debit"]) for line in lines), Decimal("0.00")
        )
        credit = sum(
            (type_cast(Decimal, line["credit"]) for line in lines), Decimal("0.00")
        )
        exceptions = [
            "Account mappings require Finance approval before posting.",
            "Payment clearing does not assert bank settlement.",
        ]
        if invoice.status == "draft":
            exceptions.append("Draft Invoice has no posting authority.")
        return {
            "invoice_id": invoice.id,
            "currency": invoice.currency,
            "preview_only": True,
            "balanced": debit == credit,
            "debit_total": debit,
            "credit_total": credit,
            "lines": tuple(lines),
            "reconciliation_exceptions": tuple(exceptions),
        }

    async def customer_balance(
        self,
        session: AsyncSession,
        company_id: UUID,
        branches: frozenset[UUID],
        customer_id: UUID,
        *,
        as_of: date,
    ) -> dict[str, object] | None:
        customer = await session.scalar(
            select(Customer).where(
                Customer.company_id == company_id, Customer.id == customer_id
            )
        )
        if customer is None:
            return None
        invoices = tuple(
            (
                await session.scalars(
                    select(Invoice).where(
                        Invoice.company_id == company_id,
                        Invoice.customer_id == customer_id,
                        Invoice.branch_id.in_(branches),
                    )
                )
            ).all()
        )
        currencies = {item.currency for item in invoices}
        if len(currencies) > 1:
            raise InvoiceValidation(
                "Customer balance requires a single currency scope."
            )
        invoice_ids = tuple(item.id for item in invoices)
        totals: dict[str, Decimal] = {}
        if invoice_ids:
            ledger = (
                await session.execute(
                    select(
                        ARLedgerEntry.entry_type,
                        func.coalesce(func.sum(ARLedgerEntry.amount), 0),
                    )
                    .where(
                        ARLedgerEntry.company_id == company_id,
                        ARLedgerEntry.invoice_id.in_(invoice_ids),
                    )
                    .group_by(ARLedgerEntry.entry_type)
                )
            ).all()
            totals = {kind: Decimal(amount) for kind, amount in ledger}
        receipts = (
            await session.execute(
                select(
                    func.coalesce(func.sum(PaymentReceipt.available_amount), 0),
                    func.coalesce(func.sum(PaymentReceipt.disputed_amount), 0),
                ).where(
                    PaymentReceipt.company_id == company_id,
                    PaymentReceipt.customer_id == customer_id,
                    PaymentReceipt.branch_id.in_(branches),
                )
            )
        ).one()
        result: dict[str, object] = {
            "customer_id": customer.id,
            "customer_number": customer.customer_number,
            "customer_display_name": customer.display_name,
            "currency": next(iter(currencies), "USD"),
            "invoice_total": sum((item.total_amount for item in invoices), Decimal(0)),
            "open_balance": sum((item.open_amount for item in invoices), Decimal(0)),
            "credit_total": -totals.get("credit_memo", Decimal(0)),
            "write_off_total": -totals.get("write_off", Decimal(0)),
            "applied_payment_total": -totals.get("payment_application", Decimal(0))
            + totals.get("application_reversal", Decimal(0)),
            "unapplied_receipt_total": Decimal(receipts[0]),
            "disputed_receipt_total": Decimal(receipts[1]),
            "native_invoice_count": len(invoices),
            "legacy_evidence_incomplete": any(
                item.legacy_evidence_missing for item in invoices
            ),
            "as_of": as_of,
        }
        native_values = {
            key: result[key]
            for key in (
                "currency",
                "invoice_total",
                "open_balance",
                "applied_payment_total",
                "unapplied_receipt_total",
                "disputed_receipt_total",
                "native_invoice_count",
            )
        }
        has_native_financial_evidence = bool(invoices) or any(
            Decimal(value) != 0 for value in receipts
        )
        classifications = [
            native_evidence(
                company_id=str(company_id),
                customer_id=str(customer.id),
                as_of=as_of,
                acquired_at=max(
                    (item.updated_at for item in invoices), default=customer.updated_at
                ),
                values=native_values,
                partial=bool(result["legacy_evidence_incomplete"]),
                conflicting=any(
                    item.accounting_status == "reconciliation_required"
                    for item in invoices
                )
                or Decimal(receipts[1]) > 0,
            )
            if has_native_financial_evidence
            else unavailable_source_evidence(
                company_id=str(company_id),
                customer_id=str(customer.id),
                source_system="acp_native",
            )
        ]
        source_rows = (
            await session.execute(
                select(CustomerSourceIdentity, CustomerMigrationRun)
                .join(
                    CustomerMigrationRun,
                    CustomerMigrationRun.id == CustomerSourceIdentity.first_run_id,
                )
                .where(
                    CustomerSourceIdentity.company_id == company_id,
                    CustomerSourceIdentity.customer_id == customer_id,
                    CustomerSourceIdentity.branch_id.in_(branches),
                    CustomerMigrationRun.company_id == company_id,
                )
                .order_by(
                    CustomerSourceIdentity.source_system,
                    CustomerSourceIdentity.created_at,
                )
            )
        ).all()
        if source_rows:
            classifications.extend(
                historical_source_evidence(
                    company_id=str(company_id),
                    customer_id=str(customer.id),
                    source_system=identity.source_system,
                    source_record_identity=identity.source_customer_id,
                    acquired_at=run.completed_at or run.started_at,
                    evidence_digest=run.source_sha256,
                    complete=run.status == "completed" and run.unresolved_count == 0,
                )
                for identity, run in source_rows
            )
        else:
            classifications.append(
                unavailable_source_evidence(
                    company_id=str(company_id), customer_id=str(customer.id)
                )
            )
        result["evidence_classifications"] = tuple(
            item.as_dict() for item in classifications
        )
        return result

    async def _reduction(self, session, spec, kind, event):
        async with session.begin():
            invoice = await self._required(session, spec, lock=True)
            if await self._mutation_replay(session, invoice, spec, kind):
                return invoice
            self._version(invoice, spec.expected_version)
            amount = spec.amount.quantize(CENT)
            if (
                invoice.status not in {"issued", "partially_paid", "adjusted"}
                or amount <= 0
                or amount > invoice.open_amount
                or not spec.reason_code.strip()
            ):
                raise InvoiceConflict("Adjustment exceeds the open Invoice balance.")
            invoice.open_amount -= amount
            invoice.status = "paid" if invoice.open_amount == 0 else "adjusted"
            self._advance(invoice, spec.actor_user_id)
            self._ar(session, invoice, kind, -amount, spec)
            self._event(session, invoice, event, spec.actor_user_id)
            return invoice

    @staticmethod
    async def _next_number(session, company_id):
        value = await session.scalar(
            insert(InvoiceNumberSequence)
            .values(company_id=company_id, last_value=1)
            .on_conflict_do_update(
                index_elements=[InvoiceNumberSequence.company_id],
                set_={
                    "last_value": InvoiceNumberSequence.last_value + 1,
                    "updated_at": func.now(),
                },
            )
            .returning(InvoiceNumberSequence.last_value)
        )
        return f"INV-{value:06d}"

    @staticmethod
    async def _required(session, spec, lock=False):
        stmt = select(Invoice).where(
            Invoice.company_id == spec.company_id,
            Invoice.branch_id == spec.branch_id,
            Invoice.id == spec.invoice_id,
        )
        invoice = await session.scalar(stmt.with_for_update() if lock else stmt)
        if invoice is None:
            raise InvoiceNotFound("Invoice was not found.")
        return invoice

    async def _replay(self, session, company_id, key, operation, request_digest):
        existing = await session.scalar(
            select(InvoiceIdempotency).where(
                InvoiceIdempotency.company_id == company_id,
                InvoiceIdempotency.idempotency_key == key,
            )
        )
        if existing is None:
            return None
        if existing.operation != operation or existing.request_digest != request_digest:
            raise InvoiceConflict("Idempotency key conflicts with prior evidence.")
        return await session.scalar(
            select(Invoice).where(
                Invoice.company_id == company_id, Invoice.id == existing.invoice_id
            )
        )

    async def _mutation_replay(self, session, invoice, spec, operation):
        request = _digest(
            {
                "operation": operation,
                **{
                    k: v
                    for k, v in asdict(spec).items()
                    if k not in {"expected_version", "actor_user_id", "occurred_at"}
                },
            }
        )
        replay = await self._replay(
            session, spec.company_id, spec.idempotency_key, operation, request
        )
        if replay:
            return True
        await self._assert_invoice_operation_allowed(session, invoice)
        self._idempotency(session, invoice, spec.idempotency_key, operation, request)
        return False

    @staticmethod
    async def _assert_invoice_operation_allowed(session, invoice) -> None:
        hold = await active_operational_hold(
            session,
            company_id=invoice.company_id,
            families=("invoice", "accounts_receivable_control"),
            native_identities=(str(invoice.id), invoice.invoice_number),
        )
        if hold is not None:
            raise InvoiceConflict(
                "Invoice mutation is held by an active governed accounting exception."
            )

    @staticmethod
    def _idempotency(session, invoice, key, operation, request):
        session.add(
            InvoiceIdempotency(
                company_id=invoice.company_id,
                idempotency_key=key,
                operation=operation,
                request_digest=request,
                invoice_id=invoice.id,
            )
        )

    @staticmethod
    def _version(invoice, expected):
        if invoice.version != expected:
            raise InvoiceConflict("Invoice version is stale.")

    @staticmethod
    def _advance(invoice, actor):
        invoice.version += 1
        invoice.updated_by_user_id = actor
        invoice.updated_at = datetime.now(timezone.utc)

    @staticmethod
    def _ar(session, invoice, kind, amount, spec, source_id=None):
        session.add(
            ARLedgerEntry(
                company_id=invoice.company_id,
                branch_id=invoice.branch_id,
                customer_id=invoice.customer_id,
                invoice_id=invoice.id,
                entry_type=kind,
                amount=amount,
                currency=invoice.currency,
                source_id=source_id or invoice.id,
                source_version=invoice.version,
                reason_code=getattr(spec, "reason_code", None),
                idempotency_key=spec.idempotency_key,
                actor_user_id=spec.actor_user_id,
                occurred_at=spec.occurred_at,
            )
        )

    @staticmethod
    def _event(session, invoice, event, actor, *, extra_payload=None):
        payload = {
            "schema_version": 1,
            "invoice_id": str(invoice.id),
            "customer_id": str(invoice.customer_id),
            "currency": invoice.currency,
            "subtotal": str(invoice.subtotal_amount),
            "discount": str(invoice.discount_amount),
            "tax": str(invoice.tax_amount),
            "total": str(invoice.total_amount),
            "open_amount": str(invoice.open_amount),
            "source_version": invoice.version,
            "calculation_digest": invoice.calculation_digest,
        }
        if extra_payload:
            payload.update(extra_payload)
        BusinessEventService.stage(
            session,
            BusinessEventCreate(
                event_type=event,
                entity_type="invoice",
                entity_id=invoice.id,
                company_id=invoice.company_id,
                branch_id=invoice.branch_id,
                user_id=actor,
                payload=payload,
            ),
        )


invoice_service = InvoiceService()
