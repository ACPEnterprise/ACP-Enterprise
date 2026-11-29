"""Create encrypted read-only bank provider connection authority."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "c8e4g2i6k0m4"
down_revision: str | Sequence[str] | None = "x3y5z7a9c1e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "accounting_bank_provider_connections",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "company_id",
            UUID(as_uuid=True),
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(24), nullable=False),
        sa.Column("provider_item_id", sa.String(180), nullable=False),
        sa.Column("institution_id", sa.String(180), nullable=False),
        sa.Column("institution_name", sa.String(160), nullable=False),
        sa.Column("token_key_id", sa.String(80), nullable=False),
        sa.Column("token_nonce", sa.LargeBinary(), nullable=False),
        sa.Column("token_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("token_digest", sa.String(64), nullable=False),
        sa.Column("sync_cursor_nonce", sa.LargeBinary()),
        sa.Column("sync_cursor_ciphertext", sa.LargeBinary()),
        sa.Column("sync_cursor_digest", sa.String(64)),
        sa.Column("selected_accounts", JSONB(), nullable=False),
        sa.Column("consent_expires_at", sa.DateTime(timezone=True)),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("last_sync_at", sa.DateTime(timezone=True)),
        sa.Column("last_error_code", sa.String(80)),
        sa.Column(
            "created_by_user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "revoked_by_user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("provider IN ('plaid')", name="ck_bank_provider_identity"),
        sa.CheckConstraint(
            "state IN ('pending_account_binding','active','login_required','revoked','error')",
            name="ck_bank_provider_state",
        ),
        sa.UniqueConstraint(
            "company_id", "provider", "provider_item_id", name="uq_bank_provider_item"
        ),
        sa.UniqueConstraint("company_id", "id", name="uq_bank_provider_company_id"),
    )
    op.create_table(
        "accounting_bank_provider_webhook_receipts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", UUID(as_uuid=True), nullable=False),
        sa.Column("connection_id", UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(24), nullable=False),
        sa.Column("provider_item_id", sa.String(180), nullable=False),
        sa.Column("webhook_type", sa.String(80), nullable=False),
        sa.Column("webhook_code", sa.String(80), nullable=False),
        sa.Column("body_digest", sa.String(64), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "connection_id"],
            [
                "accounting_bank_provider_connections.company_id",
                "accounting_bank_provider_connections.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "company_id",
            "connection_id",
            "webhook_code",
            "body_digest",
            name="uq_bank_provider_webhook_replay",
        ),
    )
    op.create_table(
        "accounting_bank_provider_balance_snapshots",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", UUID(as_uuid=True), nullable=False),
        sa.Column("bank_account_id", UUID(as_uuid=True), nullable=False),
        sa.Column("current_balance", sa.Numeric(18, 2), nullable=False),
        sa.Column("available_balance", sa.Numeric(18, 2)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("source_as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "bank_account_id"],
            ["accounting_bank_accounts.company_id", "accounting_bank_accounts.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "company_id",
            "bank_account_id",
            "source_as_of",
            "source_digest",
            name="uq_bank_provider_balance_evidence",
        ),
    )
    op.create_table(
        "accounting_bank_provider_account_bindings",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", UUID(as_uuid=True), nullable=False),
        sa.Column("connection_id", UUID(as_uuid=True), nullable=False),
        sa.Column("provider_account_id", sa.String(180), nullable=False),
        sa.Column("bank_account_id", UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_by_user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "connection_id"],
            [
                "accounting_bank_provider_connections.company_id",
                "accounting_bank_provider_connections.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "bank_account_id"],
            ["accounting_bank_accounts.company_id", "accounting_bank_accounts.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "company_id",
            "connection_id",
            "provider_account_id",
            name="uq_bank_provider_account_identity",
        ),
        sa.UniqueConstraint(
            "company_id",
            "connection_id",
            "bank_account_id",
            name="uq_bank_provider_canonical_account",
        ),
    )


def downgrade() -> None:
    op.drop_table("accounting_bank_provider_account_bindings")
    op.drop_table("accounting_bank_provider_balance_snapshots")
    op.drop_table("accounting_bank_provider_webhook_receipts")
    op.drop_table("accounting_bank_provider_connections")
