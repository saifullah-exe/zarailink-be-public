# Module 13 (Feedback and Support): bug reports, feature requests, general feedback and callback requests.
import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

# "support" = the user asks to be contacted (SDS Module 13 FE-3, callback request); the admin list shows their phone.
Category = Literal["bug", "feature", "general", "support"]
Status = Literal["open", "in_review", "resolved"]


class FeedbackCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    category: Category
    title: str = Field(min_length=3, max_length=255)
    description: Optional[str] = Field(None, max_length=5000)

    @field_validator("description")
    @classmethod
    def _blank_is_none(cls, v: Optional[str]) -> Optional[str]:
        return v or None


class FeedbackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    category: str
    title: str
    description: Optional[str] = None
    screenshot_url: Optional[str] = None
    status: str
    created_at: datetime


class FeedbackAdminOut(FeedbackOut):
    user_id: uuid.UUID
    user_name: Optional[str] = None
    user_phone: Optional[str] = None  # needed to call back on "support" requests


class FeedbackStatusUpdate(BaseModel):
    status: Status
