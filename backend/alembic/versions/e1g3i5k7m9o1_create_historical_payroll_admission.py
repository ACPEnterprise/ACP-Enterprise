"""Create tenant-isolated historical Payroll admission.

Revision ID: e1g3i5k7m9o1
Revises: d9f5h7j1l3n5
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e1g3i5k7m9o1"
down_revision: str | Sequence[str] | None = "d9f5h7j1l3n5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

U = postgresql.UUID(as_uuid=True)
TZ = sa.DateTime(timezone=True)


def _secure(table: str) -> None:
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    op.execute(
        f'CREATE POLICY "acp_tenant_isolation" ON "{table}" '
        "USING (company_id = acp_rls_company_id()) "
        "WITH CHECK (company_id = acp_rls_company_id())"
    )


def upgrade() -> None:
    op.create_table(
        "historical_payroll_identities",
        sa.Column("id", U, primary_key=True),
        sa.Column(
            "company_id",
            U,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("native_employee_id", U),
        sa.Column("source_system", sa.String(40), nullable=False),
        sa.Column("source_identity", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("normalized_name", sa.String(200), nullable=False),
        sa.Column("resolution_state", sa.String(20), nullable=False),
        sa.Column("resolution_reason", sa.String(240), nullable=False),
        sa.Column("evidence_digest", sa.String(64), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("updated_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "native_employee_id"],
            ["employees.company_id", "employees.id"],
            name="fk_historical_payroll_identity_employee",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "resolution_state IN ('MATCHED','UNRESOLVED','QUARANTINED')",
            name="ck_historical_payroll_identity_resolution",
        ),
        sa.UniqueConstraint(
            "company_id",
            "source_system",
            "source_identity",
            name="uq_historical_payroll_identity_source",
        ),
        sa.UniqueConstraint(
            "company_id", "id", name="uq_historical_payroll_identity_company_id"
        ),
    )
    op.create_index(
        "ix_historical_payroll_identity_resolution",
        "historical_payroll_identities",
        ["company_id", "resolution_state"],
    )
    op.create_table(
        "historical_paychecks",
        sa.Column("id", U, primary_key=True),
        sa.Column(
            "company_id",
            U,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("historical_identity_id", U, nullable=False),
        sa.Column("native_employee_id", U),
        sa.Column("source_identity", sa.String(64), nullable=False),
        sa.Column("source_file_sha256", sa.String(64), nullable=False),
        sa.Column("row_sha256", sa.String(64), nullable=False),
        sa.Column("source_row_number", sa.Integer(), nullable=False),
        sa.Column("pay_date", sa.Date()),
        sa.Column("gross_wages", sa.Numeric(18, 2)),
        sa.Column("net_wages", sa.Numeric(18, 2)),
        sa.Column("payment_method", sa.String(80)),
        sa.Column("reference", sa.String(120)),
        sa.Column("source_status", sa.String(80)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("migration_digest", sa.String(64), nullable=False),
        sa.Column("limitations", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "historical_identity_id"],
            [
                "historical_payroll_identities.company_id",
                "historical_payroll_identities.id",
            ],
            name="fk_historical_paycheck_identity",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "native_employee_id"],
            ["employees.company_id", "employees.id"],
            name="fk_historical_paycheck_employee",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "source_identity ~ '^[0-9a-f]{64}$' AND source_file_sha256 ~ '^[0-9a-f]{64}$' AND row_sha256 ~ '^[0-9a-f]{64}$' AND migration_digest ~ '^[0-9a-f]{64}$'",
            name="ck_historical_paycheck_digests",
        ),
        sa.CheckConstraint("currency = 'USD'", name="ck_historical_paycheck_currency"),
        sa.UniqueConstraint(
            "company_id", "source_identity", name="uq_historical_paycheck_source"
        ),
        sa.UniqueConstraint(
            "company_id", "id", name="uq_historical_paycheck_company_id"
        ),
    )
    op.create_index(
        "ix_historical_paycheck_employee_date",
        "historical_paychecks",
        ["company_id", "native_employee_id", "pay_date"],
    )
    _secure("historical_payroll_identities")
    _secure("historical_paychecks")


def downgrade() -> None:
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT count(*) FROM historical_paychecks")):
        raise RuntimeError("downgrade blocked: historical Payroll evidence exists")
    for table in ("historical_paychecks", "historical_payroll_identities"):
        op.execute(f'DROP POLICY IF EXISTS "acp_tenant_isolation" ON "{table}"')
    op.drop_table("historical_paychecks")
    op.drop_table("historical_payroll_identities")
