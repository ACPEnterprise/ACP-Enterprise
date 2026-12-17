from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ChartVersion(Base):
    __tablename__ = "accounting_chart_versions"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="ck_accounting_chart_name"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_accounting_chart_currency"),
        CheckConstraint(
            "length(btrim(accounting_basis)) > 0", name="ck_accounting_chart_basis"
        ),
        UniqueConstraint(
            "company_id", "version", name="uq_accounting_chart_company_version"
        ),
        UniqueConstraint("company_id", "id", name="uq_accounting_chart_company_id"),
        Index(
            "uq_accounting_chart_one_active",
            "company_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    accounting_basis: Mapped[str] = mapped_column(String(40), nullable=False)
    source_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    effective_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    approved_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class Account(Base):
    __tablename__ = "accounting_accounts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "chart_version_id"],
            ["accounting_chart_versions.company_id", "accounting_chart_versions.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "classification IN ('asset','liability','equity','revenue','expense')",
            name="ck_accounting_accounts_classification",
        ),
        CheckConstraint(
            "normal_balance IN ('debit','credit')",
            name="ck_accounting_accounts_normal_balance",
        ),
        CheckConstraint(
            "status IN ('active','archived')", name="ck_accounting_accounts_status"
        ),
        CheckConstraint("length(btrim(code)) > 0", name="ck_accounting_accounts_code"),
        CheckConstraint("length(btrim(name)) > 0", name="ck_accounting_accounts_name"),
        UniqueConstraint(
            "company_id", "code", name="uq_accounting_accounts_company_code"
        ),
        UniqueConstraint("company_id", "id", name="uq_accounting_accounts_company_id"),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    chart_version_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(240), nullable=False)
    classification: Mapped[str] = mapped_column(String(16), nullable=False)
    normal_balance: Mapped[str] = mapped_column(String(6), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="active")
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AccountSourceIdentity(Base):
    __tablename__ = "accounting_account_source_identities"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "account_id"],
            ["accounting_accounts.company_id", "accounting_accounts.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "company_id",
            "source_system",
            "source_company_id",
            "source_account_id",
            name="uq_accounting_source_identity",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    source_system: Mapped[str] = mapped_column(String(40), nullable=False)
    source_company_id: Mapped[str] = mapped_column(String(160), nullable=False)
    source_account_id: Mapped[str] = mapped_column(String(160), nullable=False)
    source_code: Mapped[str] = mapped_column(String(80), nullable=False)
    source_type: Mapped[str] = mapped_column(String(80), nullable=False)
    source_subtype: Mapped[str | None] = mapped_column(String(80))
    source_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AccountingSourcePostingReceipt(Base):
    """Append-only receipt binding a governed source fact to a posted journal."""

    __tablename__ = "accounting_source_posting_receipts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            name="fk_accounting_source_receipts_branch",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('posted','reversed','reconciliation_required')",
            name="ck_accounting_source_receipts_status",
        ),
        CheckConstraint(
            "source_digest ~ '^[0-9a-f]{64}$'",
            name="ck_accounting_source_receipts_source_digest",
        ),
        CheckConstraint(
            "fact_digest ~ '^[0-9a-f]{64}$'",
            name="ck_accounting_source_receipts_fact_digest",
        ),
        UniqueConstraint(
            "company_id",
            "source_identity",
            name="uq_accounting_source_receipts_identity",
        ),
        UniqueConstraint(
            "company_id",
            "source_type",
            "source_id",
            "source_event_id",
            name="uq_accounting_source_receipts_source",
        ),
        UniqueConstraint(
            "company_id", "journal_id", name="uq_accounting_source_receipts_journal"
        ),
        Index(
            "ix_accounting_source_receipts_source",
            "company_id",
            "source_type",
            "source_id",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    branch_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    source_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    source_event_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    source_identity: Mapped[str] = mapped_column(String(256), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    fact_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    posting_rule_version: Mapped[str] = mapped_column(String(80), nullable=False)
    journal_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("accounting_journals.id", ondelete="RESTRICT"),
        nullable=False,
    )
    journal_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AccountingSourcePostingRuleVersion(Base):
    """Company-approved, effective-dated rule authority for source facts."""

    __tablename__ = "accounting_source_posting_rule_versions"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('invoice','invoice_manual_payment',"
            "'inventory_material_issue','payroll_commission_earning_authority',"
            "'timekeeping_job_labor','bill','vendor_credit','disbursement',"
            "'accounts_payable_bill_reversal',"
            "'accounts_payable_disbursement_reversal',"
            "'payment_receipt_capture','payment_refund','payment_settlement')",
            name="ck_accounting_source_rule_source_type",
        ),
        CheckConstraint(
            "event_type IN ('invoice.issued','invoice.manual_payment_recorded',"
            "'inventory.material_issued','payroll.commission_earning_approved',"
            "'timekeeping.job_work_clock_recorded',"
            "'accounts_payable.bill_approved',"
            "'accounts_payable.vendor_credit_issued',"
            "'accounts_payable.disbursement_applied','payment.receipt_captured',"
            "'accounts_payable.bill_reversed',"
            "'accounts_payable.disbursement_reversed',"
            "'payment.refund_succeeded','payment.settlement_received')",
            name="ck_accounting_source_rule_event_type",
        ),
        CheckConstraint(
            "(source_type = 'invoice' AND event_type = 'invoice.issued') OR "
            "(source_type = 'invoice_manual_payment' AND "
            "event_type = 'invoice.manual_payment_recorded') OR "
            "(source_type = 'inventory_material_issue' AND "
            "event_type = 'inventory.material_issued') OR "
            "(source_type = 'payroll_commission_earning_authority' AND "
            "event_type = 'payroll.commission_earning_approved') OR "
            "(source_type = 'timekeeping_job_labor' AND "
            "event_type = 'timekeeping.job_work_clock_recorded') OR "
            "(source_type = 'bill' AND "
            "event_type = 'accounts_payable.bill_approved') OR "
            "(source_type = 'vendor_credit' AND "
            "event_type = 'accounts_payable.vendor_credit_issued') OR "
            "(source_type = 'disbursement' AND "
            "event_type = 'accounts_payable.disbursement_applied') OR "
            "(source_type = 'accounts_payable_bill_reversal' AND "
            "event_type = 'accounts_payable.bill_reversed') OR "
            "(source_type = 'accounts_payable_disbursement_reversal' AND "
            "event_type = 'accounts_payable.disbursement_reversed') OR "
            "(source_type = 'payment_receipt_capture' AND "
            "event_type = 'payment.receipt_captured') OR "
            "(source_type = 'payment_refund' AND "
            "event_type = 'payment.refund_succeeded') OR "
            "(source_type = 'payment_settlement' AND "
            "event_type = 'payment.settlement_received')",
            name="ck_accounting_source_rule_pair",
        ),
        CheckConstraint(
            "lifecycle IN ('draft','approved','superseded','retired')",
            name="ck_accounting_source_rule_lifecycle",
        ),
        CheckConstraint(
            "effective_end IS NULL OR effective_end > effective_start",
            name="ck_accounting_source_rule_interval",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$'",
            name="ck_accounting_source_rule_currency",
        ),
        UniqueConstraint(
            "company_id",
            "source_type",
            "event_type",
            "rule_version",
            name="uq_accounting_source_rule_version",
        ),
        UniqueConstraint(
            "company_id", "id", name="uq_accounting_source_rule_company_id"
        ),
        UniqueConstraint(
            "company_id", "rule_digest", name="uq_accounting_source_rule_digest"
        ),
        UniqueConstraint(
            "supersedes_rule_id", name="uq_accounting_source_rule_supersedes"
        ),
        Index(
            "ix_accounting_source_rule_resolution",
            "company_id",
            "source_type",
            "event_type",
            "currency",
            "lifecycle",
            "effective_start",
            "effective_end",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_type: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(80), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    effective_start: Mapped[date] = mapped_column(Date, nullable=False)
    effective_end: Mapped[date | None] = mapped_column(Date)
    lifecycle: Mapped[str] = mapped_column(String(16), nullable=False)
    decision_evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    approved_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supersedes_rule_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("accounting_source_posting_rule_versions.id", ondelete="RESTRICT"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AccountingSourcePostingRuleLeg(Base):
    """Immutable account leg belonging to a source posting rule version."""

    __tablename__ = "accounting_source_posting_rule_legs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "rule_id"],
            [
                "accounting_source_posting_rule_versions.company_id",
                "accounting_source_posting_rule_versions.id",
            ],
            name="fk_accounting_source_rule_legs_rule",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "account_id"],
            ["accounting_accounts.company_id", "accounting_accounts.id"],
            name="fk_accounting_source_rule_legs_account",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "posting_side IN ('debit','credit')",
            name="ck_accounting_source_rule_leg_side",
        ),
        UniqueConstraint(
            "company_id",
            "rule_id",
            "component",
            name="uq_accounting_source_rule_leg_component",
        ),
        Index(
            "ix_accounting_source_rule_legs_rule",
            "company_id",
            "rule_id",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    rule_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    component: Mapped[str] = mapped_column(String(80), nullable=False)
    posting_side: Mapped[str] = mapped_column(String(8), nullable=False)
    account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class BankAccount(Base):
    """Provider-neutral bank identity mapped to one Accounting cash account."""

    __tablename__ = "accounting_bank_accounts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "ledger_account_id"],
            ["accounting_accounts.company_id", "accounting_accounts.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "account_type IN ('checking','savings','money_market','cash','other')",
            name="ck_accounting_bank_account_type",
        ),
        CheckConstraint(
            "status IN ('active','inactive')", name="ck_accounting_bank_account_status"
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_bank_account_currency"),
        CheckConstraint(
            "length(btrim(masked_identity)) > 0",
            name="ck_bank_account_masked_identity",
        ),
        CheckConstraint(
            "opening_balance IS NULL OR (opening_balance_date IS NOT NULL AND opening_balance_provenance <> '{}'::jsonb)",
            name="ck_bank_account_opening_provenance",
        ),
        UniqueConstraint(
            "company_id",
            "source_system",
            "source_account_id",
            name="uq_bank_account_source_identity",
        ),
        UniqueConstraint("company_id", "id", name="uq_bank_account_company_id"),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    ledger_account_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    institution_name: Mapped[str] = mapped_column(String(160), nullable=False)
    account_name: Mapped[str] = mapped_column(String(160), nullable=False)
    account_type: Mapped[str] = mapped_column(String(24), nullable=False)
    masked_identity: Mapped[str] = mapped_column(String(40), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    source_system: Mapped[str] = mapped_column(String(40), nullable=False)
    source_account_id: Mapped[str] = mapped_column(String(180), nullable=False)
    source_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    source_as_of: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    opening_balance: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    opening_balance_date: Mapped[date | None] = mapped_column(Date)
    opening_balance_provenance: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class BankProviderConnection(Base):
    """Tenant-scoped provider Item; plaintext access tokens never persist."""

    __tablename__ = "accounting_bank_provider_connections"
    __table_args__ = (
        CheckConstraint("provider IN ('plaid')", name="ck_bank_provider_identity"),
        CheckConstraint(
            "state IN ('pending_account_binding','active','login_required','revoked','error')",
            name="ck_bank_provider_state",
        ),
        UniqueConstraint(
            "company_id", "provider", "provider_item_id", name="uq_bank_provider_item"
        ),
        UniqueConstraint("company_id", "id", name="uq_bank_provider_company_id"),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    provider_item_id: Mapped[str] = mapped_column(String(180), nullable=False)
    institution_id: Mapped[str] = mapped_column(String(180), nullable=False)
    institution_name: Mapped[str] = mapped_column(String(160), nullable=False)
    token_key_id: Mapped[str] = mapped_column(String(80), nullable=False)
    token_nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    token_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    token_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    sync_cursor_nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    sync_cursor_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    sync_cursor_digest: Mapped[str | None] = mapped_column(String(64))
    selected_accounts: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    consent_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending_account_binding"
    )
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    revoked_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class BankProviderWebhookReceipt(Base):
    __tablename__ = "accounting_bank_provider_webhook_receipts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "connection_id"],
            [
                "accounting_bank_provider_connections.company_id",
                "accounting_bank_provider_connections.id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "company_id",
            "connection_id",
            "webhook_code",
            "body_digest",
            name="uq_bank_provider_webhook_replay",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    connection_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    provider_item_id: Mapped[str] = mapped_column(String(180), nullable=False)
    webhook_type: Mapped[str] = mapped_column(String(80), nullable=False)
    webhook_code: Mapped[str] = mapped_column(String(80), nullable=False)
    body_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class BankProviderBalanceSnapshot(Base):
    __tablename__ = "accounting_bank_provider_balance_snapshots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "bank_account_id"],
            ["accounting_bank_accounts.company_id", "accounting_bank_accounts.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "company_id",
            "bank_account_id",
            "source_as_of",
            "source_digest",
            name="uq_bank_provider_balance_evidence",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    bank_account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    current_balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    available_balance: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    source_as_of: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class BankProviderAccountBinding(Base):
    """Explicit provider crosswalk that preserves canonical account provenance."""

    __tablename__ = "accounting_bank_provider_account_bindings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "connection_id"],
            [
                "accounting_bank_provider_connections.company_id",
                "accounting_bank_provider_connections.id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "bank_account_id"],
            ["accounting_bank_accounts.company_id", "accounting_bank_accounts.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "company_id",
            "connection_id",
            "provider_account_id",
            name="uq_bank_provider_account_identity",
        ),
        UniqueConstraint(
            "company_id",
            "connection_id",
            "bank_account_id",
            name="uq_bank_provider_canonical_account",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    connection_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    provider_account_id: Mapped[str] = mapped_column(String(180), nullable=False)
    bank_account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class BankTransaction(Base):
    """Immutable source transaction identity with controlled pending-to-posted evolution."""

    __tablename__ = "accounting_bank_transactions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "bank_account_id"],
            ["accounting_bank_accounts.company_id", "accounting_bank_accounts.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "kind IN ('deposit','withdrawal','check','ach','merchant_settlement','fee','interest','refund','reversal','transfer','payroll','vendor_payment','owner_movement','other')",
            name="ck_bank_transaction_kind",
        ),
        CheckConstraint(
            "state IN ('pending','posted')", name="ck_bank_transaction_state"
        ),
        CheckConstraint(
            "direction IN ('inflow','outflow')", name="ck_bank_transaction_direction"
        ),
        CheckConstraint("amount > 0", name="ck_bank_transaction_positive_amount"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_bank_transaction_currency"),
        UniqueConstraint(
            "company_id",
            "bank_account_id",
            "source_system",
            "external_transaction_id",
            name="uq_bank_transaction_source_identity",
        ),
        UniqueConstraint("company_id", "id", name="uq_bank_transaction_company_id"),
        Index(
            "ix_bank_transaction_period", "company_id", "bank_account_id", "posted_date"
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    bank_account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    source_system: Mapped[str] = mapped_column(String(40), nullable=False)
    external_transaction_id: Mapped[str] = mapped_column(String(240), nullable=False)
    related_identity: Mapped[str | None] = mapped_column(String(240))
    group_key: Mapped[str | None] = mapped_column(String(240))
    source_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    source_as_of: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    posted_date: Mapped[date] = mapped_column(Date, nullable=False)
    effective_date: Mapped[date | None] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    direction: Mapped[str] = mapped_column(String(12), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    memo: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(12), nullable=False)
    prior_source_digest: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class BankTransactionMatch(Base):
    __tablename__ = "accounting_bank_transaction_matches"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "bank_transaction_id"],
            [
                "accounting_bank_transactions.company_id",
                "accounting_bank_transactions.id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "state IN ('matched','unmatched','ambiguous','review_required','ignored','transfer_candidate','reconciliation_only')",
            name="ck_bank_transaction_match_state",
        ),
        CheckConstraint(
            "NOT deterministic OR state = 'matched'",
            name="ck_bank_match_deterministic_state",
        ),
        UniqueConstraint(
            "company_id", "bank_transaction_id", name="uq_bank_match_transaction"
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    bank_transaction_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    state: Mapped[str] = mapped_column(String(28), nullable=False)
    target_type: Mapped[str | None] = mapped_column(String(48))
    target_identity: Mapped[str | None] = mapped_column(String(240))
    candidate_evidence: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    deterministic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reason_code: Mapped[str] = mapped_column(String(80), nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    decided_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class BankReconciliation(Base):
    __tablename__ = "accounting_bank_reconciliations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "bank_account_id"],
            ["accounting_bank_accounts.company_id", "accounting_bank_accounts.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "period_start <= period_end", name="ck_bank_reconciliation_period"
        ),
        CheckConstraint(
            "status IN ('draft','ready_to_submit','submitted_for_review','closed')",
            name="ck_bank_reconciliation_status",
        ),
        CheckConstraint(
            "status <> 'closed' OR (difference = 0 AND closed_at IS NOT NULL AND reviewer_user_id IS NOT NULL)",
            name="ck_bank_reconciliation_closed_integrity",
        ),
        CheckConstraint("version >= 1", name="ck_bank_reconciliation_version"),
        CheckConstraint(
            "status NOT IN ('submitted_for_review','closed') OR submitted_at IS NOT NULL",
            name="ck_bank_reconciliation_submission_integrity",
        ),
        UniqueConstraint(
            "company_id",
            "bank_account_id",
            "statement_identity",
            name="uq_bank_reconciliation_statement",
        ),
        UniqueConstraint("company_id", "id", name="uq_bank_reconciliation_company_id"),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    bank_account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    statement_identity: Mapped[str] = mapped_column(String(240), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    ending_balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    book_balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    cleared_total: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    outstanding_total: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    difference: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    cleared_transaction_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    outstanding_items: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    source_evidence: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    preparer_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    preparer_membership_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("memberships.id", ondelete="RESTRICT")
    )
    reviewer_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    prepared_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ControlAccountAssignment(Base):
    __tablename__ = "accounting_control_account_assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "account_id"],
            ["accounting_accounts.company_id", "accounting_accounts.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "control_role IN ('accounts_receivable','accounts_payable','bank_cash','undeposited_funds','payment_clearing','sales_tax_payable','inventory_asset','payroll_liability','opening_balance')",
            name="ck_accounting_control_role",
        ),
        UniqueConstraint(
            "company_id",
            "control_role",
            "qualifier",
            "effective_from",
            name="uq_accounting_control_assignment",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    control_role: Mapped[str] = mapped_column(String(32), nullable=False)
    qualifier: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date)
    approved_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )


class AccountingPeriod(Base):
    __tablename__ = "accounting_periods"
    __table_args__ = (
        CheckConstraint("start_date <= end_date", name="ck_accounting_period_dates"),
        CheckConstraint(
            "status IN ('open','closing','closed','reopened')",
            name="ck_accounting_period_status",
        ),
        UniqueConstraint(
            "company_id", "start_date", "end_date", name="uq_accounting_period_range"
        ),
        UniqueConstraint("company_id", "id", name="uq_accounting_period_company_id"),
        Index("ix_accounting_period_lookup", "company_id", "start_date", "end_date"),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="open")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class PeriodTransition(Base):
    __tablename__ = "accounting_period_transitions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "period_id"],
            ["accounting_periods.company_id", "accounting_periods.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "from_status IN ('open','closing','closed','reopened') AND to_status IN ('open','closing','closed','reopened') AND from_status <> to_status",
            name="ck_accounting_period_transition",
        ),
        UniqueConstraint(
            "company_id",
            "period_id",
            "from_version",
            name="uq_accounting_period_transition_version",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    period_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    from_status: Mapped[str] = mapped_column(String(12), nullable=False)
    to_status: Mapped[str] = mapped_column(String(12), nullable=False)
    from_version: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    requested_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    approved_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    evidence_digest: Mapped[str | None] = mapped_column(String(64))
    rejected_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    rejection_evidence_digest: Mapped[str | None] = mapped_column(String(64))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class Journal(Base):
    __tablename__ = "accounting_journals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "period_id"],
            ["accounting_periods.company_id", "accounting_periods.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "reversal_of_id"],
            ["accounting_journals.company_id", "accounting_journals.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "journal_type IN ('manual','automated','opening','reversal','corrective')",
            name="ck_accounting_journal_type",
        ),
        CheckConstraint(
            "status IN ('draft','prepared','approved','posted','rejected','cancelled')",
            name="ck_accounting_journal_status",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name="ck_accounting_journal_currency"
        ),
        CheckConstraint(
            "total_debits >= 0 AND total_credits >= 0",
            name="ck_accounting_journal_totals_nonnegative",
        ),
        CheckConstraint(
            "status <> 'posted' OR (total_debits > 0 AND total_debits = total_credits AND approved_by_user_id IS NOT NULL AND posted_at IS NOT NULL)",
            name="ck_accounting_journal_posted_balanced",
        ),
        CheckConstraint(
            "reversal_evidence_digest IS NULL OR "
            "(journal_type = 'reversal' AND reversal_evidence_digest ~ '^[0-9a-f]{64}$')",
            name="ck_accounting_journal_reversal_evidence",
        ),
        UniqueConstraint("company_id", "id", name="uq_accounting_journal_company_id"),
        UniqueConstraint(
            "company_id",
            "client_idempotency_key",
            name="uq_accounting_journal_client_key",
        ),
        UniqueConstraint(
            "company_id", "reversal_of_id", name="uq_accounting_journal_reversal"
        ),
        Index("ix_accounting_journal_period", "company_id", "period_id", "status"),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    period_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    journal_type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="draft")
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    total_debits: Mapped[Decimal] = mapped_column(
        Numeric(20, 4), nullable=False, default=Decimal(0)
    )
    total_credits: Mapped[Decimal] = mapped_column(
        Numeric(20, 4), nullable=False, default=Decimal(0)
    )
    source_system: Mapped[str] = mapped_column(String(80), nullable=False)
    source_type: Mapped[str] = mapped_column(String(80), nullable=False)
    source_identity: Mapped[str] = mapped_column(String(200), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    reversal_evidence_digest: Mapped[str | None] = mapped_column(String(64))
    posting_rule_version: Mapped[str] = mapped_column(String(80), nullable=False)
    client_idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    prepared_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    approved_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reversal_of_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AccountingOperation(Base):
    """Provider-neutral operational accounting register bound to a journal."""

    __tablename__ = "accounting_operations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "journal_id"],
            ["accounting_journals.company_id", "accounting_journals.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "related_operation_id"],
            ["accounting_operations.company_id", "accounting_operations.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "kind IN ('undeposited_receipt','deposit','card_account','card_charge','card_credit','card_payment','fixed_asset','depreciation','tax_accrual','tax_payment','inventory_valuation','inventory_purchase','inventory_usage','inventory_adjustment','job_cost','cutover_activation')",
            name="ck_accounting_operation_kind",
        ),
        CheckConstraint(
            "status IN ('draft','active','posted','reversed')",
            name="ck_accounting_operation_status",
        ),
        CheckConstraint("amount >= 0", name="ck_accounting_operation_amount"),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name="ck_accounting_operation_currency"
        ),
        UniqueConstraint("company_id", "id", name="uq_accounting_operation_company_id"),
        UniqueConstraint(
            "company_id", "kind", "reference", name="uq_accounting_operation_reference"
        ),
        Index(
            "ix_accounting_operation_company_kind_date",
            "company_id",
            "kind",
            "effective_date",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    reference: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    journal_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    related_operation_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    payload: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    provenance: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class JournalLine(Base):
    __tablename__ = "accounting_journal_lines"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "journal_id"],
            ["accounting_journals.company_id", "accounting_journals.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "account_id"],
            ["accounting_accounts.company_id", "accounting_accounts.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0)",
            name="ck_accounting_line_one_side",
        ),
        UniqueConstraint("journal_id", "ordinal", name="uq_accounting_line_ordinal"),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    journal_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    branch_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    debit: Mapped[Decimal] = mapped_column(
        Numeric(20, 4), nullable=False, default=Decimal(0)
    )
    credit: Mapped[Decimal] = mapped_column(
        Numeric(20, 4), nullable=False, default=Decimal(0)
    )
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class JournalApproval(Base):
    __tablename__ = "accounting_journal_approvals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "journal_id"],
            ["accounting_journals.company_id", "accounting_journals.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "approval_type IN ('journal','period_reopen','opening_state','reconciliation')",
            name="ck_accounting_approval_type",
        ),
        UniqueConstraint(
            "company_id",
            "journal_id",
            "approval_type",
            name="uq_accounting_journal_approval",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    journal_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    approval_type: Mapped[str] = mapped_column(String(24), nullable=False)
    approved_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class PostingSource(Base):
    __tablename__ = "accounting_posting_sources"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "journal_id"],
            ["accounting_journals.company_id", "accounting_journals.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "company_id",
            "source_system",
            "source_type",
            "source_identity",
            "posting_rule_version",
            name="uq_accounting_posting_source",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    journal_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    source_system: Mapped[str] = mapped_column(String(80), nullable=False)
    source_type: Mapped[str] = mapped_column(String(80), nullable=False)
    source_identity: Mapped[str] = mapped_column(String(200), nullable=False)
    posting_rule_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    correlation_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class PostingFailure(Base):
    __tablename__ = "accounting_posting_failures"
    __table_args__ = (
        CheckConstraint(
            "length(btrim(error_code)) > 0", name="ck_accounting_failure_code"
        ),
        Index(
            "ix_accounting_failure_source",
            "company_id",
            "source_system",
            "source_type",
            "source_identity",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_system: Mapped[str] = mapped_column(String(80), nullable=False)
    source_type: Mapped[str] = mapped_column(String(80), nullable=False)
    source_identity: Mapped[str] = mapped_column(String(200), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    error_code: Mapped[str] = mapped_column(String(80), nullable=False)
    correlation_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    details: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    failed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class OpeningControlPackage(Base):
    """Immutable cutoff control evidence before governed opening application."""

    __tablename__ = "accounting_opening_control_packages"
    __table_args__ = (
        CheckConstraint(
            "status IN ('REVIEW_REQUIRED','READY_FOR_APPROVAL','APPROVED','APPLIED')",
            name="ck_opening_control_package_status",
        ),
        CheckConstraint(
            "total_debits >= 0 AND total_credits >= 0",
            name="ck_opening_control_package_totals",
        ),
        CheckConstraint("version >= 1", name="ck_opening_control_package_version"),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "package_identity",
            name="uq_opening_control_package_identity",
        ),
        UniqueConstraint(
            "company_id", "id", name="uq_opening_control_package_company_id"
        ),
        Index("ix_opening_control_package_cutoff", "company_id", "cutoff_at", "status"),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    realm_id: Mapped[str] = mapped_column(String(160), nullable=False)
    package_identity: Mapped[str] = mapped_column(String(200), nullable=False)
    source_version: Mapped[str] = mapped_column(String(80), nullable=False)
    cutoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cutoff_timezone: Mapped[str] = mapped_column(String(80), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    source_as_of: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    source_manifest_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    total_debits: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    total_credits: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    ar_control_balance: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    ar_subledger_balance: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    ap_control_balance: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    ap_subledger_balance: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    evidence_snapshot: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    prepared_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    approved_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    applied_journal_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("accounting_journals.id", ondelete="RESTRICT")
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OpeningControlException(Base):
    __tablename__ = "accounting_opening_control_exceptions"
    __table_args__ = (
        CheckConstraint(
            "disposition IN ('MATCHED','SOURCE_ONLY','ACP_ONLY','AMOUNT_DIFFERENCE',"
            "'DATE_CUTOFF_DIFFERENCE','DUPLICATE','MISSING_LINK','REVIEW_REQUIRED')",
            name="ck_opening_control_exception_disposition",
        ),
        ForeignKeyConstraint(
            ["company_id", "package_id"],
            [
                "accounting_opening_control_packages.company_id",
                "accounting_opening_control_packages.id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "company_id",
            "package_id",
            "exception_identity",
            name="uq_opening_control_exception_identity",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    package_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    exception_identity: Mapped[str] = mapped_column(String(200), nullable=False)
    control_family: Mapped[str] = mapped_column(String(32), nullable=False)
    disposition: Mapped[str] = mapped_column(String(32), nullable=False)
    source_identity: Mapped[str | None] = mapped_column(String(200))
    native_identity: Mapped[str | None] = mapped_column(String(200))
    source_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    native_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AccountingSourcePopulation(Base):
    """Immutable, versioned manifest for an admitted accounting source population."""

    __tablename__ = "accounting_source_populations"
    __table_args__ = (
        CheckConstraint(
            "record_count >= 0", name="ck_accounting_source_population_count"
        ),
        CheckConstraint(
            "status IN ('sealed','superseded','withdrawn')",
            name="ck_accounting_source_population_status",
        ),
        CheckConstraint(
            "manifest_digest ~ '^[0-9a-f]{64}$' AND evidence_digest ~ '^[0-9a-f]{64}$'",
            name="ck_accounting_source_population_digests",
        ),
        UniqueConstraint(
            "company_id",
            "source_system",
            "population_key",
            "version",
            name="uq_accounting_source_population_version",
        ),
        UniqueConstraint(
            "company_id", "id", name="uq_accounting_source_population_company"
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_system: Mapped[str] = mapped_column(String(80), nullable=False)
    population_key: Mapped[str] = mapped_column(String(160), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    record_count: Mapped[int] = mapped_column(Integer, nullable=False)
    manifest_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="sealed")
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AccountingOperationalException(Base):
    """Durable exception with an explicit, bounded operational restriction."""

    __tablename__ = "accounting_operational_exceptions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "population_id"],
            [
                "accounting_source_populations.company_id",
                "accounting_source_populations.id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "period_id"],
            ["accounting_periods.company_id", "accounting_periods.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('open','held','recommended','resolved','rejected')",
            name="ck_accounting_operational_exception_status",
        ),
        CheckConstraint(
            "severity IN ('information','warning','blocking')",
            name="ck_accounting_operational_exception_severity",
        ),
        CheckConstraint(
            "operation_restriction IN ('none','source_identity','family','period_close')",
            name="ck_accounting_operational_exception_restriction",
        ),
        CheckConstraint(
            "(operation_restriction = 'period_close' AND period_id IS NOT NULL) OR "
            "(operation_restriction <> 'period_close' AND period_id IS NULL)",
            name="ck_accounting_operational_exception_period_scope",
        ),
        CheckConstraint(
            "(amount IS NULL AND currency IS NULL) OR "
            "(amount IS NOT NULL AND currency ~ '^[A-Z]{3}$')",
            name="ck_accounting_operational_exception_money",
        ),
        CheckConstraint(
            "evidence_digest ~ '^[0-9a-f]{64}$' AND "
            "(recommendation_digest IS NULL OR recommendation_digest ~ '^[0-9a-f]{64}$') AND "
            "(resolution_digest IS NULL OR resolution_digest ~ '^[0-9a-f]{64}$')",
            name="ck_accounting_operational_exception_digests",
        ),
        CheckConstraint(
            "(status <> 'recommended' OR recommendation IS NOT NULL) AND "
            "(status NOT IN ('resolved','rejected') OR "
            "(resolution IS NOT NULL AND resolution_digest IS NOT NULL AND resolved_by_user_id IS NOT NULL))",
            name="ck_accounting_operational_exception_evidence",
        ),
        UniqueConstraint(
            "company_id",
            "population_id",
            "exception_identity",
            name="uq_accounting_operational_exception_identity",
        ),
        Index(
            "ix_accounting_operational_exception_open",
            "company_id",
            "status",
            "family",
        ),
        Index(
            "ix_accounting_operational_exception_period_close",
            "company_id",
            "period_id",
            "status",
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    population_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    period_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    exception_identity: Mapped[str] = mapped_column(String(200), nullable=False)
    family: Mapped[str] = mapped_column(String(80), nullable=False)
    classification: Mapped[str] = mapped_column(String(80), nullable=False)
    severity: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open")
    operation_restriction: Mapped[str] = mapped_column(String(32), nullable=False)
    source_identity: Mapped[str | None] = mapped_column(String(200))
    native_identity: Mapped[str | None] = mapped_column(String(200))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    currency: Mapped[str | None] = mapped_column(String(3))
    description: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    recommendation: Mapped[str | None] = mapped_column(Text)
    recommendation_digest: Mapped[str | None] = mapped_column(String(64))
    recommended_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    resolution: Mapped[str | None] = mapped_column(Text)
    resolution_digest: Mapped[str | None] = mapped_column(String(64))
    resolved_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
