"""Expand QBO admission ledger for the v2 native-verification graph.

Revision ID: b0d2f4h6j8l0
Revises: a9c1e3g5i7k9
"""

from alembic import op

revision = "b0d2f4h6j8l0"
down_revision = "a9c1e3g5i7k9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_qbo_admission_phase_order_attempt",
        "qbo_admission_run_phases",
        type_="check",
    )
    op.create_check_constraint(
        "ck_qbo_admission_phase_order_attempt",
        "qbo_admission_run_phases",
        "phase_order BETWEEN 1 AND 21 AND attempt >= 1",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_qbo_admission_phase_order_attempt",
        "qbo_admission_run_phases",
        type_="check",
    )
    op.create_check_constraint(
        "ck_qbo_admission_phase_order_attempt",
        "qbo_admission_run_phases",
        "phase_order BETWEEN 1 AND 7 AND attempt >= 1",
    )
