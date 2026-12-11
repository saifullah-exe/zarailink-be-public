from typing import Optional, Tuple, List, Dict, Any
import uuid
import hashlib
import json
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import func, or_
from app.models.listing import Listing
from app.models.user import User
from app.models.deal import Deal
from app.services import listing_rules

async def browse_listings(
    crop_type: Optional[str],
    category: Optional[str],
    quality_grade: Optional[str],
    province: Optional[str],
    min_price: Optional[float],
    max_price: Optional[float],
    min_quantity: Optional[float],
    skip: int,
    limit: int,
    db: AsyncSession,
    redis
) -> Tuple[List[dict], int]:
    
    filter_params = {
        "crop_type": crop_type, "category": category,
        "quality_grade": quality_grade, "province": province,
        "min_price": min_price, "max_price": max_price,
        "min_quantity": min_quantity,
        "skip": skip, "limit": limit
    }
    filter_hash = hashlib.md5(json.dumps(filter_params, sort_keys=True).encode()).hexdigest()
    cache_key = f"zarailink:listing:browse:{filter_hash}"
    
    cached = await redis.get(cache_key)
    if cached is not None:
        return json.loads(cached)
        
    stmt = select(Listing, User).join(User, Listing.farmer_id == User.id).where(listing_rules.open_for_sale())
    count_stmt = select(func.count(Listing.id)).join(User, Listing.farmer_id == User.id).where(listing_rules.open_for_sale())
    # open_for_sale: active, stock >= one minimum order, not past its harvest date / expiry (same rule as the home counts)
    
    if crop_type:
        crop_cond = or_(*[Listing.crop_type.ilike(f"%{n}%") for n in listing_rules.crop_names(crop_type)])  # Corn = Maize
        stmt = stmt.where(crop_cond)
        count_stmt = count_stmt.where(crop_cond)
    if category:
        stmt = stmt.where(Listing.category == category)
        count_stmt = count_stmt.where(Listing.category == category)
    if quality_grade:
        stmt = stmt.where(Listing.quality_grade == quality_grade)
        count_stmt = count_stmt.where(Listing.quality_grade == quality_grade)
    if province:
        names = listing_rules.ISLAMABAD_NAMES if province.strip().lower() in listing_rules.ISLAMABAD_NAMES else (province,)
        prov_cond = or_(*[User.province.ilike(f"%{n}%") for n in names])  # "Federal" and "Islamabad" are the same place
        stmt = stmt.where(prov_cond)
        count_stmt = count_stmt.where(prov_cond)
    if min_price is not None:
        stmt = stmt.where(Listing.unit_price_pkr >= min_price)
        count_stmt = count_stmt.where(Listing.unit_price_pkr >= min_price)
    if max_price is not None:
        stmt = stmt.where(Listing.unit_price_pkr <= max_price)
        count_stmt = count_stmt.where(Listing.unit_price_pkr <= max_price)
    if min_quantity is not None:
        stmt = stmt.where(Listing.quantity_available_maund >= min_quantity)
        count_stmt = count_stmt.where(Listing.quantity_available_maund >= min_quantity)
        
    total_result = await db.execute(count_stmt)
    total_count = total_result.scalar() or 0
    
    # newest first; id breaks ties so pages never overlap or skip a listing (no ORDER BY = arbitrary order)
    stmt = stmt.order_by(Listing.created_at.desc(), Listing.id).offset(skip).limit(limit)
    result = await db.execute(stmt)
    
    items_list = []
    for listing, user in result.all():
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
        items_list.append(item)
        
    response_data = (items_list, total_count)
    await redis.setex(cache_key, 120, json.dumps(response_data))
    return response_data

async def get_buyer_orders(buyer_id: uuid.UUID, db: AsyncSession) -> dict:
    """Every deal of the buyer, newest first, in three buckets. A deal must stay visible through
    ready_for_pickup / picked_up / completed_by_* (it used to drop out after 'confirmed')."""
    rows = (await db.execute(
        select(Deal, Listing, User).join(Listing, Deal.listing_id == Listing.id)
        .join(User, Deal.farmer_id == User.id).where(Deal.buyer_id == buyer_id)
        .order_by(Deal.confirmed_at.desc()))).all()
    buckets = {"confirmed_orders": [], "completed_orders": [], "cancelled_orders": []}
    for deal, listing, user in rows:
        key = {"completed": "completed_orders", "cancelled": "cancelled_orders"}.get(deal.status, "confirmed_orders")
        buckets[key].append({
            "id": deal.id,
            "listing_id": listing.id,
            "crop_type": listing.crop_type,
            "agreed_price": deal.agreed_price,
            "agreed_quantity": deal.agreed_quantity,
            "status": deal.status,
            "confirmed_at": deal.confirmed_at,
            "farmer_contact": user.phone_number,
            "farmer_name": user.full_name,
        })
    return buckets
