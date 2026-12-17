"""Fail-closed operational enforcement for governed accounting exceptions."""

from __future__ import annotations

from collections.abc import Collection
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.models import AccountingOperationalException

_ACTIVE = ("open", "held", "recommended")


def _is_native_uuid(value: str) -> bool:
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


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
    # Source IDs and document numbers may be reused across families. Only
    # native primary keys can identify a linked record across family boundaries
    # (for example a payment being applied to a held invoice).
    if source_scope or native_scope:
        matches = []
        if family_scope:
            matches.append(
                AccountingOperationalException.family.in_(family_scope)
                & or_(
                    AccountingOperationalException.source_identity.in_(source_scope),
                    AccountingOperationalException.native_identity.in_(native_scope),
                )
            )
        linked_ids = tuple(value for value in native_scope if _is_native_uuid(value))
        if linked_ids:
            matches.append(
                AccountingOperationalException.native_identity.in_(linked_ids)
            )
        if matches:
            restrictions.append(
                (
                    AccountingOperationalException.operation_restriction
                    == "source_identity"
                )
                & or_(*matches)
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
