import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_admin
from app.core.database import get_db
from app.models.user import User
from app.schemas.feedback import Category, FeedbackAdminOut, FeedbackStatusUpdate, Status
from app.services import feedback_service

router = APIRouter()


@router.get("/feedback", response_model=list[FeedbackAdminOut])
async def list_feedback(status: Optional[Status] = None, category: Optional[Category] = None,
                        limit: int = Query(100, ge=1, le=200),
                        _: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    return await feedback_service.admin_list(db, status, category, limit)


@router.patch("/feedback/{feedback_id}", response_model=FeedbackAdminOut)
async def set_feedback_status(feedback_id: uuid.UUID, body: FeedbackStatusUpdate,
                              _: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    return await feedback_service.admin_set_status(db, feedback_id, body.status)
