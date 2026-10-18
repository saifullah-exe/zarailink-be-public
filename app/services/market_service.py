from typing import Optional, Tuple, List, Dict, Any
import uuid
import hashlib
import json
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import update, func
from app.models.listing import Listing
from app.models.user import User
from app.models.zarai_agent_mandate import ZaraiAgentMandate
from app.models.bid import Bid
from app.models.deal import Deal
from app.schemas.listing import PlaceBidRequest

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
        
    stmt = select(Listing, User).join(User, Listing.farmer_id == User.id).where(Listing.status == 'active')
    count_stmt = select(func.count(Listing.id)).join(User, Listing.farmer_id == User.id).where(Listing.status == 'active')
    
    # Filter out listings that cannot accept new orders
    stmt = stmt.where(Listing.quantity_available_maund >= Listing.min_partition_size_maund)
    count_stmt = count_stmt.where(Listing.quantity_available_maund >= Listing.min_partition_size_maund)
    
    if crop_type:
        stmt = stmt.where(Listing.crop_type.ilike(f"%{crop_type}%"))
        count_stmt = count_stmt.where(Listing.crop_type.ilike(f"%{crop_type}%"))
    if category:
        stmt = stmt.where(Listing.category == category)
        count_stmt = count_stmt.where(Listing.category == category)
    if quality_grade:
        stmt = stmt.where(Listing.quality_grade == quality_grade)
        count_stmt = count_stmt.where(Listing.quality_grade == quality_grade)
    if province:
        stmt = stmt.where(User.province.ilike(f"%{province}%"))
        count_stmt = count_stmt.where(User.province.ilike(f"%{province}%"))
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
    
    stmt = stmt.offset(skip).limit(limit)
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

# RETIRED — replaced by negotiation thread system.
# This function is no longer called by any route.
# Kept for reference. Will be used by ZaraiAgent in future.
async def place_bid(
    listing_id: uuid.UUID,
    buyer_id: uuid.UUID,
    data: PlaceBidRequest,
    db: AsyncSession
) -> Tuple[Bid, str]:
    result = await db.execute(select(Listing).where(Listing.id == listing_id))
    listing = result.scalars().first()
    if not listing:
        raise ValueError("Listing not found")
    if listing.status != 'active':
        raise ValueError("Listing is not accepting bids")
    if listing.farmer_id == buyer_id:
        raise ValueError("Cannot bid on own listing")
        
    result = await db.execute(select(ZaraiAgentMandate).where(ZaraiAgentMandate.listing_id == listing_id))
    mandate = result.scalars().first()
    if not mandate:
        raise ValueError("ZaraiAgent not configured for this listing")
        
    if data.buyer_offer_price < mandate.reservation_price:
        agent_message = "Your offer is below the minimum acceptable price. Please submit a higher offer."
        bid = Bid(
            listing_id=listing_id,
            buyer_id=buyer_id,
            buyer_offer_price=data.buyer_offer_price,
            buyer_message=data.buyer_message,
            status='rejected',
            agent_message=agent_message
        )
        db.add(bid)
        await db.commit()
        await db.refresh(bid)
        return bid, agent_message
        
    result = await db.execute(
        select(func.max(Bid.round_number)).where(Bid.listing_id == listing_id).where(Bid.buyer_id == buyer_id)
    )
    max_round = result.scalar() or 0
    next_round = max_round + 1
    
    if data.buyer_offer_price >= mandate.preferred_price and mandate.auto_accept_enabled:
        agent_message = "Congratulations! Your offer has been accepted. A deal has been confirmed."
        bid = Bid(
            listing_id=listing_id,
            buyer_id=buyer_id,
            round_number=next_round,
            buyer_offer_price=data.buyer_offer_price,
            buyer_message=data.buyer_message,
            status='accepted',
            agent_message=agent_message
        )
        db.add(bid)
        
        deal = Deal(
            listing_id=listing_id,
            winning_bid_id=bid.id,
            farmer_id=listing.farmer_id,
            buyer_id=buyer_id,
            agreed_price=data.buyer_offer_price,
            agreed_quantity=listing.quantity_maund,
            status='confirmed'
        )
        db.add(deal)
        listing.status = 'sold'
        
        await db.execute(
            update(Bid)
            .where(Bid.listing_id == listing.id)
            .where(Bid.id != bid.id)
            .where(Bid.status.in_(['pending', 'countered']))
            .values(status='rejected')
        )
        
        from app.core.redis import get_redis
        redis = get_redis()
        await redis.delete("zarailink:listing:active_list")
        await redis.delete(f"zarailink:listing:{listing.id}")
        
        await db.commit()
        await db.refresh(bid)
        return bid, agent_message

    # ═══════════════════════════════════════════════════════════════════
    # ZARAIAGENT CONCESSION ENGINE PLACEHOLDER
    # Replace this block when ZaraiAgent negotiation logic is implemented.
    # The function must compute a counter-price using the
    # Boulware-to-Conceder curve parameterized by:
    #   - time elapsed vs. mandate.deadline
    #   - current round_number vs. expected negotiation rounds
    #   - mandate.reservation_price and mandate.preferred_price
    # For now: counter at midpoint between offer and preferred_price.
    # ═══════════════════════════════════════════════════════════════════
    counter_price = round((data.buyer_offer_price + mandate.preferred_price) / 2, 2)
    agent_message = (
        f"Thank you for your offer. On behalf of the farmer, "
        f"I propose Rs. {counter_price}/maund. "
        f"Please consider this revised price."
    )
    
    bid = Bid(
        listing_id=listing_id,
        buyer_id=buyer_id,
        round_number=next_round,
        buyer_offer_price=data.buyer_offer_price,
        buyer_message=data.buyer_message,
        status='countered',
        agent_counter_price=counter_price,
        agent_message=agent_message
    )
    db.add(bid)
    await db.commit()
    await db.refresh(bid)
    return bid, agent_message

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
