"""Create governed historical payroll import ledger.

Revision ID: h9j1l3n5p7r9
Revises: f2h4j6l8n0p2
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "h9j1l3n5p7r9"
down_revision = "f2h4j6l8n0p2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "historical_payroll_import_batches",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("file_format", sa.String(12), nullable=False),
        sa.Column("entry_mode", sa.String(16), nullable=False, server_default="file"),
        sa.Column("mapped_columns", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("counts", postgresql.JSONB(), nullable=False),
        sa.Column("source_totals", postgresql.JSONB(), nullable=False),
        sa.Column("preview_digest", sa.String(64), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("committed_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("committed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('draft','preview_ready','committed','rejected')", name="ck_historical_payroll_import_batch_status"),
        sa.UniqueConstraint("company_id", "id", name="uq_historical_payroll_import_batch_company_id"),
    )
    op.create_index("ix_historical_payroll_import_batch_company_status", "historical_payroll_import_batches", ["company_id", "status"])
    op.create_table(
        "historical_payroll_import_rows",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("row_digest", sa.String(64), nullable=False),
        sa.Column("employee", sa.String(200), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True)),
        sa.Column("source_employee_reference", sa.String(240)),
        sa.Column("period_start", sa.Date()),
        sa.Column("period_end", sa.Date()),
        sa.Column("pay_date", sa.Date()),
        sa.Column("check_number", sa.String(80)),
        sa.Column("gross", sa.Numeric(18, 2)),
        sa.Column("net", sa.Numeric(18, 2)),
        sa.Column("employee_taxes", sa.Numeric(18, 2)),
        sa.Column("deductions", sa.Numeric(18, 2)),
        sa.Column("employer_taxes", sa.Numeric(18, 2)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("match_reason", sa.String(80), nullable=False),
        sa.Column("duplicate_of", sa.String(120)),
        sa.Column("errors", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("resolution_history", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("source_reference", sa.String(240)),
        sa.Column("supporting_document", sa.String(240)),
        sa.Column("source_payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id", "batch_id"], ["historical_payroll_import_batches.company_id", "historical_payroll_import_batches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["company_id", "employee_id"], ["employees.company_id", "employees.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("batch_id", "row_number", name="uq_historical_payroll_import_row_number"),
        sa.CheckConstraint("status IN ('READY','HELD','DUPLICATE','COMMITTED')", name="ck_historical_payroll_import_row_status"),
    )
    op.create_index("ix_historical_payroll_import_row_company_digest", "historical_payroll_import_rows", ["company_id", "row_digest"])
    op.create_table(
        "historical_payroll_reconciliations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("accounting_action", sa.String(32), nullable=False),
        sa.Column("source_totals", postgresql.JSONB(), nullable=False),
        sa.Column("reconciled_totals", postgresql.JSONB(), nullable=False),
        sa.Column("taxable_wages", postgresql.JSONB(), nullable=False),
        sa.Column("opening_ytd_balances", postgresql.JSONB(), nullable=False),
        sa.Column("accounting_transaction_refs", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("unresolved_fields", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("mismatch_details", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("evidence_digest", sa.String(64), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id", "batch_id"], ["historical_payroll_import_batches.company_id", "historical_payroll_import_batches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["company_id", "employee_id"], ["employees.company_id", "employees.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("company_id", "batch_id", "employee_id", name="uq_historical_payroll_reconciliation_employee"),
        sa.CheckConstraint("status IN ('draft','held','reviewed','reconciled')", name="ck_historical_payroll_reconciliation_status"),
        sa.CheckConstraint("accounting_action IN ('reference_existing','prepare_internal_entry','hold')", name="ck_historical_payroll_reconciliation_accounting_action"),
    )


def downgrade() -> None:
    op.drop_table("historical_payroll_reconciliations")
    op.drop_index("ix_historical_payroll_import_row_company_digest", table_name="historical_payroll_import_rows")
    op.drop_table("historical_payroll_import_rows")
    op.drop_index("ix_historical_payroll_import_batch_company_status", table_name="historical_payroll_import_batches")
    op.drop_table("historical_payroll_import_batches")
