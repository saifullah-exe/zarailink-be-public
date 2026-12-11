import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel


class NotificationOut(BaseModel):
    id: uuid.UUID
    type: str  # e.g. offer_received, deal_confirmed, deal_status, reel_approved
    title: str
    body: str
    data: Optional[dict[str, Any]] = None  # ids the app needs to open the right screen (thread_id, deal_id, reel_id...)
    is_read: bool
    created_at: datetime


class UnreadCount(BaseModel):
    unread_count: int


class ReadAllResult(BaseModel):
    updated: int
