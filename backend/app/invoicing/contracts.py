from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID


@dataclass(frozen=True, slots=True)
class CreateFromEstimate:
    company_id: UUID
    branch_id: UUID
    estimate_id: UUID
    job_id: UUID
    due_date: date
    terms: str
    actor_user_id: UUID
    idempotency_key: str


@dataclass(frozen=True, slots=True)
class DirectInvoiceLine:
    line_type: str
    pricing_method: str
    title: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    taxable: bool
    tax_classification_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class CreateDirectInvoice:
    company_id: UUID
    branch_id: UUID
    customer_id: UUID
    service_location_id: UUID
    job_id: UUID | None
    parent_invoice_id: UUID | None
    workflow_type: str
    billing_type: str
    payment_terms_code: str
    contract_reference: str | None
    billing_sequence: int | None
    currency: str
    due_date: date
    terms: str
    discount_type: str | None
    discount_value: Decimal | None
    lines: tuple[DirectInvoiceLine, ...]
    actor_user_id: UUID
    idempotency_key: str


@dataclass(frozen=True, slots=True)
class InvoiceMutation:
    company_id: UUID
    branch_id: UUID
    invoice_id: UUID
    expected_version: int
    actor_user_id: UUID
    idempotency_key: str
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class AmountMutation(InvoiceMutation):
    amount: Decimal
    reason_code: str


@dataclass(frozen=True, slots=True)
class PaymentReceiptFact:
    company_id: UUID
    branch_id: UUID
    customer_id: UUID
    receipt_id: UUID
    currency: str
    verified_amount: Decimal
    occurred_at: datetime
    evidence_digest: str


@dataclass(frozen=True, slots=True)
class PaymentApplication(InvoiceMutation):
    receipt_id: UUID
    amount: Decimal


@dataclass(frozen=True, slots=True)
class RecordManualPayment(InvoiceMutation):
    amount: Decimal
    payment_method: str
    reference: str


@dataclass(frozen=True, slots=True)
class PostingReceiptFact:
    company_id: UUID
    branch_id: UUID
    invoice_id: UUID
    source_event_id: UUID
    journal_id: UUID
    journal_version: int
    policy_version: str
    status: str
    effective_date: date
    posted_at: datetime
