"""Buyer saved searches (a push when a matching listing goes live) and price alerts (a push when an AMIS price
crosses the user's target). See .dev/modules/marketplace/saved-searches-and-price-alerts.md."""
import uuid
from datetime import timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.listing import Listing
from app.models.market_watch import PriceAlert, SavedSearch
from app.models.user import User
from app.services import market_insights_service as mi
from app.services.amis_markets import PUNJAB_DISTRICTS
from app.services.listing_rules import canonical_crop, crop_names
from app.services.notification_service import notify_t

MAX_PER_USER = 10
PRICE_MAX_AGE = timedelta(days=3)  # don't fire on a week-old price


def _norm(s: Optional[str]) -> Optional[str]:
    s = " ".join((s or "").split())
    return s or None


async def _count(db: AsyncSession, model, user_id) -> int:
    return (await db.execute(select(func.count()).select_from(model).where(model.user_id == user_id))).scalar() or 0


async def list_for(db: AsyncSession, model, user_id):
    return (await db.execute(select(model).where(model.user_id == user_id).order_by(model.created_at.desc()))).scalars().all()


async def delete_for(db: AsyncSession, model, user_id, item_id: uuid.UUID) -> None:
    if not (await db.execute(delete(model).where(model.id == item_id, model.user_id == user_id))).rowcount:
        raise HTTPException(404, "Not found")


# ─── Saved searches ─────────────────────────────────────────────────────────

async def add_search(db: AsyncSession, user: User, data) -> SavedSearch:
    if await _count(db, SavedSearch, user.id) >= MAX_PER_USER:
        raise HTTPException(409, f"You can save up to {MAX_PER_USER} searches. Delete one first.")
    s = SavedSearch(user_id=user.id, crop_type=canonical_crop(data.crop_type), district=_norm(data.district),
                    max_price_pkr=data.max_price_pkr, min_quantity_maund=data.min_quantity_maund)
    db.add(s)
    await db.flush()
    await db.refresh(s)
    return s


def search_matches(s, crops: list[str], district: Optional[str], price: float, qty: float) -> bool:
    return (s.crop_type.lower() in crops
            and (not s.district or (district or "").strip().lower() == s.district.lower())
            and (s.max_price_pkr is None or price <= s.max_price_pkr)
            and (s.min_quantity_maund is None or qty >= s.min_quantity_maund))


async def notify_matches(db: AsyncSession, listing: Listing) -> int:
    """A listing just went live for the first time: tell every buyer whose saved search it matches, once each."""
    crops = crop_names(listing.crop_type)
    farmer = await db.get(User, listing.farmer_id)
    searches = (await db.execute(select(SavedSearch).where(
        func.lower(SavedSearch.crop_type).in_(crops), SavedSearch.user_id != listing.farmer_id))).scalars().all()
    users = {s.user_id for s in searches if search_matches(s, crops, farmer and farmer.district,
                                                            listing.unit_price_pkr, listing.quantity_available_maund)}
    for uid in users:
        await notify_t(db, uid, "listing_match", "listing_match", {"listing_id": listing.id},
                       crop=listing.crop_type, p=listing.unit_price_pkr, q=listing.quantity_available_maund)
    return len(users)


# ─── Price alerts ───────────────────────────────────────────────────────────

def _district_or_422(district: Optional[str]) -> Optional[str]:
    d = _norm(district)
    if not d:
        return None
    hit = next((x for x in PUNJAB_DISTRICTS if x.lower() == d.lower()), None)
    if not hit:
        raise HTTPException(422, "district must be a Punjab district with an AMIS market, or empty for Punjab")
    return hit


async def add_alert(db: AsyncSession, user: User, data) -> PriceAlert:
    _, crop, _ = mi.crop_or_404(data.crop_type)
    if await _count(db, PriceAlert, user.id) >= MAX_PER_USER:
        raise HTTPException(409, f"You can keep up to {MAX_PER_USER} price alerts. Delete one first.")
    a = PriceAlert(user_id=user.id, crop_type=crop, district=_district_or_422(data.district),
                   direction=data.direction, target_price_pkr=data.target_price_pkr)
    db.add(a)
    await db.flush()
    await db.refresh(a)
    return a


def crossed(direction: str, price: float, target: float) -> bool:
    return price >= target if direction == "above" else price <= target


async def check_alerts(db: AsyncSession) -> int:
    """After the daily AMIS import: each waiting alert whose latest (fresh) median crossed the target fires once."""
    alerts = (await db.execute(select(PriceAlert).where(PriceAlert.triggered_on.is_(None)))).scalars().all()
    latest: dict = {}
    fired = 0
    for a in alerts:
        key = (a.crop_type, a.district)
        if key not in latest:
            day = await mi._latest_day(db, a.crop_type, a.district)
            rows = await mi._daily(db, a.crop_type, day, day, a.district) if day and day >= mi.pk_today() - PRICE_MAX_AGE else []
            latest[key] = (day, rows[0][1]) if rows else None
        if not latest[key] or not crossed(a.direction, latest[key][1], a.target_price_pkr):
            continue
        a.triggered_on, a.triggered_price_pkr = latest[key]
        place = a.district or (lambda lang: "Punjab" if lang == "en" else "پنجاب")
        await notify_t(db, a.user_id, "price_alert", f"price_{a.direction}",
                       {"crop_type": a.crop_type, "district": a.district or "", "alert_id": a.id},
                       crop=a.crop_type, place=place, p=a.triggered_price_pkr, target=a.target_price_pkr)
        fired += 1
    return fired

