from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.auth import (
    FarmerSignupRequest, FarmerLoginRequest, VerifyOTPRequest,
    BuyerSignupRequest, BuyerLoginRequest, ForgotPasswordRequest, ResetPasswordRequest,
    UpgradeToBuyerRequest, UpgradeToFarmerRequest, RefreshTokenRequest, AuthResponse
)
from app.services.auth import (
    register_farmer, login_farmer, verify_otp,
    register_buyer, login_buyer, request_password_reset, reset_password,
    upgrade_to_buyer, upgrade_to_farmer,
    refresh_token
)
from app.core.database import get_db
from app.core.auth import get_current_user
from app.models.user import User

router = APIRouter()

# ─────────────────────────────────────────────────────────────────────────────
# Farmer auth
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/farmer/signup", status_code=status.HTTP_201_CREATED)
async def farmer_signup(request: FarmerSignupRequest, session: AsyncSession = Depends(get_db)):
    """Step 1: Cache farmer data and send OTP to phone."""
    return await register_farmer(request, session)


@router.post("/farmer/login", status_code=status.HTTP_200_OK)
async def farmer_login(request: FarmerLoginRequest, session: AsyncSession = Depends(get_db)):
    """Step 1: Send OTP to registered farmer phone."""
    return await login_farmer(request, session)


@router.post("/farmer/verify-otp", response_model=AuthResponse, status_code=status.HTTP_200_OK)
async def farmer_verify_otp(request: VerifyOTPRequest, session: AsyncSession = Depends(get_db)):
    """Step 2: Validate OTP — completes signup or login, returns tokens."""
    return await verify_otp(request, session)


# ─────────────────────────────────────────────────────────────────────────────
# Buyer auth
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/buyer/signup", status_code=status.HTTP_201_CREATED)
async def buyer_signup(request: BuyerSignupRequest, session: AsyncSession = Depends(get_db)):
    """Step 1: Cache buyer data and send OTP to phone."""
    return await register_buyer(request, session)


@router.post("/buyer/verify-otp", response_model=AuthResponse, status_code=status.HTTP_200_OK)
async def buyer_verify_otp(request: VerifyOTPRequest, session: AsyncSession = Depends(get_db)):
    """Step 2: Validate OTP — completes buyer signup and returns tokens."""
    return await verify_otp(request, session)


@router.post("/buyer/login", response_model=AuthResponse, status_code=status.HTTP_200_OK)
async def buyer_login(request: BuyerLoginRequest, session: AsyncSession = Depends(get_db)):
    """Direct password-based login for verified buyers."""
    return await login_buyer(request, session)


@router.post("/buyer/forgot-password", status_code=status.HTTP_200_OK)
async def buyer_forgot_password(request: ForgotPasswordRequest, session: AsyncSession = Depends(get_db)):
    """Step 1: Send password-reset OTP to buyer's phone."""
    return await request_password_reset(request, session)


@router.post("/buyer/reset-password", status_code=status.HTTP_200_OK)
async def buyer_reset_password(request: ResetPasswordRequest, session: AsyncSession = Depends(get_db)):
    """Step 2: Validate OTP and set new password."""
    return await reset_password(request, session)


# ─────────────────────────────────────────────────────────────────────────────
# Role upgrades (authenticated)
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/upgrade-to-buyer", status_code=status.HTTP_200_OK)
async def api_upgrade_to_buyer(
    request: UpgradeToBuyerRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """Add buyer role to an existing farmer account."""
    return await upgrade_to_buyer(request, current_user, session)


@router.post("/upgrade-to-farmer", status_code=status.HTTP_200_OK)
async def api_upgrade_to_farmer(
    request: UpgradeToFarmerRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """Add farmer role to an existing buyer account."""
    return await upgrade_to_farmer(request, current_user, session)


# ─────────────────────────────────────────────────────────────────────────────
# Token refresh
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/refresh", status_code=status.HTTP_200_OK)
async def refresh(request: RefreshTokenRequest):
    """Exchange a refresh token for a new access token."""
    return await refresh_token(request)
