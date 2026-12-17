"""Archive native files without deleting their bytes, captions or links."""

import sqlalchemy as sa
from alembic import op

revision = "713f84cd5e62"
down_revision = "f6912854dc71"
branch_labels = None
depends_on = None


def upgrade():
    owner = ["company_id", "branch_id", "customer_id"]
    op.create_table(
        "customer_file_archives",
        sa.Column("file_id", sa.UUID(), primary_key=True),
        *(
            sa.Column(key, sa.UUID(), nullable=False)
            for key in [*owner, "author_user_id"]
        ),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_customer_file_archives_version"),
        sa.ForeignKeyConstraint(
            [*owner, "file_id"],
            [f"customer_files.{key}" for key in [*owner, "id"]],
            name="fk_customer_file_archives_file",
        ),
    )
    op.execute("ALTER TABLE customer_file_archives ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE customer_file_archives FORCE ROW LEVEL SECURITY")
    scope = "company_id = acp_rls_company_id() AND acp_rls_branch_allowed(branch_id)"
    op.execute(
        f"CREATE POLICY acp_tenant_isolation ON customer_file_archives USING ({scope}) WITH CHECK ({scope})"
    )


def downgrade():
    # Never discard visibility decisions or their version history. An RLS-filtered
    # count would miss other branches, so require an unrestricted migration role.
    op.execute("LOCK TABLE customer_file_archives IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        DECLARE prior_rls text := current_setting('row_security');
        BEGIN
            PERFORM set_config('row_security', 'off', true);
            IF EXISTS (SELECT 1 FROM customer_file_archives) THEN
                RAISE EXCEPTION 'Customer file archive history exists. Preserve it before rollback.';
            END IF;
            PERFORM set_config('row_security', prior_rls, true);
        END;
        $$;
    """)
    op.drop_table("customer_file_archives")
