from typing import Optional, List
import uuid
from datetime import datetime
from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import update
from app.models.listing import Listing
from app.models.zarai_agent_mandate import ZaraiAgentMandate
from app.models.deal import Deal
from app.schemas.listing import ListingCreateRequest, ListingUpdateRequest, MandateCreateRequest
from app.services import storage_service, zarai_agent, listing_rules, market_watch
from app.services.auth import _format_phone
from app.core.redis import get_redis, cache_delete_pattern

async def create_listing(
    farmer_id: uuid.UUID,
    data: ListingCreateRequest,
    agent_auto_negotiate: bool,
    image_file: Optional[UploadFile],
    db: AsyncSession
) -> Listing:
    if data.min_partition_size_maund <= 0 or data.min_partition_size_maund > data.quantity_maund:
        raise ValueError("Minimum order size cannot exceed total quantity")
    image_url = None
    if image_file:
        image_url = await storage_service.upload_image(image_file, "zarailink/listings")
        
    listing = Listing(
        farmer_id=farmer_id,
        status='draft',
        agent_auto_negotiate=agent_auto_negotiate,
        quantity_available_maund=data.quantity_maund,
        image_url=image_url,
        **data.model_dump()
    )
    db.add(listing)
    await db.commit()
    await db.refresh(listing)
    return listing

async def configure_mandate(
    listing_id: uuid.UUID,
    farmer_id: uuid.UUID,
    data: MandateCreateRequest,
    db: AsyncSession
) -> ZaraiAgentMandate:
    result = await db.execute(select(Listing).where(Listing.id == listing_id))
    listing = result.scalars().first()
    if not listing:
        raise ValueError("Not found")
    if listing.farmer_id != farmer_id:
        raise ValueError("Forbidden")
    if listing.status != 'draft':
        raise ValueError("Cannot modify active listing")
        
    fields = data.model_dump()
    phone = (fields.get("secondary_contact_phone") or "").strip()
    if phone:  # FR12.4: no SMS service, so the second contact must be someone the app can notify
        phone = _format_phone(phone)
        contact = await zarai_agent._user_by_phone(db, phone)
        if not contact:
            raise ValueError("Secondary contact must be a registered ZaraiLink user")
        if contact.id == farmer_id:
            raise ValueError("Secondary contact must be someone other than you")
    fields["secondary_contact_phone"] = phone or None

    result = await db.execute(select(ZaraiAgentMandate).where(ZaraiAgentMandate.listing_id == listing_id))
    mandate = result.scalars().first()
    
    if mandate:
        for k, v in fields.items():
            setattr(mandate, k, v)
    else:
        mandate = ZaraiAgentMandate(
            listing_id=listing_id,
            farmer_id=farmer_id,
            **fields
        )
        db.add(mandate)
        
    await db.commit()
    await db.refresh(mandate)
    return mandate

async def activate_listing(
    listing_id: uuid.UUID,
    farmer_id: uuid.UUID,
    db: AsyncSession
) -> Listing:
    result = await db.execute(select(Listing).where(Listing.id == listing_id))
    listing = result.scalars().first()
    if not listing:
        raise ValueError("Not found")
    if listing.farmer_id != farmer_id:
        raise ValueError("Forbidden")
        
    if listing.status not in ('draft', 'paused', 'active'):
        raise ValueError(f"A {listing.status} listing cannot be activated")
    if listing.expected_harvest_dt and listing.expected_harvest_dt < listing_rules.pkt_today():
        raise ValueError("The harvest date has already passed. Edit the date first.")
    if listing.agent_auto_negotiate:
        result = await db.execute(select(ZaraiAgentMandate).where(ZaraiAgentMandate.listing_id == listing_id))
        mandate = result.scalars().first()
        if not mandate:
            raise ValueError("ZaraiAgent mandate must be configured because agent auto-negotiate is enabled")
        
        # Normalise both sides to naive UTC before comparing
        deadline_naive = mandate.deadline.replace(tzinfo=None) if mandate.deadline.tzinfo else mandate.deadline
        if deadline_naive <= datetime.utcnow():
            raise ValueError("Mandate deadline has already passed")
        
    first_time = listing.status == 'draft'
    listing.status = 'active'
    if first_time:  # buyers' saved searches hear about new listings only, not a resumed one
        await market_watch.notify_matches(db, listing)
    await db.commit()
    await db.refresh(listing)
    
    # the buyers' feed is cached for 2 min per filter (zarailink:listing:browse:*): clear it, or a new listing
    # stays invisible to buyers until the cache runs out
    await _invalidate_browse_cache(listing_id)
    
    return listing

async def get_farmer_listings(
    farmer_id: uuid.UUID,
    status: Optional[str],
    db: AsyncSession
) -> List[Listing]:
    if await listing_rules.expire_due(db):  # so the farmer never sees a past-deadline listing as active
        await db.commit()
        await _invalidate_browse_cache()
    stmt = select(Listing).where(Listing.farmer_id == farmer_id)
    stmt = stmt.where(Listing.status == status) if status else stmt.where(Listing.status != 'removed')
    result = await db.execute(stmt.order_by(Listing.created_at.desc()))
    return list(result.scalars().all())


async def _invalidate_browse_cache(listing_id: Optional[uuid.UUID] = None) -> None:
    try:
        if listing_id:
            await get_redis().delete(f"zarailink:listing:{listing_id}")
        await cache_delete_pattern("zarailink:listing:browse:*")
    except Exception:
        pass  # a cache failure must not fail the farmer's change


async def _own_listing(listing_id: uuid.UUID, farmer_id: uuid.UUID, db: AsyncSession) -> Listing:
    listing = (await db.execute(select(Listing).where(Listing.id == listing_id))).scalars().first()
    if not listing or listing.status == 'removed':
        raise ValueError("Not found")
    if listing.farmer_id != farmer_id:
        raise ValueError("Forbidden")
    return listing


async def update_listing(listing_id: uuid.UUID, farmer_id: uuid.UUID, data: ListingUpdateRequest, db: AsyncSession) -> Listing:
    listing = await _own_listing(listing_id, farmer_id, db)
    if listing.status not in ('draft', 'active', 'paused'):
        raise ValueError(f"A {listing.status} listing cannot be edited. Create a new listing instead.")
    changes = data.model_dump(exclude_unset=True)
    sold = listing.quantity_maund - listing.quantity_available_maund  # already reserved by confirmed deals
    qty = changes.pop("quantity_maund", listing.quantity_maund)
    if qty < sold:
        raise ValueError(f"{sold:g} maund is already sold; the total cannot be below that")
    available = round(qty - sold, 4)
    min_order = changes.get("min_partition_size_maund", listing.min_partition_size_maund)
    if available > 0 and min_order > available:
        raise ValueError("Minimum order size cannot exceed the quantity available")
    harvest = changes.get("expected_harvest_dt", listing.expected_harvest_dt)
    if "expected_harvest_dt" in changes and listing.status != 'draft' and harvest and harvest < listing_rules.pkt_today():
        raise ValueError("The harvest date cannot be in the past")
    for k, v in changes.items():  # validated first: a refused edit must not leave the row half changed
        setattr(listing, k, v)
    listing.quantity_maund, listing.quantity_available_maund = qty, available
    await db.commit()
    await db.refresh(listing)
    await _invalidate_browse_cache(listing_id)
    return listing


async def set_paused(listing_id: uuid.UUID, farmer_id: uuid.UUID, pause: bool, db: AsyncSession) -> Listing:
    """pause: active -> paused (hidden from buyers, open chats stay); resume: paused -> active."""
    listing = await _own_listing(listing_id, farmer_id, db)
    if pause:
        if listing.status != 'active':
            raise ValueError("Only an active listing can be paused")
        listing.status = 'paused'
    else:
        if listing.status != 'paused':
            raise ValueError("Only a paused listing can be resumed")
        if listing.expected_harvest_dt and listing.expected_harvest_dt < listing_rules.pkt_today():
            raise ValueError("The harvest date has already passed. Edit the date first.")
        listing.status = 'active'
    await db.commit()
    await db.refresh(listing)
    await _invalidate_browse_cache(listing_id)
    return listing


OPEN_DEAL = ('confirmed', 'ready_for_pickup', 'picked_up', 'completed_by_farmer', 'completed_by_buyer', 'disputed')


async def delete_listing(listing_id: uuid.UUID, farmer_id: uuid.UUID, db: AsyncSession) -> None:
    """Owner only. Kept in the database as 'removed' (deals and chats reference it) but gone from every list."""
    listing = await _own_listing(listing_id, farmer_id, db)
    open_deals = (await db.execute(select(Deal.id).where(Deal.listing_id == listing_id, Deal.status.in_(OPEN_DEAL)).limit(1))).first()
    if open_deals:
        raise ValueError("This listing has a deal in progress. Finish or cancel the deal first.")
    listing.status = 'removed'
    await db.commit()
    await _invalidate_browse_cache(listing_id)

async def update_listing_partition_size(
    listing_id: uuid.UUID,
    farmer_id: uuid.UUID,
    new_min_size: float,
    db: AsyncSession
) -> Listing:
    result = await db.execute(select(Listing).where(Listing.id == listing_id))
    listing = result.scalars().first()
    
    if not listing:
        raise ValueError("Not found")
    if listing.farmer_id != farmer_id:
        raise ValueError("Forbidden")
        
    if listing.status not in ('draft', 'active'):
        raise ValueError("Cannot update a sold or expired listing")
        
    if new_min_size <= 0 or new_min_size > listing.quantity_available_maund:
        raise ValueError(f"Minimum order size must be > 0 and <= {listing.quantity_available_maund}")
        
    listing.min_partition_size_maund = new_min_size
    await db.commit()
    await db.refresh(listing)
    
    redis = get_redis()
    await redis.delete(f"zarailink:listing:{listing_id}")
    await cache_delete_pattern("zarailink:listing:browse:*")
            
    return listing


def suggest_prices(asking: float, market: Optional[float], change_pct: Optional[float]) -> dict:
    """ZaraiAgent mandate defaults: lowest = 95% of today's Punjab median, target = the highest of the asking price,
    median + 5% and next week's forecast. No market data: 90% / 100% of the asking price. Rounded to Rs 10."""
    r10 = lambda x: float(round(x / 10) * 10)
    if not market:
        return {"market_price": None, "forecast_change_pct": None, "basis": "asking_price",
                "suggested_reservation_price": r10(asking * 0.9), "suggested_preferred_price": r10(asking)}
    week = market * (1 + change_pct / 100) if change_pct is not None else 0
    return {"market_price": market, "forecast_change_pct": change_pct, "basis": "market",
            "suggested_reservation_price": r10(market * 0.95),
            "suggested_preferred_price": r10(max(asking, market * 1.05, week))}


async def mandate_suggestion(listing_id: uuid.UUID, farmer_id: uuid.UUID, db: AsyncSession) -> dict:
    listing = await _own_listing(listing_id, farmer_id, db)
    market, change = await zarai_agent._market(db, listing.crop_type)
    return suggest_prices(listing.unit_price_pkr, market, change)
