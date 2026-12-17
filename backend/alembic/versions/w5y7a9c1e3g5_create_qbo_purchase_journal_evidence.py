"""Create immutable QBO Purchase and JournalEntry evidence.

Revision ID: w5y7a9c1e3g5
Revises: v4x6z8b0d2f4
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "w5y7a9c1e3g5"
down_revision = "v4x6z8b0d2f4"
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
        "qbo_historical_purchase_journal_admissions",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, sa.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("family", sa.String(24), nullable=False),
        sa.Column("provider_transaction_id", sa.String(191), nullable=False),
        sa.Column("provider_version", sa.String(80), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("transaction_date", sa.Date, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("total_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("line_count", sa.Integer, nullable=False),
        sa.Column("source_payee_id", sa.String(191)),
        sa.Column("native_payee_id", U),
        sa.Column("payee_type", sa.String(24)),
        sa.Column("binding_receipt_digest", sa.String(64), nullable=False),
        sa.Column("binding_digest", sa.String(64), nullable=False),
        sa.Column("account_authority_digest", sa.String(64), nullable=False),
        sa.Column("duplicate_exclusion_digest", sa.String(64), nullable=False),
        sa.Column("authority_digest", sa.String(64), nullable=False),
        sa.Column("evidence_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(48), nullable=False),
        sa.Column("admitted_by_user_id", U, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("admitted_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(["company_id", "branch_id"], ["branches.company_id", "branches.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("family IN ('purchase','journal_entry')", name="ck_qbo_purchase_journal_family"),
        sa.CheckConstraint("status = 'BOUND_SOURCE_EVIDENCE_NO_POSTING'", name="ck_qbo_purchase_journal_status"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$' AND total_amount > 0 AND line_count > 0", name="ck_qbo_purchase_journal_amounts"),
        sa.CheckConstraint("length(source_digest) = 64 AND length(binding_receipt_digest) = 64 AND length(binding_digest) = 64 AND length(account_authority_digest) = 64 AND length(duplicate_exclusion_digest) = 64 AND length(authority_digest) = 64 AND length(evidence_digest) = 64", name="ck_qbo_purchase_journal_digests"),
        sa.UniqueConstraint("company_id", "realm_id", "family", "provider_transaction_id", name="uq_qbo_purchase_journal_source"),
        sa.UniqueConstraint("company_id", "id", name="uq_qbo_purchase_journal_scope"),
    )
    op.create_table(
        "qbo_historical_purchase_journal_lines",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, nullable=False),
        sa.Column("admission_id", U, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("source_line_id", sa.String(191), nullable=False),
        sa.Column("source_account_id", sa.String(191), nullable=False),
        sa.Column("account_source_identity_id", U, sa.ForeignKey("accounting_account_source_identities.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("account_id", U, nullable=False),
        sa.Column("source_item_id", sa.String(191)),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("source_class_id", sa.String(191)),
        sa.Column("native_class_id", U),
        sa.Column("source_location_id", sa.String(191)),
        sa.Column("native_location_id", U),
        sa.Column("account_mapping_digest", sa.String(64), nullable=False),
        sa.Column("dimension_mapping_digest", sa.String(64), nullable=False),
        sa.Column("line_digest", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["company_id", "admission_id"], ["qbo_historical_purchase_journal_admissions.company_id", "qbo_historical_purchase_journal_admissions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["company_id", "account_id"], ["accounting_accounts.company_id", "accounting_accounts.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("position > 0 AND amount > 0 AND direction IN ('debit','credit')", name="ck_qbo_purchase_journal_line_values"),
        sa.CheckConstraint("length(account_mapping_digest) = 64 AND length(dimension_mapping_digest) = 64 AND length(line_digest) = 64", name="ck_qbo_purchase_journal_line_digests"),
        sa.UniqueConstraint("admission_id", "position", name="uq_qbo_purchase_journal_line_position"),
        sa.UniqueConstraint("admission_id", "source_line_id", name="uq_qbo_purchase_journal_line_source"),
    )
    op.create_table(
        "qbo_historical_purchase_journal_holds",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, sa.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("family", sa.String(24), nullable=False),
        sa.Column("provider_transaction_id", sa.String(191), nullable=False),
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
        sa.CheckConstraint("family IN ('purchase','journal_entry')", name="ck_qbo_purchase_journal_hold_family"),
        sa.CheckConstraint("length(source_digest) = 64 AND length(authority_digest) = 64 AND length(hold_digest) = 64", name="ck_qbo_purchase_journal_hold_digests"),
        sa.UniqueConstraint("company_id", "realm_id", "family", "provider_transaction_id", "provider_version", "source_digest", name="uq_qbo_purchase_journal_hold_revision"),
    )
    _secure("qbo_historical_purchase_journal_admissions", branch_scoped=True)
    _secure("qbo_historical_purchase_journal_lines", branch_scoped=False)
    _secure("qbo_historical_purchase_journal_holds", branch_scoped=True)
    op.execute("""
        CREATE FUNCTION acp_qbo_historical_purchase_journal_immutable()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'QBO Purchase/Journal evidence is append-only';
        END; $$
    """)
    for table in (
        "qbo_historical_purchase_journal_admissions",
        "qbo_historical_purchase_journal_lines",
        "qbo_historical_purchase_journal_holds",
    ):
        op.execute(f"""
            CREATE TRIGGER {table}_immutable
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION acp_qbo_historical_purchase_journal_immutable()
        """)


def downgrade() -> None:
    for table in (
        "qbo_historical_purchase_journal_holds",
        "qbo_historical_purchase_journal_lines",
        "qbo_historical_purchase_journal_admissions",
    ):
        op.execute(f"DROP TRIGGER {table}_immutable ON {table}")
    op.execute("DROP FUNCTION acp_qbo_historical_purchase_journal_immutable()")
    op.drop_table("qbo_historical_purchase_journal_holds")
    op.drop_table("qbo_historical_purchase_journal_lines")
    op.drop_table("qbo_historical_purchase_journal_admissions")
