"""Allow governed commission-only compensation authorities.

Revision ID: n7r9t1v3x5z7
Revises: k6p8r0t2v4x6
"""

import sqlalchemy as sa
from alembic import op


revision = "n7r9t1v3x5z7"
down_revision = "k6p8r0t2v4x6"
branch_labels = None
depends_on = None


def _replace_constraints(type_expression: str, shape_expression: str) -> None:
    table = "payroll_compensation_authority_versions"
    op.drop_constraint("ck_payroll_comp_type", table, type_="check")
    op.drop_constraint("ck_payroll_comp_shape", table, type_="check")
    op.create_check_constraint("ck_payroll_comp_type", table, type_expression)
    op.create_check_constraint("ck_payroll_comp_shape", table, shape_expression)


def upgrade() -> None:
    _replace_constraints(
        "compensation_type IN ('hourly','salaried','commission_only')",
        "(compensation_type = 'hourly' AND hourly_rate > 0 "
        "AND salary_amount IS NULL AND salary_frequency IS NULL) OR "
        "(compensation_type = 'salaried' AND salary_amount > 0 "
        "AND salary_frequency IS NOT NULL AND hourly_rate IS NULL) OR "
        "(compensation_type = 'commission_only' AND hourly_rate IS NULL "
        "AND salary_amount IS NULL AND salary_frequency IS NULL)",
    )


def downgrade() -> None:
    bind = op.get_bind()
    count = bind.execute(
        sa.text(
            "SELECT count(*) FROM payroll_compensation_authority_versions "
            "WHERE compensation_type = 'commission_only'"
        )
    ).scalar_one()
    if count:
        raise RuntimeError("cannot downgrade while commission-only authorities exist")
    _replace_constraints(
        "compensation_type IN ('hourly','salaried')",
        "(compensation_type = 'hourly' AND hourly_rate > 0 "
        "AND salary_amount IS NULL AND salary_frequency IS NULL) OR "
        "(compensation_type = 'salaried' AND salary_amount > 0 "
        "AND salary_frequency IS NOT NULL AND hourly_rate IS NULL)",
    )
