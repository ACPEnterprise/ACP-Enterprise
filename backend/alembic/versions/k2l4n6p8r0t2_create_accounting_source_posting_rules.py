"""Create persisted source-posting rule authority.

Revision ID: k2l4n6p8r0t2
Revises: j1k3m5n7p9r1
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "k2l4n6p8r0t2"
down_revision = "j1k3m5n7p9r1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accounting_source_posting_rule_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_type", sa.String(64), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("rule_version", sa.String(80), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("effective_start", sa.Date(), nullable=False),
        sa.Column("effective_end", sa.Date()),
        sa.Column("lifecycle", sa.String(16), nullable=False),
        sa.Column("decision_evidence_digest", sa.String(64), nullable=False),
        sa.Column("rule_digest", sa.String(64), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True)),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("supersedes_rule_id", postgresql.UUID(as_uuid=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "source_type IN ('invoice','invoice_manual_payment')",
            name="ck_accounting_source_rule_source_type",
        ),
        sa.CheckConstraint(
            "event_type IN ('invoice.issued','invoice.manual_payment_recorded')",
            name="ck_accounting_source_rule_event_type",
        ),
        sa.CheckConstraint(
            "(source_type = 'invoice' AND event_type = 'invoice.issued') OR "
            "(source_type = 'invoice_manual_payment' AND "
            "event_type = 'invoice.manual_payment_recorded')",
            name="ck_accounting_source_rule_pair",
        ),
        sa.CheckConstraint(
            "lifecycle IN ('draft','approved','superseded','retired')",
            name="ck_accounting_source_rule_lifecycle",
        ),
        sa.CheckConstraint(
            "effective_end IS NULL OR effective_end > effective_start",
            name="ck_accounting_source_rule_interval",
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'",
            name="ck_accounting_source_rule_currency",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_rule_id"],
            ["accounting_source_posting_rule_versions.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "company_id",
            "source_type",
            "event_type",
            "rule_version",
            name="uq_accounting_source_rule_version",
        ),
        sa.UniqueConstraint(
            "company_id", "id", name="uq_accounting_source_rule_company_id"
        ),
        sa.UniqueConstraint(
            "company_id", "rule_digest", name="uq_accounting_source_rule_digest"
        ),
        sa.UniqueConstraint(
            "supersedes_rule_id", name="uq_accounting_source_rule_supersedes"
        ),
    )
    op.create_index(
        "ix_accounting_source_rule_resolution",
        "accounting_source_posting_rule_versions",
        [
            "company_id",
            "source_type",
            "event_type",
            "currency",
            "lifecycle",
            "effective_start",
            "effective_end",
        ],
    )
    op.create_table(
        "accounting_source_posting_rule_legs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("component", sa.String(80), nullable=False),
        sa.Column("posting_side", sa.String(8), nullable=False),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "rule_id"],
            [
                "accounting_source_posting_rule_versions.company_id",
                "accounting_source_posting_rule_versions.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "account_id"],
            ["accounting_accounts.company_id", "accounting_accounts.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "posting_side IN ('debit','credit')",
            name="ck_accounting_source_rule_leg_side",
        ),
        sa.UniqueConstraint(
            "company_id",
            "rule_id",
            "component",
            name="uq_accounting_source_rule_leg_component",
        ),
    )
    op.create_index(
        "ix_accounting_source_rule_legs_rule",
        "accounting_source_posting_rule_legs",
        ["company_id", "rule_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_accounting_source_rule_legs_rule",
        table_name="accounting_source_posting_rule_legs",
    )
    op.drop_table("accounting_source_posting_rule_legs")
    op.drop_index(
        "ix_accounting_source_rule_resolution",
        table_name="accounting_source_posting_rule_versions",
    )
    op.drop_table("accounting_source_posting_rule_versions")
