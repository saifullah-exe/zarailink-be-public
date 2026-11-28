# Module 9 FR9.4 deal disputes.
import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Reason = Literal["not_delivered", "not_picked_up", "not_paid", "quality", "other"]
DisputeStatus = Literal["open", "upheld", "dismissed"]


class DisputeCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    reason: Reason
    description: Optional[str] = Field(None, max_length=2000)


class DisputeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    deal_id: uuid.UUID
    raised_by_id: uuid.UUID
    against_user_id: uuid.UUID
    reason: str
    description: Optional[str] = None
    status: str
    resolution_note: Optional[str] = None
    created_at: datetime
    resolved_at: Optional[datetime] = None


class DisputeAdminOut(DisputeOut):
    against_user_name: Optional[str] = None
    against_user_score: Optional[float] = None  # after this dispute was counted


class DisputeResolve(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    status: Literal["upheld", "dismissed"]
    resolution_note: Optional[str] = Field(None, max_length=2000)
