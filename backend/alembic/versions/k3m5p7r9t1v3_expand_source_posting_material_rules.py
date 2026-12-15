"""Allow governed inventory material issue source-posting rules.

Revision ID: k3m5p7r9t1v3
Revises: k2l4n6p8r0t2
"""

from alembic import op
import sqlalchemy as sa


revision = "k3m5p7r9t1v3"
down_revision = "k2l4n6p8r0t2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_accounting_source_rule_source_type",
        "accounting_source_posting_rule_versions",
        type_="check",
    )
    op.drop_constraint(
        "ck_accounting_source_rule_event_type",
        "accounting_source_posting_rule_versions",
        type_="check",
    )
    op.drop_constraint(
        "ck_accounting_source_rule_pair",
        "accounting_source_posting_rule_versions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_source_type",
        "accounting_source_posting_rule_versions",
        "source_type IN ('invoice','invoice_manual_payment',"
        "'inventory_material_issue')",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_event_type",
        "accounting_source_posting_rule_versions",
        "event_type IN ('invoice.issued','invoice.manual_payment_recorded',"
        "'inventory.material_issued')",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_pair",
        "accounting_source_posting_rule_versions",
        "(source_type = 'invoice' AND event_type = 'invoice.issued') OR "
        "(source_type = 'invoice_manual_payment' AND "
        "event_type = 'invoice.manual_payment_recorded') OR "
        "(source_type = 'inventory_material_issue' AND "
        "event_type = 'inventory.material_issued')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    material_rules = bind.execute(
        sa.text(
            "SELECT count(*) FROM accounting_source_posting_rule_versions "
            "WHERE source_type = 'inventory_material_issue'"
        )
    ).scalar_one()
    if material_rules:
        raise RuntimeError(
            "cannot downgrade while inventory material source-posting rules exist"
        )
    op.drop_constraint(
        "ck_accounting_source_rule_source_type",
        "accounting_source_posting_rule_versions",
        type_="check",
    )
    op.drop_constraint(
        "ck_accounting_source_rule_event_type",
        "accounting_source_posting_rule_versions",
        type_="check",
    )
    op.drop_constraint(
        "ck_accounting_source_rule_pair",
        "accounting_source_posting_rule_versions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_source_type",
        "accounting_source_posting_rule_versions",
        "source_type IN ('invoice','invoice_manual_payment')",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_event_type",
        "accounting_source_posting_rule_versions",
        "event_type IN ('invoice.issued','invoice.manual_payment_recorded')",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_pair",
        "accounting_source_posting_rule_versions",
        "(source_type = 'invoice' AND event_type = 'invoice.issued') OR "
        "(source_type = 'invoice_manual_payment' AND "
        "event_type = 'invoice.manual_payment_recorded')",
    )
