"""Create per-user, per-company navigation preferences."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "r4t6v8x0z2b4"
down_revision = "n7r9t1v3x5z7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "navigation_preferences",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_order", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("more_item_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "company_id", name="uq_navigation_preferences_user_company"),
    )
    op.create_index("ix_navigation_preferences_company_user", "navigation_preferences", ["company_id", "user_id"])
    op.execute('ALTER TABLE "navigation_preferences" ENABLE ROW LEVEL SECURITY')
    op.execute('ALTER TABLE "navigation_preferences" FORCE ROW LEVEL SECURITY')
    op.execute(
        'CREATE POLICY "acp_navigation_preferences_isolation" ON "navigation_preferences" '
        "USING (company_id = acp_rls_company_id() AND user_id = acp_rls_user_id()) "
        "WITH CHECK (company_id = acp_rls_company_id() AND user_id = acp_rls_user_id())"
    )


def downgrade() -> None:
    op.execute('DROP POLICY IF EXISTS "acp_navigation_preferences_isolation" ON "navigation_preferences"')
    op.drop_index("ix_navigation_preferences_company_user", table_name="navigation_preferences")
    op.drop_table("navigation_preferences")
