"""Link branch-private customer files to zero or more of the customer's jobs."""

import sqlalchemy as sa
from alembic import op

revision = "e27a30c16bd9"
down_revision = "713f84cd5e62"
branch_labels = None
depends_on = None


def upgrade():
    owner = ["company_id", "branch_id", "customer_id"]
    op.create_table(
        "customer_file_jobs",
        sa.Column("file_id", sa.UUID(), primary_key=True),
        sa.Column("job_id", sa.UUID(), primary_key=True),
        *(
            sa.Column(key, sa.UUID(), nullable=False)
            for key in [*owner, "author_user_id"]
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            [*owner, "file_id"],
            [f"customer_files.{key}" for key in [*owner, "id"]],
            name="fk_customer_file_jobs_file",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "branch_id", "job_id"],
            ["jobs.company_id", "jobs.branch_id", "jobs.id"],
            name="fk_customer_file_jobs_job",
        ),
    )
    op.create_index(
        "ix_customer_file_jobs_job",
        "customer_file_jobs",
        [*owner, "job_id", "file_id"],
    )
    op.execute("ALTER TABLE customer_file_jobs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE customer_file_jobs FORCE ROW LEVEL SECURITY")
    scope = "company_id = acp_rls_company_id() AND acp_rls_branch_allowed(branch_id)"
    op.execute(
        f"CREATE POLICY acp_tenant_isolation ON customer_file_jobs USING ({scope}) WITH CHECK ({scope})"
    )


def downgrade():
    # Never discard job associations. An RLS-filtered
    # count would miss other branches, so require an unrestricted migration role.
    op.execute("LOCK TABLE customer_file_jobs IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        DECLARE prior_rls text := current_setting('row_security');
        BEGIN
            PERFORM set_config('row_security', 'off', true);
            IF EXISTS (SELECT 1 FROM customer_file_jobs) THEN
                RAISE EXCEPTION 'Customer file job link history exists. Preserve it before rollback.';
            END IF;
            PERFORM set_config('row_security', prior_rls, true);
        END;
        $$;
    """)
    op.drop_table("customer_file_jobs")
