import uuid
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.deal import DealResponse, DealStatusUpdateRequest, FeedbackCreateRequest, FeedbackResponse
from app.schemas.dispute import DisputeCreate, DisputeOut
from app.services import deal_service, dispute_service

router = APIRouter()

@router.get("/mine/", response_model=List[DealResponse])
async def get_my_deals(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    user_roles = current_user.roles or []
    deals_seen = {}

    if "buyer" in user_roles:
        buyer_deals = await deal_service.get_deals_for_user(current_user.id, "buyer", db)
        for d in buyer_deals:
            deals_seen[d.id] = d

    if "farmer" in user_roles:
        farmer_deals = await deal_service.get_deals_for_user(current_user.id, "farmer", db)
        for d in farmer_deals:
            if d.id not in deals_seen:
                deals_seen[d.id] = d

    return list(deals_seen.values())

@router.get("/{deal_id}", response_model=DealResponse)
async def get_deal(
    deal_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        deal = await deal_service.get_deal_by_id(deal_id, current_user.id, db)
        return deal
    except ValueError as e:
        if str(e) == "Access denied":
            raise HTTPException(status_code=403, detail=str(e))
        raise HTTPException(status_code=404, detail=str(e))

@router.patch("/{deal_id}/status", response_model=DealResponse)
async def update_deal_status(
    deal_id: uuid.UUID,
    request: DealStatusUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        deal = await deal_service.update_deal_status(deal_id, current_user.id, request, db)
        return deal
    except ValueError as e:
        if "Only the" in str(e) or "Access denied" in str(e):
            raise HTTPException(status_code=403, detail=str(e))
        if "Invalid status transition" in str(e):
            raise HTTPException(status_code=409, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/{deal_id}/feedback", response_model=FeedbackResponse, status_code=201)
async def submit_deal_feedback(
    deal_id: uuid.UUID,
    request: FeedbackCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        feedback = await deal_service.create_deal_feedback(deal_id, current_user.id, request, db)
        return feedback
    except ValueError as e:
        if "Access denied" in str(e) or "Invalid target user" in str(e):
            raise HTTPException(status_code=403, detail=str(e))
        if "Feedback can only be provided for completed deals" in str(e) or "already provided feedback" in str(e):
            raise HTTPException(status_code=409, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))


# ── Module 9 FR9.4: flag a deal as unfulfilled ──
@router.post("/{deal_id}/dispute", response_model=DisputeOut, status_code=201)
async def flag_deal(deal_id: uuid.UUID, body: DisputeCreate,
                    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Either party, within 30 days of confirmation, once per deal. The deal becomes `disputed`."""
    return await dispute_service.flag(db, deal_id, current_user, body)


@router.get("/{deal_id}/dispute", response_model=DisputeOut)
async def get_deal_dispute(deal_id: uuid.UUID,
                           current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await dispute_service.get_for_deal(db, deal_id, current_user)
