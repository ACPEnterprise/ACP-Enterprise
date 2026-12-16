"""Bind approved AP bills to their immutable source event.

Revision ID: n9v1x3z5b7d9
Revises: n8t0v2x4z6b8
"""

import sqlalchemy as sa
from alembic import op

revision = "n9v1x3z5b7d9"
down_revision = "n8t0v2x4z6b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ap_bills",
        sa.Column("approval_event_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        "fk_ap_bills_approval_event",
        "ap_bills",
        "business_events",
        ["company_id", "approval_event_id"],
        ["company_id", "id"],
        ondelete="RESTRICT",
    )
    op.execute(
        sa.text(
            "UPDATE ap_bills AS bill "
            "SET approval_event_id = ("
            "SELECT event.id FROM business_events AS event "
            "WHERE event.company_id = bill.company_id "
            "AND event.entity_type = 'accounts_payable' "
            "AND event.entity_id = bill.id "
            "AND event.event_type = 'accounts_payable.bill_approved' "
            "AND event.user_id = bill.approved_by_user_id"
            ") WHERE bill.approval_event_id IS NULL AND 1 = ("
            "SELECT count(*) FROM business_events AS event "
            "WHERE event.company_id = bill.company_id "
            "AND event.entity_type = 'accounts_payable' "
            "AND event.entity_id = bill.id "
            "AND event.event_type = 'accounts_payable.bill_approved' "
            "AND event.user_id = bill.approved_by_user_id"
            ")"
        )
    )
    op.create_unique_constraint(
        "uq_ap_bills_approval_event",
        "ap_bills",
        ["approval_event_id"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_ap_bills_approval_event", "ap_bills", type_="unique")
    op.drop_constraint("fk_ap_bills_approval_event", "ap_bills", type_="foreignkey")
    op.drop_column("ap_bills", "approval_event_id")
