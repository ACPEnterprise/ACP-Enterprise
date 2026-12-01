"""Add employee-level historical Payroll reconciliation.

Revision ID: f2h4j6l8n0p2
Revises: e1g3i5k7m9o1
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f2h4j6l8n0p2"
down_revision: str | Sequence[str] | None = "e1g3i5k7m9o1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    table = "historical_payroll_identities"
    for name in (
        "aggregate_gross_wages",
        "aggregate_net_wages",
        "gross_wages_2026",
        "net_wages_2026",
    ):
        op.add_column(
            table,
            sa.Column(name, sa.Numeric(18, 2), nullable=False, server_default="0"),
        )
    op.add_column(
        table,
        sa.Column("paycheck_count", sa.Integer(), nullable=False, server_default="0"),
    )
    for name in ("employee_taxes", "employer_taxes", "deductions"):
        op.add_column(table, sa.Column(name, sa.Numeric(18, 2)))
    op.add_column(table, sa.Column("ytd_totals", postgresql.JSONB()))
    op.add_column(
        table,
        sa.Column(
            "reconciliation_evidence",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    raise RuntimeError(
        "downgrade blocked: employee-level historical Payroll reconciliation is durable"
    )
