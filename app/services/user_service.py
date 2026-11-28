import uuid
from typing import List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import func
from app.models.user import User
from app.models.farm_plot import FarmPlot
from app.schemas.user import UserProfileUpdateRequest, FarmPlotCreate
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
