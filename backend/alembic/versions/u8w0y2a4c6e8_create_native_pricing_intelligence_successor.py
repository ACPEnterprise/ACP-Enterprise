"""Create native pricing intelligence as a child of the deployed Beta head.

This is an isolated successor to OM1-B migration ``c8e2g4i6k8m1``.  The
original migration is intentionally not reparented or applied: it belongs to
the divergent ``b7d9f1h3j5l8`` lineage.  These tables are draft-governance
records only and do not activate or publish Price Book selling prices.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "u8w0y2a4c6e8"
down_revision: str | Sequence[str] | None = "s6u8w0y2a4c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pricing_financial_objectives",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("desired_owner_salary", sa.Numeric(18, 2), nullable=False),
        sa.Column("target_net_operating_margin", sa.Numeric(9, 6), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("advanced_assumptions", postgresql.JSONB(), nullable=False),
        sa.Column("methodology_classification", sa.String(32), nullable=False),
        sa.Column("methodology_notes", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("supersedes_objective_id", postgresql.UUID(as_uuid=True)),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True)),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("approval_reason", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("revision >= 1", name="ck_pricing_objective_revision"),
        sa.CheckConstraint(
            "desired_owner_salary >= 0", name="ck_pricing_objective_salary"
        ),
        sa.CheckConstraint(
            "target_net_operating_margin >= 0 AND target_net_operating_margin < 1",
            name="ck_pricing_objective_margin",
        ),
        sa.CheckConstraint(
            "status IN ('draft','approved','superseded')",
            name="ck_pricing_objective_status",
        ),
        sa.CheckConstraint(
            "methodology_classification IN ('verified_historical','reconstructed','newly_designed')",
            name="ck_pricing_objective_methodology",
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name="ck_pricing_objective_currency"
        ),
        sa.CheckConstraint("version >= 1", name="ck_pricing_objective_version"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_objective_id"],
            ["pricing_financial_objectives.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_id", "revision", name="uq_pricing_objective_company_revision"
        ),
        sa.UniqueConstraint("company_id", "id", name="uq_pricing_objective_company_id"),
    )
    op.create_index(
        "ix_pricing_objective_history",
        "pricing_financial_objectives",
        ["company_id", "status", "revision"],
    )
    op.create_index(
        "uq_pricing_objective_one_approved",
        "pricing_financial_objectives",
        ["company_id"],
        unique=True,
        postgresql_where=sa.text("status = 'approved'"),
    )
    op.create_table(
        "pricing_benchmark_observations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("metric_key", sa.String(100), nullable=False),
        sa.Column("value", sa.Numeric(18, 6), nullable=False),
        sa.Column("unit", sa.String(60), nullable=False),
        sa.Column("source_title", sa.String(300), nullable=False),
        sa.Column("publisher", sa.String(200), nullable=False),
        sa.Column("source_uri", sa.String(1000)),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("published_on", sa.Date(), nullable=False),
        sa.Column("retrieved_on", sa.Date(), nullable=False),
        sa.Column("definition", sa.Text(), nullable=False),
        sa.Column("methodology", sa.Text(), nullable=False),
        sa.Column("applicability", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("value >= 0", name="ck_pricing_benchmark_value"),
        sa.CheckConstraint(
            "status IN ('draft','approved','retired')",
            name="ck_pricing_benchmark_status",
        ),
        sa.CheckConstraint(
            "source_digest ~ '^[0-9a-f]{64}$'", name="ck_pricing_benchmark_digest"
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "id", name="uq_pricing_benchmark_company_id"),
    )
    op.create_index(
        "ix_pricing_benchmark_metric",
        "pricing_benchmark_observations",
        ["company_id", "metric_key", "status"],
    )
    op.create_table(
        "pricing_calculation_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("objective_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("service_item_id", postgresql.UUID(as_uuid=True)),
        sa.Column("input_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("result_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("input_digest", sa.String(64), nullable=False),
        sa.Column("result_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('draft_only','incomplete')", name="ck_pricing_run_status"
        ),
        sa.CheckConstraint(
            "input_digest ~ '^[0-9a-f]{64}$'", name="ck_pricing_run_input_digest"
        ),
        sa.CheckConstraint(
            "result_digest ~ '^[0-9a-f]{64}$'", name="ck_pricing_run_result_digest"
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["company_id", "objective_id"],
            [
                "pricing_financial_objectives.company_id",
                "pricing_financial_objectives.id",
            ],
            name="fk_pricing_run_objective",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "service_item_id"],
            ["price_book_service_items.company_id", "price_book_service_items.id"],
            name="fk_pricing_run_service_item",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "id", name="uq_pricing_run_company_id"),
    )
    op.create_index(
        "ix_pricing_run_history",
        "pricing_calculation_runs",
        ["company_id", "created_at"],
    )
    for table in (
        "pricing_financial_objectives",
        "pricing_benchmark_observations",
        "pricing_calculation_runs",
    ):
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
        op.execute(
            f'CREATE POLICY "acp_tenant_isolation" ON "{table}" '
            "USING (company_id = acp_rls_company_id()) "
            "WITH CHECK (company_id = acp_rls_company_id())"
        )


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM pricing_calculation_runs) "
        "OR EXISTS (SELECT 1 FROM pricing_benchmark_observations) "
        "OR EXISTS (SELECT 1 FROM pricing_financial_objectives) THEN "
        "RAISE EXCEPTION 'downgrade blocked: governed pricing evidence exists'; "
        "END IF; END $$"
    )
    op.drop_table("pricing_calculation_runs")
    op.drop_table("pricing_benchmark_observations")
    op.drop_table("pricing_financial_objectives")
