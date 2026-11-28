# Module 9 FR9.4: either deal party can flag a deal as unfulfilled; an admin upholds or dismisses it.
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.deal import Deal
from app.models.deal_dispute import DealDispute
from app.models.user import User
from app.schemas.dispute import DisputeAdminOut, DisputeCreate, DisputeOut
from app.services import reliability
from app.services.notification_service import notify

FLAG_WINDOW = timedelta(days=30)            # FR9.4: only within 30 days of confirmation
NOT_FLAGGABLE = ("completed", "cancelled", "disputed")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # deals.confirmed_at is naive UTC (DB now())


async def _party_deal(db: AsyncSession, deal_id: uuid.UUID, user: User) -> Deal:
    deal = await db.get(Deal, deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail="Deal not found")
    if user.id not in (deal.farmer_id, deal.buyer_id):
        raise HTTPException(status_code=403, detail="Access denied")
    return deal


async def flag(db: AsyncSession, deal_id: uuid.UUID, user: User, data: DisputeCreate) -> DealDispute:
    deal = await _party_deal(db, deal_id, user)
    existing = (await db.execute(select(DealDispute).where(DealDispute.deal_id == deal.id))).scalars().first()
    if existing:
        raise HTTPException(status_code=409, detail="This deal has already been flagged")
    if deal.status in NOT_FLAGGABLE:
        raise HTTPException(status_code=409, detail=f"A {deal.status} deal can't be flagged")
    if _utcnow() - deal.confirmed_at > FLAG_WINDOW:
        raise HTTPException(status_code=422, detail="Deals can only be flagged within 30 days of confirmation")

    other = deal.buyer_id if user.id == deal.farmer_id else deal.farmer_id
    dispute = DealDispute(deal_id=deal.id, raised_by_id=user.id, against_user_id=other, reason=data.reason,
                          description=data.description or None, previous_status=deal.status)
    db.add(dispute)
    deal.status = "disputed"  # freezes the deal: no status change is allowed from here (deal_service)
    notify(db, other, "deal_disputed", "Deal flagged as unfulfilled",
           "The other party reported a problem with this deal. Our team will review it.",
           {"deal_id": deal.id, "reason": data.reason})
    await reliability.recalculate(db, [deal.farmer_id, deal.buyer_id])
    await db.refresh(dispute)
    return dispute


async def get_for_deal(db: AsyncSession, deal_id: uuid.UUID, user: User) -> DealDispute:
    await _party_deal(db, deal_id, user)
    d = (await db.execute(select(DealDispute).where(DealDispute.deal_id == deal_id))).scalars().first()
    if not d:
        raise HTTPException(status_code=404, detail="This deal has no dispute")
    return d


def _admin_out(d: DealDispute, against: Optional[User]) -> DisputeAdminOut:
    return DisputeAdminOut(**DisputeOut.model_validate(d).model_dump(),
                           against_user_name=against.full_name if against else None,
                           against_user_score=against.reliability_score if against else None)


async def admin_list(db: AsyncSession, status: Optional[str], limit: int) -> list[DisputeAdminOut]:
    q = select(DealDispute, User).join(User, User.id == DealDispute.against_user_id)
    if status:
        q = q.where(DealDispute.status == status)
    rows = (await db.execute(q.order_by(DealDispute.created_at.desc()).limit(limit))).all()
    return [_admin_out(d, u) for d, u in rows]


async def admin_resolve(db: AsyncSession, dispute_id: uuid.UUID, status: str, note: Optional[str]) -> DisputeAdminOut:
    d = await db.get(DealDispute, dispute_id)
    if not d:
        raise HTTPException(status_code=404, detail="Dispute not found")
    if d.status != "open":
        raise HTTPException(status_code=409, detail=f"Dispute already {d.status}")
    deal = await db.get(Deal, d.deal_id)
    d.status, d.resolution_note, d.resolved_at = status, note or None, _utcnow()
    if status == "dismissed":
        deal.status = d.previous_status  # the deal carries on where it was
    # upheld: the deal stays 'disputed' (final) and the flag keeps counting against the user
    body = ("The flag on this deal was upheld." if status == "upheld"
            else "The flag on this deal was dismissed. The deal continues.")
    for uid in (deal.farmer_id, deal.buyer_id):
        notify(db, uid, "deal_dispute_resolved", "Deal dispute reviewed", body,
               {"deal_id": deal.id, "dispute_id": d.id, "outcome": status})
    await reliability.recalculate(db, [deal.farmer_id, deal.buyer_id])
    return _admin_out(d, await db.get(User, d.against_user_id))
