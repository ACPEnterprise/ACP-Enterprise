"""Admit governed Accounts Payable reversal posting rules.

Revision ID: p6a8c0e2g4i6
Revises: o4y6a8c0e2g4
"""

from alembic import op

revision = "p6a8c0e2g4i6"
down_revision = "o4y6a8c0e2g4"
branch_labels = None
depends_on = None

TABLE = "accounting_source_posting_rule_versions"


def _replace(*, reversals: bool) -> None:
    op.drop_constraint("ck_accounting_source_rule_pair", TABLE, type_="check")
    op.drop_constraint("ck_accounting_source_rule_event_type", TABLE, type_="check")
    op.drop_constraint("ck_accounting_source_rule_source_type", TABLE, type_="check")
    sources = (
        ",'accounts_payable_bill_reversal','accounts_payable_disbursement_reversal'"
        if reversals
        else ""
    )
    events = (
        ",'accounts_payable.bill_reversed','accounts_payable.disbursement_reversed'"
        if reversals
        else ""
    )
    pairs = (
        " OR (source_type = 'accounts_payable_bill_reversal' AND event_type = 'accounts_payable.bill_reversed')"
        " OR (source_type = 'accounts_payable_disbursement_reversal' AND event_type = 'accounts_payable.disbursement_reversed')"
        if reversals
        else ""
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_source_type",
        TABLE,
        "source_type IN ('invoice','invoice_manual_payment','inventory_material_issue',"
        "'payroll_commission_earning_authority','timekeeping_job_labor','bill',"
        "'vendor_credit','disbursement','payment_receipt_capture','payment_refund',"
        "'payment_settlement'" + sources + ")",
    )
    op.create_check_constraint(
        "ck_accounting_source_rule_event_type",
        TABLE,
        "event_type IN ('invoice.issued','invoice.manual_payment_recorded',"
        "'inventory.material_issued','payroll.commission_earning_approved',"
        "'timekeeping.job_work_clock_recorded','accounts_payable.bill_approved',"
        "'accounts_payable.vendor_credit_issued','accounts_payable.disbursement_applied',"
        "'payment.receipt_captured','payment.refund_succeeded','payment.settlement_received'"
        + events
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
        "(source_type = 'bill' AND event_type = 'accounts_payable.bill_approved') OR "
        "(source_type = 'vendor_credit' AND event_type = 'accounts_payable.vendor_credit_issued') OR "
        "(source_type = 'disbursement' AND event_type = 'accounts_payable.disbursement_applied') OR "
        "(source_type = 'payment_receipt_capture' AND event_type = 'payment.receipt_captured') OR "
        "(source_type = 'payment_refund' AND event_type = 'payment.refund_succeeded') OR "
        "(source_type = 'payment_settlement' AND event_type = 'payment.settlement_received')"
        + pairs,
    )


def upgrade() -> None:
    _replace(reversals=True)


def downgrade() -> None:
    _replace(reversals=False)
