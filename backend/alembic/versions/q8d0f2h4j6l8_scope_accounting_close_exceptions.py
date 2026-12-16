"""Scope accounting close exceptions to an exact period.

Revision ID: q8d0f2h4j6l8
Revises: q7c9e1g3i5k7
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "q8d0f2h4j6l8"
down_revision = "q7c9e1g3i5k7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "accounting_operational_exceptions",
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_accounting_operational_exception_period",
        "accounting_operational_exceptions",
        "accounting_periods",
        ["company_id", "period_id"],
        ["company_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_accounting_operational_exception_period_close",
        "accounting_operational_exceptions",
        ["company_id", "period_id", "status"],
    )
    op.create_check_constraint(
        "ck_accounting_operational_exception_period_scope",
        "accounting_operational_exceptions",
        "(operation_restriction = 'period_close' AND period_id IS NOT NULL) OR "
        "(operation_restriction <> 'period_close' AND period_id IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_accounting_operational_exception_period_scope",
        "accounting_operational_exceptions",
        type_="check",
    )
    op.drop_index(
        "ix_accounting_operational_exception_period_close",
        table_name="accounting_operational_exceptions",
    )
    op.drop_constraint(
        "fk_accounting_operational_exception_period",
        "accounting_operational_exceptions",
        type_="foreignkey",
    )
    op.drop_column("accounting_operational_exceptions", "period_id")
