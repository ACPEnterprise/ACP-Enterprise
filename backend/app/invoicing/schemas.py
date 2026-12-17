from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class InvoiceSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class CreateInvoiceInput(InvoiceSchema):
    branch_id: UUID
    estimate_id: UUID
    job_id: UUID
    due_date: date
    terms: str = Field(min_length=1, max_length=8000)
    idempotency_key: str = Field(min_length=1, max_length=160)


class DirectInvoiceLineInput(InvoiceSchema):
    line_type: Literal["service", "material", "other"]
    pricing_method: Literal["flat_rate", "custom"]
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(min_length=1, max_length=4000)
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=6)
    unit_price: Decimal = Field(ge=0, max_digits=18, decimal_places=4)
    taxable: bool = False
    tax_classification_id: UUID | None = None


class CreateDirectInvoiceInput(InvoiceSchema):
    branch_id: UUID
    customer_id: UUID
    service_location_id: UUID
    job_id: UUID | None = None
    parent_invoice_id: UUID | None = None
    workflow_type: Literal[
        "residential_service", "commercial_service", "new_construction"
    ]
    billing_type: Literal["standard", "deposit", "progress", "final", "change_order"]
    payment_terms_code: Literal[
        "due_on_receipt", "net_15", "net_30", "net_45", "net_60", "custom"
    ]
    contract_reference: str | None = Field(default=None, max_length=160)
    billing_sequence: int | None = Field(default=None, ge=1)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    due_date: date
    terms: str = Field(min_length=1, max_length=8000)
    discount_type: Literal["fixed", "percentage"] | None = None
    discount_value: Decimal | None = Field(default=None, ge=0)
    lines: tuple[DirectInvoiceLineInput, ...] = Field(min_length=1, max_length=100)
    idempotency_key: str = Field(min_length=8, max_length=160)


class MutationInput(InvoiceSchema):
    branch_id: UUID
    expected_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=160)
    occurred_at: AwareDatetime


class AmountInput(MutationInput):
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    reason_code: str = Field(min_length=1, max_length=80)


class PaymentApplicationInput(MutationInput):
    receipt_id: UUID
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)


class ManualPaymentInput(MutationInput):
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    payment_method: Literal[
        "cash", "check", "ach_external", "card_external", "other_manual"
    ]
    reference: str = Field(min_length=1, max_length=80)


class ManualPaymentItem(InvoiceSchema):
    id: UUID
    invoice_id: UUID
    customer_id: UUID
    payment_method: str
    reference_label: str
    amount: Decimal
    currency: str
    occurred_at: datetime
    settlement_state: Literal["not_asserted"]
    accounting_state: Literal["not_posted"]
    evidence_digest: str
    recorded_by_user_id: UUID
    created_at: datetime


class ManualPaymentResult(InvoiceSchema):
    invoice: "InvoiceItem"
    payment: ManualPaymentItem


class PaymentReceiptDocumentItem(InvoiceSchema):
    document_type: Literal["payment_receipt"]
    document_number: str
    document_digest: str
    invoice_id: UUID
    invoice_number: str
    customer_name: str
    payment_method: str
    reference_label: str
    amount: Decimal
    currency: str
    occurred_at: datetime
    settlement_state: Literal["not_asserted"]
    accounting_state: Literal["not_posted"]
    evidence_notice: str


class InvoiceItem(InvoiceSchema):
    id: UUID
    company_id: UUID
    branch_id: UUID
    customer_id: UUID
    service_location_id: UUID
    job_id: UUID | None
    estimate_id: UUID | None
    estimate_revision_id: UUID | None
    parent_invoice_id: UUID | None
    source_type: str
    workflow_type: str
    billing_type: str
    payment_terms_code: str
    contract_reference: str | None
    billing_sequence: int | None
    invoice_number: str
    status: str
    accounting_status: str
    currency: str
    issue_date: date
    due_date: date
    terms: str
    subtotal_amount: Decimal
    discount_amount: Decimal
    taxable_basis: Decimal | None
    tax_amount: Decimal
    total_amount: Decimal
    open_amount: Decimal
    calculation_digest: str
    legacy_evidence_missing: bool
    version: int
    issued_at: datetime | None
    created_at: datetime
    updated_at: datetime


class InvoiceWorkspaceItem(InvoiceSchema):
    id: UUID
    branch_id: UUID
    customer_id: UUID
    customer_number: str
    customer_display_name: str
    service_location_id: UUID
    service_location_label: str
    job_id: UUID | None
    job_number: str
    estimate_id: UUID | None
    invoice_number: str
    status: str
    accounting_status: str
    currency: str
    issue_date: date
    due_date: date
    terms: str
    total_amount: Decimal
    open_amount: Decimal
    age_days: int
    aging_bucket: str
    attention_reasons: tuple[str, ...]
    last_ar_activity_type: str | None
    last_ar_activity_at: datetime | None
    legacy_evidence_missing: bool
    version: int


class RevenueDocumentLine(InvoiceSchema):
    position: int
    line_type: str
    pricing_method: str
    title: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    line_total: Decimal
    tax_amount: Decimal


class RevenueDocumentItem(InvoiceSchema):
    document_type: Literal["invoice", "payment_receipt"]
    document_number: str
    document_digest: str
    generated_at: datetime
    customer_name: str
    service_location: str
    status: str
    currency: str
    issue_date: date
    due_date: date
    terms: str
    workflow_type: str
    billing_type: str
    subtotal_amount: Decimal
    discount_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    open_amount: Decimal
    lines: tuple[RevenueDocumentLine, ...]
    evidence_notice: str


class PostingPreviewLine(InvoiceSchema):
    account_role: str
    debit: Decimal
    credit: Decimal
    source: str


class PostingPreviewItem(InvoiceSchema):
    invoice_id: UUID
    currency: str
    preview_only: Literal[True]
    balanced: bool
    debit_total: Decimal
    credit_total: Decimal
    lines: tuple[PostingPreviewLine, ...]
    reconciliation_exceptions: tuple[str, ...]


class ReceivablesAgingBucket(InvoiceSchema):
    key: Literal[
        "not_due", "due_today", "past_due_1_15", "past_due_16_30", "past_due_31_plus"
    ]
    label: str
    invoice_count: int = Field(ge=0)
    amount: Decimal | None


class ReceivablesReconstructionHold(InvoiceSchema):
    invoice_id: UUID
    reason: str


class ReceivablesSummary(InvoiceSchema):
    as_of: date
    generated_at: datetime
    branch_id: UUID | None
    currency: str | None
    evidence_state: Literal[
        "AVAILABLE", "MEASURED_ZERO", "CONFLICTING_CURRENCIES", "REVIEW_REQUIRED"
    ]
    open_invoice_count: int = Field(ge=0)
    reconstruction_hold_count: int = Field(ge=0)
    reconstruction_holds: tuple[ReceivablesReconstructionHold, ...]
    total_open_amount: Decimal | None
    due_today_amount: Decimal | None
    buckets: tuple[ReceivablesAgingBucket, ...]


class InvoiceCandidateItem(InvoiceSchema):
    branch_id: UUID
    estimate_id: UUID
    job_id: UUID
    job_number: str
    customer_id: UUID
    customer_display_name: str
    service_location_label: str
    accepted_total: Decimal
    currency: str


class CustomerEvidenceClassificationItem(InvoiceSchema):
    company_id: UUID
    customer_id: UUID
    source_system: str
    source_record_identity: str | None
    as_of: date | None
    acquired_at: datetime | None
    evidence_digest: str | None
    completeness: str
    conflict_state: str
    classification: Literal[
        "CURRENT_AUTHORITATIVE",
        "HISTORICAL_SOURCE_EVIDENCE",
        "STALE",
        "CONFLICTING",
        "PARTIAL",
        "UNAVAILABLE",
    ]
    authority: str


class CustomerBalanceItem(InvoiceSchema):
    customer_id: UUID
    customer_number: str
    customer_display_name: str
    currency: str
    invoice_total: Decimal
    open_balance: Decimal
    credit_total: Decimal
    write_off_total: Decimal
    applied_payment_total: Decimal
    unapplied_receipt_total: Decimal
    disputed_receipt_total: Decimal
    native_invoice_count: int
    legacy_evidence_incomplete: bool
    as_of: date
    evidence_classifications: tuple[CustomerEvidenceClassificationItem, ...] = ()
