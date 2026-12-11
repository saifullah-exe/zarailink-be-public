from pydantic import BaseModel, Field
from typing import Optional, List

class FarmerSignupRequest(BaseModel):
    phone_number: str = Field(..., description="Phone number with country code, e.g., 03001234567")
    full_name: str
    preferred_language: Optional[str] = "ur"
    province: Optional[str] = None
    district: Optional[str] = None

class FarmerLoginRequest(BaseModel):
    phone_number: str = Field(..., description="Phone number with country code, e.g., 03001234567")

class VerifyOTPRequest(BaseModel):
    phone_number: str = Field(..., description="Phone number with country code, e.g., 03001234567")
    otp: str = Field(..., min_length=6, max_length=6)

class BuyerSignupRequest(BaseModel):
    phone_number: str = Field(..., description="Phone number with country code, e.g., 03001234567")
    password: str = Field(..., min_length=6)
    full_name: str
    province: Optional[str] = None
    district: Optional[str] = None

class BuyerLoginRequest(BaseModel):
    phone_number: str = Field(..., description="Phone number with country code, e.g., 03001234567")
    password: str = Field(..., min_length=6)

class ForgotPasswordRequest(BaseModel):
    phone_number: str = Field(..., description="Phone number with country code, e.g., 03001234567")

class ResetPasswordRequest(BaseModel):
    phone_number: str = Field(..., description="Phone number with country code, e.g., 03001234567")
    otp: str = Field(..., min_length=6, max_length=6)
    new_password: str = Field(..., min_length=6)

class UpgradeToBuyerRequest(BaseModel):
    password: str = Field(..., min_length=6)

class UpgradeToFarmerRequest(BaseModel):
    province: Optional[str] = None
    district: Optional[str] = None

class AuthUserInfo(BaseModel):
    id: str
    phone: Optional[str] = None

class AuthResponse(BaseModel):
    access_token: str
    refresh_token: str
    user_id: str
    user: Optional[AuthUserInfo] = None

class RefreshTokenRequest(BaseModel):
    refresh_token: str
