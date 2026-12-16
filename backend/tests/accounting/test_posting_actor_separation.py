from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest
from app.accounting.errors import AccountingConflict
from app.accounting.service import AccountingService
from app.platform.permissions.authorization import AuthorizationContext


class _Transaction:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_args: object) -> None:
        return None


class _Session:
    def begin(self) -> _Transaction:
        return _Transaction()


class _Service(AccountingService):
    def __init__(self, journal: SimpleNamespace) -> None:
        super().__init__()
        self._journal = journal

    async def _locked_journal(self, *_args: object) -> SimpleNamespace:
        return self._journal


def _context(*, company_id: object, actor_id: object) -> AuthorizationContext:
    return cast(
        AuthorizationContext,
        SimpleNamespace(
            company=SimpleNamespace(id=company_id),
            user=SimpleNamespace(id=actor_id),
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("actor_role", ("preparer", "approver"))
async def test_post_journal_requires_poster_distinct_from_both_prior_actors(
    actor_role: str,
) -> None:
    company_id = uuid4()
    preparer_id = uuid4()
    approver_id = uuid4()
    journal = SimpleNamespace(
        id=uuid4(),
        status="approved",
        version=3,
        approved_by_user_id=approver_id,
        prepared_by_user_id=preparer_id,
    )
    poster_id = preparer_id if actor_role == "preparer" else approver_id

    with pytest.raises(AccountingConflict, match=f"Journal {actor_role} cannot post"):
        await _Service(journal).post_journal(
            cast(Any, _Session()),
            context=_context(company_id=company_id, actor_id=poster_id),
            journal_id=journal.id,
            expected_version=journal.version,
        )
