"""Immutable, non-posting QBO customer-credit/refund evidence."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class QboHistoricalCreditRefundAdmission(Base):
    __tablename__ = "qbo_historical_credit_refund_admissions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "invoice_admission_id"],
            [
                "qbo_historical_invoice_admissions.company_id",
                "qbo_historical_invoice_admissions.id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "source_family IN ('credit_memo','refund_receipt')",
            name="ck_qbo_credit_refund_family",
        ),
        CheckConstraint(
            "status = 'BOUND_EXISTING_NATIVE_EVIDENCE'",
            name="ck_qbo_credit_refund_status",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$' AND total_amount > 0 AND allocation_amount > 0 AND line_count > 0",
            name="ck_qbo_credit_refund_amounts",
        ),
        CheckConstraint(
            "length(source_digest)=64 AND length(binding_receipt_digest)=64 AND length(binding_digest)=64 AND length(duplicate_exclusion_digest)=64 AND length(line_authority_digest)=64 AND length(authority_digest)=64 AND length(evidence_digest)=64",
            name="ck_qbo_credit_refund_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "source_family",
            "provider_transaction_id",
            name="uq_qbo_credit_refund_source",
        ),
        UniqueConstraint(
            "company_id",
            "native_effect_id",
            "source_family",
            name="uq_qbo_credit_refund_native_effect",
        ),
        UniqueConstraint("company_id", "id", name="uq_qbo_credit_refund_scope"),
        Index(
            "ix_qbo_credit_refund_company_date",
            "company_id",
            "branch_id",
            "transaction_date",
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
    realm_id: Mapped[str] = mapped_column(String(160), nullable=False)
    source_family: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_transaction_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    qbo_customer_id: Mapped[str] = mapped_column(String(191), nullable=False)
    qbo_invoice_id: Mapped[str] = mapped_column(String(191), nullable=False)
    invoice_admission_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    native_invoice_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    native_customer_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    native_effect_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    allocation_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    binding_receipt_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    binding_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    duplicate_exclusion_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    line_authority_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    authority_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(48), nullable=False)
    admitted_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    admitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class QboHistoricalCreditRefundLineEvidence(Base):
    __tablename__ = "qbo_historical_credit_refund_lines"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "admission_id"],
            [
                "qbo_historical_credit_refund_admissions.company_id",
                "qbo_historical_credit_refund_admissions.id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "income_account_id"],
            ["accounting_accounts.company_id", "accounting_accounts.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "position > 0 AND amount > 0 AND quantity > 0 AND unit_price >= 0 AND length(item_source_digest)=64 AND length(mapping_digest)=64",
            name="ck_qbo_credit_refund_line_evidence",
        ),
        UniqueConstraint(
            "admission_id", "position", name="uq_qbo_credit_refund_line_position"
        ),
        UniqueConstraint(
            "admission_id", "source_line_id", name="uq_qbo_credit_refund_line_source"
        ),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    admission_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    source_line_id: Mapped[str] = mapped_column(String(191), nullable=False)
    source_item_id: Mapped[str] = mapped_column(String(191), nullable=False)
    item_provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    item_source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    income_account_source_identity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("accounting_account_source_identities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    income_account_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    mapping_digest: Mapped[str] = mapped_column(String(64), nullable=False)


class QboHistoricalCreditRefundHold(Base):
    __tablename__ = "qbo_historical_credit_refund_holds"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "source_family IN ('credit_memo','refund_receipt') AND length(source_digest)=64 AND length(authority_digest)=64 AND length(hold_digest)=64",
            name="ck_qbo_credit_refund_hold",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "source_family",
            "provider_transaction_id",
            "provider_version",
            "source_digest",
            name="uq_qbo_credit_refund_hold_revision",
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
    realm_id: Mapped[str] = mapped_column(String(160), nullable=False)
    source_family: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_transaction_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(120), nullable=False)
    reason_detail: Mapped[str] = mapped_column(Text, nullable=False)
    authority_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    hold_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    held_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    held_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
