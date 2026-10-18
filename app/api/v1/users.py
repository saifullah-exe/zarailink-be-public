from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.auth import get_current_user, get_current_farmer
from app.models.user import User
from app.schemas.user import UserProfileResponse, UserProfileUpdateRequest, FarmPlotCreate, FarmPlotResponse, UpdatePasswordRequest
from app.services import user_service

router = APIRouter()

@router.post("/me/password")
async def update_password(body: UpdatePasswordRequest, current_user: User = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)):
    # Stored as a local hash; the Supabase (OTP-login) password is never touched, so OTP login keeps working
    await user_service.set_password(current_user, body.password, db)
    return {"message": "Password updated successfully"}

@router.get("/me", response_model=UserProfileResponse)
async def get_me(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        user = await user_service.get_user_profile(current_user.id, db)
        return UserProfileResponse.model_validate(user)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

@router.patch("/me", response_model=UserProfileResponse)
async def update_me(body: UserProfileUpdateRequest, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        user = await user_service.update_user_profile(current_user.id, body, db)
        return UserProfileResponse.model_validate(user)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

@router.post("/me/farm-plots", response_model=FarmPlotResponse, status_code=status.HTTP_201_CREATED)
async def create_farm_plot(body: FarmPlotCreate, current_user: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    try:
        plot = await user_service.add_farm_plot(current_user.id, body, db)
        return FarmPlotResponse.model_validate(plot)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))

@router.get("/me/farm-plots", response_model=List[FarmPlotResponse])
async def get_my_farm_plots(current_user: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    plots = await user_service.get_farm_plots(current_user.id, db)
    return [FarmPlotResponse.model_validate(p) for p in plots]

@router.post("/me/upgrade-to-seller", response_model=UserProfileResponse)
async def upgrade_to_seller(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        user = await user_service.upgrade_to_seller(current_user.id, db)
        return UserProfileResponse.model_validate(user)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
