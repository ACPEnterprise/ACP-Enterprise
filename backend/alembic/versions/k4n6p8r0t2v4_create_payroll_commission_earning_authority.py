"""Create governed tenant-scoped commission earning authority."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "k4n6p8r0t2v4"
down_revision = "k3m5p7r9t1v3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payroll_commission_earning_authorities",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("pay_period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("policy_version", sa.String(120), nullable=False),
        sa.Column("evidence_digest", sa.String(64), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column(
            "status", sa.String(16), nullable=False, server_default=sa.text("'draft'")
        ),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True)),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("audit_reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["company_id", "branch_id", "job_id"],
            ["jobs.company_id", "jobs.branch_id", "jobs.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["employees.company_id", "employees.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "pay_period_id"],
            ["timekeeping_pay_periods.company_id", "timekeeping_pay_periods.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.CheckConstraint("amount > 0", name="ck_payroll_commission_amount_positive"),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name="ck_payroll_commission_currency"
        ),
        sa.CheckConstraint(
            "policy_version <> ''", name="ck_payroll_commission_policy_present"
        ),
        sa.CheckConstraint(
            "evidence_digest ~ '^[0-9a-f]{64}$'",
            name="ck_payroll_commission_evidence_digest",
        ),
        sa.CheckConstraint(
            "request_digest ~ '^[0-9a-f]{64}$'",
            name="ck_payroll_commission_request_digest",
        ),
        sa.CheckConstraint(
            "status IN ('draft','approved')", name="ck_payroll_commission_status"
        ),
        sa.CheckConstraint(
            "(status = 'draft' AND approved_by_user_id IS NULL AND approved_at IS NULL) "
            "OR (status = 'approved' AND approved_by_user_id IS NOT NULL "
            "AND approved_at IS NOT NULL)",
            name="ck_payroll_commission_approval_state",
        ),
        sa.CheckConstraint(
            "approved_by_user_id IS NULL OR approved_by_user_id <> created_by_user_id",
            name="ck_payroll_commission_separate_approval",
        ),
        sa.UniqueConstraint(
            "company_id", "id", name="uq_payroll_commission_company_id"
        ),
        sa.UniqueConstraint(
            "company_id", "idempotency_key", name="uq_payroll_commission_idempotency"
        ),
        sa.UniqueConstraint(
            "company_id",
            "job_id",
            "employee_id",
            "pay_period_id",
            "evidence_digest",
            name="uq_payroll_commission_source_evidence",
        ),
    )
    op.create_index(
        "ix_payroll_commission_company_period",
        "payroll_commission_earning_authorities",
        ["company_id", "pay_period_id", "status"],
    )
    op.create_index(
        "ix_payroll_commission_company_job_employee",
        "payroll_commission_earning_authorities",
        ["company_id", "job_id", "employee_id"],
    )

    # This table is newer than the generic tenant-RLS migration. Apply the
    # same fail-closed company and branch policy explicitly here.
    op.execute(
        'ALTER TABLE "payroll_commission_earning_authorities" ENABLE ROW LEVEL SECURITY'
    )
    op.execute(
        'ALTER TABLE "payroll_commission_earning_authorities" FORCE ROW LEVEL SECURITY'
    )
    op.execute(
        'CREATE POLICY "acp_tenant_isolation" '
        'ON "payroll_commission_earning_authorities" '
        "USING (company_id = acp_rls_company_id() "
        "AND acp_rls_branch_allowed(branch_id)) "
        "WITH CHECK (company_id = acp_rls_company_id() "
        "AND acp_rls_branch_allowed(branch_id))"
    )


def downgrade() -> None:
    op.execute(
        'DROP POLICY IF EXISTS "acp_tenant_isolation" '
        'ON "payroll_commission_earning_authorities"'
    )
    op.execute(
        'ALTER TABLE "payroll_commission_earning_authorities" '
        "NO FORCE ROW LEVEL SECURITY"
    )
    op.execute(
        'ALTER TABLE "payroll_commission_earning_authorities" '
        "DISABLE ROW LEVEL SECURITY"
    )
    op.drop_index(
        "ix_payroll_commission_company_job_employee",
        table_name="payroll_commission_earning_authorities",
    )
    op.drop_index(
        "ix_payroll_commission_company_period",
        table_name="payroll_commission_earning_authorities",
    )
    op.drop_table("payroll_commission_earning_authorities")
