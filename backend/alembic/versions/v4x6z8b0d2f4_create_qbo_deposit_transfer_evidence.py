"""Create immutable QBO Deposit and Transfer evidence.

Revision ID: v4x6z8b0d2f4
Revises: u3w5y7a9c1e3
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "v4x6z8b0d2f4"
down_revision = "u3w5y7a9c1e3"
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
        "qbo_historical_cash_evidence_admissions",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, sa.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("family", sa.String(16), nullable=False),
        sa.Column("provider_transaction_id", sa.String(191), nullable=False),
        sa.Column("provider_version", sa.String(80), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("transaction_date", sa.Date, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("total_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("primary_account_source_identity_id", U, sa.ForeignKey("accounting_account_source_identities.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("primary_account_id", U, nullable=False),
        sa.Column("leg_count", sa.Integer, nullable=False),
        sa.Column("duplicate_disposition", sa.String(64), nullable=False),
        sa.Column("related_provider_transaction_id", sa.String(191)),
        sa.Column("duplicate_register_digest", sa.String(64), nullable=False),
        sa.Column("account_authority_digest", sa.String(64), nullable=False),
        sa.Column("authority_digest", sa.String(64), nullable=False),
        sa.Column("evidence_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(48), nullable=False),
        sa.Column("admitted_by_user_id", U, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("admitted_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(["company_id", "branch_id"], ["branches.company_id", "branches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["company_id", "primary_account_id"], ["accounting_accounts.company_id", "accounting_accounts.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("family IN ('deposit','transfer')", name="ck_qbo_historical_cash_evidence_family"),
        sa.CheckConstraint("status = 'BOUND_SOURCE_EVIDENCE_NO_POSTING'", name="ck_qbo_historical_cash_evidence_status"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$' AND total_amount > 0 AND leg_count > 0", name="ck_qbo_historical_cash_evidence_amounts"),
        sa.CheckConstraint("length(source_digest) = 64 AND length(duplicate_register_digest) = 64 AND length(account_authority_digest) = 64 AND length(authority_digest) = 64 AND length(evidence_digest) = 64", name="ck_qbo_historical_cash_evidence_digests"),
        sa.UniqueConstraint("company_id", "realm_id", "family", "provider_transaction_id", name="uq_qbo_historical_cash_evidence_source"),
        sa.UniqueConstraint("company_id", "realm_id", "family", "provider_transaction_id", "provider_version", name="uq_qbo_historical_cash_evidence_revision"),
        sa.UniqueConstraint("company_id", "id", name="uq_qbo_historical_cash_evidence_scope"),
    )
    op.create_table(
        "qbo_historical_cash_evidence_legs",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, nullable=False),
        sa.Column("admission_id", U, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("source_line_id", sa.String(191), nullable=False),
        sa.Column("source_account_id", sa.String(191), nullable=False),
        sa.Column("account_source_identity_id", U, sa.ForeignKey("accounting_account_source_identities.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("account_id", U, nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("linked_transaction_ids", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("account_mapping_digest", sa.String(64), nullable=False),
        sa.Column("leg_digest", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["company_id", "admission_id"], ["qbo_historical_cash_evidence_admissions.company_id", "qbo_historical_cash_evidence_admissions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["company_id", "account_id"], ["accounting_accounts.company_id", "accounting_accounts.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("position > 0 AND amount > 0 AND direction IN ('in','out')", name="ck_qbo_historical_cash_evidence_leg_values"),
        sa.CheckConstraint("length(account_mapping_digest) = 64 AND length(leg_digest) = 64", name="ck_qbo_historical_cash_evidence_leg_digests"),
        sa.UniqueConstraint("admission_id", "position", name="uq_qbo_historical_cash_evidence_leg_position"),
        sa.UniqueConstraint("admission_id", "source_line_id", name="uq_qbo_historical_cash_evidence_leg_source"),
    )
    op.create_table(
        "qbo_historical_cash_evidence_holds",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, sa.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("family", sa.String(16), nullable=False),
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
        sa.CheckConstraint("family IN ('deposit','transfer')", name="ck_qbo_historical_cash_evidence_hold_family"),
        sa.CheckConstraint("length(source_digest) = 64 AND length(authority_digest) = 64 AND length(hold_digest) = 64", name="ck_qbo_historical_cash_evidence_hold_digests"),
        sa.UniqueConstraint("company_id", "realm_id", "family", "provider_transaction_id", "provider_version", "source_digest", name="uq_qbo_historical_cash_evidence_hold_revision"),
    )
    _secure("qbo_historical_cash_evidence_admissions", branch_scoped=True)
    _secure("qbo_historical_cash_evidence_legs", branch_scoped=False)
    _secure("qbo_historical_cash_evidence_holds", branch_scoped=True)
    op.execute("""
        CREATE FUNCTION acp_qbo_historical_cash_evidence_immutable()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'QBO Deposit/Transfer evidence is append-only';
        END; $$
    """)
    for table in (
        "qbo_historical_cash_evidence_admissions",
        "qbo_historical_cash_evidence_legs",
        "qbo_historical_cash_evidence_holds",
    ):
        op.execute(f"""
            CREATE TRIGGER {table}_immutable
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION acp_qbo_historical_cash_evidence_immutable()
        """)


def downgrade() -> None:
    for table in (
        "qbo_historical_cash_evidence_holds",
        "qbo_historical_cash_evidence_legs",
        "qbo_historical_cash_evidence_admissions",
    ):
        op.execute(f"DROP TRIGGER {table}_immutable ON {table}")
    op.execute("DROP FUNCTION acp_qbo_historical_cash_evidence_immutable()")
    op.drop_table("qbo_historical_cash_evidence_holds")
    op.drop_table("qbo_historical_cash_evidence_legs")
    op.drop_table("qbo_historical_cash_evidence_admissions")
