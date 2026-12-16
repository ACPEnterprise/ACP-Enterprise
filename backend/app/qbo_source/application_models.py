from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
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


class QboNativeApplicationRecord(Base):
    """Append-only disposition for one acquired QBO record revision."""

    __tablename__ = "qbo_native_application_records"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "disposition IN ('APPLIED','BOUND','QUARANTINED',"
            "'PROVIDER_UNAVAILABLE','UNSUPPORTED','REJECTED_WITH_REASON')",
            name="ck_qbo_application_disposition",
        ),
        CheckConstraint("version >= 1", name="ck_qbo_application_version"),
        CheckConstraint(
            "length(source_digest) = 64 AND length(evidence_digest) = 64",
            name="ck_qbo_application_digests",
        ),
        CheckConstraint(
            "(disposition IN ('APPLIED','BOUND')) = (native_id IS NOT NULL)",
            name="ck_qbo_application_native_result",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "source_family",
            "provider_record_id",
            "version",
            name="uq_qbo_application_record_version",
        ),
        Index(
            "uq_qbo_application_record_current",
            "company_id",
            "realm_id",
            "source_family",
            "provider_record_id",
            unique=True,
            postgresql_where=text("superseded_at IS NULL"),
        ),
        Index(
            "ix_qbo_application_company_family_disposition",
            "company_id",
            "source_family",
            "disposition",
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
    branch_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    realm_id: Mapped[str] = mapped_column(String(160), nullable=False)
    source_family: Mapped[str] = mapped_column(String(80), nullable=False)
    provider_record_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str | None] = mapped_column(String(80))
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    source_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disposition: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(100), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    native_type: Mapped[str | None] = mapped_column(String(80))
    native_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    deterministic_match_basis: Mapped[str | None] = mapped_column(String(120))
    dependency_identities: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    display_evidence: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    applied_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class QboNativeReviewItem(Base):
    """Human-readable review queue card for one quarantined QBO record."""

    __tablename__ = "qbo_native_review_items"
    __table_args__ = (
        CheckConstraint(
            "state IN ('OPEN','RESOLVED','IGNORED','REJECTED')",
            name="ck_qbo_review_state",
        ),
        UniqueConstraint("application_record_id", name="uq_qbo_review_application"),
        UniqueConstraint("company_id", "id", name="uq_qbo_review_item_company"),
        Index("ix_qbo_review_company_state", "company_id", "state", "source_family"),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    application_record_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("qbo_native_application_records.id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_family: Mapped[str] = mapped_column(String(80), nullable=False)
    provider_record_id: Mapped[str] = mapped_column(String(191), nullable=False)
    reference_number: Mapped[str | None] = mapped_column(String(160))
    source_date: Mapped[str | None] = mapped_column(String(40))
    source_amount: Mapped[str | None] = mapped_column(String(80))
    source_entity_names: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    candidate_native_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    conflicting_fields: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    exact_conflict: Mapped[str] = mapped_column(Text, nullable=False)
    affected_dependents: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    allowed_actions: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="OPEN")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by_user_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    resolution_note: Mapped[str | None] = mapped_column(Text)


class QboNativeReviewDecision(Base):
    """Append-only governed decision for one QBO review item."""

    __tablename__ = "qbo_native_review_decisions"
    __table_args__ = (
        CheckConstraint(
            "action IN ('BIND_EXISTING','MAP_ACCOUNT','MAP_CUSTOMER','MAP_VENDOR',"
            "'CONFIRM_SOURCE_VERSION','HOLD_FOR_ACCOUNTANT','DEFER_EXTERNAL',"
            "'REJECT_WITH_REASON')",
            name="ck_qbo_review_decision_action",
        ),
        CheckConstraint(
            "authority_class IN ('OWNER','ACCOUNTANT','EXTERNAL_EVIDENCE_REQUIRED')",
            name="ck_qbo_review_decision_authority",
        ),
        ForeignKeyConstraint(
            ["company_id", "review_item_id"],
            ["qbo_native_review_items.company_id", "qbo_native_review_items.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "company_id", name="uq_qbo_review_decision_company"),
        Index(
            "uq_qbo_review_decision_current",
            "company_id",
            "review_item_id",
            unique=True,
            postgresql_where=text("superseded_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    review_item_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    application_record_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("qbo_native_application_records.id", ondelete="RESTRICT"),
        nullable=False,
    )
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    authority_class: Mapped[str] = mapped_column(String(32), nullable=False)
    target_native_type: Mapped[str | None] = mapped_column(String(80))
    target_native_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_reference: Mapped[str | None] = mapped_column(String(240))
    decision_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    supersedes_decision_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("qbo_native_review_decisions.id")
    )
    decided_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class QboUnappliedReceiptDecision(Base):
    """Independently approved, source-revision-bound unapplied receipt authority."""

    __tablename__ = "qbo_unapplied_receipt_decisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["customer_source_identity_id", "company_id", "branch_id", "customer_id"],
            [
                "customer_source_identities.id",
                "customer_source_identities.company_id",
                "customer_source_identities.branch_id",
                "customer_source_identities.customer_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "treatment = 'RETAIN_AS_UNAPPLIED_CUSTOMER_RECEIPT'",
            name="ck_qbo_unapplied_decision_treatment",
        ),
        CheckConstraint(
            "duplicate_disposition = 'PROVEN_UNIQUE'",
            name="ck_qbo_unapplied_decision_duplicate",
        ),
        CheckConstraint(
            "amount > 0 AND currency = 'USD'",
            name="ck_qbo_unapplied_decision_amount",
        ),
        CheckConstraint(
            "length(source_digest) = 64 AND length(accountant_register_digest) = 64 "
            "AND length(duplicate_register_digest) = 64 "
            "AND length(hcp_evidence_digest) = 64 AND length(manual_evidence_digest) = 64 "
            "AND length(processor_evidence_digest) = 64 "
            "AND length(unapplied_control_digest) = 64 AND length(decision_digest) = 64",
            name="ck_qbo_unapplied_decision_digests",
        ),
        CheckConstraint(
            "approved_by_user_id <> independently_approved_by_user_id",
            name="ck_qbo_unapplied_decision_separation",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_record_id",
            "provider_version",
            "source_digest",
            name="uq_qbo_unapplied_decision_source_revision",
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
    provider_record_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    customer_source_identity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    customer_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    transaction_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    treatment: Mapped[str] = mapped_column(String(80), nullable=False)
    duplicate_disposition: Mapped[str] = mapped_column(String(32), nullable=False)
    accountant_register_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    duplicate_register_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    hcp_evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    manual_evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    processor_evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    unapplied_control_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    decision_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    approved_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    independently_approved_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    independently_approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class QboPaymentReceiptSourceMapping(Base):
    """Append-only QBO revision to native receipt-evidence identity mapping."""

    __tablename__ = "qbo_payment_receipt_source_mappings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "length(source_digest) = 64 AND length(evidence_digest) = 64",
            name="ck_qbo_receipt_mapping_digests",
        ),
        UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_record_id",
            "provider_version",
            name="uq_qbo_receipt_mapping_source_revision",
        ),
        UniqueConstraint(
            "company_id", "receipt_evidence_id", name="uq_qbo_receipt_mapping_native"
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
    provider_record_id: Mapped[str] = mapped_column(String(191), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    receipt_evidence_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("invoice_payment_receipt_evidence.id", ondelete="RESTRICT"),
        nullable=False,
    )
    decision_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("qbo_unapplied_receipt_decisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    customer_source_identity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("customer_source_identities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    deposit_account_reference: Mapped[str | None] = mapped_column(String(191))
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
