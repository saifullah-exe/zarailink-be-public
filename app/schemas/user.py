from typing import Optional, List
import uuid
from datetime import date, datetime
from pydantic import BaseModel, ConfigDict, Field

class UserProfileResponse(BaseModel):
    id: uuid.UUID
    full_name: Optional[str] = None
    roles: List[str]
    phone_number: Optional[str] = None
    email: Optional[str] = None
    province: Optional[str] = None
    district: Optional[str] = None
    village: Optional[str] = None
    preferred_language: str
    reliability_score: float
    is_verified: bool
    profile_photo_url: Optional[str] = None
    gender: Optional[str] = None
    business_name: Optional[str] = None
    business_type: Optional[str] = None
    crop_preferences: Optional[List[str]] = None
    fcm_token: Optional[str] = None
    bio: Optional[str] = None
    cnic_verified: bool
    is_active: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

class UpdatePasswordRequest(BaseModel):
    password: str = Field(..., min_length=6)

class UserProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    province: Optional[str] = None
    district: Optional[str] = None
    village: Optional[str] = None
    preferred_language: Optional[str] = None
    profile_photo_url: Optional[str] = None
    gender: Optional[str] = None
    business_name: Optional[str] = None
    business_type: Optional[str] = None
    crop_preferences: Optional[List[str]] = None
    fcm_token: Optional[str] = None
    bio: Optional[str] = Field(None, max_length=500)  # send "" to clear it

    model_config = ConfigDict(from_attributes=True)

class FarmPlotCreate(BaseModel):
    plot_name: str
    area_acres: Optional[float] = None
    soil_type: Optional[str] = None
    gps_lat: Optional[float] = None
    gps_lng: Optional[float] = None
    boundary_json: Optional[dict] = None

class FarmPlotUpdate(BaseModel):
    """PATCH: only the fields sent change; null clears an optional field."""
    plot_name: Optional[str] = Field(None, min_length=1, max_length=255)
    area_acres: Optional[float] = Field(None, ge=0, le=100000)
    soil_type: Optional[str] = Field(None, max_length=100)
    gps_lat: Optional[float] = Field(None, ge=-90, le=90)
    gps_lng: Optional[float] = Field(None, ge=-180, le=180)
    boundary_json: Optional[dict] = None


class PlotActiveCrop(BaseModel):
    crop_id: uuid.UUID
    crop_type: str
    variety: Optional[str] = None
    sowing_date: date
    growth_stage: Optional[str] = None


class PlotLatestSoil(BaseModel):
    analysis_id: uuid.UUID
    created_at: datetime
    overall: Optional[str] = None


class FarmPlotResponse(BaseModel):
    id: uuid.UUID
    farmer_id: uuid.UUID
    plot_name: str
    area_acres: Optional[float] = None
    soil_type: Optional[str] = None
    gps_lat: Optional[float] = None
    gps_lng: Optional[float] = None
    boundary_json: Optional[dict] = None
    created_at: datetime
    active_crop: Optional[PlotActiveCrop] = None      # the one sown crop on this plot (2026-12-04)
    latest_soil: Optional[PlotLatestSoil] = None

    model_config = ConfigDict(from_attributes=True)
