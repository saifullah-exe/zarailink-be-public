import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.common import CursorPage
from app.schemas.notification import NotificationOut, ReadAllResult, UnreadCount
from app.services import notification_service as svc

router = APIRouter()


@router.get("", response_model=CursorPage[NotificationOut])
async def list_notifications(unread_only: bool = False, cursor: Optional[str] = None,
                             limit: int = Query(20, ge=1, le=50),
                             user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.list_for_user(db, user, unread_only, cursor, limit)


@router.get("/unread-count", response_model=UnreadCount)
async def unread_count(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"unread_count": await svc.unread_count(db, user)}


@router.post("/read-all", response_model=ReadAllResult)
async def read_all(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"updated": await svc.mark_all_read(db, user)}


@router.patch("/{notification_id}/read", response_model=NotificationOut)
async def mark_read(notification_id: uuid.UUID, user: User = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)):
    return await svc.mark_read(db, user, notification_id)
