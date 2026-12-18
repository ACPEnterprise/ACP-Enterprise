from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.platform.navigation_preferences.router import response_for
from app.platform.navigation_preferences.schemas import NavigationPreferenceWrite


def test_preference_payload_cannot_place_an_unordered_item_in_more() -> None:
    with pytest.raises(ValidationError, match="present in item_order"):
        NavigationPreferenceWrite(item_order=["customers"], more_item_ids=["payroll"])


def test_response_identity_is_taken_from_the_authorized_context() -> None:
    user_id = uuid4()
    company_id = uuid4()
    context = SimpleNamespace(
        user=SimpleNamespace(id=user_id),
        company=SimpleNamespace(id=company_id),
    )
    row = SimpleNamespace(
        item_order=["dispatch", "customers"],
        more_item_ids=["customers"],
        version=3,
        updated_at=None,
    )

    result = response_for(row, context)

    assert result.user_id == user_id
    assert result.company_id == company_id
    assert result.item_order == ["dispatch", "customers"]
    assert result.more_item_ids == ["customers"]
    assert result.version == 3


def test_migration_binds_rows_to_both_user_and_company_context() -> None:
    migration = Path(__file__).parents[2] / "alembic" / "versions" / "r4t6v8x0z2b4_create_navigation_preferences.py"
    source = migration.read_text()

    assert 'revision = "r4t6v8x0z2b4"' in source
    assert 'down_revision = "n7r9t1v3x5z7"' in source
    assert "ENABLE ROW LEVEL SECURITY" in source
    assert "FORCE ROW LEVEL SECURITY" in source
    assert "company_id = acp_rls_company_id() AND user_id = acp_rls_user_id()" in source
