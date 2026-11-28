"""Add tenant merchant configuration and provider-hosted checkout authority.

Revision ID: a6c8e0g2i4k7
Revises: z5b7d9f1h3j6
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a6c8e0g2i4k7"
down_revision: str | Sequence[str] | None = "z5b7d9f1h3j6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

U = postgresql.UUID(as_uuid=True)
TZ = sa.DateTime(timezone=True)
M = sa.Numeric(18, 2)


def upgrade() -> None:
    op.drop_constraint(
        "payment_settlements_check", "payment_settlements", type_="check"
    )
    op.create_check_constraint(
        "ck_payment_settlements_nonnegative",
        "payment_settlements",
        "gross_amount >= 0 AND refund_amount >= 0 AND dispute_amount >= 0 "
        "AND fee_amount >= 0",
    )
    op.create_table(
        "payment_merchant_accounts",
        sa.Column("id", U, primary_key=True),
        sa.Column(
            "company_id",
            U,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("environment", sa.String(16), nullable=False),
        sa.Column("merchant_account", sa.String(120), nullable=False),
        sa.Column("location_id", sa.String(120), nullable=False),
        sa.Column("api_credential_reference", sa.String(240), nullable=False),
        sa.Column("webhook_secret_reference", sa.String(240), nullable=False),
        sa.Column("webhook_notification_url", sa.String(500), nullable=False),
        sa.Column("accepted_methods", postgresql.JSONB(), nullable=False),
        sa.Column(
            "mobile_collection_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "activated_by_user_id",
            U,
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
        ),
        sa.Column("activated_at", TZ),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("updated_at", TZ, nullable=False),
        sa.CheckConstraint(
            "environment IN ('sandbox','production')",
            name="ck_payment_merchant_accounts_environment",
        ),
        sa.CheckConstraint(
            "status IN ('pending','active','disabled','revoked')",
            name="ck_payment_merchant_accounts_status",
        ),
        sa.CheckConstraint(
            "api_credential_reference NOT LIKE '%://%' AND "
            "webhook_secret_reference NOT LIKE '%://%'",
            name="ck_payment_merchant_accounts_opaque_references",
        ),
        sa.UniqueConstraint("company_id", "provider", "merchant_account"),
        sa.UniqueConstraint("company_id", "id"),
    )
    op.create_index(
        "ix_payment_merchant_accounts_active",
        "payment_merchant_accounts",
        ["company_id", "environment", "status"],
    )
    op.create_index(
        "uq_payment_merchant_accounts_one_active_company",
        "payment_merchant_accounts",
        ["company_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_table(
        "payment_hosted_checkout_sessions",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, nullable=False),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("customer_id", U, nullable=False),
        sa.Column("invoice_id", U, nullable=False),
        sa.Column("intent_id", U, nullable=False),
        sa.Column("merchant_configuration_id", U, nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("merchant_account", sa.String(120), nullable=False),
        sa.Column("provider_checkout_id", sa.String(255)),
        sa.Column("provider_order_id", sa.String(255)),
        sa.Column("checkout_url", sa.String(1000)),
        sa.Column("amount", M, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("accepted_methods", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("idempotency_key", sa.String(120), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("provider_evidence_digest", sa.String(64)),
        sa.Column(
            "created_by_user_id",
            U,
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("updated_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "customer_id"],
            ["customers.company_id", "customers.id"],
            name="fk_payment_hosted_checkouts_customer_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "branch_id", "invoice_id", "customer_id"],
            [
                "invoices.company_id",
                "invoices.branch_id",
                "invoices.id",
                "invoices.customer_id",
            ],
            name="fk_payment_hosted_checkouts_invoice_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "intent_id"],
            ["payment_intents.company_id", "payment_intents.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "merchant_configuration_id"],
            ["payment_merchant_accounts.company_id", "payment_merchant_accounts.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "status IN ('creating','active','completed','failed','expired','cancelled','reconciliation_required')",
            name="ck_payment_hosted_checkout_sessions_status",
        ),
        sa.UniqueConstraint("company_id", "idempotency_key"),
        sa.UniqueConstraint("company_id", "provider", "provider_checkout_id"),
        sa.UniqueConstraint("company_id", "provider", "provider_order_id"),
        sa.UniqueConstraint("company_id", "id"),
    )
    op.create_index(
        "ix_payment_hosted_checkout_sessions_scope",
        "payment_hosted_checkout_sessions",
        ["company_id", "branch_id", "invoice_id", "status"],
    )
    op.create_table(
        "payment_provider_operation_routes",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, nullable=False),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("merchant_account", sa.String(120), nullable=False),
        sa.Column("reference_kind", sa.String(16), nullable=False),
        sa.Column("provider_reference_id", sa.String(255), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "branch_id"],
            ["branches.company_id", "branches.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "reference_kind IN ('order','refund')",
            name="ck_payment_provider_operation_routes_kind",
        ),
        sa.UniqueConstraint(
            "company_id",
            "provider",
            "merchant_account",
            "reference_kind",
            "provider_reference_id",
        ),
    )
    for table in (
        "payment_merchant_accounts",
        "payment_hosted_checkout_sessions",
        "payment_provider_operation_routes",
    ):
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    op.execute(
        "CREATE POLICY acp_tenant_isolation ON payment_merchant_accounts "
        "USING (company_id = acp_rls_company_id()) "
        "WITH CHECK (company_id = acp_rls_company_id())"
    )
    op.execute(
        "CREATE POLICY acp_tenant_isolation ON payment_hosted_checkout_sessions "
        "USING (company_id = acp_rls_company_id() AND acp_rls_branch_allowed(branch_id)) "
        "WITH CHECK (company_id = acp_rls_company_id() AND acp_rls_branch_allowed(branch_id))"
    )
    op.execute(
        "CREATE POLICY acp_tenant_isolation ON payment_provider_operation_routes "
        "USING (company_id = acp_rls_company_id()) "
        "WITH CHECK (company_id = acp_rls_company_id())"
    )


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM payment_provider_operation_routes) "
        "OR EXISTS (SELECT 1 FROM payment_hosted_checkout_sessions) "
        "OR EXISTS (SELECT 1 FROM payment_merchant_accounts) THEN "
        "RAISE EXCEPTION 'downgrade blocked: merchant payment authority exists'; "
        "END IF; END $$"
    )
    op.drop_table("payment_provider_operation_routes")
    op.drop_table("payment_hosted_checkout_sessions")
    op.drop_table("payment_merchant_accounts")
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM payment_settlements WHERE "
        "gross_amount - refund_amount - dispute_amount - fee_amount "
        "+ adjustment_amount <> net_amount) THEN "
        "RAISE EXCEPTION 'downgrade blocked: settlement variance exists'; "
        "END IF; END $$"
    )
    op.drop_constraint(
        "ck_payment_settlements_nonnegative", "payment_settlements", type_="check"
    )
    op.create_check_constraint(
        "payment_settlements_check",
        "payment_settlements",
        "gross_amount - refund_amount - dispute_amount - fee_amount "
        "+ adjustment_amount = net_amount",
    )
