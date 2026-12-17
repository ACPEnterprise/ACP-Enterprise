"""Append-only evidence for governed QBO Deposit and Transfer bindings."""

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


class QboHistoricalCashEvidenceAdmission(Base):
    """One exact non-posting Deposit or Transfer evidence admission."""

    __tablename__ = "qbo_historical_cash_evidence_admissions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "primary_account_id"],
            ["accounting_accounts.company_id", "accounting_accounts.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "family IN ('deposit','transfer')",
            name="ck_qbo_historical_cash_evidence_family",
        ),
        CheckConstraint(
            "status = 'BOUND_SOURCE_EVIDENCE_NO_POSTING'",
            name="ck_qbo_historical_cash_evidence_status",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$' AND total_amount > 0 AND leg_count > 0",
            name="ck_qbo_historical_cash_evidence_amounts",
        ),
        CheckConstraint(
            "length(source_digest) = 64 AND length(duplicate_register_digest) = 64 "
            "AND length(account_authority_digest) = 64 "
            "AND length(authority_digest) = 64 AND length(evidence_digest) = 64",
            name="ck_qbo_historical_cash_evidence_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "family",
            "provider_transaction_id",
            name="uq_qbo_historical_cash_evidence_source",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "family",
            "provider_transaction_id",
            "provider_version",
            name="uq_qbo_historical_cash_evidence_revision",
        ),
        UniqueConstraint(
            "company_id", "id", name="uq_qbo_historical_cash_evidence_scope"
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
    family: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_transaction_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    primary_account_source_identity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("accounting_account_source_identities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    primary_account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    leg_count: Mapped[int] = mapped_column(Integer, nullable=False)
    duplicate_disposition: Mapped[str] = mapped_column(String(64), nullable=False)
    related_provider_transaction_id: Mapped[str | None] = mapped_column(
        String(191)
    )
    duplicate_register_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    account_authority_digest: Mapped[str] = mapped_column(String(64), nullable=False)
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


class QboHistoricalCashEvidenceLeg(Base):
    """Exact mapped source leg for an admitted Deposit or Transfer."""

    __tablename__ = "qbo_historical_cash_evidence_legs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "admission_id"],
            [
                "qbo_historical_cash_evidence_admissions.company_id",
                "qbo_historical_cash_evidence_admissions.id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "account_id"],
            ["accounting_accounts.company_id", "accounting_accounts.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "position > 0 AND amount > 0 AND direction IN ('in','out')",
            name="ck_qbo_historical_cash_evidence_leg_values",
        ),
        CheckConstraint(
            "length(account_mapping_digest) = 64 AND length(leg_digest) = 64",
            name="ck_qbo_historical_cash_evidence_leg_digests",
        ),
        UniqueConstraint(
            "admission_id", "position", name="uq_qbo_historical_cash_evidence_leg_position"
        ),
        UniqueConstraint(
            "admission_id", "source_line_id", name="uq_qbo_historical_cash_evidence_leg_source"
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    admission_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    source_line_id: Mapped[str] = mapped_column(String(191), nullable=False)
    source_account_id: Mapped[str] = mapped_column(String(191), nullable=False)
    account_source_identity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("accounting_account_source_identities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    account_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    linked_transaction_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    account_mapping_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    leg_digest: Mapped[str] = mapped_column(String(64), nullable=False)


class QboHistoricalCashEvidenceHold(Base):
    """Record-level hold that does not block independent evidence."""

    __tablename__ = "qbo_historical_cash_evidence_holds"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "family IN ('deposit','transfer')",
            name="ck_qbo_historical_cash_evidence_hold_family",
        ),
        CheckConstraint(
            "length(source_digest) = 64 AND length(authority_digest) = 64 "
            "AND length(hold_digest) = 64",
            name="ck_qbo_historical_cash_evidence_hold_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "family",
            "provider_transaction_id",
            "provider_version",
            "source_digest",
            name="uq_qbo_historical_cash_evidence_hold_revision",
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
    family: Mapped[str] = mapped_column(String(16), nullable=False)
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
