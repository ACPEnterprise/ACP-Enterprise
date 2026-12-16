"""Admit AP credit and applied-disbursement source posting.

Revision ID: o0v2x4z6b8d0
Revises: n9u1w3y5a7c9
"""

from alembic import op

revision = "o0v2x4z6b8d0"
down_revision = "n9u1w3y5a7c9"
branch_labels = None
depends_on = None

TABLE = "accounting_source_posting_rule_versions"


def _replace_constraints(*, expanded: bool) -> None:
    op.drop_constraint("ck_accounting_source_rule_pair", TABLE, type_="check")
    op.drop_constraint("ck_accounting_source_rule_event_type", TABLE, type_="check")
    op.drop_constraint("ck_accounting_source_rule_source_type", TABLE, type_="check")
    extra_sources = ",'vendor_credit','disbursement'" if expanded else ""
    extra_events = (
        ",'accounts_payable.vendor_credit_issued','accounts_payable.disbursement_applied'"
        if expanded
        else ""
    )
    extra_pairs = (
        " OR (source_type = 'vendor_credit' AND event_type = 'accounts_payable.vendor_credit_issued')"
        " OR (source_type = 'disbursement' AND event_type = 'accounts_payable.disbursement_applied')"
        if expanded
        else ""
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_source_type",
        TABLE,
        "source_type IN ('invoice','invoice_manual_payment','inventory_material_issue',"
        "'payroll_commission_earning_authority','timekeeping_job_labor','bill'"
        + extra_sources
        + ")",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_event_type",
        TABLE,
        "event_type IN ('invoice.issued','invoice.manual_payment_recorded',"
        "'inventory.material_issued','payroll.commission_earning_approved',"
        "'timekeeping.job_work_clock_recorded','accounts_payable.bill_approved'"
        + extra_events
        + ")",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_pair",
        TABLE,
        "(source_type = 'invoice' AND event_type = 'invoice.issued') OR "
        "(source_type = 'invoice_manual_payment' AND event_type = 'invoice.manual_payment_recorded') OR "
        "(source_type = 'inventory_material_issue' AND event_type = 'inventory.material_issued') OR "
        "(source_type = 'payroll_commission_earning_authority' AND event_type = 'payroll.commission_earning_approved') OR "
        "(source_type = 'timekeeping_job_labor' AND event_type = 'timekeeping.job_work_clock_recorded') OR "
        "(source_type = 'bill' AND event_type = 'accounts_payable.bill_approved')"
        + extra_pairs,
    )


def upgrade() -> None:
    _replace_constraints(expanded=True)


def downgrade() -> None:
    _replace_constraints(expanded=False)
