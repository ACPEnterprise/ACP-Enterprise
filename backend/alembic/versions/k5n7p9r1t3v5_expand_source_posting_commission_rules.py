"""Allow governed approved commission earning source-posting rules.

Revision ID: k5n7p9r1t3v5
Revises: k4n6p8r0t2v4
"""

import sqlalchemy as sa
from alembic import op

revision = "k5n7p9r1t3v5"
down_revision = "k4n6p8r0t2v4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    table = "accounting_source_posting_rule_versions"
    op.drop_constraint("ck_accounting_source_rule_source_type", table, type_="check")
    op.drop_constraint("ck_accounting_source_rule_event_type", table, type_="check")
    op.drop_constraint("ck_accounting_source_rule_pair", table, type_="check")
    op.create_check_constraint(
        "ck_accounting_source_rule_source_type",
        table,
        "source_type IN ('invoice','invoice_manual_payment',"
        "'inventory_material_issue','payroll_commission_earning_authority')",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_event_type",
        table,
        "event_type IN ('invoice.issued','invoice.manual_payment_recorded',"
        "'inventory.material_issued','payroll.commission_earning_approved')",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_pair",
        table,
        "(source_type = 'invoice' AND event_type = 'invoice.issued') OR "
        "(source_type = 'invoice_manual_payment' AND "
        "event_type = 'invoice.manual_payment_recorded') OR "
        "(source_type = 'inventory_material_issue' AND "
        "event_type = 'inventory.material_issued') OR "
        "(source_type = 'payroll_commission_earning_authority' AND "
        "event_type = 'payroll.commission_earning_approved')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    commission_rules = bind.execute(
        sa.text(
            "SELECT count(*) FROM accounting_source_posting_rule_versions "
            "WHERE source_type = 'payroll_commission_earning_authority'"
        )
    ).scalar_one()
    if commission_rules:
        raise RuntimeError(
            "cannot downgrade while commission source-posting rules exist"
        )

    table = "accounting_source_posting_rule_versions"
    op.drop_constraint("ck_accounting_source_rule_source_type", table, type_="check")
    op.drop_constraint("ck_accounting_source_rule_event_type", table, type_="check")
    op.drop_constraint("ck_accounting_source_rule_pair", table, type_="check")
    op.create_check_constraint(
        "ck_accounting_source_rule_source_type",
        table,
        "source_type IN ('invoice','invoice_manual_payment',"
        "'inventory_material_issue')",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_event_type",
        table,
        "event_type IN ('invoice.issued','invoice.manual_payment_recorded',"
        "'inventory.material_issued')",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_pair",
        table,
        "(source_type = 'invoice' AND event_type = 'invoice.issued') OR "
        "(source_type = 'invoice_manual_payment' AND "
        "event_type = 'invoice.manual_payment_recorded') OR "
        "(source_type = 'inventory_material_issue' AND "
        "event_type = 'inventory.material_issued')",
    )
