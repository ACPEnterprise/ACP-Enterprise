"""Govern QBO fully-unapplied receipt evidence.

Revision ID: q7c9e1g3i5k7
Revises: p6a8c0e2g4i6
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "q7c9e1g3i5k7"
down_revision = "p6a8c0e2g4i6"
branch_labels = None
depends_on = None

U = postgresql.UUID(as_uuid=True)
TZ = sa.DateTime(timezone=True)


def _secure(table: str) -> None:
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    op.execute(
        f'CREATE POLICY "acp_tenant_isolation" ON "{table}" '
        "USING (company_id = acp_rls_company_id() "
        "AND acp_rls_branch_allowed(branch_id)) "
        "WITH CHECK (company_id = acp_rls_company_id() "
        "AND acp_rls_branch_allowed(branch_id))"
    )


def upgrade() -> None:
    op.create_table(
        "qbo_unapplied_receipt_decisions",
        sa.Column("id", U, primary_key=True),
        sa.Column(
            "company_id",
            U,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("provider_record_id", sa.String(191), nullable=False),
        sa.Column("provider_version", sa.String(80), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("customer_source_identity_id", U, nullable=False),
        sa.Column("customer_id", U, nullable=False),
        sa.Column("transaction_date", TZ, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("treatment", sa.String(80), nullable=False),
        sa.Column("duplicate_disposition", sa.String(32), nullable=False),
        sa.Column("accountant_register_digest", sa.String(64), nullable=False),
        sa.Column("duplicate_register_digest", sa.String(64), nullable=False),
        sa.Column("hcp_evidence_digest", sa.String(64), nullable=False),
        sa.Column("manual_evidence_digest", sa.String(64), nullable=False),
        sa.Column("processor_evidence_digest", sa.String(64), nullable=False),
        sa.Column("unapplied_control_digest", sa.String(64), nullable=False),
        sa.Column("decision_digest", sa.String(64), nullable=False),
        sa.Column(
            "approved_by_user_id",
            U,
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("approved_at", TZ, nullable=False),
        sa.Column(
            "independently_approved_by_user_id",
            U,
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("independently_approved_at", TZ, nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customer_source_identity_id", "company_id", "branch_id", "customer_id"],
            [
                "customer_source_identities.id",
                "customer_source_identities.company_id",
                "customer_source_identities.branch_id",
                "customer_source_identities.customer_id",
            ],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "treatment = 'RETAIN_AS_UNAPPLIED_CUSTOMER_RECEIPT'",
            name="ck_qbo_unapplied_decision_treatment",
        ),
        sa.CheckConstraint(
            "duplicate_disposition = 'PROVEN_UNIQUE'",
            name="ck_qbo_unapplied_decision_duplicate",
        ),
        sa.CheckConstraint(
            "amount > 0 AND currency = 'USD'", name="ck_qbo_unapplied_decision_amount"
        ),
        sa.CheckConstraint(
            "length(source_digest) = 64 AND length(accountant_register_digest) = 64 "
            "AND length(duplicate_register_digest) = 64 "
            "AND length(hcp_evidence_digest) = 64 AND length(manual_evidence_digest) = 64 "
            "AND length(processor_evidence_digest) = 64 AND length(unapplied_control_digest) = 64 "
            "AND length(decision_digest) = 64",
            name="ck_qbo_unapplied_decision_digests",
        ),
        sa.CheckConstraint(
            "approved_by_user_id <> independently_approved_by_user_id",
            name="ck_qbo_unapplied_decision_separation",
        ),
        sa.UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_record_id",
            "provider_version",
            "source_digest",
            name="uq_qbo_unapplied_decision_source_revision",
        ),
    )
    op.create_table(
        "qbo_payment_receipt_source_mappings",
        sa.Column("id", U, primary_key=True),
        sa.Column(
            "company_id",
            U,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("realm_id", sa.String(160), nullable=False),
        sa.Column("provider_record_id", sa.String(191), nullable=False),
        sa.Column("provider_version", sa.String(80), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column(
            "receipt_evidence_id",
            U,
            sa.ForeignKey("invoice_payment_receipt_evidence.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "decision_id",
            U,
            sa.ForeignKey("qbo_unapplied_receipt_decisions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "customer_source_identity_id",
            U,
            sa.ForeignKey("customer_source_identities.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("deposit_account_reference", sa.String(191)),
        sa.Column("evidence_digest", sa.String(64), nullable=False),
        sa.Column("acquired_at", TZ, nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "length(source_digest) = 64 AND length(evidence_digest) = 64",
            name="ck_qbo_receipt_mapping_digests",
        ),
        sa.UniqueConstraint(
            "company_id",
            "realm_id",
            "provider_record_id",
            "provider_version",
            name="uq_qbo_receipt_mapping_source_revision",
        ),
        sa.UniqueConstraint(
            "company_id", "receipt_evidence_id", name="uq_qbo_receipt_mapping_native"
        ),
    )
    _secure("qbo_unapplied_receipt_decisions")
    _secure("qbo_payment_receipt_source_mappings")


def downgrade() -> None:
    for table in (
        "qbo_payment_receipt_source_mappings",
        "qbo_unapplied_receipt_decisions",
    ):
        op.execute(f'DROP POLICY IF EXISTS "acp_tenant_isolation" ON "{table}"')
        op.execute(f'ALTER TABLE "{table}" NO FORCE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY')
    op.drop_table("qbo_payment_receipt_source_mappings")
    op.drop_table("qbo_unapplied_receipt_decisions")
