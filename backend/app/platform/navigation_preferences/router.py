from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_database_session
from app.platform.navigation_preferences.models import NavigationPreference
from app.platform.navigation_preferences.schemas import (
    NavigationPreferenceResponse,
    NavigationPreferenceWrite,
)
from app.platform.permissions.dependencies import ResolvedAuthorization

router = APIRouter(prefix="/api/v1/navigation", tags=["Navigation Preferences"])
DatabaseSession = Annotated[AsyncSession, Depends(get_database_session)]


def response_for(row: NavigationPreference | None, context: ResolvedAuthorization) -> NavigationPreferenceResponse:
    return NavigationPreferenceResponse(
        user_id=context.user.id,
        company_id=context.company.id,
        item_order=list(row.item_order) if row else [],
        more_item_ids=list(row.more_item_ids) if row else [],
        version=row.version if row else 0,
        updated_at=row.updated_at if row else None,
    )


async def get_row(session: AsyncSession, context: ResolvedAuthorization) -> NavigationPreference | None:
    return await session.scalar(
        select(NavigationPreference).where(
            NavigationPreference.user_id == context.user.id,
            NavigationPreference.company_id == context.company.id,
        )
    )


@router.get("/preferences", response_model=NavigationPreferenceResponse)
async def read_navigation_preferences(
    context: ResolvedAuthorization,
    session: DatabaseSession,
) -> NavigationPreferenceResponse:
    return response_for(await get_row(session, context), context)


@router.put("/preferences", response_model=NavigationPreferenceResponse)
async def write_navigation_preferences(
    payload: NavigationPreferenceWrite,
    context: ResolvedAuthorization,
    session: DatabaseSession,
) -> NavigationPreferenceResponse:
    row = await get_row(session, context)
    if row and payload.expected_version is not None and row.version != payload.expected_version:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Navigation preferences changed elsewhere; refresh and retry.")
    if row is None:
        row = NavigationPreference(
            user_id=context.user.id,
            company_id=context.company.id,
            item_order=payload.item_order,
            more_item_ids=payload.more_item_ids,
            version=1,
        )
        session.add(row)
    else:
        row.item_order = payload.item_order
        row.more_item_ids = payload.more_item_ids
        row.version += 1
        row.updated_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(row)
    return response_for(row, context)


@router.delete("/preferences", status_code=status.HTTP_204_NO_CONTENT)
async def restore_default_navigation(
    context: ResolvedAuthorization,
    session: DatabaseSession,
) -> Response:
    await session.execute(
        delete(NavigationPreference).where(
            NavigationPreference.user_id == context.user.id,
            NavigationPreference.company_id == context.company.id,
        )
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
