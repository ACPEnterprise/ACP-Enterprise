"""Create explicit per-period Payroll employee Include/Exclude evidence."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "s6u8w0y2a4c6"
down_revision = "r4t6v8x0z2b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payroll_period_employee_selections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("pay_period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("included", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "updated_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "pay_period_id"],
            ["timekeeping_pay_periods.company_id", "timekeeping_pay_periods.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["employees.company_id", "employees.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "company_id",
            "pay_period_id",
            "employee_id",
            name="uq_payroll_period_employee_selection",
        ),
    )
    op.create_index(
        "ix_payroll_period_employee_selection_period",
        "payroll_period_employee_selections",
        ["company_id", "pay_period_id", "included"],
    )
    op.execute(
        'ALTER TABLE "payroll_period_employee_selections" ENABLE ROW LEVEL SECURITY'
    )
    op.execute(
        'ALTER TABLE "payroll_period_employee_selections" FORCE ROW LEVEL SECURITY'
    )
    op.execute(
        'CREATE POLICY "acp_payroll_period_employee_selection_isolation" '
        'ON "payroll_period_employee_selections" '
        "USING (company_id = acp_rls_company_id()) "
        "WITH CHECK (company_id = acp_rls_company_id())"
    )


def downgrade() -> None:
    op.execute(
        'DROP POLICY IF EXISTS "acp_payroll_period_employee_selection_isolation" '
        'ON "payroll_period_employee_selections"'
    )
    op.execute(
        'ALTER TABLE "payroll_period_employee_selections" '
        "NO FORCE ROW LEVEL SECURITY"
    )
    op.execute(
        'ALTER TABLE "payroll_period_employee_selections" '
        "DISABLE ROW LEVEL SECURITY"
    )
    op.drop_index(
        "ix_payroll_period_employee_selection_period",
        table_name="payroll_period_employee_selections",
    )
    op.drop_table("payroll_period_employee_selections")
