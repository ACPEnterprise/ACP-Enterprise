"""Link branch-private customer files to zero or more of the customer's sites."""

import sqlalchemy as sa
from alembic import op

revision = "d35f9743c2a8"
down_revision = "b8512f7ac469"
branch_labels = None
depends_on = None


def upgrade():
    owner = ["company_id", "branch_id", "customer_id"]
    op.create_unique_constraint(
        "uq_customer_files_owner_id", "customer_files", [*owner, "id"]
    )
    op.create_table(
        "customer_file_locations",
        sa.Column("file_id", sa.UUID(), primary_key=True),
        sa.Column("location_id", sa.UUID(), primary_key=True),
        *(
            sa.Column(key, sa.UUID(), nullable=False)
            for key in [*owner, "author_user_id"]
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            [*owner, "file_id"],
            [f"customer_files.{key}" for key in [*owner, "id"]],
            name="fk_customer_file_locations_file",
        ),
        sa.ForeignKeyConstraint(
            ["location_id", "customer_id"],
            ["service_locations.id", "service_locations.customer_id"],
            name="fk_customer_file_locations_site",
        ),
    )
    op.create_index(
        "ix_customer_file_locations_site",
        "customer_file_locations",
        [*owner, "location_id", "file_id"],
    )
    op.execute("ALTER TABLE customer_file_locations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE customer_file_locations FORCE ROW LEVEL SECURITY")
    scope = "company_id = acp_rls_company_id() AND acp_rls_branch_allowed(branch_id)"
    op.execute(
        f"CREATE POLICY acp_tenant_isolation ON customer_file_locations USING ({scope}) WITH CHECK ({scope})"
    )


def downgrade():
    # Block concurrent inserts and fail closed if branch policies hide rows.
    op.execute("LOCK TABLE customer_file_locations IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        DECLARE prior_rls text := current_setting('row_security');
        BEGIN
            PERFORM set_config('row_security', 'off', true);
            IF EXISTS (SELECT 1 FROM customer_file_locations) THEN
                RAISE EXCEPTION 'Customer file location links exist. Preserve them before rollback.';
            END IF;
            PERFORM set_config('row_security', prior_rls, true);
        END;
        $$;
    """)
    op.drop_table("customer_file_locations")
    op.drop_constraint("uq_customer_files_owner_id", "customer_files", type_="unique")
