import uuid
from typing import List, Optional
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.models.listing import Listing
from app.models.deal import Deal
from app.models.deal_review import DealReview
from app.schemas.deal import DealStatusUpdateRequest, FeedbackCreateRequest
from app.core.redis import get_redis, cache_delete_pattern
from app.services.notification_service import notify_t
from app.services import reliability

async def get_deals_for_user(user_id: uuid.UUID, role: str, db: AsyncSession) -> List[Deal]:
    stmt = select(Deal)  # DealResponse needs neither the listing nor the thread: no extra queries
    
    if role == "buyer":
        stmt = stmt.where(Deal.buyer_id == user_id)
    elif role == "farmer":
        stmt = stmt.where(Deal.farmer_id == user_id)
        
    stmt = stmt.order_by(Deal.updated_at.desc())
    result = await db.execute(stmt)
    deals = list(result.scalars().all())
    await _attach_buyer_phone(deals, db)
    return deals


async def _attach_buyer_phone(deals: List[Deal], db: AsyncSession) -> None:
    """DealResponse.buyer_phone_for_coordination: the farmer's counterpart of farmer_phone_for_coordination."""
    ids = {d.buyer_id for d in deals}
    if not ids:
        return
    rows = await db.execute(select(User.id, User.phone_number).where(User.id.in_(ids)))
    phones = dict(rows.all())
    for d in deals:
        d.buyer_phone_for_coordination = phones.get(d.buyer_id)


async def get_deal_by_id(deal_id: uuid.UUID, requesting_user_id: uuid.UUID, db: AsyncSession) -> Deal:
    result = await db.execute(
        select(Deal).where(Deal.id == deal_id)
    )
    deal = result.scalars().first()
    
    if not deal:
        raise ValueError("Deal not found")
        
    if requesting_user_id not in (deal.buyer_id, deal.farmer_id):
        raise ValueError("Access denied")
        
    await _attach_buyer_phone([deal], db)
    return deal

async def update_deal_status(deal_id: uuid.UUID, requesting_user_id: uuid.UUID, request: DealStatusUpdateRequest, db: AsyncSession) -> Deal:
    deal = await get_deal_by_id(deal_id, requesting_user_id, db)
    
    allowed_transitions = {
        "confirmed": ["ready_for_pickup", "cancelled"],
        "ready_for_pickup": ["picked_up", "cancelled"],
        "picked_up": ["completed"],
        "completed_by_farmer": ["completed"],
        "completed_by_buyer": ["completed"],
        "completed": [],
        "cancelled": [],
        "disputed": [],  # frozen until an admin dismisses the dispute (dispute_service)
    }
    
    if request.status not in allowed_transitions.get(deal.status, []):
        raise ValueError(f"Invalid status transition from {deal.status} to {request.status}")
        
    # Role specific constraints
    if request.status == "ready_for_pickup" and requesting_user_id != deal.farmer_id:
        raise ValueError("Only the farmer can mark a deal as ready for pickup")
        
    if request.status == "picked_up" and requesting_user_id != deal.buyer_id:
        raise ValueError("Only the buyer can mark a deal as picked up")
        
    if request.status == "completed":
        if requesting_user_id == deal.farmer_id:
            if deal.status == "completed_by_buyer":
                deal.status = "completed"
            else:
                deal.status = "completed_by_farmer"
        elif requesting_user_id == deal.buyer_id:
            if deal.status == "completed_by_farmer":
                deal.status = "completed"
            else:
                deal.status = "completed_by_buyer"
    else:
        deal.status = request.status

    if deal.status == "cancelled" and deal.thread_id:
        await _release_stock(deal, db)

    other = deal.buyer_id if requesting_user_id == deal.farmer_id else deal.farmer_id
    await notify_t(db, other, "deal_status", f"ds_{deal.status}", {"deal_id": deal.id, "status": deal.status})
    if deal.status == "completed":  # FR9.5: a completed deal raises both reliability scores
        await reliability.recalculate(db, [deal.farmer_id, deal.buyer_id])
    await db.commit()
    await db.refresh(deal)
    return deal


async def _release_stock(deal: Deal, db: AsyncSession) -> None:
    """Stock is reserved when a deal is confirmed (negotiation_service.create_deal_from_offer); a cancelled deal
    gives it back, and a listing that had sold out reopens."""
    listing = (await db.execute(select(Listing).where(Listing.id == deal.listing_id).with_for_update()
                                .execution_options(populate_existing=True))).scalars().first()
    if not listing:
        return
    listing.quantity_available_maund = round(min(listing.quantity_maund,
                                                 listing.quantity_available_maund + deal.agreed_quantity), 4)
    if listing.status == "sold" and listing.quantity_available_maund >= listing.min_partition_size_maund:
        listing.status = "active"
    try:
        await get_redis().delete(f"zarailink:listing:{listing.id}")
        await cache_delete_pattern("zarailink:listing:browse:*")
    except Exception:
        pass  # cache failure must not block the cancel


# Sent to the party who did NOT make the change.

async def create_deal_feedback(deal_id: uuid.UUID, reviewer_id: uuid.UUID, request: FeedbackCreateRequest, db: AsyncSession) -> DealReview:
    deal = await get_deal_by_id(deal_id, reviewer_id, db)
    
    if deal.status != "completed":
        raise ValueError("Feedback can only be provided for completed deals")
        
    if request.target_user_id not in (deal.buyer_id, deal.farmer_id) or request.target_user_id == reviewer_id:
        raise ValueError("Invalid target user for feedback")
        
    # Check if feedback already exists
    existing = await db.execute(
        select(DealReview)
        .where(DealReview.deal_id == deal_id)
        .where(DealReview.reviewer_id == reviewer_id)
    )
    if existing.scalars().first():
        raise ValueError("You have already provided feedback for this deal")
        
    feedback = DealReview(
        reviewer_id=reviewer_id,
        target_user_id=request.target_user_id,
        deal_id=deal.id,
        rating=request.rating,
        comment=request.comment
    )
    db.add(feedback)
    await db.commit()
    await db.refresh(feedback)
    
    return feedback


MIN_REVIEWS_FOR_AVERAGE = 3  # SDS FR5.7: the average shows only after 3 reviews
REVIEWS_SHOWN = 50


def review_average(count: int, avg: Optional[float]) -> Optional[float]:
    return round(float(avg), 2) if count >= MIN_REVIEWS_FOR_AVERAGE and avg is not None else None


async def reviews_for(user_id: uuid.UUID, db: AsyncSession) -> dict:
    """Stars + comments other parties left this user after completed deals (POST /deals/{id}/feedback), newest
    first. Reviewer names only, never phones."""
    user = await db.get(User, user_id)
    if not user:
        raise ValueError("User not found")
    count, avg = (await db.execute(select(func.count(), func.avg(DealReview.rating))
                                   .where(DealReview.target_user_id == user_id))).one()
    rows = (await db.execute(select(DealReview, User.full_name).join(User, User.id == DealReview.reviewer_id)
                             .where(DealReview.target_user_id == user_id)
                             .order_by(DealReview.created_at.desc()).limit(REVIEWS_SHOWN))).all()
    return {"user_id": user_id, "full_name": user.full_name, "average_rating": review_average(count, avg),
            "review_count": count,
            "reviews": [{"rating": r.rating, "comment": r.comment, "reviewer_name": name, "created_at": r.created_at}
                        for r, name in rows]}
