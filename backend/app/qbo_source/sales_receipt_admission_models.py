"""Append-only, non-posting evidence for historical QBO SalesReceipts."""

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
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


class QboHistoricalSalesReceiptAdmission(Base):
    __tablename__ = "qbo_historical_sales_receipt_admissions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status = 'BOUND_SOURCE_EVIDENCE_NO_POSTING'",
            name="ck_qbo_sales_receipt_status",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$' AND total_amount > 0 AND line_count > 0",
            name="ck_qbo_sales_receipt_amounts",
        ),
        CheckConstraint(
            "length(source_digest)=64 AND length(binding_receipt_digest)=64 "
            "AND length(binding_digest)=64 AND length(account_authority_digest)=64 "
            "AND length(duplicate_exclusion_digest)=64 AND length(payment_link_digest)=64 "
            "AND length(authority_digest)=64 AND length(evidence_digest)=64",
            name="ck_qbo_sales_receipt_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_transaction_id",
            name="uq_qbo_sales_receipt_source",
        ),
        UniqueConstraint("company_id", "id", name="uq_qbo_sales_receipt_scope"),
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
    provider_transaction_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    source_customer_id: Mapped[str] = mapped_column(String(191), nullable=False)
    customer_source_identity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("customer_source_identities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    customer_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    service_location_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    job_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    deposit_account_source_id: Mapped[str] = mapped_column(String(191), nullable=False)
    deposit_account_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    payment_method_source_id: Mapped[str] = mapped_column(String(191), nullable=False)
    deposit_reference_id: Mapped[str] = mapped_column(String(191), nullable=False)
    binding_receipt_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    binding_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    account_authority_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    duplicate_exclusion_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    payment_link_digest: Mapped[str] = mapped_column(String(64), nullable=False)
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


class QboHistoricalSalesReceiptLineEvidence(Base):
    __tablename__ = "qbo_historical_sales_receipt_lines"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "admission_id"],
            [
                "qbo_historical_sales_receipt_admissions.company_id",
                "qbo_historical_sales_receipt_admissions.id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "position > 0 AND amount > 0", name="ck_qbo_sales_receipt_line_values"
        ),
        CheckConstraint(
            "length(item_authority_digest)=64 AND length(account_mapping_digest)=64 "
            "AND length(tax_mapping_digest)=64 AND length(line_digest)=64",
            name="ck_qbo_sales_receipt_line_digests",
        ),
        UniqueConstraint(
            "admission_id", "position", name="uq_qbo_sales_receipt_line_position"
        ),
        UniqueConstraint(
            "admission_id", "source_line_id", name="uq_qbo_sales_receipt_line_source"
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
    source_income_account_id: Mapped[str] = mapped_column(String(191), nullable=False)
    income_account_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    description: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    source_tax_code_id: Mapped[str] = mapped_column(String(191), nullable=False)
    tax_account_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    item_authority_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    account_mapping_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    tax_mapping_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    line_digest: Mapped[str] = mapped_column(String(64), nullable=False)


class QboHistoricalSalesReceiptHold(Base):
    __tablename__ = "qbo_historical_sales_receipt_holds"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "length(source_digest)=64 AND length(authority_digest)=64 AND length(hold_digest)=64",
            name="ck_qbo_sales_receipt_hold_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_transaction_id",
            "provider_version",
            "source_digest",
            name="uq_qbo_sales_receipt_hold_revision",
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
