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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PricingFinancialObjective(Base):
    __tablename__ = "pricing_financial_objectives"
    __table_args__ = (
        CheckConstraint("revision >= 1", name="ck_pricing_objective_revision"),
        CheckConstraint(
            "desired_owner_salary >= 0", name="ck_pricing_objective_salary"
        ),
        CheckConstraint(
            "target_net_operating_margin >= 0 AND target_net_operating_margin < 1",
            name="ck_pricing_objective_margin",
        ),
        CheckConstraint(
            "status IN ('draft','approved','superseded')",
            name="ck_pricing_objective_status",
        ),
        CheckConstraint(
            "methodology_classification IN ('verified_historical','reconstructed','newly_designed')",
            name="ck_pricing_objective_methodology",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name="ck_pricing_objective_currency"
        ),
        CheckConstraint("version >= 1", name="ck_pricing_objective_version"),
        UniqueConstraint(
            "company_id", "revision", name="uq_pricing_objective_company_revision"
        ),
        UniqueConstraint("company_id", "id", name="uq_pricing_objective_company_id"),
        Index("ix_pricing_objective_history", "company_id", "status", "revision"),
        Index(
            "uq_pricing_objective_one_approved",
            "company_id",
            unique=True,
            postgresql_where=text("status = 'approved'"),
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
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    desired_owner_salary: Mapped[Decimal] = mapped_column(
        Numeric(18, 2), nullable=False
    )
    target_net_operating_margin: Mapped[Decimal] = mapped_column(
        Numeric(9, 6), nullable=False
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    advanced_assumptions: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    methodology_classification: Mapped[str] = mapped_column(String(32), nullable=False)
    methodology_notes: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    supersedes_objective_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("pricing_financial_objectives.id", ondelete="RESTRICT"),
    )
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    approved_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approval_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class PricingBenchmarkObservation(Base):
    __tablename__ = "pricing_benchmark_observations"
    __table_args__ = (
        CheckConstraint("value >= 0", name="ck_pricing_benchmark_value"),
        CheckConstraint(
            "status IN ('draft','approved','retired')",
            name="ck_pricing_benchmark_status",
        ),
        CheckConstraint(
            "source_digest ~ '^[0-9a-f]{64}$'", name="ck_pricing_benchmark_digest"
        ),
        UniqueConstraint("company_id", "id", name="uq_pricing_benchmark_company_id"),
        Index("ix_pricing_benchmark_metric", "company_id", "metric_key", "status"),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    metric_key: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    unit: Mapped[str] = mapped_column(String(60), nullable=False)
    source_title: Mapped[str] = mapped_column(String(300), nullable=False)
    publisher: Mapped[str] = mapped_column(String(200), nullable=False)
    source_uri: Mapped[str | None] = mapped_column(String(1000))
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    published_on: Mapped[date] = mapped_column(Date, nullable=False)
    retrieved_on: Mapped[date] = mapped_column(Date, nullable=False)
    definition: Mapped[str] = mapped_column(Text, nullable=False)
    methodology: Mapped[str] = mapped_column(Text, nullable=False)
    applicability: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    approved_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class PricingCalculationRun(Base):
    __tablename__ = "pricing_calculation_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "objective_id"],
            [
                "pricing_financial_objectives.company_id",
                "pricing_financial_objectives.id",
            ],
            name="fk_pricing_run_objective",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "service_item_id"],
            ["price_book_service_items.company_id", "price_book_service_items.id"],
            name="fk_pricing_run_service_item",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('draft_only','incomplete')", name="ck_pricing_run_status"
        ),
        CheckConstraint(
            "input_digest ~ '^[0-9a-f]{64}$'", name="ck_pricing_run_input_digest"
        ),
        CheckConstraint(
            "result_digest ~ '^[0-9a-f]{64}$'", name="ck_pricing_run_result_digest"
        ),
        UniqueConstraint("company_id", "id", name="uq_pricing_run_company_id"),
        Index("ix_pricing_run_history", "company_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    company_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    objective_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    service_item_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    input_snapshot: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    result_snapshot: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    input_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    result_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
