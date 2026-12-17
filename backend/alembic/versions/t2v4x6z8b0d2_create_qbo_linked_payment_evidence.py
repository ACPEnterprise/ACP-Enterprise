"""Create append-only QBO linked-payment evidence.

Revision ID: t2v4x6z8b0d2
Revises: s1u3w5y7a9c1
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "t2v4x6z8b0d2"
down_revision = "s1u3w5y7a9c1"
branch_labels = None
depends_on = None
U = postgresql.UUID(as_uuid=True)
TZ = sa.DateTime(timezone=True)


def _secure(table: str, *, branch_scoped: bool) -> None:
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    branch = " AND acp_rls_branch_allowed(branch_id)" if branch_scoped else ""
    op.execute(
        f'CREATE POLICY "acp_tenant_isolation" ON "{table}" '
        f"USING (company_id = acp_rls_company_id(){branch}) "
        f"WITH CHECK (company_id = acp_rls_company_id(){branch})"
    )


def upgrade() -> None:
    op.create_table(
        "qbo_historical_linked_payment_admissions",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, sa.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("provider_payment_id", sa.String(191), nullable=False),
        sa.Column("provider_version", sa.String(80), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("qbo_customer_id", sa.String(191), nullable=False),
        sa.Column("native_receipt_id", U, nullable=False),
        sa.Column("native_customer_id", U, nullable=False),
        sa.Column("payment_date", sa.Date, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("total_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("unapplied_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("application_count", sa.Integer, nullable=False),
        sa.Column("binding_receipt_digest", sa.String(64), nullable=False),
        sa.Column("invoice_crosswalk_digest", sa.String(64), nullable=False),
        sa.Column("duplicate_exclusion_digest", sa.String(64), nullable=False),
        sa.Column("application_set_digest", sa.String(64), nullable=False),
        sa.Column("authority_digest", sa.String(64), nullable=False),
        sa.Column("evidence_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(56), nullable=False),
        sa.Column("admitted_by_user_id", U, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("admitted_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(["company_id", "branch_id"], ["branches.company_id", "branches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["company_id", "native_receipt_id"], ["payment_receipts.company_id", "payment_receipts.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("status = 'BOUND_EXISTING_NATIVE_RECEIPT_EVIDENCE'", name="ck_qbo_linked_payment_admission_status"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$' AND total_amount > 0 AND application_count > 0 AND unapplied_amount = 0", name="ck_qbo_linked_payment_admission_amounts"),
        sa.CheckConstraint("length(source_digest) = 64 AND length(binding_receipt_digest) = 64 AND length(invoice_crosswalk_digest) = 64 AND length(duplicate_exclusion_digest) = 64 AND length(application_set_digest) = 64 AND length(authority_digest) = 64 AND length(evidence_digest) = 64", name="ck_qbo_linked_payment_admission_digests"),
        sa.UniqueConstraint("company_id", "realm_id", "provider_payment_id", name="uq_qbo_linked_payment_admission_source"),
        sa.UniqueConstraint("company_id", "native_receipt_id", name="uq_qbo_linked_payment_admission_receipt"),
        sa.UniqueConstraint("company_id", "id", name="uq_qbo_linked_payment_admission_scope"),
    )
    op.create_index("ix_qbo_linked_payment_admission_company_date", "qbo_historical_linked_payment_admissions", ["company_id", "branch_id", "payment_date"])
    op.create_table(
        "qbo_historical_linked_payment_applications",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, nullable=False),
        sa.Column("admission_id", U, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("provider_invoice_id", sa.String(191), nullable=False),
        sa.Column("invoice_admission_id", U, nullable=False),
        sa.Column("native_invoice_id", U, nullable=False),
        sa.Column("native_receipt_event_id", U, nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("application_digest", sa.String(64), nullable=False),
        sa.Column("native_application_evidence_digest", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["company_id", "admission_id"], ["qbo_historical_linked_payment_admissions.company_id", "qbo_historical_linked_payment_admissions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["company_id", "invoice_admission_id"], ["qbo_historical_invoice_admissions.company_id", "qbo_historical_invoice_admissions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["company_id", "native_invoice_id"], ["invoices.company_id", "invoices.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("position > 0 AND amount > 0 AND length(application_digest) = 64 AND length(native_application_evidence_digest) = 64", name="ck_qbo_linked_payment_application_evidence"),
        sa.UniqueConstraint("admission_id", "position", name="uq_qbo_linked_payment_application_position"),
        sa.UniqueConstraint("admission_id", "provider_invoice_id", name="uq_qbo_linked_payment_application_invoice"),
    )
    op.create_table(
        "qbo_historical_linked_payment_holds",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, sa.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("provider_payment_id", sa.String(191), nullable=False),
        sa.Column("provider_version", sa.String(80), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("reason_code", sa.String(120), nullable=False),
        sa.Column("reason_detail", sa.Text, nullable=False),
        sa.Column("authority_digest", sa.String(64), nullable=False),
        sa.Column("hold_digest", sa.String(64), nullable=False),
        sa.Column("evidence", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("held_by_user_id", U, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("held_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(["company_id", "branch_id"], ["branches.company_id", "branches.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("length(source_digest) = 64 AND length(authority_digest) = 64 AND length(hold_digest) = 64", name="ck_qbo_linked_payment_hold_digests"),
        sa.UniqueConstraint("company_id", "realm_id", "provider_payment_id", "provider_version", "source_digest", name="uq_qbo_linked_payment_hold_revision"),
    )
    _secure("qbo_historical_linked_payment_admissions", branch_scoped=True)
    _secure("qbo_historical_linked_payment_applications", branch_scoped=False)
    _secure("qbo_historical_linked_payment_holds", branch_scoped=True)
    op.execute("""
        CREATE FUNCTION acp_qbo_historical_linked_payment_immutable()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'QBO historical linked-payment evidence is append-only';
        END; $$
    """)
    for table in (
        "qbo_historical_linked_payment_admissions",
        "qbo_historical_linked_payment_applications",
        "qbo_historical_linked_payment_holds",
    ):
        op.execute(f"""
            CREATE TRIGGER {table}_immutable
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION acp_qbo_historical_linked_payment_immutable()
        """)


def downgrade() -> None:
    for table in (
        "qbo_historical_linked_payment_holds",
        "qbo_historical_linked_payment_applications",
        "qbo_historical_linked_payment_admissions",
    ):
        op.execute(f"DROP TRIGGER {table}_immutable ON {table}")
    op.execute("DROP FUNCTION acp_qbo_historical_linked_payment_immutable()")
    op.drop_table("qbo_historical_linked_payment_holds")
    op.drop_table("qbo_historical_linked_payment_applications")
    op.drop_index("ix_qbo_linked_payment_admission_company_date", table_name="qbo_historical_linked_payment_admissions")
    op.drop_table("qbo_historical_linked_payment_admissions")
