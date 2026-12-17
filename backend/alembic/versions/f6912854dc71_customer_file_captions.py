"""Keep editable file captions separate from the original customer upload."""

import sqlalchemy as sa
from alembic import op

revision = "f6912854dc71"
down_revision = "d35f9743c2a8"
branch_labels = None
depends_on = None


def upgrade():
    owner = ["company_id", "branch_id", "customer_id"]
    op.create_table(
        "customer_file_captions",
        sa.Column("file_id", sa.UUID(), primary_key=True),
        *(
            sa.Column(key, sa.UUID(), nullable=False)
            for key in [*owner, "author_user_id"]
        ),
        sa.Column("caption", sa.String(500), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_customer_file_captions_version"),
        sa.ForeignKeyConstraint(
            [*owner, "file_id"],
            [f"customer_files.{key}" for key in [*owner, "id"]],
            name="fk_customer_file_captions_file",
        ),
    )
    op.execute("ALTER TABLE customer_file_captions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE customer_file_captions FORCE ROW LEVEL SECURITY")
    scope = "company_id = acp_rls_company_id() AND acp_rls_branch_allowed(branch_id)"
    op.execute(
        f"CREATE POLICY acp_tenant_isolation ON customer_file_captions USING ({scope}) WITH CHECK ({scope})"
    )


def downgrade():
    op.drop_table("customer_file_captions")
