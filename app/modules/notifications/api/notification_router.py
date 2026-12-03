"""Authenticated in-app notification inbox."""
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db_session
from app.core.security import CurrentUser, get_current_user
from app.modules.notifications.models.notification import Notification

router = APIRouter(prefix="/api/v1/notifications", tags=["Notifications"])


class NotificationOut(BaseModel):
    id: uuid.UUID
    event: str
    payload: dict
    read_at: datetime | None
    created_at: datetime
    model_config = {"from_attributes": True}


@router.get("/me", response_model=list[NotificationOut])
async def my_notifications(
    unread_only: bool = Query(False),
    limit: int = Query(50, ge=1, le=100),
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    stmt = select(Notification).where(
        Notification.company_id == user.company_id,
        Notification.employee_id == user.employee_id,
    )
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    result = await session.execute(stmt.order_by(Notification.created_at.desc()).limit(limit))
    return list(result.scalars().all())


@router.patch("/{notification_id}/read")
async def mark_notification_read(
    notification_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    result = await session.execute(
        update(Notification)
        .where(
            Notification.id == notification_id,
            Notification.company_id == user.company_id,
            Notification.employee_id == user.employee_id,
        )
        .values(read_at=datetime.now(timezone.utc))
        .returning(Notification.id)
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Notification not found.")
    await session.commit()
    return {"message": "Notification marked as read."}


@router.post("/read-all")
async def mark_all_notifications_read(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    await session.execute(
        update(Notification)
        .where(
            Notification.company_id == user.company_id,
            Notification.employee_id == user.employee_id,
            Notification.read_at.is_(None),
        )
        .values(read_at=datetime.now(timezone.utc))
    )
    await session.commit()
    return {"message": "Notifications marked as read."}
