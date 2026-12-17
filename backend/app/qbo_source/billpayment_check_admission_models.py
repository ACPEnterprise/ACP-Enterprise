"""Immutable QBO BillPayment/Check evidence; never AP or ledger postings."""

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
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class QboHistoricalBillPaymentCheckAdmission(Base):
    __tablename__ = "qbo_historical_billpayment_check_admissions"
    __table_args__ = (
        ForeignKeyConstraint(["company_id", "branch_id"], ["branches.company_id", "branches.id"], ondelete="RESTRICT"),
        CheckConstraint("family IN ('bill_payment','check')", name="ck_qbo_bp_check_family"),
        CheckConstraint("status = 'BOUND_SOURCE_EVIDENCE_NO_POSTING'", name="ck_qbo_bp_check_status"),
        CheckConstraint("amount > 0 AND allocation_count > 0 AND currency ~ '^[A-Z]{3}$'", name="ck_qbo_bp_check_amount"),
        CheckConstraint("length(source_digest)=64 AND length(binding_digest)=64 AND length(evidence_digest)=64", name="ck_qbo_bp_check_digests"),
        UniqueConstraint("company_id", "realm_id", "family", "provider_transaction_id", name="uq_qbo_bp_check_source"),
        UniqueConstraint("company_id", "native_disbursement_id", name="uq_qbo_bp_check_disbursement"),
        UniqueConstraint("company_id", "id", name="uq_qbo_bp_check_scope"),
    )
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    branch_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    realm_id: Mapped[str] = mapped_column(String(160), nullable=False)
    family: Mapped[str] = mapped_column(String(24), nullable=False)
    provider_transaction_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    native_vendor_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    native_disbursement_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    native_payment_account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    instrument: Mapped[str] = mapped_column(String(40), nullable=False)
    allocation_count: Mapped[int] = mapped_column(Integer, nullable=False)
    binding_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(48), nullable=False)
    admitted_by_user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    admitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class QboHistoricalBillPaymentAllocationEvidence(Base):
    __tablename__ = "qbo_historical_billpayment_allocations"
    __table_args__ = (
        ForeignKeyConstraint(["company_id", "admission_id"], ["qbo_historical_billpayment_check_admissions.company_id", "qbo_historical_billpayment_check_admissions.id"], ondelete="RESTRICT"),
        CheckConstraint("position > 0 AND amount > 0 AND length(evidence_digest)=64", name="ck_qbo_bp_allocation"),
        UniqueConstraint("admission_id", "position", name="uq_qbo_bp_allocation_position"),
        UniqueConstraint("admission_id", "provider_bill_id", name="uq_qbo_bp_allocation_bill"),
    )
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    admission_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_bill_id: Mapped[str] = mapped_column(String(191), nullable=False)
    native_bill_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)


class QboHistoricalBillPaymentCheckHold(Base):
    __tablename__ = "qbo_historical_billpayment_check_holds"
    __table_args__ = (
        ForeignKeyConstraint(["company_id", "branch_id"], ["branches.company_id", "branches.id"], ondelete="RESTRICT"),
        CheckConstraint("length(source_digest)=64 AND length(authority_digest)=64 AND length(hold_digest)=64", name="ck_qbo_bp_check_hold_digests"),
        UniqueConstraint("company_id", "realm_id", "family", "provider_transaction_id", "provider_version", "source_digest", name="uq_qbo_bp_check_hold_revision"),
    )
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    branch_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    realm_id: Mapped[str] = mapped_column(String(160), nullable=False)
    family: Mapped[str] = mapped_column(String(24), nullable=False)
    provider_transaction_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    authority_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    hold_code: Mapped[str] = mapped_column(String(100), nullable=False)
    hold_detail: Mapped[str] = mapped_column(Text, nullable=False)
    hold_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    recorded_by_user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
