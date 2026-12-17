"""Branch-private native customer files."""

import sqlalchemy as sa
from alembic import op

revision = "b8512f7ac469"
down_revision = "n7r9t1v3x5z7"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "customer_files",
        *(
            sa.Column(key, sa.UUID(), nullable=False, primary_key=key == "id")
            for key in (
                "id",
                "company_id",
                "branch_id",
                "customer_id",
                "author_user_id",
            )
        ),
        sa.Column("filename", sa.String(180), nullable=False),
        sa.Column("media_type", sa.String(32), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "customer_id"], ["customers.company_id", "customers.id"]
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "branch_id"], ["branches.company_id", "branches.id"]
        ),
        sa.UniqueConstraint(
            "company_id",
            "branch_id",
            "customer_id",
            "sha256",
            name="uq_customer_files_content",
        ),
        sa.CheckConstraint(
            "size_bytes BETWEEN 1 AND 10485760 AND length(content) = size_bytes",
            name="ck_customer_files_size",
        ),
    )
    op.create_index(
        "ix_customer_files_page",
        "customer_files",
        ["company_id", "branch_id", "customer_id", "created_at", "id"],
    )
    op.execute("ALTER TABLE customer_files ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE customer_files FORCE ROW LEVEL SECURITY")
    scope = "company_id = acp_rls_company_id() AND acp_rls_branch_allowed(branch_id)"
    op.execute(
        f"CREATE POLICY acp_tenant_isolation ON customer_files USING ({scope}) WITH CHECK ({scope})"
    )


def downgrade():
    # Block concurrent inserts and fail closed if branch policies hide rows.
    op.execute("LOCK TABLE customer_files IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        DECLARE prior_rls text := current_setting('row_security');
        BEGIN
            PERFORM set_config('row_security', 'off', true);
            IF EXISTS (SELECT 1 FROM customer_files) THEN
                RAISE EXCEPTION 'Original customer files exist. Preserve them before rollback.';
            END IF;
            PERFORM set_config('row_security', prior_rls, true);
        END;
        $$;
    """)
    op.drop_table("customer_files")
