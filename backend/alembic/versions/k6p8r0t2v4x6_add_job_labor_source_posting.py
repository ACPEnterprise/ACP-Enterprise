"""Allow governed direct job-labor source-posting rules.

Revision ID: k6p8r0t2v4x6
Revises: k5n7p9r1t3v5
"""

import sqlalchemy as sa
from alembic import op

revision = "k6p8r0t2v4x6"
down_revision = "k5n7p9r1t3v5"
branch_labels = None
depends_on = None


def _replace_constraints(source_types: str, event_types: str, pairs: str) -> None:
    table = "accounting_source_posting_rule_versions"
    op.drop_constraint("ck_accounting_source_rule_source_type", table, type_="check")
    op.drop_constraint("ck_accounting_source_rule_event_type", table, type_="check")
    op.drop_constraint("ck_accounting_source_rule_pair", table, type_="check")
    op.create_check_constraint("ck_accounting_source_rule_source_type", table, source_types)
    op.create_check_constraint("ck_accounting_source_rule_event_type", table, event_types)
    op.create_check_constraint("ck_accounting_source_rule_pair", table, pairs)


def upgrade() -> None:
    _replace_constraints(
        "source_type IN ('invoice','invoice_manual_payment',"
        "'inventory_material_issue','payroll_commission_earning_authority',"
        "'timekeeping_job_labor')",
        "event_type IN ('invoice.issued','invoice.manual_payment_recorded',"
        "'inventory.material_issued','payroll.commission_earning_approved',"
        "'timekeeping.job_work_clock_recorded')",
        "(source_type = 'invoice' AND event_type = 'invoice.issued') OR "
        "(source_type = 'invoice_manual_payment' AND "
        "event_type = 'invoice.manual_payment_recorded') OR "
        "(source_type = 'inventory_material_issue' AND "
        "event_type = 'inventory.material_issued') OR "
        "(source_type = 'payroll_commission_earning_authority' AND "
        "event_type = 'payroll.commission_earning_approved') OR "
        "(source_type = 'timekeeping_job_labor' AND "
        "event_type = 'timekeeping.job_work_clock_recorded')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    labor_rules = bind.execute(
        sa.text(
            "SELECT count(*) FROM accounting_source_posting_rule_versions "
            "WHERE source_type = 'timekeeping_job_labor'"
        )
    ).scalar_one()
    if labor_rules:
        raise RuntimeError("cannot downgrade while job-labor source-posting rules exist")
    _replace_constraints(
        "source_type IN ('invoice','invoice_manual_payment',"
        "'inventory_material_issue','payroll_commission_earning_authority')",
        "event_type IN ('invoice.issued','invoice.manual_payment_recorded',"
        "'inventory.material_issued','payroll.commission_earning_approved')",
        "(source_type = 'invoice' AND event_type = 'invoice.issued') OR "
        "(source_type = 'invoice_manual_payment' AND "
        "event_type = 'invoice.manual_payment_recorded') OR "
        "(source_type = 'inventory_material_issue' AND "
        "event_type = 'inventory.material_issued') OR "
        "(source_type = 'payroll_commission_earning_authority' AND "
        "event_type = 'payroll.commission_earning_approved')",
    )
