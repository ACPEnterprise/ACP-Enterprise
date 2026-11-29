from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CollectInput(BaseModel):
    branch_id: UUID
    customer_id: UUID
    invoice_id: UUID | None = None
    amount: Decimal = Field(gt=0, decimal_places=2)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    opaque_payment_method: str = Field(
        pattern=r"^opaque_[A-Za-z0-9_.:-]+$", max_length=255
    )
    idempotency_key: str = Field(min_length=8, max_length=120)


class ApplyInput(BaseModel):
    branch_id: UUID
    invoice_id: UUID
    amount: Decimal = Field(gt=0, decimal_places=2)
    expected_invoice_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=8, max_length=120)
    occurred_at: datetime


class RefundInput(BaseModel):
    branch_id: UUID
    amount: Decimal = Field(gt=0, decimal_places=2)
    reason: str = Field(min_length=1, max_length=500)
    expected_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=8, max_length=120)


class DepositInput(BaseModel):
    branch_id: UUID
    receipt_ids: tuple[UUID, ...] = Field(min_length=1, max_length=500)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    destination_reference: str = Field(min_length=1, max_length=255)
    idempotency_key: str = Field(min_length=8, max_length=120)


class SettlementInput(BaseModel):
    provider_payout_id: str = Field(min_length=1, max_length=255)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    settlement_date: date
    gross_amount: Decimal = Field(ge=0, decimal_places=2)
    refund_amount: Decimal = Field(ge=0, decimal_places=2)
    dispute_amount: Decimal = Field(ge=0, decimal_places=2)
    fee_amount: Decimal = Field(ge=0, decimal_places=2)
    adjustment_amount: Decimal = Field(decimal_places=2)
    net_amount: Decimal = Field(decimal_places=2)
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class DisputeInput(BaseModel):
    branch_id: UUID
    amount: Decimal = Field(gt=0, decimal_places=2)
    provider_dispute_id: str = Field(min_length=1, max_length=255)
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(min_length=8, max_length=120)
    expected_version: int = Field(ge=1)


class HostedCheckoutInput(BaseModel):
    branch_id: UUID
    customer_id: UUID
    invoice_id: UUID
    amount: Decimal = Field(gt=0, decimal_places=2)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    accepted_methods: tuple[Literal["card", "ach"], ...] = ("card",)
    idempotency_key: str = Field(min_length=8, max_length=120)


class HostedCheckoutItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    branch_id: UUID
    customer_id: UUID
    invoice_id: UUID
    intent_id: UUID
    provider: str
    amount: Decimal
    currency: str
    accepted_methods: list[str]
    status: str
    checkout_url: str | None
    created_at: datetime


class MerchantReadinessItem(BaseModel):
    configured: bool
    credentials_ready: bool
    provider: str | None = None
    environment: str | None = None
    accepted_methods: tuple[str, ...] = ()
    mobile_collection_enabled: bool = False
    live_money_movement: bool = False


class MerchantConfigurationInput(BaseModel):
    provider: str = Field(default="square", pattern=r"^[a-z][a-z0-9_]{1,31}$")
    environment: Literal["sandbox", "production"]
    merchant_account: str = Field(pattern=r"^[A-Za-z0-9_-]{2,120}$")
    location_id: str = Field(pattern=r"^[A-Za-z0-9_-]{2,120}$")
    accepted_methods: tuple[Literal["card", "ach"], ...] = ("card",)
    mobile_collection_enabled: bool = True


class IntentItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    branch_id: UUID
    customer_id: UUID
    invoice_id: UUID | None
    amount: Decimal
    currency: str
    status: str
    version: int


class ReceiptItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    branch_id: UUID
    customer_id: UUID
    intent_id: UUID
    currency: str
    status: str
    captured_amount: Decimal
    available_amount: Decimal
    applied_amount: Decimal
    refunded_amount: Decimal
    disputed_amount: Decimal
    version: int
    captured_at: datetime


class RefundItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    receipt_id: UUID
    amount: Decimal
    currency: str
    status: str
    reason: str


class DepositItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    branch_id: UUID
    currency: str
    status: str
    gross_amount: Decimal
    destination_reference: str
    evidence_digest: str
    created_at: datetime


class SettlementItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    provider: str
    provider_payout_id: str
    currency: str
    settlement_date: date
    gross_amount: Decimal
    refund_amount: Decimal
    dispute_amount: Decimal
    fee_amount: Decimal
    adjustment_amount: Decimal
    net_amount: Decimal
    status: str
    evidence_digest: str
    received_at: datetime


EvidenceState = Literal[
    "AVAILABLE", "MEASURED_ZERO", "INCOMPLETE", "CONFLICTING", "UNAVAILABLE"
]


class MoneyAmountItem(BaseModel):
    amount: Decimal | None
    currency: str | None
    evidence_state: EvidenceState
    limitation: str | None = None


class BankAccountItem(BaseModel):
    account_id: str
    display_name: str
    account_type: str
    current_balance: Decimal | None
    available_balance: Decimal | None
    currency: str | None
    provider: str
    provider_as_of: datetime
    last_sync_at: datetime
    stale: bool
    reconciliation_state: str | None


class BankBalanceItem(MoneyAmountItem):
    connection_state: Literal["NOT_CONNECTED", "CONNECTED"]
    provider_as_of: datetime | None
    last_sync_at: datetime | None
    accounts: tuple[BankAccountItem, ...]


class DueInvoiceItem(BaseModel):
    invoice_id: UUID
    invoice_number: str
    branch_id: UUID
    customer_id: UUID
    invoice_date: date
    due_date: date
    terms: str
    open_balance: Decimal
    currency: str


class DueTodayItem(MoneyAmountItem):
    invoice_count: int
    items: tuple[DueInvoiceItem, ...]
    drilldown_path: str


class CodExpectedItem(MoneyAmountItem):
    items: tuple[dict[str, object], ...]


class CardTransactionItem(BaseModel):
    receipt_id: UUID
    intent_id: UUID
    branch_id: UUID
    customer_id: UUID
    invoice_id: UUID | None
    provider: str
    provider_operation_id: str | None
    charged_amount: Decimal
    refunded_amount: Decimal
    chargeback_amount: Decimal
    currency: str
    collected_at: datetime
    settlement_state: Literal["NOT_LINKED"]
    deposit_state: Literal["NOT_PROVEN"]
    evidence_digest: str


class FeeEvidenceItem(BaseModel):
    settlement_id: UUID
    provider: str
    provider_payout_id: str
    settlement_date: date
    gross_amount: Decimal
    fee_amount: Decimal
    net_amount: Decimal
    currency: str
    reconciliation_state: str
    evidence_digest: str


class CardProcessingItem(BaseModel):
    transaction_count: int
    amount_charged: MoneyAmountItem
    refund_amount: MoneyAmountItem
    chargeback_amount: MoneyAmountItem
    fees_paid: MoneyAmountItem
    effective_fee_rate: Decimal | None
    transactions: tuple[CardTransactionItem, ...]
    fee_evidence: tuple[FeeEvidenceItem, ...]
    limitation: str


class CollectionEvidenceItem(BaseModel):
    source_type: Literal["PROVIDER_RECEIPT", "MANUAL_PAYMENT_EVIDENCE"]
    source_id: UUID
    branch_id: UUID
    customer_id: UUID
    invoice_id: UUID | None
    amount: Decimal
    currency: str
    occurred_at: datetime
    settlement_state: Literal["NOT_LINKED", "NOT_ASSERTED"]
    evidence_digest: str


class CollectionStateItem(BaseModel):
    collected: MoneyAmountItem
    collection_evidence: tuple[CollectionEvidenceItem, ...]
    settled_gross: MoneyAmountItem
    settled_net: MoneyAmountItem
    deposited: MoneyAmountItem


class MoneyPositionItem(BaseModel):
    company_id: UUID
    branch_id: UUID | None
    period_start: date
    period_end: date
    as_of: date
    generated_at: datetime
    bank_balance: BankBalanceItem
    accounts_receivable_due_today: DueTodayItem
    cod_expected_today: CodExpectedItem
    expected_collections_today: MoneyAmountItem
    card_processing: CardProcessingItem
    collection_state: CollectionStateItem
