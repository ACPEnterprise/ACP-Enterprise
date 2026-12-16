from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AccountingSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)


class ChartCreate(AccountingSchema):
    name: str = Field(min_length=1, max_length=160)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    accounting_basis: str = Field(min_length=1, max_length=40)
    source_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    effective_at: datetime


class ChartResponse(ChartCreate):
    id: UUID
    company_id: UUID
    version: int
    is_active: bool


class AccountCreate(AccountingSchema):
    chart_version_id: UUID
    code: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=240)
    classification: str
    normal_balance: str
    effective_from: date
    source_system: str = Field(min_length=1, max_length=40)
    source_company_id: str = Field(min_length=1, max_length=160)
    source_account_id: str = Field(min_length=1, max_length=160)
    source_code: str = Field(min_length=1, max_length=80)
    source_type: str = Field(min_length=1, max_length=80)
    source_subtype: str | None = Field(default=None, max_length=80)
    source_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")


class AccountResponse(AccountingSchema):
    id: UUID
    company_id: UUID
    chart_version_id: UUID
    code: str
    name: str
    classification: str
    normal_balance: str
    status: str
    effective_from: date
    effective_to: date | None


class AccountStatusUpdate(AccountingSchema):
    status: str
    effective_on: date | None = None


class SourcePostingRuleLegCreate(AccountingSchema):
    component: str = Field(min_length=1, max_length=80)
    account_id: UUID
    posting_side: Literal["debit", "credit"]
    description: str = Field(min_length=1, max_length=500)


class SourcePostingRuleCreate(AccountingSchema):
    rule_version: str = Field(min_length=1, max_length=80)
    source_type: Literal[
        "invoice",
        "invoice_manual_payment",
        "inventory_material_issue",
        "payroll_commission_earning_authority",
        "timekeeping_job_labor",
        "bill",
        "accounts_payable_bill_reversal",
        "vendor_credit",
        "disbursement",
        "accounts_payable_disbursement_reversal",
        "payment_receipt_capture",
        "payment_refund",
        "payment_settlement",
    ]
    event_type: Literal[
        "invoice.issued",
        "invoice.manual_payment_recorded",
        "inventory.material_issued",
        "payroll.commission_earning_approved",
        "timekeeping.job_work_clock_recorded",
        "accounts_payable.bill_approved",
        "accounts_payable.bill_reversed",
        "accounts_payable.vendor_credit_issued",
        "accounts_payable.disbursement_applied",
        "accounts_payable.disbursement_reversed",
        "payment.receipt_captured",
        "payment.refund_succeeded",
        "payment.settlement_received",
    ]
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    effective_start: date
    effective_end: date | None = None
    decision_evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    legs: tuple[SourcePostingRuleLegCreate, ...] = Field(min_length=2)


class SourcePostingRuleLegResponse(SourcePostingRuleLegCreate):
    rule_id: UUID
    company_id: UUID


class SourcePostingRuleResponse(AccountingSchema):
    id: UUID
    company_id: UUID
    source_type: str
    event_type: str
    rule_version: str
    currency: str
    effective_start: date
    effective_end: date | None
    lifecycle: str
    decision_evidence_digest: str
    rule_digest: str
    created_by_user_id: UUID
    approved_by_user_id: UUID | None
    approved_at: datetime | None
    legs: tuple[SourcePostingRuleLegResponse, ...]


class ControlAssignmentCreate(AccountingSchema):
    account_id: UUID
    control_role: str
    qualifier: str = Field(default="", max_length=160)
    effective_from: date


class PeriodCreate(AccountingSchema):
    name: str = Field(min_length=1, max_length=80)
    start_date: date
    end_date: date


class PeriodResponse(AccountingSchema):
    id: UUID
    company_id: UUID
    name: str
    start_date: date
    end_date: date
    status: str
    version: int


class PeriodTransitionRequest(AccountingSchema):
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=1000)
    finance_approver_user_id: UUID | None = None
    evidence_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    controls_reconciled: bool = False
    readiness_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class JournalLineCreate(AccountingSchema):
    account_id: UUID
    branch_id: UUID | None = None
    debit: Decimal = Field(default=Decimal(0), ge=0, max_digits=20, decimal_places=4)
    credit: Decimal = Field(default=Decimal(0), ge=0, max_digits=20, decimal_places=4)
    description: str = Field(min_length=1, max_length=500)

    @field_validator("debit", "credit")
    @classmethod
    def finite_money(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("Money must be finite")
        return value


class JournalCreate(AccountingSchema):
    period_id: UUID
    journal_type: str
    effective_date: date
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    description: str = Field(min_length=1, max_length=500)
    source_system: str = Field(min_length=1, max_length=80)
    source_type: str = Field(min_length=1, max_length=80)
    source_identity: str = Field(min_length=1, max_length=200)
    source_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    posting_rule_version: str = Field(min_length=1, max_length=80)
    client_idempotency_key: str = Field(min_length=1, max_length=160)
    evidence_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    control_override_reason: str | None = Field(default=None, max_length=1000)
    lines: tuple[JournalLineCreate, ...] = Field(min_length=2)


class JournalApprove(AccountingSchema):
    expected_version: int = Field(ge=1)
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    reason: str = Field(min_length=1, max_length=1000)


class JournalTransition(AccountingSchema):
    expected_version: int = Field(ge=1)


class SourcePostingPrepareRequest(AccountingSchema):
    source_type: Literal[
        "invoice",
        "invoice_manual_payment",
        "inventory_material_issue",
        "payroll_commission_earning_authority",
        "timekeeping_job_labor",
        "bill",
        "accounts_payable_bill_reversal",
        "vendor_credit",
        "disbursement",
        "accounts_payable_disbursement_reversal",
        "payment_receipt_capture",
        "payment_refund",
        "payment_settlement",
    ]
    source_id: UUID
    source_event_id: UUID
    period_id: UUID


class SourcePostingFinalizeRequest(AccountingSchema):
    source_type: Literal[
        "invoice",
        "invoice_manual_payment",
        "inventory_material_issue",
        "payroll_commission_earning_authority",
        "timekeeping_job_labor",
        "bill",
        "accounts_payable_bill_reversal",
        "vendor_credit",
        "disbursement",
        "accounts_payable_disbursement_reversal",
        "payment_receipt_capture",
        "payment_refund",
        "payment_settlement",
    ]
    source_id: UUID
    source_event_id: UUID
    journal_id: UUID


class SourcePostingApproveRequest(AccountingSchema):
    source_type: Literal[
        "invoice",
        "invoice_manual_payment",
        "inventory_material_issue",
        "payroll_commission_earning_authority",
        "timekeeping_job_labor",
        "bill",
        "accounts_payable_bill_reversal",
        "vendor_credit",
        "disbursement",
        "accounts_payable_disbursement_reversal",
        "payment_receipt_capture",
        "payment_refund",
        "payment_settlement",
    ]
    source_id: UUID
    source_event_id: UUID
    journal_id: UUID
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=1000)


class ReversalCreate(AccountingSchema):
    effective_date: date
    period_id: UUID
    client_idempotency_key: str = Field(min_length=1, max_length=160)
    source_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    reason: str = Field(min_length=1, max_length=1000)


class JournalLineResponse(AccountingSchema):
    id: UUID
    ordinal: int
    account_id: UUID
    branch_id: UUID | None
    debit: Decimal
    credit: Decimal
    description: str


class JournalResponse(AccountingSchema):
    id: UUID
    company_id: UUID
    period_id: UUID
    journal_type: str
    status: str
    effective_date: date
    currency: str
    description: str
    total_debits: Decimal
    total_credits: Decimal
    source_system: str
    source_type: str
    source_identity: str
    source_digest: str
    posting_rule_version: str
    prepared_by_user_id: UUID
    approved_by_user_id: UUID | None
    posted_at: datetime | None
    reversal_of_id: UUID | None
    version: int
    lines: tuple[JournalLineResponse, ...]


class TrialBalanceResponse(AccountingSchema):
    total_debits: Decimal
    total_credits: Decimal
    net: Decimal
    balanced: bool


class AccountingOperationCreate(AccountingSchema):
    kind: str
    reference: str = Field(min_length=1, max_length=200)
    effective_date: date
    amount: Decimal = Field(ge=0, max_digits=20, decimal_places=4)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    related_operation_id: UUID | None = None
    payload: dict[str, object] = Field(default_factory=dict)
    provenance: dict[str, object]
    journal: JournalCreate | None = None


class AccountingOperationResponse(AccountingSchema):
    id: UUID
    company_id: UUID
    kind: str
    reference: str
    status: str
    effective_date: date
    amount: Decimal
    currency: str
    journal_id: UUID | None
    journal_status: str | None = None
    related_operation_id: UUID | None
    payload: dict[str, object]
    provenance: dict[str, object]
    created_by_user_id: UUID
    created_at: datetime


class AccountingDashboardResponse(AccountingSchema):
    account_count: int
    active_account_count: int
    open_period_count: int
    close_status: str
    discrepancy_count: int
    operation_counts: dict[str, int]
    trial_balance_debits: Decimal
    trial_balance_credits: Decimal
    balanced: bool


class SourcePopulationCreate(AccountingSchema):
    source_system: str = Field(min_length=1, max_length=80)
    population_key: str = Field(min_length=1, max_length=160)
    version: int = Field(ge=1)
    as_of: datetime
    record_count: int = Field(ge=0)
    manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class OperationalExceptionCreate(AccountingSchema):
    population_id: UUID
    period_id: UUID | None = None
    exception_identity: str = Field(min_length=1, max_length=200)
    family: str = Field(min_length=1, max_length=80)
    classification: str = Field(min_length=1, max_length=80)
    severity: Literal["information", "warning", "blocking"]
    operation_restriction: Literal["none", "source_identity", "family", "period_close"]
    source_identity: str | None = Field(default=None, max_length=200)
    native_identity: str | None = Field(default=None, max_length=200)
    amount: Decimal | None = None
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    description: str = Field(min_length=1, max_length=4000)
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class ExceptionRecommendationCreate(AccountingSchema):
    expected_version: int = Field(ge=1)
    recommendation: str = Field(min_length=1, max_length=4000)
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class ExceptionResolutionCreate(AccountingSchema):
    expected_version: int = Field(ge=1)
    disposition: Literal["resolved", "rejected"]
    resolution: str = Field(min_length=1, max_length=4000)
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
