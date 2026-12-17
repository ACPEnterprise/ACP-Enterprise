"""Create immutable QBO BillPayment and Check evidence.

Revision ID: x6z8b0d2f4h6
Revises: w5y7a9c1e3g5
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "x6z8b0d2f4h6"
down_revision = "w5y7a9c1e3g5"
branch_labels = None
depends_on = None
U = postgresql.UUID(as_uuid=True)
TZ = sa.DateTime(timezone=True)


def _secure(table: str, *, branch: bool) -> None:
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    branch_clause = " AND acp_rls_branch_allowed(branch_id)" if branch else ""
    op.execute(f'CREATE POLICY "acp_tenant_isolation" ON "{table}" USING (company_id=acp_rls_company_id(){branch_clause}) WITH CHECK (company_id=acp_rls_company_id(){branch_clause})')


def upgrade() -> None:
    op.create_table(
        "qbo_historical_billpayment_check_admissions",
        sa.Column("id", U, primary_key=True), sa.Column("company_id", U, sa.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False), sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False), sa.Column("family", sa.String(24), nullable=False), sa.Column("provider_transaction_id", sa.String(191), nullable=False), sa.Column("provider_version", sa.String(80), nullable=False), sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("native_vendor_id", U, nullable=False), sa.Column("native_disbursement_id", U, nullable=False), sa.Column("native_payment_account_id", U, nullable=False), sa.Column("transaction_date", sa.Date, nullable=False), sa.Column("currency", sa.String(3), nullable=False), sa.Column("amount", sa.Numeric(18,2), nullable=False), sa.Column("instrument", sa.String(40), nullable=False), sa.Column("allocation_count", sa.Integer, nullable=False), sa.Column("binding_digest", sa.String(64), nullable=False), sa.Column("evidence_digest", sa.String(64), nullable=False), sa.Column("status", sa.String(48), nullable=False), sa.Column("admitted_by_user_id", U, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False), sa.Column("admitted_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(["company_id","branch_id"],["branches.company_id","branches.id"],ondelete="RESTRICT"), sa.CheckConstraint("family IN ('bill_payment','check')",name="ck_qbo_bp_check_family"), sa.CheckConstraint("status='BOUND_SOURCE_EVIDENCE_NO_POSTING'",name="ck_qbo_bp_check_status"), sa.CheckConstraint("amount>0 AND allocation_count>0 AND currency ~ '^[A-Z]{3}$'",name="ck_qbo_bp_check_amount"), sa.CheckConstraint("length(source_digest)=64 AND length(binding_digest)=64 AND length(evidence_digest)=64",name="ck_qbo_bp_check_digests"), sa.UniqueConstraint("company_id","realm_id","family","provider_transaction_id",name="uq_qbo_bp_check_source"), sa.UniqueConstraint("company_id","native_disbursement_id",name="uq_qbo_bp_check_disbursement"), sa.UniqueConstraint("company_id","id",name="uq_qbo_bp_check_scope"),
    )
    op.create_table(
        "qbo_historical_billpayment_allocations", sa.Column("id",U,primary_key=True), sa.Column("company_id",U,nullable=False), sa.Column("admission_id",U,nullable=False), sa.Column("position",sa.Integer,nullable=False), sa.Column("provider_bill_id",sa.String(191),nullable=False), sa.Column("native_bill_id",U,nullable=False), sa.Column("amount",sa.Numeric(18,2),nullable=False), sa.Column("evidence_digest",sa.String(64),nullable=False),
        sa.ForeignKeyConstraint(["company_id","admission_id"],["qbo_historical_billpayment_check_admissions.company_id","qbo_historical_billpayment_check_admissions.id"],ondelete="RESTRICT"), sa.CheckConstraint("position>0 AND amount>0 AND length(evidence_digest)=64",name="ck_qbo_bp_allocation"), sa.UniqueConstraint("admission_id","position",name="uq_qbo_bp_allocation_position"), sa.UniqueConstraint("admission_id","provider_bill_id",name="uq_qbo_bp_allocation_bill"),
    )
    op.create_table(
        "qbo_historical_billpayment_check_holds", sa.Column("id",U,primary_key=True), sa.Column("company_id",U,sa.ForeignKey("companies.id",ondelete="RESTRICT"),nullable=False), sa.Column("branch_id",U,nullable=False), sa.Column("realm_id",sa.String(160),nullable=False), sa.Column("family",sa.String(24),nullable=False), sa.Column("provider_transaction_id",sa.String(191),nullable=False), sa.Column("provider_version",sa.String(80),nullable=False), sa.Column("source_digest",sa.String(64),nullable=False), sa.Column("authority_digest",sa.String(64),nullable=False), sa.Column("hold_code",sa.String(100),nullable=False), sa.Column("hold_detail",sa.Text,nullable=False), sa.Column("hold_digest",sa.String(64),nullable=False), sa.Column("recorded_by_user_id",U,sa.ForeignKey("users.id",ondelete="RESTRICT"),nullable=False), sa.Column("recorded_at",TZ,nullable=False), sa.ForeignKeyConstraint(["company_id","branch_id"],["branches.company_id","branches.id"],ondelete="RESTRICT"), sa.CheckConstraint("length(source_digest)=64 AND length(authority_digest)=64 AND length(hold_digest)=64",name="ck_qbo_bp_check_hold_digests"), sa.UniqueConstraint("company_id","realm_id","family","provider_transaction_id","provider_version","source_digest",name="uq_qbo_bp_check_hold_revision"),
    )
    for table, branch in (("qbo_historical_billpayment_check_admissions",True),("qbo_historical_billpayment_allocations",False),("qbo_historical_billpayment_check_holds",True)):
        _secure(table, branch=branch)
    op.execute("CREATE FUNCTION acp_qbo_bp_check_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'QBO BillPayment/Check evidence is append-only'; END; $$")
    for table in ("qbo_historical_billpayment_check_admissions","qbo_historical_billpayment_allocations","qbo_historical_billpayment_check_holds"):
        op.execute(f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION acp_qbo_bp_check_immutable()")


def downgrade() -> None:
    for table in ("qbo_historical_billpayment_check_holds","qbo_historical_billpayment_allocations","qbo_historical_billpayment_check_admissions"):
        op.execute(f"DROP TRIGGER {table}_immutable ON {table}")
    op.execute("DROP FUNCTION acp_qbo_bp_check_immutable()")
    for table in ("qbo_historical_billpayment_check_holds","qbo_historical_billpayment_allocations","qbo_historical_billpayment_check_admissions"):
        op.drop_table(table)
