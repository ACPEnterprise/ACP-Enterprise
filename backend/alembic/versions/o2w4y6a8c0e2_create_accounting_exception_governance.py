"""Create versioned accounting population and exception governance.

Revision ID: o2w4y6a8c0e2
Revises: o0v2x4z6b8d0
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "o2w4y6a8c0e2"
down_revision = "o0v2x4z6b8d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accounting_source_populations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "company_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("source_system", sa.String(80), nullable=False),
        sa.Column("population_key", sa.String(160), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("record_count", sa.Integer(), nullable=False),
        sa.Column("manifest_digest", sa.String(64), nullable=False),
        sa.Column("evidence_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column(
            "created_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("record_count >= 0", name="ck_accounting_source_population_count"),
        sa.CheckConstraint(
            "status IN ('sealed','superseded','withdrawn')",
            name="ck_accounting_source_population_status",
        ),
        sa.CheckConstraint(
            "manifest_digest ~ '^[0-9a-f]{64}$' AND evidence_digest ~ '^[0-9a-f]{64}$'",
            name="ck_accounting_source_population_digests",
        ),
        sa.UniqueConstraint(
            "company_id",
            "source_system",
            "population_key",
            "version",
            name="uq_accounting_source_population_version",
        ),
        sa.UniqueConstraint(
            "company_id", "id", name="uq_accounting_source_population_company"
        ),
    )
    op.create_table(
        "accounting_operational_exceptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("population_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("exception_identity", sa.String(200), nullable=False),
        sa.Column("family", sa.String(80), nullable=False),
        sa.Column("classification", sa.String(80), nullable=False),
        sa.Column("severity", sa.String(24), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("operation_restriction", sa.String(32), nullable=False),
        sa.Column("source_identity", sa.String(200)),
        sa.Column("native_identity", sa.String(200)),
        sa.Column("amount", sa.Numeric(20, 4)),
        sa.Column("currency", sa.String(3)),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("evidence_digest", sa.String(64), nullable=False),
        sa.Column("recommendation", sa.Text()),
        sa.Column("recommendation_digest", sa.String(64)),
        sa.Column(
            "recommended_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
        ),
        sa.Column("resolution", sa.Text()),
        sa.Column("resolution_digest", sa.String(64)),
        sa.Column(
            "resolved_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "created_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "population_id"],
            ["accounting_source_populations.company_id", "accounting_source_populations.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "status IN ('open','held','recommended','resolved','rejected')",
            name="ck_accounting_operational_exception_status",
        ),
        sa.CheckConstraint(
            "severity IN ('information','warning','blocking')",
            name="ck_accounting_operational_exception_severity",
        ),
        sa.CheckConstraint(
            "operation_restriction IN ('none','source_identity','family','period_close')",
            name="ck_accounting_operational_exception_restriction",
        ),
        sa.CheckConstraint(
            "(amount IS NULL AND currency IS NULL) OR "
            "(amount IS NOT NULL AND currency ~ '^[A-Z]{3}$')",
            name="ck_accounting_operational_exception_money",
        ),
        sa.CheckConstraint(
            "evidence_digest ~ '^[0-9a-f]{64}$' AND "
            "(recommendation_digest IS NULL OR recommendation_digest ~ '^[0-9a-f]{64}$') AND "
            "(resolution_digest IS NULL OR resolution_digest ~ '^[0-9a-f]{64}$')",
            name="ck_accounting_operational_exception_digests",
        ),
        sa.CheckConstraint(
            "(status <> 'recommended' OR recommendation IS NOT NULL) AND "
            "(status NOT IN ('resolved','rejected') OR "
            "(resolution IS NOT NULL AND resolution_digest IS NOT NULL AND resolved_by_user_id IS NOT NULL))",
            name="ck_accounting_operational_exception_evidence",
        ),
        sa.UniqueConstraint(
            "company_id",
            "population_id",
            "exception_identity",
            name="uq_accounting_operational_exception_identity",
        ),
    )
    op.create_index(
        "ix_accounting_operational_exception_open",
        "accounting_operational_exceptions",
        ["company_id", "status", "family"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_accounting_operational_exception_open",
        table_name="accounting_operational_exceptions",
    )
    op.drop_table("accounting_operational_exceptions")
    op.drop_table("accounting_source_populations")
