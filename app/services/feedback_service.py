# Module 13 (Feedback and Support). The FAQ (FE-2) and the AI help chat (FE-4) live in the app / ZaraiDost;
# the backend stores feedback + callback requests and lets an admin work through them.
import uuid
from datetime import timedelta
from typing import Optional

from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.feedback import Feedback
from app.models.user import User
from app.schemas.feedback import FeedbackAdminOut, FeedbackCreate
from app.services import storage_service
from app.services.notification_service import notify

DAILY_LIMIT = 10                      # per user per rolling 24 h: keeps a stuck "send" button or a script from flooding the table
MAX_SCREENSHOT_BYTES = 5 * 1024 * 1024
SCREENSHOT_FOLDER = "zarailink/feedback"


async def create(db: AsyncSession, user: User, data: FeedbackCreate, screenshot: Optional[UploadFile]) -> Feedback:
    sent = (await db.execute(select(func.count()).select_from(Feedback).where(
        Feedback.user_id == user.id, Feedback.created_at >= func.now() - timedelta(days=1)))).scalar()
    if sent >= DAILY_LIMIT:
        raise HTTPException(status_code=429, detail="Too many feedback messages today, try again tomorrow")

    url = None
    if screenshot is not None and screenshot.filename:
        if not (screenshot.content_type or "").startswith("image/"):
            raise HTTPException(status_code=422, detail="screenshot must be an image")
        if (screenshot.size or 0) > MAX_SCREENSHOT_BYTES:
            raise HTTPException(status_code=413, detail="screenshot is larger than 5 MB")
        try:
            url = await storage_service.upload_image(screenshot, SCREENSHOT_FOLDER)
        except RuntimeError:
            raise HTTPException(status_code=502, detail="Screenshot upload failed, try again")

    fb = Feedback(user_id=user.id, category=data.category, title=data.title,
                  description=data.description, screenshot_url=url)
    db.add(fb)
    await db.flush()
    await db.refresh(fb)  # id, status and created_at come from server defaults
    return fb


async def list_mine(db: AsyncSession, user: User, limit: int) -> list[Feedback]:
    return list((await db.execute(select(Feedback).where(Feedback.user_id == user.id)
                                  .order_by(Feedback.created_at.desc()).limit(limit))).scalars().all())


def _admin_out(fb: Feedback, user: Optional[User]) -> FeedbackAdminOut:
    return FeedbackAdminOut(id=fb.id, category=fb.category, title=fb.title, description=fb.description,
                            screenshot_url=fb.screenshot_url, status=fb.status, created_at=fb.created_at,
                            user_id=fb.user_id, user_name=user.full_name if user else None,
                            user_phone=user.phone_number if user else None)


async def admin_list(db: AsyncSession, status: Optional[str], category: Optional[str],
                     limit: int) -> list[FeedbackAdminOut]:
    # ponytail: newest-first with a limit, no cursor; add cursor paging when the table outgrows one screen
    q = select(Feedback, User).join(User, User.id == Feedback.user_id)
    if status:
        q = q.where(Feedback.status == status)
    if category:
        q = q.where(Feedback.category == category)
    rows = (await db.execute(q.order_by(Feedback.created_at.desc()).limit(limit))).all()
    return [_admin_out(fb, u) for fb, u in rows]


async def admin_set_status(db: AsyncSession, feedback_id: uuid.UUID, status: str) -> FeedbackAdminOut:
    fb = await db.get(Feedback, feedback_id)
    if not fb:
        raise HTTPException(status_code=404, detail="Feedback not found")
    if fb.status != status:
        fb.status = status
        if status == "resolved":
            notify(db, fb.user_id, "feedback_resolved", "Your feedback was resolved",
                   f"Thank you! We have resolved: {fb.title}", {"feedback_id": fb.id})
    return _admin_out(fb, await db.get(User, fb.user_id))
