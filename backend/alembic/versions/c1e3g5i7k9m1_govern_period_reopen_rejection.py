"""Govern immutable Accounting period reopen rejection.

Revision ID: c1e3g5i7k9m1
Revises: b0d2f4h6j8l0
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c1e3g5i7k9m1"
down_revision = "b0d2f4h6j8l0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "accounting_period_transitions",
        sa.Column("rejected_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "accounting_period_transitions",
        sa.Column("rejection_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "accounting_period_transitions",
        sa.Column("rejection_evidence_digest", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "accounting_period_transitions",
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_accounting_period_transition_rejected_by",
        "accounting_period_transitions",
        "users",
        ["rejected_by_user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_accounting_period_transition_decision",
        "accounting_period_transitions",
        "NOT (approved_by_user_id IS NOT NULL AND rejected_by_user_id IS NOT NULL) "
        "AND ((rejected_by_user_id IS NULL AND rejection_reason IS NULL "
        "AND rejection_evidence_digest IS NULL AND rejected_at IS NULL) "
        "OR (rejected_by_user_id IS NOT NULL AND length(btrim(rejection_reason)) > 0 "
        "AND rejection_evidence_digest ~ '^[0-9a-f]{64}$' AND rejected_at IS NOT NULL))",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_accounting_period_transition_decision",
        "accounting_period_transitions",
        type_="check",
    )
    op.drop_constraint(
        "fk_accounting_period_transition_rejected_by",
        "accounting_period_transitions",
        type_="foreignkey",
    )
    op.drop_column("accounting_period_transitions", "rejected_at")
    op.drop_column("accounting_period_transitions", "rejection_evidence_digest")
    op.drop_column("accounting_period_transitions", "rejection_reason")
    op.drop_column("accounting_period_transitions", "rejected_by_user_id")
