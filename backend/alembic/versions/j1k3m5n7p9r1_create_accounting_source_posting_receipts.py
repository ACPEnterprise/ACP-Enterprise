"""Create generic Accounting source-posting receipts.

Revision ID: j1k3m5n7p9r1
Revises: h9j1l3n5p7r9
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "j1k3m5n7p9r1"
down_revision = "h9j1l3n5p7r9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accounting_source_posting_receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "company_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_type", sa.String(64), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_identity", sa.String(256), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("fact_digest", sa.String(64), nullable=False),
        sa.Column("posting_rule_version", sa.String(80), nullable=False),
        sa.Column(
            "journal_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("accounting_journals.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("journal_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "recorded_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('posted','reversed','reconciliation_required')",
            name="ck_accounting_source_receipts_status",
        ),
        sa.CheckConstraint(
            "source_digest ~ '^[0-9a-f]{64}$'",
            name="ck_accounting_source_receipts_source_digest",
        ),
        sa.CheckConstraint(
            "fact_digest ~ '^[0-9a-f]{64}$'",
            name="ck_accounting_source_receipts_fact_digest",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            name="fk_accounting_source_receipts_branch",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "company_id",
            "source_identity",
            name="uq_accounting_source_receipts_identity",
        ),
        sa.UniqueConstraint(
            "company_id",
            "source_type",
            "source_id",
            "source_event_id",
            name="uq_accounting_source_receipts_source",
        ),
        sa.UniqueConstraint(
            "company_id", "journal_id", name="uq_accounting_source_receipts_journal"
        ),
    )
    op.create_index(
        "ix_accounting_source_receipts_source",
        "accounting_source_posting_receipts",
        ["company_id", "source_type", "source_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_accounting_source_receipts_source",
        table_name="accounting_source_posting_receipts",
    )
    op.drop_table("accounting_source_posting_receipts")
