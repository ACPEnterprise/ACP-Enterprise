"""Create immutable QBO SalesReceipt evidence.

Revision ID: y7a9c1e3g5i7
Revises: x6z8b0d2f4h6
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "y7a9c1e3g5i7"
down_revision = "x6z8b0d2f4h6"
branch_labels = None
depends_on = None
U = postgresql.UUID(as_uuid=True)
TZ = sa.DateTime(timezone=True)
TABLES = (
    "qbo_historical_sales_receipt_admissions",
    "qbo_historical_sales_receipt_lines",
    "qbo_historical_sales_receipt_holds",
)


def _secure(table: str, *, branch: bool) -> None:
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    branch_sql = " AND acp_rls_branch_allowed(branch_id)" if branch else ""
    op.execute(
        f'CREATE POLICY "acp_tenant_isolation" ON "{table}" USING (company_id=acp_rls_company_id(){branch_sql}) WITH CHECK (company_id=acp_rls_company_id(){branch_sql})'
    )


def upgrade() -> None:
    op.create_table(
        "qbo_historical_sales_receipt_admissions",
        sa.Column("id", U, primary_key=True),
        sa.Column(
            "company_id",
            U,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("provider_transaction_id", sa.String(191), nullable=False),
        sa.Column("provider_version", sa.String(80), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("transaction_date", sa.Date, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("total_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("line_count", sa.Integer, nullable=False),
        sa.Column("source_customer_id", sa.String(191), nullable=False),
        sa.Column(
            "customer_source_identity_id",
            U,
            sa.ForeignKey("customer_source_identities.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "customer_id",
            U,
            sa.ForeignKey("customers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("service_location_id", U, nullable=False),
        sa.Column("job_id", U, nullable=False),
        sa.Column("deposit_account_source_id", sa.String(191), nullable=False),
        sa.Column("deposit_account_id", U, nullable=False),
        sa.Column("payment_method_source_id", sa.String(191), nullable=False),
        sa.Column("deposit_reference_id", sa.String(191), nullable=False),
        sa.Column("binding_receipt_digest", sa.String(64), nullable=False),
        sa.Column("binding_digest", sa.String(64), nullable=False),
        sa.Column("account_authority_digest", sa.String(64), nullable=False),
        sa.Column("duplicate_exclusion_digest", sa.String(64), nullable=False),
        sa.Column("payment_link_digest", sa.String(64), nullable=False),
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
        sa.CheckConstraint(
            "status='BOUND_SOURCE_EVIDENCE_NO_POSTING'",
            name="ck_qbo_sales_receipt_status",
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$' AND total_amount>0 AND line_count>0",
            name="ck_qbo_sales_receipt_amounts",
        ),
        sa.CheckConstraint(
            "length(source_digest)=64 AND length(binding_receipt_digest)=64 AND length(binding_digest)=64 AND length(account_authority_digest)=64 AND length(duplicate_exclusion_digest)=64 AND length(payment_link_digest)=64 AND length(authority_digest)=64 AND length(evidence_digest)=64",
            name="ck_qbo_sales_receipt_digests",
        ),
        sa.UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_transaction_id",
            name="uq_qbo_sales_receipt_source",
        ),
        sa.UniqueConstraint("company_id", "id", name="uq_qbo_sales_receipt_scope"),
    )
    op.create_table(
        "qbo_historical_sales_receipt_lines",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, nullable=False),
        sa.Column("admission_id", U, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("source_line_id", sa.String(191), nullable=False),
        sa.Column("source_item_id", sa.String(191), nullable=False),
        sa.Column("source_income_account_id", sa.String(191), nullable=False),
        sa.Column("income_account_id", U, nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("quantity", sa.Numeric(18, 6)),
        sa.Column("unit_price", sa.Numeric(18, 6)),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("source_tax_code_id", sa.String(191), nullable=False),
        sa.Column("tax_account_id", U),
        sa.Column("item_authority_digest", sa.String(64), nullable=False),
        sa.Column("account_mapping_digest", sa.String(64), nullable=False),
        sa.Column("tax_mapping_digest", sa.String(64), nullable=False),
        sa.Column("line_digest", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "admission_id"],
            [
                "qbo_historical_sales_receipt_admissions.company_id",
                "qbo_historical_sales_receipt_admissions.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "position>0 AND amount>0", name="ck_qbo_sales_receipt_line_values"
        ),
        sa.CheckConstraint(
            "length(item_authority_digest)=64 AND length(account_mapping_digest)=64 AND length(tax_mapping_digest)=64 AND length(line_digest)=64",
            name="ck_qbo_sales_receipt_line_digests",
        ),
        sa.UniqueConstraint(
            "admission_id", "position", name="uq_qbo_sales_receipt_line_position"
        ),
        sa.UniqueConstraint(
            "admission_id", "source_line_id", name="uq_qbo_sales_receipt_line_source"
        ),
    )
    op.create_table(
        "qbo_historical_sales_receipt_holds",
        sa.Column("id", U, primary_key=True),
        sa.Column(
            "company_id",
            U,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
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
            "length(source_digest)=64 AND length(authority_digest)=64 AND length(hold_digest)=64",
            name="ck_qbo_sales_receipt_hold_digests",
        ),
        sa.UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_transaction_id",
            "provider_version",
            "source_digest",
            name="uq_qbo_sales_receipt_hold_revision",
        ),
    )
    _secure(TABLES[0], branch=True)
    _secure(TABLES[1], branch=False)
    _secure(TABLES[2], branch=True)
    op.execute(
        "CREATE FUNCTION acp_qbo_sales_receipt_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'QBO SalesReceipt evidence is append-only'; END; $$"
    )
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION acp_qbo_sales_receipt_immutable()"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TRIGGER {table}_immutable ON {table}")
    op.execute("DROP FUNCTION acp_qbo_sales_receipt_immutable()")
    for table in reversed(TABLES):
        op.drop_table(table)
