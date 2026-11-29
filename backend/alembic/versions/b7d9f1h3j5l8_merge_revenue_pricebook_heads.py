"""Merge governed Revenue Cycle and authoritative Price Book heads.

Revision ID: b7d9f1h3j5l8
Revises: a6c8e0g2i4k7, z5a7c9e1g3i6
"""

from collections.abc import Sequence

revision: str = "b7d9f1h3j5l8"
down_revision: str | Sequence[str] | None = (
    "a6c8e0g2i4k7",
    "z5a7c9e1g3i6",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
