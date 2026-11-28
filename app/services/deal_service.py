import uuid
from typing import List, Optional
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.deal import Deal
from app.models.deal_review import DealReview
from app.schemas.deal import DealStatusUpdateRequest, FeedbackCreateRequest
from app.core.redis import get_redis
from app.services.notification_service import notify
from app.services import reliability

async def get_deals_for_user(user_id: uuid.UUID, role: str, db: AsyncSession) -> List[Deal]:
    stmt = select(Deal).options(
        selectinload(Deal.listing),
        selectinload(Deal.thread)
    )
    
    if role == "buyer":
        stmt = stmt.where(Deal.buyer_id == user_id)
    elif role == "farmer":
        stmt = stmt.where(Deal.farmer_id == user_id)
        
    stmt = stmt.order_by(Deal.updated_at.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())

async def get_deal_by_id(deal_id: uuid.UUID, requesting_user_id: uuid.UUID, db: AsyncSession) -> Deal:
    result = await db.execute(
        select(Deal)
        .options(
            selectinload(Deal.listing),
            selectinload(Deal.thread)
        )
        .where(Deal.id == deal_id)
    )
    deal = result.scalars().first()
    
    if not deal:
        raise ValueError("Deal not found")
        
    if requesting_user_id not in (deal.buyer_id, deal.farmer_id):
        raise ValueError("Access denied")
        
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

    other = deal.buyer_id if requesting_user_id == deal.farmer_id else deal.farmer_id
    title, body = _STATUS_NOTICE[deal.status]
    notify(db, other, "deal_status", title, body, {"deal_id": deal.id, "status": deal.status})
    if deal.status == "completed":  # FR9.5: a completed deal raises both reliability scores
        await reliability.recalculate(db, [deal.farmer_id, deal.buyer_id])
    await db.commit()
    await db.refresh(deal)
    return deal


# Sent to the party who did NOT make the change.
_STATUS_NOTICE = {
    "ready_for_pickup": ("Ready for pickup", "The farmer marked your order ready for pickup."),
    "picked_up": ("Order picked up", "The buyer marked the order as picked up."),
    "completed_by_farmer": ("Please confirm completion", "The farmer marked the deal complete. Confirm it to finish."),
    "completed_by_buyer": ("Please confirm completion", "The buyer marked the deal complete. Confirm it to finish."),
    "completed": ("Deal completed", "Both sides confirmed. You can now leave feedback."),
    "cancelled": ("Deal cancelled", "The other party cancelled this deal."),
}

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
