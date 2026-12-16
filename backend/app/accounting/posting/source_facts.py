"""Source-linked PostingFacts for governed revenue-cycle accounting."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.errors import (
    AccountingConflict,
    AccountingNotFound,
    AccountingValidation,
)
from app.accounting.models import (
    AccountingSourcePostingReceipt,
    ControlAccountAssignment,
)
from app.accounting.posting.contracts import PostingFact, PostingOutcome, PostingReceipt
from app.accounts_payable.models import (
    APAccountMapping,
    BillLine,
    BillRevision,
    CreditApplication,
    Disbursement,
    DisbursementApplication,
    VendorBill,
    VendorCredit,
)
from app.events.models import BusinessEvent
from app.events.types import EventType
from app.inventory.models import (
    InventoryReservation,
    MaterialIssue,
    ReservationAllocation,
    StockMovement,
)
from app.invoicing.models import Invoice, ManualPaymentReceipt
from app.jobs.models import Job
from app.payroll.commission_models import CommissionEarningAuthority
from app.payroll.models import EmployeeCompensationAuthorityVersion
from app.platform.employees.models import Employee
from app.timekeeping.models import JobWorkedIntervalRevision, PayPeriod

INVOICE_SOURCE_TYPE = "invoice"
MANUAL_PAYMENT_SOURCE_TYPE = "invoice_manual_payment"
INVOICE_COMPONENT_AR = "accounts_receivable_control"
INVOICE_COMPONENT_REVENUE = "sales_revenue"
INVOICE_COMPONENT_TAX = "sales_tax_payable"
ACCOUNTS_PAYABLE_BILL_SOURCE_TYPE = "accounts_payable_bill"
ACCOUNTS_PAYABLE_BILL_EVENT_TYPE = "accounts_payable.bill_approved"
ACCOUNTS_PAYABLE_CONTROL_COMPONENT = "accounts_payable_control"
ACCOUNTS_PAYABLE_CREDIT_APPLICATION_SOURCE_TYPE = (
    "accounts_payable_credit_application"
)
ACCOUNTS_PAYABLE_CREDIT_APPLICATION_EVENT_TYPE = (
    "accounts_payable.vendor_credit_applied"
)
ACCOUNTS_PAYABLE_DISBURSEMENT_APPLICATION_SOURCE_TYPE = (
    "accounts_payable_disbursement_application"
)
ACCOUNTS_PAYABLE_DISBURSEMENT_APPLICATION_EVENT_TYPE = (
    "accounts_payable.disbursement_applied"
)
ACCOUNTS_PAYABLE_CASH_COMPONENT = "bank_cash_control"
PAYMENT_COMPONENT_CLEARING = "payment_clearing"
INVENTORY_MATERIAL_ISSUE_SOURCE_TYPE = "inventory_material_issue"
INVENTORY_COMPONENT_ASSET = "inventory_asset"
INVENTORY_COMPONENT_COGS = "inventory_cogs"
COMMISSION_SOURCE_TYPE = "payroll_commission_earning_authority"
COMMISSION_EVENT_TYPE = "payroll.commission_earning_approved"
COMMISSION_ENTITY_TYPE = "payroll_commission_earning_authority"
JOB_LABOR_SOURCE_TYPE = "timekeeping_job_labor"
JOB_LABOR_EVENT_TYPE = "timekeeping.job_work_clock_recorded"
JOB_LABOR_COMPONENT_EXPENSE = "direct_labor_expense"
JOB_LABOR_COMPONENT_LIABILITY = "payroll_liability"
COMMISSION_COMPONENT = "commission"
COMMISSION_COMPONENT_LIABILITY = "payroll_liability"
# Descriptive aliases keep the source contract easy to consume without
# duplicating the canonical wire values.
COMMISSION_EARNING_SOURCE_TYPE = COMMISSION_SOURCE_TYPE
COMMISSION_EARNING_APPROVED_EVENT = COMMISSION_EVENT_TYPE
FACT_SCHEMA_VERSION = "1.0"
ACCOUNT_BOUND_FACT_SCHEMA_VERSION = "1.1"


def _decimal(value: Any, field: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise AccountingValidation(
            f"Source evidence field {field} is not money"
        ) from error
    if not parsed.is_finite():
        raise AccountingValidation(f"Source evidence field {field} is not finite")
    return parsed.quantize(Decimal("0.01"))


def _digest(value: Any, field: str) -> str:
    digest = str(value or "")
    if len(digest) != 64 or any(
        character not in "0123456789abcdef" for character in digest
    ):
        raise AccountingValidation(
            f"Source evidence field {field} has an invalid digest"
        )
    return digest


def _require_payload_match(payload: dict[str, Any], field: str, expected: Any) -> None:
    if str(payload.get(field)) != str(expected):
        raise AccountingConflict(
            f"Source event {field} does not match the source record"
        )


def _inventory_evidence_digest(
    *,
    issue: MaterialIssue,
    reservation: InventoryReservation,
    allocation: ReservationAllocation,
    movement: StockMovement,
    job: Job,
    event: BusinessEvent,
) -> str:
    """Digest the complete validated inventory-to-job evidence chain.

    Inventory issues do not carry a caller-supplied evidence digest.  The digest
    is therefore derived only after all authoritative records have been checked,
    so a posting cannot be based on a caller-provided amount or an unbound
    inventory movement.
    """
    evidence = {
        "allocation_id": str(allocation.id),
        "allocation_quantity": str(allocation.quantity),
        "branch_id": str(issue.branch_id),
        "company_id": str(issue.company_id),
        "event_id": str(event.id),
        "event_type": event.event_type,
        "issue_id": str(issue.id),
        "issue_quantity": str(issue.quantity),
        "item_id": str(issue.item_id),
        "job_id": str(job.id),
        "location_id": str(issue.location_id),
        "movement_id": str(movement.id),
        "movement_quantity": str(movement.quantity),
        "stocking_unit": issue.stocking_unit,
        "unit_cost": str(movement.unit_cost),
        "currency": movement.currency,
        "valuation_method": movement.valuation_method,
        "reservation_id": str(reservation.id),
    }
    return sha256(
        json.dumps(evidence, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


def invoice_issued_fact(*, invoice: Invoice, event: BusinessEvent) -> PostingFact:
    """Derive an invoice fact exclusively from an issued invoice and its event."""
    if event.event_type != EventType.INVOICE_ISSUED.value:
        raise AccountingValidation("Invoice source event is not invoice.issued")
    if (
        event.company_id != invoice.company_id
        or event.branch_id != invoice.branch_id
        or event.entity_type != "invoice"
        or event.entity_id != invoice.id
    ):
        raise AccountingConflict("Invoice source event is not bound to the invoice")

    payload = event.payload
    _require_payload_match(payload, "invoice_id", invoice.id)
    _require_payload_match(payload, "customer_id", invoice.customer_id)
    _require_payload_match(payload, "currency", invoice.currency)
    _require_payload_match(payload, "subtotal", invoice.subtotal_amount)
    _require_payload_match(payload, "discount", invoice.discount_amount)
    _require_payload_match(payload, "tax", invoice.tax_amount)
    _require_payload_match(payload, "total", invoice.total_amount)
    evidence_digest = _digest(payload.get("calculation_digest"), "calculation_digest")
    if evidence_digest != invoice.calculation_digest:
        raise AccountingConflict(
            "Invoice calculation evidence does not match the invoice"
        )
    if invoice.status in {"draft", "voided", "cancelled"}:
        raise AccountingValidation(
            "Only a non-voided issued invoice can produce a posting fact"
        )

    net_revenue = _decimal(invoice.subtotal_amount, "subtotal") - _decimal(
        invoice.discount_amount, "discount"
    )
    tax = _decimal(invoice.tax_amount, "tax")
    total = _decimal(invoice.total_amount, "total")
    if net_revenue <= 0 or total <= 0 or tax < 0 or net_revenue + tax != total:
        raise AccountingConflict("Invoice amounts do not form a balanced source fact")

    components: dict[str, Decimal] = {
        INVOICE_COMPONENT_AR: total,
        INVOICE_COMPONENT_REVENUE: net_revenue,
    }
    if tax > 0:
        components[INVOICE_COMPONENT_TAX] = tax
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=invoice.company_id,
        branch_id=invoice.branch_id,
        source_event_id=event.id,
        source_type=INVOICE_SOURCE_TYPE,
        source_id=invoice.id,
        event_type=event.event_type,
        effective_date=invoice.issue_date,
        occurred_at=event.occurred_at,
        currency=invoice.currency,
        components=components,
        evidence_digest=evidence_digest,
    )


def manual_payment_fact(
    *, invoice: Invoice, payment: ManualPaymentReceipt, event: BusinessEvent
) -> PostingFact:
    """Derive payment evidence from the receipt and its explicit business event link."""
    if event.event_type != EventType.INVOICE_MANUAL_PAYMENT_RECORDED.value:
        raise AccountingValidation(
            "Payment source event is not invoice.manual_payment_recorded"
        )
    if (
        payment.company_id != invoice.company_id
        or payment.branch_id != invoice.branch_id
        or payment.invoice_id != invoice.id
        or event.company_id != payment.company_id
        or event.branch_id != payment.branch_id
        or event.entity_type != "invoice"
        or event.entity_id != invoice.id
    ):
        raise AccountingConflict("Manual payment evidence is not bound to the invoice")
    if payment.accounting_state != "not_posted":
        raise AccountingConflict(
            "Manual payment is not available for first-time posting"
        )

    payload = event.payload
    _require_payload_match(payload, "invoice_id", invoice.id)
    _require_payload_match(payload, "manual_payment_receipt_id", payment.id)
    _require_payload_match(payload, "manual_payment_amount", payment.amount)
    _require_payload_match(payload, "manual_payment_method", payment.payment_method)
    _require_payload_match(payload, "currency", payment.currency)
    evidence_digest = _digest(
        payload.get("manual_payment_evidence_digest"),
        "manual_payment_evidence_digest",
    )
    if evidence_digest != payment.evidence_digest:
        raise AccountingConflict(
            "Manual payment evidence digest does not match the receipt"
        )
    amount = _decimal(payment.amount, "manual_payment_amount")
    if amount <= 0:
        raise AccountingValidation("Manual payment amount must be positive")
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=payment.company_id,
        branch_id=payment.branch_id,
        source_event_id=event.id,
        source_type=MANUAL_PAYMENT_SOURCE_TYPE,
        source_id=payment.id,
        event_type=event.event_type,
        effective_date=payment.occurred_at.date(),
        occurred_at=event.occurred_at,
        currency=payment.currency,
        components={
            PAYMENT_COMPONENT_CLEARING: amount,
            INVOICE_COMPONENT_AR: amount,
        },
        evidence_digest=evidence_digest,
    )


def accounts_payable_bill_fact(
    *,
    bill: VendorBill,
    revision: BillRevision,
    lines: tuple[BillLine, ...],
    mappings: tuple[APAccountMapping, ...],
    control: ControlAccountAssignment,
    event: BusinessEvent,
) -> PostingFact:
    """Derive an approved bill fact from frozen AP and Accounting authorities."""
    if event.event_type != ACCOUNTS_PAYABLE_BILL_EVENT_TYPE:
        raise AccountingValidation(
            "Accounts Payable source event is not accounts_payable.bill_approved"
        )
    if (
        event.company_id != bill.company_id
        or event.entity_type != "accounts_payable"
        or event.entity_id != bill.id
        or bill.approval_event_id != event.id
        or event.user_id != bill.approved_by_user_id
        or event.branch_id not in {None, bill.branch_id}
    ):
        raise AccountingConflict("Accounts Payable event is not bound to the bill")
    if (
        bill.status not in {"approved", "posted", "partially_paid", "paid", "credited"}
        or bill.accounting_status not in {"pending", "posted"}
        or bill.approved_by_user_id is None
        or bill.prepared_by_user_id == bill.approved_by_user_id
    ):
        raise AccountingValidation("Only an independently approved bill can post")
    _require_payload_match(event.payload, "bill_id", bill.id)
    _require_payload_match(event.payload, "amount", bill.total_amount)
    _require_payload_match(event.payload, "currency", bill.currency)
    if (
        revision.company_id != bill.company_id
        or revision.bill_id != bill.id
        or revision.revision != bill.current_revision
        or revision.frozen_at is None
    ):
        raise AccountingConflict("Bill revision is not the frozen approved revision")
    evidence_digest = _digest(revision.canonical_digest, "revision.canonical_digest")
    _digest(bill.source_digest, "bill.source_digest")
    if not lines:
        raise AccountingValidation("Approved bill has no frozen lines")

    mapping_by_id = {mapping.id: mapping for mapping in mappings}
    if len(mapping_by_id) != len(mappings):
        raise AccountingConflict("Bill account mapping evidence is duplicated")
    components: dict[str, Decimal] = {}
    account_bindings: dict[str, UUID] = {}
    total = Decimal("0.00")
    for line in lines:
        mapping = mapping_by_id.get(line.mapping_id)
        if (
            line.company_id != bill.company_id
            or line.revision_id != revision.id
            or line.branch_id != bill.branch_id
            or mapping is None
            or mapping.company_id != bill.company_id
            or mapping.effective_from > bill.bill_date
            or (
                mapping.effective_to is not None
                and mapping.effective_to <= bill.bill_date
            )
        ):
            raise AccountingConflict(
                "Bill line is not bound to an effective company account mapping"
            )
        amount = _decimal(line.net_amount, "line.net_amount") + _decimal(
            line.tax_amount, "line.tax_amount"
        )
        if amount <= 0:
            raise AccountingValidation("Bill line posting amount must be positive")
        component = f"ap_mapping:{mapping.id}"
        components[component] = components.get(component, Decimal("0.00")) + amount
        account_bindings[component] = mapping.account_id
        total += amount
    if total != _decimal(bill.total_amount, "bill.total_amount"):
        raise AccountingConflict("Bill lines do not reconcile to the approved total")
    if set(mapping_by_id) != {line.mapping_id for line in lines}:
        raise AccountingConflict("Unreferenced account mapping evidence was supplied")
    if (
        control.company_id != bill.company_id
        or control.control_role != "accounts_payable"
        or control.qualifier != ""
        or control.effective_from > bill.bill_date
        or (control.effective_to is not None and control.effective_to <= bill.bill_date)
    ):
        raise AccountingConflict("Bill lacks the effective primary AP control account")
    components[ACCOUNTS_PAYABLE_CONTROL_COMPONENT] = total
    account_bindings[ACCOUNTS_PAYABLE_CONTROL_COMPONENT] = control.account_id
    return PostingFact(
        schema_version=ACCOUNT_BOUND_FACT_SCHEMA_VERSION,
        company_id=bill.company_id,
        branch_id=bill.branch_id,
        source_event_id=event.id,
        source_type=ACCOUNTS_PAYABLE_BILL_SOURCE_TYPE,
        source_id=bill.id,
        event_type=event.event_type,
        effective_date=bill.bill_date,
        occurred_at=event.occurred_at,
        currency=bill.currency,
        components=components,
        evidence_digest=evidence_digest,
        account_bindings=account_bindings,
    )


def accounts_payable_credit_application_fact(
    *,
    application: CreditApplication,
    credit: VendorCredit,
    bill: VendorBill,
    mapping: APAccountMapping,
    control: ControlAccountAssignment,
    event: BusinessEvent,
) -> PostingFact:
    if event.event_type != ACCOUNTS_PAYABLE_CREDIT_APPLICATION_EVENT_TYPE:
        raise AccountingValidation(
            "AP credit source event is not accounts_payable.vendor_credit_applied"
        )
    if (
        application.company_id != bill.company_id
        or application.credit_id != credit.id
        or application.bill_id != bill.id
        or application.status != "applied"
        or application.application_event_id != event.id
        or event.company_id != application.company_id
        or event.entity_type != "accounts_payable"
        or event.entity_id != application.id
        or event.user_id != application.actor_user_id
        or event.branch_id not in {None, bill.branch_id}
        or credit.company_id != bill.company_id
        or credit.vendor_id != bill.vendor_id
        or credit.currency != bill.currency
        or bill.accounting_status != "posted"
    ):
        raise AccountingConflict("AP credit application evidence is not source-bound")
    _require_payload_match(event.payload, "credit_id", credit.id)
    _require_payload_match(event.payload, "bill_id", bill.id)
    _require_payload_match(event.payload, "amount", application.amount)
    amount = _decimal(application.amount, "credit_application.amount")
    if amount <= 0 or amount > _decimal(credit.amount, "credit.amount"):
        raise AccountingValidation("AP credit application amount is invalid")
    if (
        mapping.id != credit.mapping_id
        or mapping.company_id != bill.company_id
        or mapping.effective_from > credit.credit_date
        or (
            mapping.effective_to is not None
            and mapping.effective_to <= credit.credit_date
        )
        or control.company_id != bill.company_id
        or control.control_role != "accounts_payable"
        or control.qualifier != ""
        or control.effective_from > credit.credit_date
        or (
            control.effective_to is not None
            and control.effective_to <= credit.credit_date
        )
    ):
        raise AccountingConflict("AP credit application account authority is invalid")
    evidence_digest = sha256(
        json.dumps(
            {
                "application_id": str(application.id),
                "bill_id": str(bill.id),
                "credit_id": str(credit.id),
                "credit_source_digest": _digest(
                    credit.source_digest, "credit.source_digest"
                ),
                "event_id": str(event.id),
                "amount": format(amount, ".2f"),
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
    ).hexdigest()
    mapping_component = f"ap_mapping:{mapping.id}"
    return PostingFact(
        schema_version=ACCOUNT_BOUND_FACT_SCHEMA_VERSION,
        company_id=bill.company_id,
        branch_id=bill.branch_id,
        source_event_id=event.id,
        source_type=ACCOUNTS_PAYABLE_CREDIT_APPLICATION_SOURCE_TYPE,
        source_id=application.id,
        event_type=event.event_type,
        effective_date=credit.credit_date,
        occurred_at=event.occurred_at,
        currency=credit.currency,
        components={
            ACCOUNTS_PAYABLE_CONTROL_COMPONENT: amount,
            mapping_component: amount,
        },
        evidence_digest=evidence_digest,
        account_bindings={
            ACCOUNTS_PAYABLE_CONTROL_COMPONENT: control.account_id,
            mapping_component: mapping.account_id,
        },
    )


def accounts_payable_disbursement_application_fact(
    *,
    application: DisbursementApplication,
    disbursement: Disbursement,
    bill: VendorBill,
    payable_control: ControlAccountAssignment,
    cash_control: ControlAccountAssignment,
    event: BusinessEvent,
) -> PostingFact:
    if event.event_type != ACCOUNTS_PAYABLE_DISBURSEMENT_APPLICATION_EVENT_TYPE:
        raise AccountingValidation(
            "AP disbursement source event is not accounts_payable.disbursement_applied"
        )
    if (
        application.company_id != bill.company_id
        or application.disbursement_id != disbursement.id
        or application.bill_id != bill.id
        or application.status != "applied"
        or application.application_event_id != event.id
        or event.company_id != application.company_id
        or event.entity_type != "accounts_payable"
        or event.entity_id != application.id
        or event.user_id != application.actor_user_id
        or event.branch_id not in {None, bill.branch_id}
        or disbursement.company_id != bill.company_id
        or disbursement.branch_id != bill.branch_id
        or disbursement.vendor_id != bill.vendor_id
        or disbursement.currency != bill.currency
        or disbursement.status != "recorded"
        or bill.accounting_status != "posted"
    ):
        raise AccountingConflict(
            "AP disbursement application evidence is not source-bound"
        )
    _require_payload_match(event.payload, "application_id", application.id)
    _require_payload_match(event.payload, "disbursement_id", disbursement.id)
    _require_payload_match(event.payload, "bill_id", bill.id)
    _require_payload_match(event.payload, "amount", application.amount)
    _require_payload_match(event.payload, "currency", disbursement.currency)
    evidence_digest = _digest(
        event.payload.get("evidence_digest"), "disbursement.evidence_digest"
    )
    if evidence_digest != disbursement.evidence_digest:
        raise AccountingConflict("Disbursement evidence digest is contradictory")
    amount = _decimal(application.amount, "disbursement_application.amount")
    if amount <= 0 or amount > _decimal(disbursement.amount, "disbursement.amount"):
        raise AccountingValidation("AP disbursement application amount is invalid")
    for control, role in (
        (payable_control, "accounts_payable"),
        (cash_control, "bank_cash"),
    ):
        if (
            control.company_id != bill.company_id
            or control.control_role != role
            or control.qualifier != ""
            or control.effective_from > disbursement.effective_date
            or (
                control.effective_to is not None
                and control.effective_to <= disbursement.effective_date
            )
        ):
            raise AccountingConflict(
                "AP disbursement application control account is invalid"
            )
    return PostingFact(
        schema_version=ACCOUNT_BOUND_FACT_SCHEMA_VERSION,
        company_id=bill.company_id,
        branch_id=bill.branch_id,
        source_event_id=event.id,
        source_type=ACCOUNTS_PAYABLE_DISBURSEMENT_APPLICATION_SOURCE_TYPE,
        source_id=application.id,
        event_type=event.event_type,
        effective_date=disbursement.effective_date,
        occurred_at=event.occurred_at,
        currency=disbursement.currency,
        components={
            ACCOUNTS_PAYABLE_CONTROL_COMPONENT: amount,
            ACCOUNTS_PAYABLE_CASH_COMPONENT: amount,
        },
        evidence_digest=evidence_digest,
        account_bindings={
            ACCOUNTS_PAYABLE_CONTROL_COMPONENT: payable_control.account_id,
            ACCOUNTS_PAYABLE_CASH_COMPONENT: cash_control.account_id,
        },
    )


def material_issue_fact(
    *,
    issue: MaterialIssue,
    reservation: InventoryReservation,
    allocation: ReservationAllocation,
    movement: StockMovement,
    job: Job,
    event: BusinessEvent,
) -> PostingFact:
    """Derive COGS from a tenant-bound, job-bound material issue.

    The amount is calculated exclusively from the authoritative stock movement
    valuation and issued quantity.  Every related record must agree on company,
    branch, item, location, job, quantity, and source event; absent valuation is
    a hard failure and is never replaced with zero.
    """
    if event.event_type != EventType.INVENTORY_MATERIAL_ISSUED.value:
        raise AccountingValidation(
            "Inventory source event is not inventory.material_issued"
        )
    if issue.issue_type != "issue":
        raise AccountingValidation("Only an original material issue can produce COGS")
    if issue.external_reference_type != "job" or issue.external_reference_id is None:
        raise AccountingValidation("Material issue is not bound to a Job")
    if issue.quantity <= 0 or allocation.quantity <= 0 or movement.quantity <= 0:
        raise AccountingValidation("Material issue quantities must be positive")

    company_id = issue.company_id
    branch_id = issue.branch_id
    if (
        event.company_id != company_id
        or reservation.company_id != company_id
        or allocation.company_id != company_id
        or movement.company_id != company_id
        or job.company_id != company_id
    ):
        raise AccountingConflict("Inventory source evidence crosses company boundaries")
    if (
        event.branch_id != branch_id
        or reservation.branch_id != branch_id
        or allocation.branch_id != branch_id
        or movement.branch_id != branch_id
        or job.branch_id != branch_id
    ):
        raise AccountingConflict("Inventory source evidence crosses branch boundaries")
    if event.entity_type != "inventory_material_issue" or event.entity_id != issue.id:
        raise AccountingConflict("Inventory source event is not bound to the issue")
    if issue.external_reference_id != job.id:
        raise AccountingConflict("Material issue is not bound to the source Job")
    if reservation.id != issue.reservation_id:
        raise AccountingConflict("Material issue reservation does not match the issue")
    if (
        reservation.demand_type != "job"
        or reservation.demand_id != job.id
        or reservation.item_id != issue.item_id
        or reservation.location_id != issue.location_id
    ):
        raise AccountingConflict("Reservation is not bound to the source Job and item")
    if (
        allocation.id != issue.allocation_id
        or allocation.reservation_id != reservation.id
        or allocation.item_id != issue.item_id
        or allocation.location_id != issue.location_id
        or allocation.quantity != issue.quantity
    ):
        raise AccountingConflict("Material allocation is not bound to the issue")
    if reservation.issued_quantity < issue.quantity:
        raise AccountingConflict("Reservation issued quantity is below the issue")
    if (
        movement.id != issue.movement_id
        or movement.movement_type != "material_issue"
        or movement.item_id != issue.item_id
        or movement.source_location_id != issue.location_id
        or movement.destination_location_id is not None
        or movement.quantity != issue.quantity
        or movement.stocking_unit != issue.stocking_unit
        or movement.provenance_type != "material_issue"
        or movement.provenance_id != issue.id
    ):
        raise AccountingConflict("Stock movement is not bound to the material issue")

    if movement.unit_cost is None or movement.currency is None:
        raise AccountingValidation("Material issue valuation is incomplete")
    if movement.valuation_method is None or not movement.valuation_method.strip():
        raise AccountingValidation("Material issue valuation method is missing")
    if movement.currency != movement.currency.upper() or len(movement.currency) != 3:
        raise AccountingValidation("Material issue currency is invalid")
    unit_cost = _decimal(movement.unit_cost, "unit_cost")
    quantity = _decimal(issue.quantity, "quantity")
    if unit_cost <= 0:
        raise AccountingValidation("Material issue unit cost must be positive")
    amount = (unit_cost * quantity).quantize(Decimal("0.01"))
    if amount <= 0:
        raise AccountingValidation("Material issue valuation must be positive")

    payload = event.payload
    _require_payload_match(payload, "job_id", job.id)
    _require_payload_match(payload, "item_id", issue.item_id)
    _require_payload_match(payload, "location_id", issue.location_id)
    _require_payload_match(payload, "quantity", issue.quantity)
    _require_payload_match(payload, "unit", issue.stocking_unit)
    _require_payload_match(payload, "movement_id", movement.id)
    if event.occurred_at < issue.occurred_at:
        raise AccountingConflict("Inventory source event predates the material issue")

    evidence_digest = _inventory_evidence_digest(
        issue=issue,
        reservation=reservation,
        allocation=allocation,
        movement=movement,
        job=job,
        event=event,
    )
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=company_id,
        branch_id=branch_id,
        source_event_id=event.id,
        source_type=INVENTORY_MATERIAL_ISSUE_SOURCE_TYPE,
        source_id=issue.id,
        event_type=event.event_type,
        effective_date=issue.occurred_at.date(),
        occurred_at=event.occurred_at,
        currency=movement.currency,
        components={
            INVENTORY_COMPONENT_COGS: amount,
            INVENTORY_COMPONENT_ASSET: amount,
        },
        evidence_digest=evidence_digest,
    )


def commission_earning_fact(
    *,
    commission: CommissionEarningAuthority,
    job: Job,
    employee: Employee,
    pay_period: PayPeriod,
    event: BusinessEvent,
) -> PostingFact:
    """Derive a commission posting fact from approved, tenant-bound evidence.

    Commission amounts are authoritative only after the earning authority is
    approved and its approval event binds the job, employee, and pay period.
    No caller-supplied amount or missing valuation is substituted here.
    """
    if event.event_type != COMMISSION_EVENT_TYPE:
        raise AccountingValidation(
            "Commission source event is not payroll.commission_earning_approved"
        )
    if commission.status != "approved":
        raise AccountingValidation(
            "Only an approved commission earning can produce a posting fact"
        )
    company_id = commission.company_id
    branch_id = commission.branch_id
    if (
        event.company_id != company_id
        or job.company_id != company_id
        or employee.company_id != company_id
        or pay_period.company_id != company_id
    ):
        raise AccountingConflict(
            "Commission source evidence crosses company boundaries"
        )
    if (
        event.branch_id != branch_id
        or job.branch_id != branch_id
        or (
            employee.home_branch_id is not None and employee.home_branch_id != branch_id
        )
    ):
        raise AccountingConflict("Commission source evidence crosses branch boundaries")
    if event.entity_type != COMMISSION_ENTITY_TYPE or event.entity_id != commission.id:
        raise AccountingConflict("Commission source event is not bound to the earning")
    if job.id != commission.job_id:
        raise AccountingConflict("Commission earning is not bound to the source Job")
    if employee.id != commission.employee_id:
        raise AccountingConflict(
            "Commission earning is not bound to the source Employee"
        )
    if pay_period.id != commission.pay_period_id:
        raise AccountingConflict(
            "Commission earning is not bound to the source pay period"
        )
    if job.status != "completed":
        raise AccountingValidation(
            "Only a completed Job can produce a commission posting fact"
        )
    if pay_period.period_end < pay_period.period_start:
        raise AccountingValidation("Commission pay period dates are invalid")
    if (
        pay_period.processing_date < pay_period.period_end
        or pay_period.payday < pay_period.processing_date
    ):
        raise AccountingValidation("Commission pay period processing dates are invalid")

    amount = _decimal(commission.amount, "commission_amount")
    if amount <= 0:
        raise AccountingValidation("Commission amount must be positive")
    if (
        not commission.currency
        or commission.currency != commission.currency.upper()
        or len(commission.currency) != 3
    ):
        raise AccountingValidation("Commission currency is invalid")
    if not commission.policy_version.strip():
        raise AccountingValidation("Commission policy version is missing")
    evidence_digest = _digest(commission.evidence_digest, "evidence_digest")
    _digest(commission.request_digest, "request_digest")

    payload = event.payload
    _require_payload_match(payload, "commission_id", commission.id)
    _require_payload_match(payload, "job_id", job.id)
    _require_payload_match(payload, "employee_id", employee.id)
    _require_payload_match(payload, "pay_period_id", pay_period.id)
    _require_payload_match(payload, "amount", commission.amount)
    _require_payload_match(payload, "currency", commission.currency)
    _require_payload_match(payload, "policy_version", commission.policy_version)
    _require_payload_match(payload, "evidence_digest", commission.evidence_digest)
    _require_payload_match(payload, "request_digest", commission.request_digest)
    _require_payload_match(payload, "status", commission.status)

    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=company_id,
        branch_id=branch_id,
        source_event_id=event.id,
        source_type=COMMISSION_SOURCE_TYPE,
        source_id=commission.id,
        event_type=event.event_type,
        effective_date=pay_period.period_end,
        occurred_at=event.occurred_at,
        currency=commission.currency,
        components={
            COMMISSION_COMPONENT: amount,
            COMMISSION_COMPONENT_LIABILITY: amount,
        },
        evidence_digest=evidence_digest,
    )


def job_labor_fact(
    *,
    interval: JobWorkedIntervalRevision,
    job: Job,
    employee: Employee,
    compensation: Any,
    event: BusinessEvent,
) -> PostingFact:
    """Derive direct labor from an authoritative, completed job interval.

    The interval and approved hourly authority are the only valuation inputs.
    Missing or non-hourly compensation is rejected rather than treated as zero.
    """
    if event.event_type != JOB_LABOR_EVENT_TYPE:
        raise AccountingValidation("Job labor source event is not a stopped job clock")
    if (
        interval.company_id != job.company_id
        or interval.company_id != employee.company_id
        or event.company_id != interval.company_id
        or interval.branch_id != job.branch_id
        or event.branch_id != interval.branch_id
        or interval.job_id != job.id
        or interval.employee_id != employee.id
    ):
        raise AccountingConflict("Job labor evidence is not tenant- and job-bound")
    if interval.validity != "valid" or interval.confidence != "authoritative":
        raise AccountingValidation(
            "Only authoritative valid job intervals can be posted"
        )
    if interval.correction_state == "superseded":
        raise AccountingValidation("Superseded job interval cannot be posted")
    if (
        compensation.company_id != interval.company_id
        or compensation.employee_id != employee.id
    ):
        raise AccountingConflict(
            "Compensation authority is not bound to the job employee"
        )
    if compensation.lifecycle != "approved":
        raise AccountingValidation(
            "Approved compensation authority is required for job labor"
        )
    if compensation.effective_start > interval.start_at.date() or (
        compensation.effective_end is not None
        and interval.start_at.date() >= compensation.effective_end
    ):
        raise AccountingValidation(
            "No effective compensation authority covers job labor"
        )
    labor_rate_basis = "hourly_rate"
    if compensation.compensation_type == "hourly":
        hourly_rate = _decimal(compensation.hourly_rate, "hourly_rate")
    else:
        labor_component = next(
            (
                item
                for item in (compensation.recurring_components or [])
                if isinstance(item, dict)
                and item.get("kind") == "job_labor_hourly_equivalent"
            ),
            None,
        )
        if not isinstance(labor_component, dict):
            raise AccountingValidation(
                "Salaried job labor requires an evidence-bound hourly equivalent"
            )
        if not labor_component.get("evidence_digest"):
            raise AccountingValidation(
                "Salaried job labor equivalent must include evidence digest"
            )
        hourly_rate = _decimal(
            labor_component.get("hourly_rate"), "job_labor_hourly_equivalent"
        )
        labor_rate_basis = "job_labor_hourly_equivalent"
    if hourly_rate <= 0:
        raise AccountingValidation("Hourly compensation authority must be positive")
    payload = event.payload
    _require_payload_match(payload, "employee_id", employee.id)
    _require_payload_match(payload, "job_id", job.id)
    if str(payload.get("kind")) != "stop":
        raise AccountingValidation("Job labor source event must be the stop event")
    # The immutable timekeeping event is the interval lineage identity.  The
    # BusinessEvent used by the accounting seam is a separate envelope whose
    # entity_id points at that timekeeping event.
    if str(event.entity_id) not in {str(value) for value in interval.source_event_ids}:
        raise AccountingConflict(
            "Job labor source event is not in the interval lineage"
        )
    hours = (Decimal(interval.duration_seconds) / Decimal(3600)).quantize(
        Decimal("0.0001")
    )
    amount = (hours * hourly_rate).quantize(Decimal("0.01"))
    if amount <= 0:
        raise AccountingValidation("Job labor valuation must be positive")
    evidence_document = {
        "company_id": str(interval.company_id),
        "employee_id": str(interval.employee_id),
        "event_id": str(event.id),
        "hourly_rate": str(hourly_rate),
        "labor_rate_basis": labor_rate_basis,
        "labor_rate_evidence_digest": (
            next(
                (
                    str(item.get("evidence_digest"))
                    for item in (compensation.recurring_components or [])
                    if isinstance(item, dict)
                    and item.get("kind") == "job_labor_hourly_equivalent"
                ),
                None,
            )
            if labor_rate_basis == "job_labor_hourly_equivalent"
            else None
        ),
        "interval_id": str(interval.id),
        "job_id": str(interval.job_id),
        "duration_seconds": interval.duration_seconds,
        "compensation_authority_id": str(compensation.id),
    }
    evidence_digest = sha256(
        json.dumps(evidence_document, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    return PostingFact(
        schema_version=FACT_SCHEMA_VERSION,
        company_id=interval.company_id,
        branch_id=interval.branch_id,
        source_event_id=event.id,
        source_type=JOB_LABOR_SOURCE_TYPE,
        source_id=interval.id,
        event_type=event.event_type,
        effective_date=interval.stop_at.date(),
        occurred_at=event.occurred_at,
        currency="USD",
        components={
            JOB_LABOR_COMPONENT_EXPENSE: amount,
            JOB_LABOR_COMPONENT_LIABILITY: amount,
        },
        evidence_digest=evidence_digest,
    )


# Public contract name used by source-posting callers; retain the descriptive
# implementation name for callers that already use the commission-earning term.
commission_fact = commission_earning_fact


async def derive_accounts_payable_bill_fact(
    session: AsyncSession,
    *,
    company_id: UUID,
    bill_id: UUID,
    source_event_id: UUID,
) -> PostingFact:
    bill = await session.scalar(
        select(VendorBill).where(
            VendorBill.company_id == company_id, VendorBill.id == bill_id
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id,
            BusinessEvent.id == source_event_id,
        )
    )
    if bill is None or event is None:
        raise AccountingNotFound(
            "Authoritative Accounts Payable bill evidence was not found"
        )
    revision = await session.scalar(
        select(BillRevision).where(
            BillRevision.company_id == company_id,
            BillRevision.bill_id == bill.id,
            BillRevision.revision == bill.current_revision,
        )
    )
    if revision is None:
        raise AccountingConflict("Approved bill revision was not found")
    lines = tuple(
        (
            await session.scalars(
                select(BillLine)
                .where(
                    BillLine.company_id == company_id,
                    BillLine.revision_id == revision.id,
                )
                .order_by(BillLine.position, BillLine.id)
            )
        ).all()
    )
    mapping_ids = {line.mapping_id for line in lines}
    mappings = tuple(
        (
            await session.scalars(
                select(APAccountMapping).where(
                    APAccountMapping.company_id == company_id,
                    APAccountMapping.id.in_(mapping_ids),
                )
            )
        ).all()
    )
    controls = tuple(
        (
            await session.scalars(
                select(ControlAccountAssignment).where(
                    ControlAccountAssignment.company_id == company_id,
                    ControlAccountAssignment.control_role == "accounts_payable",
                    ControlAccountAssignment.qualifier == "",
                    ControlAccountAssignment.effective_from <= bill.bill_date,
                    (
                        ControlAccountAssignment.effective_to.is_(None)
                        | (ControlAccountAssignment.effective_to > bill.bill_date)
                    ),
                )
            )
        ).all()
    )
    if len(controls) != 1:
        raise AccountingConflict(
            "Exactly one effective primary AP control account is required"
        )
    return accounts_payable_bill_fact(
        bill=bill,
        revision=revision,
        lines=lines,
        mappings=mappings,
        control=controls[0],
        event=event,
    )


async def _primary_control(
    session: AsyncSession,
    *,
    company_id: UUID,
    role: str,
    effective_date: Any,
) -> ControlAccountAssignment:
    controls = tuple(
        (
            await session.scalars(
                select(ControlAccountAssignment).where(
                    ControlAccountAssignment.company_id == company_id,
                    ControlAccountAssignment.control_role == role,
                    ControlAccountAssignment.qualifier == "",
                    ControlAccountAssignment.effective_from <= effective_date,
                    (
                        ControlAccountAssignment.effective_to.is_(None)
                        | (ControlAccountAssignment.effective_to > effective_date)
                    ),
                )
            )
        ).all()
    )
    if len(controls) != 1:
        raise AccountingConflict(
            f"Exactly one effective primary {role} control account is required"
        )
    return controls[0]


async def derive_accounts_payable_credit_application_fact(
    session: AsyncSession,
    *,
    company_id: UUID,
    application_id: UUID,
    source_event_id: UUID,
) -> PostingFact:
    application = await session.scalar(
        select(CreditApplication).where(
            CreditApplication.company_id == company_id,
            CreditApplication.id == application_id,
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id,
            BusinessEvent.id == source_event_id,
        )
    )
    if application is None or event is None:
        raise AccountingNotFound("Authoritative AP credit application was not found")
    credit = await session.scalar(
        select(VendorCredit).where(
            VendorCredit.company_id == company_id,
            VendorCredit.id == application.credit_id,
        )
    )
    bill = await session.scalar(
        select(VendorBill).where(
            VendorBill.company_id == company_id,
            VendorBill.id == application.bill_id,
        )
    )
    if credit is None or bill is None:
        raise AccountingConflict("AP credit application source chain is incomplete")
    mapping = await session.scalar(
        select(APAccountMapping).where(
            APAccountMapping.company_id == company_id,
            APAccountMapping.id == credit.mapping_id,
        )
    )
    if mapping is None:
        raise AccountingConflict("AP credit application mapping was not found")
    control = await _primary_control(
        session,
        company_id=company_id,
        role="accounts_payable",
        effective_date=credit.credit_date,
    )
    return accounts_payable_credit_application_fact(
        application=application,
        credit=credit,
        bill=bill,
        mapping=mapping,
        control=control,
        event=event,
    )


async def derive_accounts_payable_disbursement_application_fact(
    session: AsyncSession,
    *,
    company_id: UUID,
    application_id: UUID,
    source_event_id: UUID,
) -> PostingFact:
    application = await session.scalar(
        select(DisbursementApplication).where(
            DisbursementApplication.company_id == company_id,
            DisbursementApplication.id == application_id,
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id,
            BusinessEvent.id == source_event_id,
        )
    )
    if application is None or event is None:
        raise AccountingNotFound(
            "Authoritative AP disbursement application was not found"
        )
    disbursement = await session.scalar(
        select(Disbursement).where(
            Disbursement.company_id == company_id,
            Disbursement.id == application.disbursement_id,
        )
    )
    bill = await session.scalar(
        select(VendorBill).where(
            VendorBill.company_id == company_id,
            VendorBill.id == application.bill_id,
        )
    )
    if disbursement is None or bill is None:
        raise AccountingConflict(
            "AP disbursement application source chain is incomplete"
        )
    payable_control = await _primary_control(
        session,
        company_id=company_id,
        role="accounts_payable",
        effective_date=disbursement.effective_date,
    )
    cash_control = await _primary_control(
        session,
        company_id=company_id,
        role="bank_cash",
        effective_date=disbursement.effective_date,
    )
    return accounts_payable_disbursement_application_fact(
        application=application,
        disbursement=disbursement,
        bill=bill,
        payable_control=payable_control,
        cash_control=cash_control,
        event=event,
    )


async def derive_invoice_issued_fact(
    session: AsyncSession, *, company_id: UUID, invoice_id: UUID, source_event_id: UUID
) -> PostingFact:
    invoice = await session.scalar(
        select(Invoice).where(
            Invoice.company_id == company_id, Invoice.id == invoice_id
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id,
            BusinessEvent.id == source_event_id,
        )
    )
    if invoice is None or event is None:
        raise AccountingNotFound("Authoritative invoice source evidence was not found")
    return invoice_issued_fact(invoice=invoice, event=event)


async def derive_manual_payment_fact(
    session: AsyncSession, *, company_id: UUID, payment_id: UUID
) -> PostingFact:
    payment = await session.scalar(
        select(ManualPaymentReceipt).where(
            ManualPaymentReceipt.company_id == company_id,
            ManualPaymentReceipt.id == payment_id,
        )
    )
    if payment is None:
        raise AccountingNotFound(
            "Authoritative manual payment source evidence was not found"
        )
    invoice = await session.scalar(
        select(Invoice).where(
            Invoice.company_id == company_id,
            Invoice.id == payment.invoice_id,
        )
    )
    events = tuple(
        (
            await session.scalars(
                select(BusinessEvent).where(
                    BusinessEvent.company_id == company_id,
                    BusinessEvent.entity_type == "invoice",
                    BusinessEvent.entity_id == payment.invoice_id,
                    BusinessEvent.event_type
                    == EventType.INVOICE_MANUAL_PAYMENT_RECORDED.value,
                )
            )
        ).all()
    )
    matches = tuple(
        event
        for event in events
        if str(event.payload.get("manual_payment_receipt_id")) == str(payment.id)
    )
    if invoice is None or len(matches) != 1:
        raise AccountingConflict(
            "Manual payment requires exactly one authoritative source event"
        )
    return manual_payment_fact(invoice=invoice, payment=payment, event=matches[0])


async def derive_material_issue_fact(
    session: AsyncSession, *, company_id: UUID, issue_id: UUID, source_event_id: UUID
) -> PostingFact:
    """Load and validate the complete authoritative material-issue chain."""
    issue = await session.scalar(
        select(MaterialIssue).where(
            MaterialIssue.company_id == company_id,
            MaterialIssue.id == issue_id,
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id,
            BusinessEvent.id == source_event_id,
        )
    )
    if issue is None or event is None:
        raise AccountingNotFound(
            "Authoritative material issue source evidence was not found"
        )
    if issue.external_reference_id is None:
        raise AccountingValidation("Material issue has no authoritative Job binding")
    reservation = await session.scalar(
        select(InventoryReservation).where(
            InventoryReservation.company_id == company_id,
            InventoryReservation.branch_id == issue.branch_id,
            InventoryReservation.id == issue.reservation_id,
        )
    )
    allocation = await session.scalar(
        select(ReservationAllocation).where(
            ReservationAllocation.company_id == company_id,
            ReservationAllocation.branch_id == issue.branch_id,
            ReservationAllocation.id == issue.allocation_id,
        )
    )
    movement = await session.scalar(
        select(StockMovement).where(
            StockMovement.company_id == company_id,
            StockMovement.branch_id == issue.branch_id,
            StockMovement.id == issue.movement_id,
        )
    )
    job = await session.scalar(
        select(Job).where(
            Job.company_id == company_id,
            Job.branch_id == issue.branch_id,
            Job.id == issue.external_reference_id,
        )
    )
    if any(value is None for value in (reservation, allocation, movement, job)):
        raise AccountingNotFound(
            "Material issue source chain is incomplete or outside the tenant"
        )
    assert reservation is not None
    assert allocation is not None
    assert movement is not None
    assert job is not None
    return material_issue_fact(
        issue=issue,
        reservation=reservation,
        allocation=allocation,
        movement=movement,
        job=job,
        event=event,
    )


async def derive_commission_earning_fact(
    session: AsyncSession,
    *,
    company_id: UUID,
    commission_id: UUID,
    source_event_id: UUID,
) -> PostingFact:
    """Load and validate the complete authoritative commission evidence chain."""
    commission = await session.scalar(
        select(CommissionEarningAuthority).where(
            CommissionEarningAuthority.company_id == company_id,
            CommissionEarningAuthority.id == commission_id,
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id,
            BusinessEvent.id == source_event_id,
        )
    )
    if commission is None or event is None:
        raise AccountingNotFound(
            "Authoritative commission source evidence was not found"
        )
    job = await session.scalar(
        select(Job).where(
            Job.company_id == company_id,
            Job.branch_id == commission.branch_id,
            Job.id == commission.job_id,
        )
    )
    employee = await session.scalar(
        select(Employee).where(
            Employee.company_id == company_id,
            Employee.id == commission.employee_id,
        )
    )
    pay_period = await session.scalar(
        select(PayPeriod).where(
            PayPeriod.company_id == company_id,
            PayPeriod.id == commission.pay_period_id,
        )
    )
    if any(value is None for value in (job, employee, pay_period)):
        raise AccountingNotFound(
            "Commission source chain is incomplete or outside the tenant"
        )
    assert job is not None
    assert employee is not None
    assert pay_period is not None
    return commission_earning_fact(
        commission=commission,
        job=job,
        employee=employee,
        pay_period=pay_period,
        event=event,
    )


async def derive_job_labor_fact(
    session: AsyncSession,
    *,
    company_id: UUID,
    interval_id: UUID,
    source_event_id: UUID,
) -> PostingFact:
    """Load the tenant-bound interval, stop event, job, employee and rate authority."""
    interval = await session.scalar(
        select(JobWorkedIntervalRevision).where(
            JobWorkedIntervalRevision.company_id == company_id,
            JobWorkedIntervalRevision.interval_id == interval_id,
        )
    )
    event = await session.scalar(
        select(BusinessEvent).where(
            BusinessEvent.company_id == company_id,
            BusinessEvent.id == source_event_id,
        )
    )
    if interval is None or event is None:
        raise AccountingNotFound(
            "Authoritative job labor source evidence was not found"
        )
    job = await session.scalar(
        select(Job).where(
            Job.company_id == company_id,
            Job.branch_id == interval.branch_id,
            Job.id == interval.job_id,
        )
    )
    employee = await session.scalar(
        select(Employee).where(
            Employee.company_id == company_id,
            Employee.id == interval.employee_id,
        )
    )
    compensation = await session.scalar(
        select(EmployeeCompensationAuthorityVersion)
        .where(
            EmployeeCompensationAuthorityVersion.company_id == company_id,
            EmployeeCompensationAuthorityVersion.employee_id == interval.employee_id,
            EmployeeCompensationAuthorityVersion.lifecycle == "approved",
            EmployeeCompensationAuthorityVersion.effective_start
            <= interval.start_at.date(),
        )
        .order_by(desc(EmployeeCompensationAuthorityVersion.effective_start))
    )
    if any(value is None for value in (job, employee, compensation)):
        raise AccountingNotFound(
            "Job labor source chain is incomplete or outside the tenant"
        )
    assert job is not None
    assert employee is not None
    assert compensation is not None
    return job_labor_fact(
        interval=interval,
        job=job,
        employee=employee,
        compensation=compensation,
        event=event,
    )


# Keep the bounded source-posting contract concise while retaining the
# implementation-specific alias for compatibility with existing callers.
derive_commission_fact = derive_commission_earning_fact


async def record_posted_source_receipt(
    session: AsyncSession,
    *,
    fact: PostingFact,
    receipt: PostingReceipt,
    recorded_by_user_id: UUID,
) -> AccountingSourcePostingReceipt:
    """Persist a receipt only when the posted journal exactly matches the fact."""
    if receipt.status is not PostingOutcome.POSTED:
        raise AccountingValidation("Only a posted Accounting outcome may be recorded")
    if (
        receipt.company_id != fact.company_id
        or receipt.branch_id != fact.branch_id
        or receipt.source_event_id != fact.source_event_id
        or receipt.source_type != fact.source_type
        or receipt.source_id != fact.source_id
        or receipt.effective_date != fact.effective_date
        or receipt.journal_id is None
        or receipt.journal_version is None
        or receipt.posted_at is None
    ):
        raise AccountingConflict("Posted receipt does not match the source fact")
    async with session.begin():
        existing = await session.scalar(
            select(AccountingSourcePostingReceipt).where(
                AccountingSourcePostingReceipt.company_id == fact.company_id,
                AccountingSourcePostingReceipt.source_identity == fact.source_identity,
            )
        )
        if existing is not None:
            if (
                existing.fact_digest != fact.canonical_digest()
                or existing.journal_id != receipt.journal_id
                or existing.journal_version != receipt.journal_version
            ):
                raise AccountingConflict("Source posting receipt conflicts with replay")
            return existing
        value = AccountingSourcePostingReceipt(
            company_id=fact.company_id,
            branch_id=fact.branch_id,
            source_type=fact.source_type,
            source_id=fact.source_id,
            source_event_id=fact.source_event_id,
            source_identity=fact.source_identity,
            source_digest=fact.evidence_digest,
            fact_digest=fact.canonical_digest(),
            posting_rule_version=receipt.policy_version,
            journal_id=receipt.journal_id,
            journal_version=receipt.journal_version,
            status=receipt.status.value,
            effective_date=fact.effective_date,
            posted_at=receipt.posted_at,
            recorded_by_user_id=recorded_by_user_id,
        )
        session.add(value)
        await session.flush()
        return value
