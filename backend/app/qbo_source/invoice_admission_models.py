"""Append-only evidence for exact QBO-to-native historical Invoice bindings."""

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


class QboHistoricalInvoiceAdmission(Base):
    """One exact, non-posting QBO binding to an existing native Invoice."""

    __tablename__ = "qbo_historical_invoice_admissions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "native_invoice_id"],
            ["invoices.company_id", "invoices.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status = 'BOUND_EXISTING_NATIVE_EVIDENCE'",
            name="ck_qbo_historical_invoice_admission_status",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$' AND total_amount >= 0 AND open_amount >= 0 "
            "AND tax_amount >= 0 AND line_count > 0",
            name="ck_qbo_historical_invoice_admission_amounts",
        ),
        CheckConstraint(
            "length(source_digest) = 64 AND length(crosswalk_receipt_digest) = 64 "
            "AND length(crosswalk_binding_digest) = 64 "
            "AND length(line_authority_digest) = 64 "
            "AND length(authority_digest) = 64 AND length(evidence_digest) = 64",
            name="ck_qbo_historical_invoice_admission_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_invoice_id",
            "provider_version",
            name="uq_qbo_historical_invoice_admission_source_revision",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_invoice_id",
            name="uq_qbo_historical_invoice_admission_source",
        ),
        UniqueConstraint(
            "company_id",
            "native_invoice_id",
            name="uq_qbo_historical_invoice_admission_native",
        ),
        UniqueConstraint(
            "company_id", "id", name="uq_qbo_historical_invoice_admission_scope"
        ),
        Index(
            "ix_qbo_historical_invoice_admission_company_date",
            "company_id",
            "branch_id",
            "invoice_date",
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
    provider_invoice_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    native_invoice_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    native_customer_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    native_location_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    native_job_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    hcp_invoice_id: Mapped[str] = mapped_column(String(191), nullable=False)
    qbo_customer_id: Mapped[str] = mapped_column(String(191), nullable=False)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    open_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    crosswalk_receipt_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    crosswalk_binding_digest: Mapped[str] = mapped_column(String(64), nullable=False)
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


class QboHistoricalInvoiceLineEvidence(Base):
    """Exact provider line and current QBO Item -> native revenue account evidence."""

    __tablename__ = "qbo_historical_invoice_line_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "admission_id"],
            [
                "qbo_historical_invoice_admissions.company_id",
                "qbo_historical_invoice_admissions.id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "income_account_id"],
            ["accounting_accounts.company_id", "accounting_accounts.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "position > 0 AND amount >= 0 AND quantity > 0 AND unit_price >= 0",
            name="ck_qbo_historical_invoice_line_amounts",
        ),
        CheckConstraint(
            "length(item_source_digest) = 64 AND length(mapping_digest) = 64",
            name="ck_qbo_historical_invoice_line_digests",
        ),
        UniqueConstraint(
            "admission_id", "position", name="uq_qbo_historical_invoice_line_position"
        ),
        UniqueConstraint(
            "admission_id",
            "source_line_id",
            name="uq_qbo_historical_invoice_line_source",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    admission_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    realm_id: Mapped[str] = mapped_column(String(160), nullable=False)
    source_line_id: Mapped[str] = mapped_column(String(191), nullable=False)
    source_item_id: Mapped[str] = mapped_column(String(191), nullable=False)
    item_provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    item_source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    income_account_source_identity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("accounting_account_source_identities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    income_account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    mapping_digest: Mapped[str] = mapped_column(String(64), nullable=False)


class QboHistoricalInvoiceHold(Base):
    """Record-level hold; it never blocks independently admissible Invoices."""

    __tablename__ = "qbo_historical_invoice_holds"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "length(source_digest) = 64 AND length(authority_digest) = 64 "
            "AND length(hold_digest) = 64",
            name="ck_qbo_historical_invoice_hold_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_invoice_id",
            "provider_version",
            "source_digest",
            name="uq_qbo_historical_invoice_hold_revision",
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
    provider_invoice_id: Mapped[str] = mapped_column(String(191), nullable=False)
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
