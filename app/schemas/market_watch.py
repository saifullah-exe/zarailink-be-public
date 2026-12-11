import uuid
from datetime import date, datetime
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class SavedSearchCreate(BaseModel):
    crop_type: str = Field(min_length=1, max_length=100)
    district: Optional[str] = Field(None, max_length=100, description="the farmer's district; empty = anywhere")
    max_price_pkr: Optional[float] = Field(None, gt=0)
    min_quantity_maund: Optional[float] = Field(None, gt=0)


class SavedSearchOut(SavedSearchCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    created_at: datetime


class PriceAlertCreate(BaseModel):
    crop_type: str = Field(description="an AMIS crop, as in GET /market-insights/commodities")
    district: Optional[str] = Field(None, max_length=100, description="a Punjab district; empty = Punjab")
    direction: Literal["above", "below"]
    target_price_pkr: float = Field(gt=0)


class PriceAlertOut(PriceAlertCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    triggered_on: Optional[date] = None
    triggered_price_pkr: Optional[float] = None
    created_at: datetime
