from typing import List
import uuid
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.auth import get_current_user, get_current_farmer
from app.models.user import User
from app.schemas.user import UserProfileResponse, UserProfileUpdateRequest, FarmPlotCreate, FarmPlotResponse, FarmPlotUpdate, UpdatePasswordRequest
from app.services import user_service, deal_service
from app.schemas.deal import UserReviewsResponse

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
        return (await user_service.plots_out([plot], db))[0]
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))

@router.get("/me/farm-plots", response_model=List[FarmPlotResponse])
async def get_my_farm_plots(current_user: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    plots = await user_service.get_farm_plots(current_user.id, db)
    return await user_service.plots_out(plots, db)

@router.patch("/me/farm-plots/{plot_id}", response_model=FarmPlotResponse)
async def update_farm_plot(plot_id: uuid.UUID, body: FarmPlotUpdate, current_user: User = Depends(get_current_farmer),
                           db: AsyncSession = Depends(get_db)):
    plot = await user_service.update_farm_plot(current_user.id, plot_id, body, db)
    return (await user_service.plots_out([plot], db))[0]

@router.delete("/me/farm-plots/{plot_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_farm_plot(plot_id: uuid.UUID, current_user: User = Depends(get_current_farmer),
                           db: AsyncSession = Depends(get_db)):
    await user_service.delete_farm_plot(current_user.id, plot_id, db)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.post("/me/upgrade-to-seller", response_model=UserProfileResponse)
async def upgrade_to_seller(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        user = await user_service.upgrade_to_seller(current_user.id, db)
        return UserProfileResponse.model_validate(user)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/{user_id}/reviews", response_model=UserReviewsResponse)
async def get_user_reviews(user_id: uuid.UUID, current_user: User = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)):
    """A farmer's or buyer's star ratings from completed deals (SDS FR5.7 / FR8.5). `average_rating` is null
    until there are 3 reviews. Any signed-in user may look (it is shown on listings and profiles)."""
    try:
        return await deal_service.reviews_for(user_id, db)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
