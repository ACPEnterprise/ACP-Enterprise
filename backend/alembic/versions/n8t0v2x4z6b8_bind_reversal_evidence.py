"""Bind reversal evidence to the durable journal row.

Revision ID: n8t0v2x4z6b8
Revises: n7r9t1v3x5z7
"""

import sqlalchemy as sa
from alembic import op

revision = "n8t0v2x4z6b8"
down_revision = "n7r9t1v3x5z7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "accounting_journals",
        sa.Column("reversal_evidence_digest", sa.String(length=64), nullable=True),
    )
    op.create_check_constraint(
        "ck_accounting_journal_reversal_evidence",
        "accounting_journals",
        "reversal_evidence_digest IS NULL OR "
        "(journal_type = 'reversal' AND reversal_evidence_digest ~ '^[0-9a-f]{64}$')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_accounting_journal_reversal_evidence",
        "accounting_journals",
        type_="check",
    )
    op.drop_column("accounting_journals", "reversal_evidence_digest")
