"""Create immutable QBO credit/refund evidence.

Revision ID: u3w5y7a9c1e3
Revises: t2v4x6z8b0d2
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "u3w5y7a9c1e3"
down_revision = "t2v4x6z8b0d2"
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
        "qbo_historical_credit_refund_admissions",
        sa.Column("id", U, primary_key=True),
        sa.Column(
            "company_id",
            U,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("source_family", sa.String(32), nullable=False),
        sa.Column("provider_transaction_id", sa.String(191), nullable=False),
        sa.Column("provider_version", sa.String(80), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("qbo_customer_id", sa.String(191), nullable=False),
        sa.Column("qbo_invoice_id", sa.String(191), nullable=False),
        sa.Column("invoice_admission_id", U, nullable=False),
        sa.Column("native_invoice_id", U, nullable=False),
        sa.Column("native_customer_id", U, nullable=False),
        sa.Column("native_effect_id", U, nullable=False),
        sa.Column("transaction_date", sa.Date, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("total_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("allocation_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("line_count", sa.Integer, nullable=False),
        sa.Column("binding_receipt_digest", sa.String(64), nullable=False),
        sa.Column("binding_digest", sa.String(64), nullable=False),
        sa.Column("duplicate_exclusion_digest", sa.String(64), nullable=False),
        sa.Column("line_authority_digest", sa.String(64), nullable=False),
        sa.Column("authority_digest", sa.String(64), nullable=False),
        sa.Column("evidence_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(48), nullable=False),
        sa.Column(
            "admitted_by_user_id",
            U,
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("admitted_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "invoice_admission_id"],
            [
                "qbo_historical_invoice_admissions.company_id",
                "qbo_historical_invoice_admissions.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "source_family IN ('credit_memo','refund_receipt')",
            name="ck_qbo_credit_refund_family",
        ),
        sa.CheckConstraint(
            "status = 'BOUND_EXISTING_NATIVE_EVIDENCE'",
            name="ck_qbo_credit_refund_status",
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$' AND total_amount > 0 AND allocation_amount > 0 AND line_count > 0",
            name="ck_qbo_credit_refund_amounts",
        ),
        sa.CheckConstraint(
            "length(source_digest)=64 AND length(binding_receipt_digest)=64 AND length(binding_digest)=64 AND length(duplicate_exclusion_digest)=64 AND length(line_authority_digest)=64 AND length(authority_digest)=64 AND length(evidence_digest)=64",
            name="ck_qbo_credit_refund_digests",
        ),
        sa.UniqueConstraint(
            "company_id",
            "realm_id",
            "source_family",
            "provider_transaction_id",
            name="uq_qbo_credit_refund_source",
        ),
        sa.UniqueConstraint(
            "company_id",
            "native_effect_id",
            "source_family",
            name="uq_qbo_credit_refund_native_effect",
        ),
        sa.UniqueConstraint("company_id", "id", name="uq_qbo_credit_refund_scope"),
    )
    op.create_index(
        "ix_qbo_credit_refund_company_date",
        "qbo_historical_credit_refund_admissions",
        ["company_id", "branch_id", "transaction_date"],
    )
    op.create_table(
        "qbo_historical_credit_refund_lines",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, nullable=False),
        sa.Column("admission_id", U, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("source_line_id", sa.String(191), nullable=False),
        sa.Column("source_item_id", sa.String(191), nullable=False),
        sa.Column("item_provider_version", sa.String(80), nullable=False),
        sa.Column("item_source_digest", sa.String(64), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=False),
        sa.Column("unit_price", sa.Numeric(18, 4), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column(
            "income_account_source_identity_id",
            U,
            sa.ForeignKey(
                "accounting_account_source_identities.id", ondelete="RESTRICT"
            ),
            nullable=False,
        ),
        sa.Column("income_account_id", U, nullable=False),
        sa.Column("mapping_digest", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "admission_id"],
            [
                "qbo_historical_credit_refund_admissions.company_id",
                "qbo_historical_credit_refund_admissions.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "income_account_id"],
            ["accounting_accounts.company_id", "accounting_accounts.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "position > 0 AND amount > 0 AND quantity > 0 AND unit_price >= 0 AND length(item_source_digest)=64 AND length(mapping_digest)=64",
            name="ck_qbo_credit_refund_line_evidence",
        ),
        sa.UniqueConstraint(
            "admission_id", "position", name="uq_qbo_credit_refund_line_position"
        ),
        sa.UniqueConstraint(
            "admission_id", "source_line_id", name="uq_qbo_credit_refund_line_source"
        ),
    )
    op.create_table(
        "qbo_historical_credit_refund_holds",
        sa.Column("id", U, primary_key=True),
        sa.Column(
            "company_id",
            U,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("source_family", sa.String(32), nullable=False),
        sa.Column("provider_transaction_id", sa.String(191), nullable=False),
        sa.Column("provider_version", sa.String(80), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("reason_code", sa.String(120), nullable=False),
        sa.Column("reason_detail", sa.Text, nullable=False),
        sa.Column("authority_digest", sa.String(64), nullable=False),
        sa.Column("hold_digest", sa.String(64), nullable=False),
        sa.Column(
            "evidence",
            postgresql.JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "held_by_user_id",
            U,
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("held_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "source_family IN ('credit_memo','refund_receipt') AND length(source_digest)=64 AND length(authority_digest)=64 AND length(hold_digest)=64",
            name="ck_qbo_credit_refund_hold",
        ),
        sa.UniqueConstraint(
            "company_id",
            "realm_id",
            "source_family",
            "provider_transaction_id",
            "provider_version",
            "source_digest",
            name="uq_qbo_credit_refund_hold_revision",
        ),
    )
    for table, branch_scoped in (
        ("qbo_historical_credit_refund_admissions", True),
        ("qbo_historical_credit_refund_lines", False),
        ("qbo_historical_credit_refund_holds", True),
    ):
        _secure(table, branch_scoped=branch_scoped)
    op.execute(
        """CREATE FUNCTION acp_qbo_credit_refund_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'QBO credit/refund evidence is append-only'; END; $$"""
    )
    for table in (
        "qbo_historical_credit_refund_admissions",
        "qbo_historical_credit_refund_lines",
        "qbo_historical_credit_refund_holds",
    ):
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION acp_qbo_credit_refund_immutable()"
        )


def downgrade() -> None:
    for table in (
        "qbo_historical_credit_refund_holds",
        "qbo_historical_credit_refund_lines",
        "qbo_historical_credit_refund_admissions",
    ):
        op.execute(f"DROP TRIGGER {table}_immutable ON {table}")
    op.execute("DROP FUNCTION acp_qbo_credit_refund_immutable()")
    op.drop_table("qbo_historical_credit_refund_holds")
    op.drop_table("qbo_historical_credit_refund_lines")
    op.drop_index(
        "ix_qbo_credit_refund_company_date",
        table_name="qbo_historical_credit_refund_admissions",
    )
    op.drop_table("qbo_historical_credit_refund_admissions")
