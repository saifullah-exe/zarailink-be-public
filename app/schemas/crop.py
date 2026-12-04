# Module 3 crop sync + alert schemas. Shapes follow the app team's contract
# (.dev/frontend-comms/RECEIVED/module3-crop-advisory-backend-contract.md §3).
import uuid
from datetime import date, datetime, timezone
from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, Field, PlainSerializer, StringConstraints

# DB timestamps are naive UTC; send them with a Z so the phone doesn't read them as local time.
UtcDT = Annotated[datetime, PlainSerializer(
    lambda d: d.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z"), return_type=str)]


def naive_utc(d: datetime) -> datetime:
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


class CropIn(BaseModel):
    """Full crop record from the phone; POST /crops upserts by `id`. Unknown extra fields are ignored."""
    id: uuid.UUID
    farm_plot_id: Optional[uuid.UUID] = None
    crop_type: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    variety: Optional[str] = Field(None, max_length=100)
    sowing_date: date
    expected_harvest_date: Optional[date] = None
    actual_harvest_date: Optional[date] = None
    growth_stage: Optional[str] = Field(None, max_length=50)  # stage codes differ per crop; not an enum
    health_status: Literal["healthy", "attention", "critical"] = "healthy"
    status: Literal["active", "harvested", "failed"] = "active"
    area_acres: Optional[float] = Field(None, ge=0, le=5000)
    notes: Optional[str] = Field(None, max_length=2000)


class CropOut(BaseModel):
    id: uuid.UUID
    farm_plot_id: Optional[uuid.UUID]
    plot_name: Optional[str]
    crop_type: str
    variety: Optional[str]
    sowing_date: date
    expected_harvest_date: Optional[date]
    actual_harvest_date: Optional[date]
    growth_stage: Optional[str]
    health_status: str
    status: str
    area_acres: Optional[float]
    notes: Optional[str]
    created_at: UtcDT
    updated_at: UtcDT


class CropList(BaseModel):
    data: list[CropOut]


Text = Union[dict[str, str], str]  # {"en", "ur"} or a plain string


class AlertOut(BaseModel):
    id: str
    crop_id: Optional[uuid.UUID]
    alert_type: str
    severity: str
    title: Text
    message: Text
    action: Optional[Text]
    created_at: UtcDT
    valid_until: Optional[UtcDT]


class AlertList(BaseModel):
    data: list[AlertOut]


class AlertLogIn(BaseModel):
    """Dismissal of an alert the phone made (FR3.5 notification log)."""
    alert_id: str = Field(min_length=1, max_length=200)
    crop_id: Optional[uuid.UUID] = None
    alert_type: Optional[str] = Field(None, max_length=20)
    severity: Optional[str] = Field(None, max_length=10)
    title: Optional[Text] = None
    dismissed_at: datetime
