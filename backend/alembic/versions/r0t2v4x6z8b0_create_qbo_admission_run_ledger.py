"""Create durable QBO admission run ledger.

Revision ID: r0t2v4x6z8b0
Revises: q8d0f2h4j6l8
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "r0t2v4x6z8b0"
down_revision = "q8d0f2h4j6l8"
branch_labels = None
depends_on = None
U = postgresql.UUID(as_uuid=True)
TZ = sa.DateTime(timezone=True)


def _secure(table: str) -> None:
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    op.execute(
        f'CREATE POLICY "acp_tenant_isolation" ON "{table}" '
        "USING (company_id = acp_rls_company_id() AND acp_rls_branch_allowed(branch_id)) "
        "WITH CHECK (company_id = acp_rls_company_id() AND acp_rls_branch_allowed(branch_id))"
    )


def upgrade() -> None:
    op.create_table(
        "qbo_admission_runs",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, sa.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("source_run_id", sa.String(191), nullable=False),
        sa.Column("source_manifest_sha256", sa.String(64), nullable=False),
        sa.Column("package_digest", sa.String(64), nullable=False),
        sa.Column("authority_digest", sa.String(64), nullable=False),
        sa.Column("authority_digests", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(16), nullable=False, server_default="RUNNING"),
        sa.Column("created_by_user_id", U, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("completed_at", TZ),
        sa.Column("completion_receipt_digest", sa.String(64)),
        sa.ForeignKeyConstraint(["company_id", "branch_id"], ["branches.company_id", "branches.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("status IN ('RUNNING','COMPLETED')", name="ck_qbo_admission_run_status"),
        sa.CheckConstraint(
            "length(source_manifest_sha256) = 64 AND length(package_digest) = 64 "
            "AND length(authority_digest) = 64 AND (completion_receipt_digest IS NULL "
            "OR length(completion_receipt_digest) = 64)",
            name="ck_qbo_admission_run_digests",
        ),
        sa.CheckConstraint(
            "(status = 'COMPLETED') = (completed_at IS NOT NULL AND completion_receipt_digest IS NOT NULL)",
            name="ck_qbo_admission_run_completion",
        ),
        sa.UniqueConstraint("company_id", "source_manifest_sha256", name="uq_qbo_admission_run_source_package"),
        sa.UniqueConstraint("company_id", "id", name="uq_qbo_admission_run_company"),
    )
    op.create_index("ix_qbo_admission_run_company_status", "qbo_admission_runs", ["company_id", "branch_id", "status", "created_at"])
    op.create_table(
        "qbo_admission_run_phases",
        sa.Column("id", U, primary_key=True),
        sa.Column("company_id", U, nullable=False),
        sa.Column("branch_id", U, nullable=False),
        sa.Column("run_id", U, nullable=False),
        sa.Column("phase_name", sa.String(64), nullable=False),
        sa.Column("phase_order", sa.Integer, nullable=False),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("result_counts", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("result_payload", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("result_digest", sa.String(64)),
        sa.Column("reason_digest", sa.String(64)),
        sa.Column("recorded_by_user_id", U, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("recorded_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(["company_id", "branch_id"], ["branches.company_id", "branches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["company_id", "run_id"], ["qbo_admission_runs.company_id", "qbo_admission_runs.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("state IN ('STARTED','COMPLETED','FAILED')", name="ck_qbo_admission_phase_state"),
        sa.CheckConstraint("phase_order BETWEEN 1 AND 7 AND attempt >= 1", name="ck_qbo_admission_phase_order_attempt"),
        sa.CheckConstraint(
            "(state = 'COMPLETED' AND result_digest IS NOT NULL AND reason_digest IS NULL) OR "
            "(state = 'FAILED' AND result_digest IS NULL AND reason_digest IS NOT NULL) OR "
            "(state = 'STARTED' AND result_digest IS NULL AND reason_digest IS NULL)",
            name="ck_qbo_admission_phase_evidence",
        ),
        sa.CheckConstraint("(result_digest IS NULL OR length(result_digest) = 64) AND (reason_digest IS NULL OR length(reason_digest) = 64)", name="ck_qbo_admission_phase_digests"),
        sa.UniqueConstraint("run_id", "phase_name", "attempt", "state", name="uq_qbo_admission_phase_event"),
    )
    op.create_index("ix_qbo_admission_phase_run_order", "qbo_admission_run_phases", ["company_id", "run_id", "phase_order", "attempt", "recorded_at"])
    _secure("qbo_admission_runs")
    _secure("qbo_admission_run_phases")
    op.execute("""
        CREATE FUNCTION acp_qbo_admission_phase_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'qbo admission phase facts are append-only'; END; $$
    """)
    op.execute("""
        CREATE TRIGGER qbo_admission_phase_immutable BEFORE UPDATE OR DELETE ON qbo_admission_run_phases
        FOR EACH ROW EXECUTE FUNCTION acp_qbo_admission_phase_immutable()
    """)
    op.execute("""
        CREATE FUNCTION acp_qbo_admission_run_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'qbo admission runs cannot be deleted'; END IF;
          IF OLD.status <> 'RUNNING' OR NEW.status <> 'COMPLETED' OR OLD.completed_at IS NOT NULL
             OR NEW.completed_at IS NULL OR NEW.completion_receipt_digest IS NULL
             OR OLD.id IS DISTINCT FROM NEW.id OR OLD.company_id IS DISTINCT FROM NEW.company_id
             OR OLD.branch_id IS DISTINCT FROM NEW.branch_id OR OLD.source_run_id IS DISTINCT FROM NEW.source_run_id
             OR OLD.source_manifest_sha256 IS DISTINCT FROM NEW.source_manifest_sha256
             OR OLD.package_digest IS DISTINCT FROM NEW.package_digest OR OLD.authority_digest IS DISTINCT FROM NEW.authority_digest
             OR OLD.authority_digests IS DISTINCT FROM NEW.authority_digests
             OR OLD.created_by_user_id IS DISTINCT FROM NEW.created_by_user_id OR OLD.created_at IS DISTINCT FROM NEW.created_at
          THEN RAISE EXCEPTION 'invalid qbo admission run mutation'; END IF;
          RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER qbo_admission_run_guard BEFORE UPDATE OR DELETE ON qbo_admission_runs
        FOR EACH ROW EXECUTE FUNCTION acp_qbo_admission_run_guard()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER qbo_admission_run_guard ON qbo_admission_runs")
    op.execute("DROP FUNCTION acp_qbo_admission_run_guard()")
    op.execute("DROP TRIGGER qbo_admission_phase_immutable ON qbo_admission_run_phases")
    op.execute("DROP FUNCTION acp_qbo_admission_phase_immutable()")
    op.drop_index("ix_qbo_admission_phase_run_order", table_name="qbo_admission_run_phases")
    op.drop_table("qbo_admission_run_phases")
    op.drop_index("ix_qbo_admission_run_company_status", table_name="qbo_admission_runs")
    op.drop_table("qbo_admission_runs")
