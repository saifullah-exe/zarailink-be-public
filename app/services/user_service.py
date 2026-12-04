import uuid
from typing import List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import distinct_on
from app.models.user import User
from app.models.farm_plot import FarmPlot
from fastapi import HTTPException
from app.models.crop import Crop
from app.models.soil_analysis import SoilAnalysis
from app.schemas.soil import Output
from app.services.soil_service import overall
from app.schemas.user import UserProfileUpdateRequest, FarmPlotCreate, FarmPlotUpdate, FarmPlotResponse, PlotActiveCrop, PlotLatestSoil
async def get_user_profile(user_id: uuid.UUID, db: AsyncSession) -> User:
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise ValueError("User not found")
    return user

async def update_user_profile(user_id: uuid.UUID, updates: UserProfileUpdateRequest, db: AsyncSession) -> User:
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise ValueError("User not found")
        
    update_data = updates.model_dump(exclude_none=True)
    if update_data.get("fcm_token") == "":
        update_data["fcm_token"] = None  # the app sends "" on logout: store NULL, not an empty token
    if "roles" in update_data:
        del update_data["roles"]
    if "hashed_password" in update_data:
        del update_data["hashed_password"]
        
    for key, value in update_data.items():
        setattr(user, key, value)
        
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user

async def add_farm_plot(farmer_id: uuid.UUID, data: FarmPlotCreate, db: AsyncSession) -> FarmPlot:
    result = await db.execute(select(func.count(FarmPlot.id)).where(FarmPlot.farmer_id == farmer_id))
    count = result.scalar() or 0
    if count >= 10:
        raise ValueError("Farm plot limit reached (max 10)")
        
    plot = FarmPlot(farmer_id=farmer_id, **data.model_dump())
    db.add(plot)
    await db.commit()
    await db.refresh(plot)
    return plot

async def get_farm_plots(farmer_id: uuid.UUID, db: AsyncSession) -> List[FarmPlot]:
    result = await db.execute(select(FarmPlot).where(FarmPlot.farmer_id == farmer_id))
    return list(result.scalars().all())


def _live_active(plot_ids):
    return (Crop.farm_plot_id.in_(plot_ids), Crop.status == "active", Crop.deleted_at.is_(None))


async def plots_out(plots: List[FarmPlot], db: AsyncSession) -> List[FarmPlotResponse]:
    """FarmPlot + its active crop (one per plot) + its latest soil analysis, in 2 queries."""
    ids = [p.id for p in plots]
    crops = {c.farm_plot_id: c for c in (await db.execute(
        select(Crop).where(*_live_active(ids)).order_by(Crop.created_at))).scalars()} if ids else {}
    soil = {}
    if ids:
        rows = await db.execute(
            select(SoilAnalysis).where(SoilAnalysis.farm_plot_id.in_(ids), SoilAnalysis.analysis_type == "lab",
                                       SoilAnalysis.result_json.is_not(None))
            .order_by(SoilAnalysis.farm_plot_id, SoilAnalysis.created_at.desc())
            .ext(distinct_on(SoilAnalysis.farm_plot_id)))
        soil = {s.farm_plot_id: s for s in rows.scalars()}
    out = []
    for p in plots:
        r = FarmPlotResponse.model_validate(p)
        if c := crops.get(p.id):
            r.active_crop = PlotActiveCrop(crop_id=c.id, crop_type=c.crop_type, variety=c.variety,
                                           sowing_date=c.sowing_date, growth_stage=c.growth_stage)
        if s := soil.get(p.id):
            r.latest_soil = PlotLatestSoil(analysis_id=s.id, created_at=s.created_at,
                                           overall=overall(Output.model_validate(s.result_json).results))
        out.append(r)
    return out


async def _owned_plot(farmer_id: uuid.UUID, plot_id: uuid.UUID, db: AsyncSession) -> FarmPlot:
    plot = await db.get(FarmPlot, plot_id)
    if not plot or plot.farmer_id != farmer_id:
        raise HTTPException(404, "Farm plot not found")
    return plot


async def update_farm_plot(farmer_id: uuid.UUID, plot_id: uuid.UUID, data: FarmPlotUpdate, db: AsyncSession) -> FarmPlot:
    plot = await _owned_plot(farmer_id, plot_id, db)
    changes = data.model_dump(exclude_unset=True)
    if "plot_name" in changes and changes["plot_name"] is None:
        raise HTTPException(422, "plot_name cannot be empty")
    for k, v in changes.items():
        setattr(plot, k, v)
    await db.flush()
    await db.refresh(plot)
    return plot


async def delete_farm_plot(farmer_id: uuid.UUID, plot_id: uuid.UUID, db: AsyncSession) -> None:
    """409 while a crop is sown on it; past crops, soil analyses and scans keep their data (FK ON DELETE SET NULL)."""
    plot = await _owned_plot(farmer_id, plot_id, db)
    busy = (await db.execute(select(Crop.id).where(*_live_active([plot.id])).limit(1))).first()
    if busy:
        raise HTTPException(409, "plot_has_active_crop")
    await db.delete(plot)
    await db.flush()

async def upgrade_to_seller(user_id: uuid.UUID, db: AsyncSession) -> User:
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise ValueError("User not found")
        
    roles = list(user.roles) if user.roles else []
    if 'farmer' not in roles:
        roles.append('farmer')
        user.roles = roles
        db.add(user)
        await db.commit()
        await db.refresh(user)
    return user


async def set_password(user: User, password: str, db: AsyncSession) -> None:
    from app.services.auth import hash_password  # local import: auth service imports models, keep users light
    user.hashed_password = hash_password(password)
    db.add(user)
    await db.commit()
