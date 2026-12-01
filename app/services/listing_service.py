from typing import Optional, List
import uuid
from datetime import datetime
from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import update
from app.models.listing import Listing
from app.models.zarai_agent_mandate import ZaraiAgentMandate
from app.models.bid import Bid
from app.models.deal import Deal
from app.schemas.listing import ListingCreateRequest, MandateCreateRequest
from app.services import storage_service, zarai_agent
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
        
    if listing.agent_auto_negotiate:
        result = await db.execute(select(ZaraiAgentMandate).where(ZaraiAgentMandate.listing_id == listing_id))
        mandate = result.scalars().first()
        if not mandate:
            raise ValueError("ZaraiAgent mandate must be configured because agent auto-negotiate is enabled")
        
        # Normalise both sides to naive UTC before comparing
        deadline_naive = mandate.deadline.replace(tzinfo=None) if mandate.deadline.tzinfo else mandate.deadline
        if deadline_naive <= datetime.utcnow():
            raise ValueError("Mandate deadline has already passed")
        
    listing.status = 'active'
    await db.commit()
    await db.refresh(listing)
    
    try:
        redis = get_redis()
        await redis.delete("zarailink:listing:active_list")
        await redis.delete(f"zarailink:listing:{listing_id}")
    except Exception:
        pass  # Cache invalidation failure must not block the activation response
    
    return listing

async def get_farmer_listings(
    farmer_id: uuid.UUID,
    status: Optional[str],
    db: AsyncSession
) -> List[Listing]:
    stmt = select(Listing).where(Listing.farmer_id == farmer_id)
    if status:
        stmt = stmt.where(Listing.status == status)
    result = await db.execute(stmt)
    return list(result.scalars().all())

async def get_bids_for_listing(
    listing_id: uuid.UUID,
    farmer_id: uuid.UUID,
    db: AsyncSession
) -> List[Bid]:
    result = await db.execute(select(Listing).where(Listing.id == listing_id))
    listing = result.scalars().first()
    if not listing or listing.farmer_id != farmer_id:
        raise ValueError("Not found or Forbidden")
        
    stmt = select(Bid).where(Bid.listing_id == listing_id).order_by(Bid.created_at.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())

async def respond_to_bid(
    bid_id: uuid.UUID,
    farmer_id: uuid.UUID,
    action: str,
    db: AsyncSession
) -> Bid:
    result = await db.execute(select(Bid).where(Bid.id == bid_id))
    bid = result.scalars().first()
    if not bid:
        raise ValueError("Bid not found")
        
    result = await db.execute(select(Listing).where(Listing.id == bid.listing_id))
    listing = result.scalars().first()
    if not listing or listing.farmer_id != farmer_id:
        raise ValueError("Forbidden")
        
    if bid.status not in ('pending', 'countered'):
        raise ValueError("Bid is no longer active")
        
    if action == 'accept':
        bid.status = 'accepted'
        bid.agent_message = "Offer accepted by farmer."
        deal = Deal(
            listing_id=listing.id,
            winning_bid_id=bid.id,
            farmer_id=farmer_id,
            buyer_id=bid.buyer_id,
            agreed_price=bid.buyer_offer_price,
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
        
        try:
            redis = get_redis()
            await redis.delete("zarailink:listing:active_list")
            await redis.delete(f"zarailink:listing:{listing.id}")
        except Exception:
            pass  # Cache failure must not block deal confirmation
        
    elif action == 'reject':
        bid.status = 'rejected'
        bid.agent_message = "Offer declined."
        
    await db.commit()
    await db.refresh(bid)
    return bid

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
