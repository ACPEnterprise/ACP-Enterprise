"""Create immutable QBO dimension/master evidence.

Revision ID: a9c1e3g5i7k9
Revises: z8b0d2f4h6j8
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a9c1e3g5i7k9"
down_revision = "z8b0d2f4h6j8"
branch_labels = None
depends_on = None
U = postgresql.UUID(as_uuid=True)
TZ = sa.DateTime(timezone=True)
FAMILIES = "'item','class','department','term','payment_method','tax_agency','employee','purchase_order','time_activity'"
TABLES = (
    "qbo_historical_dimension_master_admissions",
    "qbo_historical_dimension_master_holds",
)


def _secure(table: str) -> None:
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    op.execute(
        f'CREATE POLICY "acp_tenant_isolation" ON "{table}" USING '
        "(company_id=acp_rls_company_id() AND acp_rls_branch_allowed(branch_id)) "
        "WITH CHECK (company_id=acp_rls_company_id() AND acp_rls_branch_allowed(branch_id))"
    )


def upgrade() -> None:
    op.create_table(
        "qbo_historical_dimension_master_admissions",
        sa.Column("id", U, primary_key=True),
        sa.Column(
            "company_id",
            U,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("family", sa.String(32), nullable=False),
        sa.Column("provider_record_id", sa.String(191), nullable=False),
        sa.Column("provider_version", sa.String(80), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("source_effective_date", sa.Date),
        sa.Column("currency", sa.String(3)),
        sa.Column("parent_source_id", sa.String(191)),
        sa.Column("native_target_id", U),
        sa.Column("binding_receipt_digest", sa.String(64), nullable=False),
        sa.Column("mapping_digest", sa.String(64), nullable=False),
        sa.Column("duplicate_exclusion_digest", sa.String(64), nullable=False),
        sa.Column("authority_digest", sa.String(64), nullable=False),
        sa.Column("evidence_digest", sa.String(64), nullable=False),
        sa.Column("evidence", postgresql.JSONB, nullable=False),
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
            f"family IN ({FAMILIES})", name="ck_qbo_dimension_master_family"
        ),
        sa.CheckConstraint(
            "status='BOUND_SOURCE_EVIDENCE_NO_POSTING'",
            name="ck_qbo_dimension_master_status",
        ),
        sa.CheckConstraint(
            "length(source_digest)=64 AND length(binding_receipt_digest)=64 AND length(mapping_digest)=64 AND length(duplicate_exclusion_digest)=64 AND length(authority_digest)=64 AND length(evidence_digest)=64",
            name="ck_qbo_dimension_master_digests",
        ),
        sa.UniqueConstraint(
            "company_id",
            "realm_id",
            "family",
            "provider_record_id",
            name="uq_qbo_dimension_master_source",
        ),
        sa.UniqueConstraint("company_id", "id", name="uq_qbo_dimension_master_scope"),
    )
    op.create_table(
        "qbo_historical_dimension_master_holds",
        sa.Column("id", U, primary_key=True),
        sa.Column(
            "company_id",
            U,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("family", sa.String(32), nullable=False),
        sa.Column("provider_record_id", sa.String(191), nullable=False),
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
            f"family IN ({FAMILIES})", name="ck_qbo_dimension_master_hold_family"
        ),
        sa.CheckConstraint(
            "length(source_digest)=64 AND length(authority_digest)=64 AND length(hold_digest)=64",
            name="ck_qbo_dimension_master_hold_digests",
        ),
        sa.UniqueConstraint(
            "company_id",
            "realm_id",
            "family",
            "provider_record_id",
            "provider_version",
            "source_digest",
            name="uq_qbo_dimension_master_hold_revision",
        ),
    )
    for table in TABLES:
        _secure(table)
    op.execute(
        "CREATE FUNCTION acp_qbo_dimension_master_immutable() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'QBO dimension/master evidence is append-only'; END; $$"
    )
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION acp_qbo_dimension_master_immutable()"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TRIGGER {table}_immutable ON {table}")
    op.execute("DROP FUNCTION acp_qbo_dimension_master_immutable()")
    for table in reversed(TABLES):
        op.drop_table(table)
