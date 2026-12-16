"""Fail-closed operational enforcement for governed accounting exceptions."""

from __future__ import annotations

from collections.abc import Collection
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.models import AccountingOperationalException

_ACTIVE = ("open", "held", "recommended")


async def active_operational_hold(
    session: AsyncSession,
    *,
    company_id: UUID,
    families: Collection[str],
    source_identities: Collection[str] = (),
    native_identities: Collection[str] = (),
) -> UUID | None:
    """Return a bounded active hold for an exact tenant operation, if any.

    Family restrictions intentionally cover the whole family in one Company.
    Identity restrictions cover only an exact source or native identity supplied
    by the already tenant/branch-scoped mutation service.  Period-close and
    disclosure-only exceptions do not stop ordinary subledger operations.
    """
    family_scope = tuple(sorted({value.strip() for value in families if value.strip()}))
    source_scope = tuple(
        sorted({value.strip() for value in source_identities if value.strip()})
    )
    native_scope = tuple(
        sorted({value.strip() for value in native_identities if value.strip()})
    )
    restrictions = []
    if family_scope:
        restrictions.append(
            (AccountingOperationalException.operation_restriction == "family")
            & AccountingOperationalException.family.in_(family_scope)
        )
    identity_scope = source_scope + native_scope
    if identity_scope:
        restrictions.append(
            (AccountingOperationalException.operation_restriction == "source_identity")
            & or_(
                AccountingOperationalException.source_identity.in_(identity_scope),
                AccountingOperationalException.native_identity.in_(identity_scope),
            )
        )
    if not restrictions:
        return None
    return await session.scalar(
        select(AccountingOperationalException.id).where(
            AccountingOperationalException.company_id == company_id,
            AccountingOperationalException.status.in_(_ACTIVE),
            or_(*restrictions),
        )
    )
