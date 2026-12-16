"""Bind AP applications to immutable source events.

Revision ID: p0w2y4a6c8e0
Revises: n9v1x3z5b7d9
"""

import sqlalchemy as sa
from alembic import op

revision = "p0w2y4a6c8e0"
down_revision = "n9v1x3z5b7d9"
branch_labels = None
depends_on = None


def _add_event_link(table: str, unique_name: str) -> None:
    op.add_column(table, sa.Column("application_event_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        f"fk_{table}_application_event",
        table,
        "business_events",
        ["company_id", "application_event_id"],
        ["company_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(unique_name, table, ["application_event_id"])


def upgrade() -> None:
    _add_event_link(
        "ap_credit_applications", "uq_ap_credit_application_event"
    )
    _add_event_link(
        "ap_disbursement_applications", "uq_ap_disbursement_application_event"
    )
    op.execute(
        sa.text(
            "UPDATE ap_credit_applications AS application "
            "SET application_event_id = ("
            "SELECT event.id FROM business_events AS event "
            "WHERE event.company_id = application.company_id "
            "AND event.entity_type = 'accounts_payable' "
            "AND event.entity_id = application.id "
            "AND event.event_type = 'accounts_payable.vendor_credit_applied' "
            "AND event.user_id = application.actor_user_id"
            ") WHERE application.application_event_id IS NULL AND 1 = ("
            "SELECT count(*) FROM business_events AS event "
            "WHERE event.company_id = application.company_id "
            "AND event.entity_type = 'accounts_payable' "
            "AND event.entity_id = application.id "
            "AND event.event_type = 'accounts_payable.vendor_credit_applied' "
            "AND event.user_id = application.actor_user_id"
            ")"
        )
    )


def downgrade() -> None:
    for table, unique_name in (
        ("ap_disbursement_applications", "uq_ap_disbursement_application_event"),
        ("ap_credit_applications", "uq_ap_credit_application_event"),
    ):
        op.drop_constraint(unique_name, table, type_="unique")
        op.drop_constraint(
            f"fk_{table}_application_event", table, type_="foreignkey"
        )
        op.drop_column(table, "application_event_id")
