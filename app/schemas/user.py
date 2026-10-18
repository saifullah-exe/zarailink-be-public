from typing import Optional, List
import uuid
from datetime import datetime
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

    model_config = ConfigDict(from_attributes=True)
