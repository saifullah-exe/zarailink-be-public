from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.feedback import FeedbackCreate, FeedbackOut
from app.services import feedback_service as svc

router = APIRouter()


@router.post("", response_model=FeedbackOut, status_code=status.HTTP_201_CREATED)
async def submit_feedback(category: str = Form(...), title: str = Form(...),
                          description: Optional[str] = Form(None),
                          screenshot: Optional[UploadFile] = File(None),
                          user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Bug report, feature request, general feedback, or `support` (please call me back). Multipart form."""
    try:
        data = FeedbackCreate(category=category, title=title, description=description)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=e.errors(include_url=False, include_context=False))
    return await svc.create(db, user, data, screenshot)


@router.get("/mine", response_model=list[FeedbackOut])
async def my_feedback(limit: int = Query(50, ge=1, le=100),
                      user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.list_mine(db, user, limit)
