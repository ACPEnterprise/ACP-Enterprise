"""Complete native revenue-cycle authority.

Revision ID: z5b7d9f1h3j6
Revises: y4z6b8d0f2h5
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "z5b7d9f1h3j6"
down_revision: str | Sequence[str] | None = "y4z6b8d0f2h5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "invoices", "job_id", existing_type=postgresql.UUID(), nullable=True
    )
    op.add_column("invoices", sa.Column("parent_invoice_id", postgresql.UUID()))
    op.add_column(
        "invoices",
        sa.Column(
            "source_type", sa.String(24), nullable=False, server_default="estimate"
        ),
    )
    op.add_column(
        "invoices",
        sa.Column(
            "workflow_type",
            sa.String(32),
            nullable=False,
            server_default="residential_service",
        ),
    )
    op.add_column(
        "invoices",
        sa.Column(
            "billing_type", sa.String(24), nullable=False, server_default="standard"
        ),
    )
    op.add_column(
        "invoices",
        sa.Column(
            "payment_terms_code", sa.String(24), nullable=False, server_default="custom"
        ),
    )
    op.add_column("invoices", sa.Column("contract_reference", sa.String(160)))
    op.add_column("invoices", sa.Column("billing_sequence", sa.Integer()))
    op.create_foreign_key(
        "fk_invoices_parent_invoice",
        "invoices",
        "invoices",
        ["company_id", "parent_invoice_id"],
        ["company_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_invoices_source_type", "invoices", "source_type IN ('estimate','direct')"
    )
    op.create_check_constraint(
        "ck_invoices_workflow_type",
        "invoices",
        "workflow_type IN ('residential_service','commercial_service','new_construction')",
    )
    op.create_check_constraint(
        "ck_invoices_billing_type",
        "invoices",
        "billing_type IN ('standard','deposit','progress','final','change_order')",
    )
    op.create_check_constraint(
        "ck_invoices_payment_terms_code",
        "invoices",
        "payment_terms_code IN ('due_on_receipt','net_15','net_30','net_45','net_60','custom')",
    )
    op.create_check_constraint(
        "ck_invoices_billing_sequence",
        "invoices",
        "billing_sequence IS NULL OR billing_sequence >= 1",
    )
    op.create_check_constraint(
        "ck_invoices_change_order_parent",
        "invoices",
        "(billing_type = 'change_order' AND parent_invoice_id IS NOT NULL) OR billing_type <> 'change_order'",
    )
    op.create_unique_constraint(
        "uq_invoices_contract_billing_sequence",
        "invoices",
        ["company_id", "contract_reference", "billing_sequence"],
    )

    op.add_column(
        "invoice_line_items",
        sa.Column("line_type", sa.String(24), nullable=False, server_default="service"),
    )
    op.add_column(
        "invoice_line_items",
        sa.Column(
            "pricing_method", sa.String(24), nullable=False, server_default="flat_rate"
        ),
    )
    op.create_check_constraint(
        "ck_invoice_lines_type",
        "invoice_line_items",
        "line_type IN ('service','material','other')",
    )
    op.create_check_constraint(
        "ck_invoice_lines_pricing_method",
        "invoice_line_items",
        "pricing_method IN ('flat_rate','custom')",
    )

    op.add_column(
        "estimate_customer_decisions", sa.Column("signature_method", sa.String(32))
    )
    op.add_column(
        "estimate_customer_decisions",
        sa.Column(
            "electronic_signature_consent",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "estimate_customer_decisions", sa.Column("signature_digest", sa.String(64))
    )
    op.add_column(
        "estimate_customer_decisions",
        sa.Column("signed_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM invoices WHERE source_type = 'direct') THEN "
        "RAISE EXCEPTION 'downgrade blocked: direct revenue-cycle authority exists'; "
        "END IF; "
        "IF EXISTS (SELECT 1 FROM estimate_customer_decisions WHERE signature_digest IS NOT NULL) THEN "
        "RAISE EXCEPTION 'downgrade blocked: signed Estimate decisions exist'; "
        "END IF; END $$"
    )
    op.drop_column("estimate_customer_decisions", "signed_at")
    op.drop_column("estimate_customer_decisions", "signature_digest")
    op.drop_column("estimate_customer_decisions", "electronic_signature_consent")
    op.drop_column("estimate_customer_decisions", "signature_method")
    op.drop_constraint(
        "ck_invoice_lines_pricing_method", "invoice_line_items", type_="check"
    )
    op.drop_constraint("ck_invoice_lines_type", "invoice_line_items", type_="check")
    op.drop_column("invoice_line_items", "pricing_method")
    op.drop_column("invoice_line_items", "line_type")
    op.drop_constraint("ck_invoices_change_order_parent", "invoices", type_="check")
    op.drop_constraint(
        "uq_invoices_contract_billing_sequence", "invoices", type_="unique"
    )
    op.drop_constraint("ck_invoices_billing_sequence", "invoices", type_="check")
    op.drop_constraint("ck_invoices_payment_terms_code", "invoices", type_="check")
    op.drop_constraint("ck_invoices_billing_type", "invoices", type_="check")
    op.drop_constraint("ck_invoices_workflow_type", "invoices", type_="check")
    op.drop_constraint("ck_invoices_source_type", "invoices", type_="check")
    op.drop_constraint("fk_invoices_parent_invoice", "invoices", type_="foreignkey")
    op.drop_column("invoices", "billing_sequence")
    op.drop_column("invoices", "contract_reference")
    op.drop_column("invoices", "payment_terms_code")
    op.drop_column("invoices", "billing_type")
    op.drop_column("invoices", "workflow_type")
    op.drop_column("invoices", "source_type")
    op.drop_column("invoices", "parent_invoice_id")
    op.alter_column(
        "invoices", "job_id", existing_type=postgresql.UUID(), nullable=False
    )
