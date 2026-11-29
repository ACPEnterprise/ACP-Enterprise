"""Merge the qualified revenue, Price Book, and read-only banking branches."""

from collections.abc import Sequence


revision: str = "d9f5h7j1l3n5"
down_revision: tuple[str, str] = (
    "b7d9f1h3j5l8",
    "c8e4g2i6k0m4",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Record convergence; all parent migrations perform the schema changes."""


def downgrade() -> None:
    """The merge itself has no database operation to reverse."""
