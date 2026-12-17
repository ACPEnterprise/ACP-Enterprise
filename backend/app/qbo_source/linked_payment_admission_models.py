"""Append-only evidence for exact QBO linked-payment bindings."""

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


class QboHistoricalLinkedPaymentAdmission(Base):
    """One exact source revision bound to existing native receipt evidence."""

    __tablename__ = "qbo_historical_linked_payment_admissions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "native_receipt_id"],
            ["payment_receipts.company_id", "payment_receipts.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status = 'BOUND_EXISTING_NATIVE_RECEIPT_EVIDENCE'",
            name="ck_qbo_linked_payment_admission_status",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$' AND total_amount > 0 "
            "AND application_count > 0 AND unapplied_amount = 0",
            name="ck_qbo_linked_payment_admission_amounts",
        ),
        CheckConstraint(
            "length(source_digest) = 64 AND length(binding_receipt_digest) = 64 "
            "AND length(invoice_crosswalk_digest) = 64 "
            "AND length(duplicate_exclusion_digest) = 64 "
            "AND length(application_set_digest) = 64 "
            "AND length(authority_digest) = 64 AND length(evidence_digest) = 64",
            name="ck_qbo_linked_payment_admission_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_payment_id",
            name="uq_qbo_linked_payment_admission_source",
        ),
        UniqueConstraint(
            "company_id",
            "native_receipt_id",
            name="uq_qbo_linked_payment_admission_receipt",
        ),
        UniqueConstraint(
            "company_id", "id", name="uq_qbo_linked_payment_admission_scope"
        ),
        Index(
            "ix_qbo_linked_payment_admission_company_date",
            "company_id",
            "branch_id",
            "payment_date",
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
    provider_payment_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    qbo_customer_id: Mapped[str] = mapped_column(String(191), nullable=False)
    native_receipt_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    native_customer_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    unapplied_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    application_count: Mapped[int] = mapped_column(Integer, nullable=False)
    binding_receipt_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    invoice_crosswalk_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    duplicate_exclusion_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    application_set_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    authority_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(56), nullable=False)
    admitted_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    admitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class QboHistoricalLinkedPaymentApplicationEvidence(Base):
    """One exact QBO application tied to existing native application evidence."""

    __tablename__ = "qbo_historical_linked_payment_applications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "admission_id"],
            [
                "qbo_historical_linked_payment_admissions.company_id",
                "qbo_historical_linked_payment_admissions.id",
            ],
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
        ForeignKeyConstraint(
            ["company_id", "native_invoice_id"],
            ["invoices.company_id", "invoices.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "position > 0 AND amount > 0 AND length(application_digest) = 64 "
            "AND length(native_application_evidence_digest) = 64",
            name="ck_qbo_linked_payment_application_evidence",
        ),
        UniqueConstraint(
            "admission_id", "position", name="uq_qbo_linked_payment_application_position"
        ),
        UniqueConstraint(
            "admission_id",
            "provider_invoice_id",
            name="uq_qbo_linked_payment_application_invoice",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    admission_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_invoice_id: Mapped[str] = mapped_column(String(191), nullable=False)
    invoice_admission_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    native_invoice_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    native_receipt_event_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    application_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    native_application_evidence_digest: Mapped[str] = mapped_column(
        String(64), nullable=False
    )


class QboHistoricalLinkedPaymentHold(Base):
    """Record-level hold that does not block independent linked payments."""

    __tablename__ = "qbo_historical_linked_payment_holds"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "length(source_digest) = 64 AND length(authority_digest) = 64 "
            "AND length(hold_digest) = 64",
            name="ck_qbo_linked_payment_hold_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_payment_id",
            "provider_version",
            "source_digest",
            name="uq_qbo_linked_payment_hold_revision",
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
    provider_payment_id: Mapped[str] = mapped_column(String(191), nullable=False)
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
