"""Admit governed Accounts Payable bill source posting.

Revision ID: n9u1w3y5a7c9
Revises: n8t0v2x4z6b8
"""

from alembic import op

revision = "n9u1w3y5a7c9"
down_revision = "n8t0v2x4z6b8"
branch_labels = None
depends_on = None

TABLE = "accounting_source_posting_rule_versions"


def _replace_constraints(*, include_bill: bool) -> None:
    op.drop_constraint("ck_accounting_source_rule_pair", TABLE, type_="check")
    op.drop_constraint("ck_accounting_source_rule_event_type", TABLE, type_="check")
    op.drop_constraint("ck_accounting_source_rule_source_type", TABLE, type_="check")
    source_types = (
        "source_type IN ('invoice','invoice_manual_payment','inventory_material_issue',"
        "'payroll_commission_earning_authority','timekeeping_job_labor'"
        + (",'bill'" if include_bill else "")
        + ")"
    )
    event_types = (
        "event_type IN ('invoice.issued','invoice.manual_payment_recorded',"
        "'inventory.material_issued','payroll.commission_earning_approved',"
        "'timekeeping.job_work_clock_recorded'"
        + (",'accounts_payable.bill_approved'" if include_bill else "")
        + ")"
    )
    pairs = (
        "(source_type = 'invoice' AND event_type = 'invoice.issued') OR "
        "(source_type = 'invoice_manual_payment' AND event_type = 'invoice.manual_payment_recorded') OR "
        "(source_type = 'inventory_material_issue' AND event_type = 'inventory.material_issued') OR "
        "(source_type = 'payroll_commission_earning_authority' AND event_type = 'payroll.commission_earning_approved') OR "
        "(source_type = 'timekeeping_job_labor' AND event_type = 'timekeeping.job_work_clock_recorded')"
        + (
            " OR (source_type = 'bill' AND event_type = 'accounts_payable.bill_approved')"
            if include_bill
            else ""
        )
    )
    op.create_check_constraint("ck_accounting_source_rule_source_type", TABLE, source_types)
    op.create_check_constraint("ck_accounting_source_rule_event_type", TABLE, event_types)
    op.create_check_constraint("ck_accounting_source_rule_pair", TABLE, pairs)


def upgrade() -> None:
    _replace_constraints(include_bill=True)


def downgrade() -> None:
    _replace_constraints(include_bill=False)
