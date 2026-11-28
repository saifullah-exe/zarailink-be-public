# Module 9 FR9.5: reliability score (0-5) on every farmer/buyer profile, from completed deals and
# unfulfilled-deal flags raised against the user. Recalculated straight after each flag, dispute
# decision and deal completion (FR9.5 allows up to 24 h).
import uuid
from typing import Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.deal import Deal
from app.models.deal_dispute import DealDispute
from app.models.user import User

PRIOR = 2      # a new user counts as 2 clean deals, so they start at 5.0 (the column default) and one flag can't zero them
PENALTY = 2    # one flag against you weighs as much as two completed deals
COUNTED = ("open", "upheld")  # dismissed flags don't count


def score(completed: int, flags_against: int) -> float:
    # ponytail: no recency weighting (SDS mentions it); add a decay on old deals if scores feel stuck
    return round(5.0 * (completed + PRIOR) / (completed + PRIOR + PENALTY * flags_against), 2)


async def recalculate(db: AsyncSession, user_ids: Iterable[uuid.UUID]) -> None:
    await db.flush()  # count the dispute / status change made earlier in this transaction
    for uid in set(user_ids):
        completed = (await db.execute(select(func.count()).select_from(Deal).where(
            or_(Deal.farmer_id == uid, Deal.buyer_id == uid), Deal.status == "completed"))).scalar()
        flags = (await db.execute(select(func.count()).select_from(DealDispute).where(
            DealDispute.against_user_id == uid, DealDispute.status.in_(COUNTED)))).scalar()
        user = await db.get(User, uid)
        if user:
            user.reliability_score = score(completed, flags)
