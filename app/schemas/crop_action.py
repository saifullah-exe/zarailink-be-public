# Module 3 field action (irrigation, fertilizer, spray, disease check, treatment...) synced from the phone.
import uuid
from datetime import date, datetime
from typing import Annotated, Optional

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.crop import UtcDT


class CropActionIn(BaseModel):
    """POST /crops/{id}/actions upserts by `id`. `action_type` is free text (the app's own list)."""
    id: uuid.UUID
    crop_id: Optional[uuid.UUID] = None  # must equal the path id when sent
    action_type: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    step_id: Optional[str] = Field(None, max_length=100)   # spray_<problem>_<yyyymmdd>_<n> can pass 40
    scheduled_for: Optional[date] = None
    completed_at: datetime
    notes: Optional[str] = Field(None, max_length=2000)
    disease: Optional[str] = Field(None, max_length=200)
    outcome: Optional[str] = Field(None, max_length=20)
    # a `harvest` action carries the real yield (read by the yield estimate): quantity in `unit` (kg / maund / ton)
    quantity: Optional[float] = Field(None, gt=0, le=10_000_000)
    unit: Optional[str] = Field(None, max_length=20)


class CropActionOut(BaseModel):
    id: uuid.UUID
    crop_id: uuid.UUID
    action_type: str
    step_id: Optional[str]
    scheduled_for: Optional[date]
    completed_at: UtcDT
    notes: Optional[str]
    disease: Optional[str]
    outcome: Optional[str]
    quantity: Optional[float] = None
    unit: Optional[str] = None
    created_at: UtcDT
