"""Tenant-scoped commission earning authority."""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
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


class CommissionEarningAuthority(Base):
    """A durable, reviewable commission earning tied to source evidence.

    This record is an earning authority only. It does not create a payment,
    payroll run, accounting posting, or external-provider mutation.
    """

    __tablename__ = "payroll_commission_earning_authorities"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "branch_id", "job_id"],
            ["jobs.company_id", "jobs.branch_id", "jobs.id"],
            name="fk_payroll_commission_job",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["employees.company_id", "employees.id"],
            name="fk_payroll_commission_employee",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "pay_period_id"],
            ["timekeeping_pay_periods.company_id", "timekeeping_pay_periods.id"],
            name="fk_payroll_commission_pay_period",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name="fk_payroll_commission_company",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_payroll_commission_creator",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["approved_by_user_id"],
            ["users.id"],
            name="fk_payroll_commission_approver",
            ondelete="RESTRICT",
        ),
        CheckConstraint("amount > 0", name="ck_payroll_commission_amount_positive"),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name="ck_payroll_commission_currency"
        ),
        CheckConstraint(
            "policy_version <> ''", name="ck_payroll_commission_policy_present"
        ),
        CheckConstraint(
            "evidence_digest ~ '^[0-9a-f]{64}$'",
            name="ck_payroll_commission_evidence_digest",
        ),
        CheckConstraint(
            "request_digest ~ '^[0-9a-f]{64}$'",
            name="ck_payroll_commission_request_digest",
        ),
        CheckConstraint(
            "status IN ('draft','approved')", name="ck_payroll_commission_status"
        ),
        CheckConstraint(
            "(status = 'draft' AND approved_by_user_id IS NULL AND approved_at IS NULL) "
            "OR (status = 'approved' AND approved_by_user_id IS NOT NULL "
            "AND approved_at IS NOT NULL)",
            name="ck_payroll_commission_approval_state",
        ),
        CheckConstraint(
            "approved_by_user_id IS NULL OR approved_by_user_id <> created_by_user_id",
            name="ck_payroll_commission_separate_approval",
        ),
        UniqueConstraint("company_id", "id", name="uq_payroll_commission_company_id"),
        UniqueConstraint(
            "company_id", "idempotency_key", name="uq_payroll_commission_idempotency"
        ),
        UniqueConstraint(
            "company_id",
            "job_id",
            "employee_id",
            "pay_period_id",
            "evidence_digest",
            name="uq_payroll_commission_source_evidence",
        ),
        Index(
            "ix_payroll_commission_company_period",
            "company_id",
            "pay_period_id",
            "status",
        ),
        Index(
            "ix_payroll_commission_company_job_employee",
            "company_id",
            "job_id",
            "employee_id",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    branch_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    job_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    employee_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    pay_period_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(120), nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    request_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    approved_by_user_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    audit_reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
