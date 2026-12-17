"""Immutable, non-posting QBO dimension, master and commitment evidence."""

from datetime import date, datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

FAMILIES = (
    "item",
    "class",
    "department",
    "term",
    "payment_method",
    "tax_agency",
    "employee",
    "purchase_order",
    "time_activity",
)
_FAMILY_SQL = ",".join(f"'{value}'" for value in FAMILIES)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class QboHistoricalDimensionMasterAdmission(Base):
    __tablename__ = "qbo_historical_dimension_master_admissions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            f"family IN ({_FAMILY_SQL})", name="ck_qbo_dimension_master_family"
        ),
        CheckConstraint(
            "status='BOUND_SOURCE_EVIDENCE_NO_POSTING'",
            name="ck_qbo_dimension_master_status",
        ),
        CheckConstraint(
            "length(source_digest)=64 AND length(binding_receipt_digest)=64 AND length(mapping_digest)=64 AND length(duplicate_exclusion_digest)=64 AND length(authority_digest)=64 AND length(evidence_digest)=64",
            name="ck_qbo_dimension_master_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "family",
            "provider_record_id",
            name="uq_qbo_dimension_master_source",
        ),
        UniqueConstraint("company_id", "id", name="uq_qbo_dimension_master_scope"),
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
    family: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_record_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    source_effective_date: Mapped[date | None] = mapped_column(Date)
    currency: Mapped[str | None] = mapped_column(String(3))
    parent_source_id: Mapped[str | None] = mapped_column(String(191))
    native_target_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    binding_receipt_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    mapping_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    duplicate_exclusion_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    authority_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(48), nullable=False)
    admitted_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    admitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class QboHistoricalDimensionMasterHold(Base):
    __tablename__ = "qbo_historical_dimension_master_holds"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            f"family IN ({_FAMILY_SQL})", name="ck_qbo_dimension_master_hold_family"
        ),
        CheckConstraint(
            "length(source_digest)=64 AND length(authority_digest)=64 AND length(hold_digest)=64",
            name="ck_qbo_dimension_master_hold_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "family",
            "provider_record_id",
            "provider_version",
            "source_digest",
            name="uq_qbo_dimension_master_hold_revision",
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
    family: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_record_id: Mapped[str] = mapped_column(String(191), nullable=False)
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
