from typing import Optional, List
import uuid
import json
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from app.core.database import get_db
from app.core.auth import get_current_buyer
from app.models.user import User
from app.models.listing import Listing
from app.schemas.listing import (
    ListingBrowseResponse, ListingWithAvailabilityResponse, BuyerOrdersResponse
)
from app.services import market_service, market_watch
from app.models.market_watch import SavedSearch
from app.schemas.market_watch import SavedSearchCreate, SavedSearchOut
from app.core.redis import get_redis

router = APIRouter()

@router.get("/listings", response_model=ListingBrowseResponse)
async def browse_listings(
    crop_type: Optional[str] = None,
    category: Optional[str] = None,
    quality_grade: Optional[str] = None,
    province: Optional[str] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    min_quantity: Optional[float] = None,
    page: int = 1,
    limit: int = 20,
    current_buyer: User = Depends(get_current_buyer),
    db: AsyncSession = Depends(get_db)
):
    if page < 1:
        page = 1
    if limit > 100:
        limit = 100
    skip = (page - 1) * limit
    redis = get_redis()
    
    items_list, total = await market_service.browse_listings(
        crop_type, category, quality_grade, province, min_price, max_price, min_quantity,
        skip, limit, db, redis
    )
    
    return {
        "items": items_list,
        "total": total,
        "page": page,
        "limit": limit
    }

@router.get("/listings/{listing_id}", response_model=ListingWithAvailabilityResponse)
async def get_listing(
    listing_id: uuid.UUID,
    current_buyer: User = Depends(get_current_buyer),
    db: AsyncSession = Depends(get_db)
):
    redis = get_redis()
    cache_key = f"zarailink:listing:{listing_id}"
    cached = await redis.get(cache_key)
    if cached:
        return json.loads(cached)
        
    result = await db.execute(select(Listing, User).join(User, Listing.farmer_id == User.id).where(Listing.id == listing_id))
    row = result.first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Listing not found")
        
    listing, user = row
    if listing.status == "removed":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Listing not found")
    item = {
        "id": str(listing.id),
        "crop_type": listing.crop_type,
        "variety": listing.variety,
        "category": listing.category,
        "quantity_maund": listing.quantity_maund,
        "quantity_available_maund": listing.quantity_available_maund,
        "min_partition_size_maund": listing.min_partition_size_maund,
        "unit_price_pkr": listing.unit_price_pkr,
        "quality_grade": listing.quality_grade,
        "image_url": listing.image_url,
        "expected_harvest_dt": listing.expected_harvest_dt.isoformat() if listing.expected_harvest_dt else None,
        "pickup_location": listing.pickup_location,
        "status": listing.status,
        "agent_auto_negotiate": listing.agent_auto_negotiate,
        "created_at": listing.created_at.isoformat() if listing.created_at else None,
        "farmer_id": str(user.id),
        "farmer_name": user.full_name,
        "farmer_reliability_score": user.reliability_score
    }
    
    await redis.setex(cache_key, 300, json.dumps(item))
    return item

@router.get("/my-orders", response_model=BuyerOrdersResponse)
async def get_my_orders(
    current_buyer: User = Depends(get_current_buyer),
    db: AsyncSession = Depends(get_db)
):
    return await market_service.get_buyer_orders(current_buyer.id, db)


# ─── Saved searches: a push when a new listing matches ─────────────────────

@router.get("/saved-searches", response_model=List[SavedSearchOut])
async def list_saved_searches(current_buyer: User = Depends(get_current_buyer), db: AsyncSession = Depends(get_db)):
    return await market_watch.list_for(db, SavedSearch, current_buyer.id)


@router.post("/saved-searches", response_model=SavedSearchOut, status_code=status.HTTP_201_CREATED)
async def create_saved_search(body: SavedSearchCreate, current_buyer: User = Depends(get_current_buyer),
                              db: AsyncSession = Depends(get_db)):
    """When a farmer activates a new listing of this crop (Corn = Maize), in this district (the farmer's;
    empty = anywhere), at or below max_price_pkr and with at least min_quantity_maund, you get a
    `listing_match` push. Max 10."""
    return await market_watch.add_search(db, current_buyer, body)


@router.delete("/saved-searches/{search_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_saved_search(search_id: uuid.UUID, current_buyer: User = Depends(get_current_buyer),
                              db: AsyncSession = Depends(get_db)):
    await market_watch.delete_for(db, SavedSearch, current_buyer.id, search_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
