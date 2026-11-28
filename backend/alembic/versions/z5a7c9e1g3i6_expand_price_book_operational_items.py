"""Expand Price Book items for service, material, and equipment operations.

Revision ID: z5a7c9e1g3i6
Revises: x3y5z7a9c1e4

The migration is deliberately data-preserving. Existing rows remain services
with flat-rate pricing and an ``each`` unit of measure. No price version is
created, changed, or activated.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "z5a7c9e1g3i6"
down_revision: str | Sequence[str] | None = "x3y5z7a9c1e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "price_book_service_items",
        sa.Column(
            "item_type",
            sa.String(length=20),
            nullable=False,
            server_default="service",
        ),
    )
    op.add_column(
        "price_book_service_items",
        sa.Column(
            "pricing_method",
            sa.String(length=20),
            nullable=False,
            server_default="flat_rate",
        ),
    )
    op.add_column(
        "price_book_service_items",
        sa.Column(
            "unit_of_measure",
            sa.String(length=40),
            nullable=False,
            server_default="each",
        ),
    )
    op.add_column(
        "price_book_service_items",
        sa.Column("image_reference", sa.String(length=1000), nullable=True),
    )
    op.create_check_constraint(
        "ck_price_book_items_type",
        "price_book_service_items",
        "item_type IN ('service','material','equipment')",
    )
    op.create_check_constraint(
        "ck_price_book_items_pricing_method",
        "price_book_service_items",
        "pricing_method IN ('flat_rate','custom')",
    )
    op.create_index(
        "ix_price_book_items_type",
        "price_book_service_items",
        ["company_id", "item_type", "status"],
    )

    op.drop_constraint(
        "ck_price_book_candidate_bindings_entity_type",
        "price_book_candidate_bindings",
        type_="check",
    )
    op.create_check_constraint(
        "ck_price_book_candidate_bindings_entity_type",
        "price_book_candidate_bindings",
        "entity_type IN ('category','service','material')",
    )
    op.create_table(
        "price_book_spreadsheet_imports",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("payload_digest", sa.String(length=64), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column(
            "result_counts", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "payload_digest ~ '^[0-9a-f]{64}$'",
            name="ck_price_book_spreadsheet_import_digest",
        ),
        sa.CheckConstraint(
            "row_count > 0",
            name="ck_price_book_spreadsheet_import_rows",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_id",
            "idempotency_key",
            name="uq_price_book_spreadsheet_import_key",
        ),
        sa.UniqueConstraint(
            "company_id",
            "id",
            name="uq_price_book_spreadsheet_import_company_id",
        ),
    )
    op.execute('ALTER TABLE "price_book_spreadsheet_imports" ENABLE ROW LEVEL SECURITY')
    op.execute('ALTER TABLE "price_book_spreadsheet_imports" FORCE ROW LEVEL SECURITY')
    op.execute(
        """
        CREATE POLICY "acp_tenant_isolation"
        ON "price_book_spreadsheet_imports"
        USING (company_id = acp_rls_company_id())
        WITH CHECK (company_id = acp_rls_company_id())
        """
    )


def downgrade() -> None:
    connection = op.get_bind()
    non_service_count = connection.scalar(
        sa.text(
            "SELECT count(*) FROM price_book_service_items "
            "WHERE item_type <> 'service' OR pricing_method <> 'flat_rate' "
            "OR unit_of_measure <> 'each' OR image_reference IS NOT NULL"
        )
    )
    material_binding_count = connection.scalar(
        sa.text(
            "SELECT count(*) FROM price_book_candidate_bindings "
            "WHERE entity_type = 'material'"
        )
    )
    import_count = connection.scalar(
        sa.text("SELECT count(*) FROM price_book_spreadsheet_imports")
    )
    if non_service_count or material_binding_count or import_count:
        raise RuntimeError(
            "downgrade blocked: operational Price Book item evidence exists"
        )

    op.execute(
        'DROP POLICY IF EXISTS "acp_tenant_isolation" '
        'ON "price_book_spreadsheet_imports"'
    )
    op.execute(
        'ALTER TABLE "price_book_spreadsheet_imports" NO FORCE ROW LEVEL SECURITY'
    )
    op.execute(
        'ALTER TABLE "price_book_spreadsheet_imports" DISABLE ROW LEVEL SECURITY'
    )
    op.drop_table("price_book_spreadsheet_imports")
    op.drop_constraint(
        "ck_price_book_candidate_bindings_entity_type",
        "price_book_candidate_bindings",
        type_="check",
    )
    op.create_check_constraint(
        "ck_price_book_candidate_bindings_entity_type",
        "price_book_candidate_bindings",
        "entity_type IN ('category','service')",
    )
    op.drop_index("ix_price_book_items_type", table_name="price_book_service_items")
    op.drop_constraint(
        "ck_price_book_items_pricing_method",
        "price_book_service_items",
        type_="check",
    )
    op.drop_constraint(
        "ck_price_book_items_type",
        "price_book_service_items",
        type_="check",
    )
    op.drop_column("price_book_service_items", "image_reference")
    op.drop_column("price_book_service_items", "unit_of_measure")
    op.drop_column("price_book_service_items", "pricing_method")
    op.drop_column("price_book_service_items", "item_type")
