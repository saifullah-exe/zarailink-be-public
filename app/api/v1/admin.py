import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_admin
from app.core.database import get_db
from app.models.user import User
from app.schemas.feedback import Category, FeedbackAdminOut, FeedbackStatusUpdate, Status
from app.schemas.dispute import DisputeAdminOut, DisputeResolve, DisputeStatus
from app.services import dispute_service, feedback_service, zarai_agent

router = APIRouter()


@router.get("/feedback", response_model=list[FeedbackAdminOut])
async def list_feedback(status: Optional[Status] = None, category: Optional[Category] = None,
                        limit: int = Query(100, ge=1, le=200),
                        _: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    return await feedback_service.admin_list(db, status, category, limit)


@router.patch("/feedback/{feedback_id}", response_model=FeedbackAdminOut)
async def set_feedback_status(feedback_id: uuid.UUID, body: FeedbackStatusUpdate,
                              _: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    return await feedback_service.admin_set_status(db, feedback_id, body.status)


@router.get("/disputes", response_model=list[DisputeAdminOut])
async def list_disputes(status: Optional[DisputeStatus] = None, limit: int = Query(100, ge=1, le=200),
                        _: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    """Flagged deals (Module 9), newest first, with the flagged user's current reliability score."""
    return await dispute_service.admin_list(db, status, limit)


@router.patch("/disputes/{dispute_id}", response_model=DisputeAdminOut)
async def resolve_dispute(dispute_id: uuid.UUID, body: DisputeResolve,
                          _: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    """`upheld`: the deal stays `disputed` and the flag counts. `dismissed`: the deal returns to its previous status."""
    return await dispute_service.admin_resolve(db, dispute_id, body.status, body.resolution_note)


@router.get("/listings/{listing_id}/agent-log")
async def listing_agent_log(listing_id: uuid.UUID, lang: str = "en", _: User = Depends(get_current_admin),
                            db: AsyncSession = Depends(get_db)):
    """SEC-7: the full ZaraiAgent audit trail of any listing (`summary` in `lang`: ur | en | pa | skr)."""
    try:
        return await zarai_agent.agent_log(db, listing_id, None, admin=True, lang=lang)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
