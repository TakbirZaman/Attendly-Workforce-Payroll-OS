from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import CurrentUser, get_current_user, require_roles
from app.modules.holiday.models.holiday import Holiday

router = APIRouter(prefix="/api/v1/holidays", tags=["Holidays"])


@router.get("", summary="Effective holiday calendar (resolved)")
async def list_holidays(
    branch_id: uuid.UUID | None = Query(None),
    year: int | None = Query(None, ge=2000, le=2100),
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    stmt = select(Holiday).where(Holiday.company_id == user.company_id)
    if branch_id:
        stmt = stmt.where((Holiday.branch_id == branch_id) | (Holiday.scope != "branch"))
    if year:
        # Filter by year via date extract — portable
        from sqlalchemy import extract

        stmt = stmt.where(extract("year", Holiday.date) == year)
    stmt = stmt.order_by(Holiday.date)
    rows = (await session.execute(stmt)).scalars().all()
    return rows


@router.post("", status_code=201, dependencies=[Depends(require_roles("company_admin", "hr_manager"))])
async def create_holiday(payload: dict, user: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_db_session)):
    obj = Holiday(company_id=user.company_id, **payload)
    session.add(obj)
    await session.commit()
    await session.refresh(obj)
    return obj


@router.delete("/{holiday_id}", dependencies=[Depends(require_roles("company_admin", "hr_manager"))])
async def delete_holiday(holiday_id: uuid.UUID, user: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_db_session)):
    from fastapi import HTTPException

    obj = (await session.execute(select(Holiday).where(Holiday.id == holiday_id, Holiday.company_id == user.company_id))).scalar_one_or_none()
    if not obj:
        raise HTTPException(404, detail={"error": {"code": "HOLIDAY_NOT_FOUND", "message": "Holiday not found"}})
    await session.delete(obj)
    await session.commit()
    return {"status": "deleted"}
