import uuid
from datetime import datetime, timedelta
from typing import List, Tuple, Optional
from fastapi import UploadFile
from sqlalchemy import update, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.exc import IntegrityError


from app.models.listing import Listing
from app.models.deal import Deal
from app.models.negotiation_thread import NegotiationThread
from app.models.negotiation_message import NegotiationMessage
from app.models.negotiation_offer import NegotiationOffer
from app.schemas.negotiation import SendOfferRequest, ConfirmDealRequest
from app.services import storage_service
from app.services.notification_service import notify_t
from app.services import zarai_agent
from app.core.redis import get_redis, cache_delete_pattern

OFFER_TTL = timedelta(hours=48)  # SDS FR5.4: an offer nobody answers within 48 h expires


def offer_expired(status: str, created_at: datetime, now: datetime) -> bool:
    return status == "pending" and created_at <= now - OFFER_TTL


async def expire_offers(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """Daily (with the ZaraiAgent sweep): pending offers older than 48 h -> 'expired'; the sender is told.
    Accept / reject already refuse them the moment they pass 48 h (see accept_offer), so the daily run only
    flips the status and sends the notice."""
    now = now or datetime.utcnow()
    offers = (await db.execute(select(NegotiationOffer).where(
        NegotiationOffer.status == "pending", NegotiationOffer.created_at <= now - OFFER_TTL))).scalars().all()
    for o in offers:
        o.status = "expired"
        await notify_t(db, o.proposer_id, "offer_expired", "offer_expired", {"thread_id": o.thread_id, "offer_id": o.id},
                       p=o.offered_price_pkr, q=o.offered_quantity_maund)
    return len(offers)


# ── THREAD MANAGEMENT ────────────────────────────────────────────────────────

async def get_or_create_thread(listing_id: uuid.UUID, buyer_id: uuid.UUID, db: AsyncSession) -> Tuple[NegotiationThread, bool]:
    listing = await db.get(Listing, listing_id)
    if not listing:
        raise ValueError("Listing not found")
        
    if listing.status != "active":
        raise ValueError("This listing is no longer accepting negotiations")
        
    if buyer_id == listing.farmer_id:
        raise ValueError("Cannot negotiate on your own listing")
        
    result = await db.execute(
        select(NegotiationThread)
        .options(
            selectinload(NegotiationThread.deal),
            selectinload(NegotiationThread.messages),
            selectinload(NegotiationThread.offers),
            selectinload(NegotiationThread.listing),
            selectinload(NegotiationThread.buyer),
            selectinload(NegotiationThread.seller)
        )
        .where(NegotiationThread.listing_id == listing_id)
        .where(NegotiationThread.buyer_id == buyer_id)
    )
    thread = result.scalars().first()
    
    if thread:
        return thread, False
        
    new_thread = NegotiationThread(
        listing_id=listing_id,
        buyer_id=buyer_id,
        seller_id=listing.farmer_id,
        status="active"
    )
    db.add(new_thread)
    await db.flush()
    await notify_t(db, listing.farmer_id, "negotiation_started", "negotiation_started",
                   {"thread_id": new_thread.id, "listing_id": listing.id}, crop=listing.crop_type)
    await db.commit()
    await db.refresh(new_thread)
    
    # Eager load relationships for the new thread
    result = await db.execute(
        select(NegotiationThread)
        .options(
            selectinload(NegotiationThread.deal),
            selectinload(NegotiationThread.messages),
            selectinload(NegotiationThread.offers),
            selectinload(NegotiationThread.listing),
            selectinload(NegotiationThread.buyer),
            selectinload(NegotiationThread.seller)
        )
        .where(NegotiationThread.id == new_thread.id)
    )
    return result.scalars().first(), True

async def get_thread_by_id(thread_id: uuid.UUID, requesting_user_id: uuid.UUID, db: AsyncSession) -> NegotiationThread:
    result = await db.execute(
        select(NegotiationThread)
        .options(
            selectinload(NegotiationThread.deal),
            selectinload(NegotiationThread.messages).selectinload(NegotiationMessage.offer), 
            selectinload(NegotiationThread.offers),
            selectinload(NegotiationThread.listing),
            selectinload(NegotiationThread.buyer),
            selectinload(NegotiationThread.seller)
        )
        .where(NegotiationThread.id == thread_id)
    )
    thread = result.scalars().first()
    
    if not thread:
        raise ValueError("Thread not found")
        
    if requesting_user_id not in (thread.buyer_id, thread.seller_id):
        raise ValueError("Access denied")
        
    return thread

async def list_threads_for_user(user_id: uuid.UUID, role: str, db: AsyncSession) -> List[NegotiationThread]:
    stmt = select(NegotiationThread).options(
        selectinload(NegotiationThread.listing),
        selectinload(NegotiationThread.buyer),
        selectinload(NegotiationThread.seller),
        selectinload(NegotiationThread.deal),
        selectinload(NegotiationThread.messages)
    )
    
    if role == "buyer":
        stmt = stmt.where(NegotiationThread.buyer_id == user_id)
    elif role == "farmer":
        stmt = stmt.where(NegotiationThread.seller_id == user_id)
        
    stmt = stmt.order_by(NegotiationThread.updated_at.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())

async def list_threads_for_listing(listing_id: uuid.UUID, farmer_id: uuid.UUID, db: AsyncSession) -> List[NegotiationThread]:
    listing = await db.get(Listing, listing_id)
    if not listing or listing.farmer_id != farmer_id:
        raise ValueError("Forbidden")
        
    result = await db.execute(
        select(NegotiationThread)
        .options(
            selectinload(NegotiationThread.listing),
            selectinload(NegotiationThread.buyer),
            selectinload(NegotiationThread.seller),
            selectinload(NegotiationThread.deal),
            selectinload(NegotiationThread.messages)
        )
        .where(NegotiationThread.listing_id == listing_id)
        .order_by(NegotiationThread.created_at.desc())
    )
    return list(result.scalars().all())

async def close_thread(thread_id: uuid.UUID, requesting_user_id: uuid.UUID, db: AsyncSession) -> NegotiationThread:
    thread = await get_thread_by_id(thread_id, requesting_user_id, db)
    
    if thread.status != "active":
        raise ValueError("Thread is already closed or has a confirmed deal")
        
    new_status = "closed_by_buyer" if requesting_user_id == thread.buyer_id else "closed_by_seller"
    thread.status = new_status
    
    sys_msg = NegotiationMessage(
        thread_id=thread.id,
        sender_id=requesting_user_id,
        message_type="thread_closed",
        text_content="This negotiation thread has been closed."
    )
    db.add(sys_msg)
    
    await db.commit()
    
    # Re-fetch with all relationships so format_thread_detail doesn't hit lazy-load crash
    return await get_thread_by_id(thread_id, requesting_user_id, db)

# ── MESSAGE SENDING ──────────────────────────────────────────────────────────

async def send_text_message(thread_id: uuid.UUID, sender_id: uuid.UUID, text_content: str, db: AsyncSession) -> NegotiationMessage:
    thread = await get_thread_by_id(thread_id, sender_id, db)
    
    if thread.status != "active":
        raise ValueError("Cannot send messages in a closed thread")
        
    msg = NegotiationMessage(
        thread_id=thread.id,
        sender_id=sender_id,
        message_type="text",
        text_content=text_content.strip()
    )
    db.add(msg)
    thread.updated_at = datetime.utcnow()
    
    await db.commit()
    await db.refresh(msg)
    
    # Eager load relationships for the returned message
    result = await db.execute(
        select(NegotiationMessage)
        .options(
            selectinload(NegotiationMessage.offer),
            selectinload(NegotiationMessage.thread)
        )
        .where(NegotiationMessage.id == msg.id)
    )
    return result.scalars().first()

async def send_voice_message(thread_id: uuid.UUID, sender_id: uuid.UUID, audio_file: UploadFile, audio_duration_sec: Optional[float], db: AsyncSession) -> NegotiationMessage:
    thread = await get_thread_by_id(thread_id, sender_id, db)
    
    if thread.status != "active":
        raise ValueError("Cannot send messages in a closed thread")
        
    allowed_types = ['audio/mpeg', 'audio/mp4', 'audio/wav', 'audio/ogg', 'audio/webm', 'audio/aac']
    if audio_file.content_type not in allowed_types:
        raise ValueError("Invalid audio format")
        
    if audio_file.size and audio_file.size > 25 * 1024 * 1024:
        raise ValueError("Invalid audio format or size")
        
    secure_url = await storage_service.upload_audio(audio_file, folder="zarailink/voice_messages")
    
    msg = NegotiationMessage(
        thread_id=thread.id,
        sender_id=sender_id,
        message_type="voice",
        audio_url=secure_url,
        audio_duration_sec=audio_duration_sec
    )
    db.add(msg)
    thread.updated_at = datetime.utcnow()
    
    await db.commit()
    await db.refresh(msg)
    
    # Eager load relationships
    result = await db.execute(
        select(NegotiationMessage)
        .options(
            selectinload(NegotiationMessage.offer),
            selectinload(NegotiationMessage.thread)
        )
        .where(NegotiationMessage.id == msg.id)
    )
    return result.scalars().first()

# ── OFFERS ───────────────────────────────────────────────────────────────────

async def send_offer(thread_id: uuid.UUID, proposer_id: uuid.UUID, data: SendOfferRequest, db: AsyncSession) -> Tuple[NegotiationMessage, NegotiationOffer]:
    thread = await get_thread_by_id(thread_id, proposer_id, db)
    
    if thread.status != "active":
        raise ValueError("Cannot send messages in a closed thread")
        
    listing = thread.listing
    if data.offered_quantity_maund < listing.min_partition_size_maund:
        raise ValueError(f"Minimum order is {listing.min_partition_size_maund} maund")
    if data.offered_quantity_maund > listing.quantity_available_maund:
        raise ValueError(f"Only {listing.quantity_available_maund} maund available")
        
    await db.execute(
        update(NegotiationOffer)
        .where(NegotiationOffer.thread_id == thread_id)
        .where(NegotiationOffer.status == "pending")
        .values(status="superseded")
    )
    
    new_offer = NegotiationOffer(
        thread_id=thread_id,
        proposer_id=proposer_id,
        offered_price_pkr=data.offered_price_pkr,
        offered_quantity_maund=data.offered_quantity_maund,
        status="pending"
    )
    db.add(new_offer)
    await db.flush()
    
    if proposer_id == thread.buyer_id:
        auto_text = f"Offer: Rs. {data.offered_price_pkr}/maund for {data.offered_quantity_maund} maund"
    else:
        auto_text = f"Counter offer: Rs. {data.offered_price_pkr}/maund for {data.offered_quantity_maund} maund"
        
    offer_msg = NegotiationMessage(
        thread_id=thread_id,
        sender_id=proposer_id,
        message_type="offer",
        offer_id=new_offer.id,
        text_content=auto_text
    )
    db.add(offer_msg)
    
    if data.message_to_other_party:
        text_msg = NegotiationMessage(
            thread_id=thread_id,
            sender_id=proposer_id,
            message_type="text",
            text_content=data.message_to_other_party.strip()
        )
        db.add(text_msg)

    # Module 12: in agent mode ZaraiAgent answers the buyer's offer (and notifies whoever it needs to)
    handled = proposer_id == thread.buyer_id and await zarai_agent.handle_buyer_offer(db, thread, listing, new_offer)
    if not handled:
        recipient = thread.seller_id if proposer_id == thread.buyer_id else thread.buyer_id
        await notify_t(db, recipient, "offer_received", "offer_new" if proposer_id == thread.buyer_id else "offer_counter",
                       {"thread_id": thread.id, "offer_id": new_offer.id},
                       p=data.offered_price_pkr, q=data.offered_quantity_maund)

    thread.updated_at = datetime.utcnow()
    await db.commit()
    if thread.status == "deal_made":
        await _invalidate_listing_cache(listing.id)
    
    # Eager load the offer and thread
    result = await db.execute(
        select(NegotiationMessage)
        .options(
            selectinload(NegotiationMessage.offer),
            selectinload(NegotiationMessage.thread)
        )
        .where(NegotiationMessage.id == offer_msg.id)
    )
    
    return result.scalars().first(), new_offer

async def accept_offer(offer_id: uuid.UUID, accepting_user_id: uuid.UUID, db: AsyncSession) -> NegotiationOffer:
    result = await db.execute(
        select(NegotiationOffer)
        .options(
            selectinload(NegotiationOffer.thread),
            selectinload(NegotiationOffer.proposer)
        )
        .where(NegotiationOffer.id == offer_id)
    )
    offer = result.scalars().first()
    
    if not offer:
        raise ValueError("Offer not found")
        
    thread = offer.thread
    if accepting_user_id not in (thread.buyer_id, thread.seller_id):
        raise ValueError("Access denied")
        
    if offer.status != "pending" or offer_expired(offer.status, offer.created_at, datetime.utcnow()):
        raise ValueError("This offer is no longer available")
        
    if accepting_user_id == offer.proposer_id:
        raise ValueError("You cannot accept your own offer")
        
    offer.status = "accepted"
    
    sys_msg = NegotiationMessage(
        thread_id=thread.id,
        sender_id=accepting_user_id,
        message_type="offer_accepted",
        offer_id=offer.id,
        text_content="Offer accepted. Please complete the deal details."
    )
    db.add(sys_msg)
    deal_made = await zarai_agent.on_offer_accepted(db, thread, offer, accepting_user_id)
    if not deal_made:
        await notify_t(db, offer.proposer_id, "offer_accepted", "offer_accepted",
                       {"thread_id": thread.id, "offer_id": offer.id},
                       p=offer.offered_price_pkr, q=offer.offered_quantity_maund)

    thread.updated_at = datetime.utcnow()
    await db.commit()
    if deal_made:
        await _invalidate_listing_cache(thread.listing_id)
    
    # Re-fetch with eager loads so caller can access .proposer without lazy-load crash
    result = await db.execute(
        select(NegotiationOffer)
        .options(
            selectinload(NegotiationOffer.thread),
            selectinload(NegotiationOffer.proposer)
        )
        .where(NegotiationOffer.id == offer_id)
    )
    return result.scalars().first()

async def reject_offer(offer_id: uuid.UUID, rejecting_user_id: uuid.UUID, db: AsyncSession) -> NegotiationOffer:
    result = await db.execute(
        select(NegotiationOffer)
        .options(
            selectinload(NegotiationOffer.thread),
            selectinload(NegotiationOffer.proposer)
        )
        .where(NegotiationOffer.id == offer_id)
    )
    offer = result.scalars().first()
    
    if not offer:
        raise ValueError("Offer not found")
        
    thread = offer.thread
    if rejecting_user_id not in (thread.buyer_id, thread.seller_id):
        raise ValueError("Access denied")
        
    if offer.status != "pending" or offer_expired(offer.status, offer.created_at, datetime.utcnow()):
        raise ValueError("This offer is no longer available")
        
    if rejecting_user_id == offer.proposer_id:
        raise ValueError("You cannot reject your own offer")
        
    offer.status = "rejected"
    
    sys_msg = NegotiationMessage(
        thread_id=thread.id,
        sender_id=rejecting_user_id,
        message_type="offer_rejected",
        offer_id=offer.id,
        text_content="Offer declined. You can continue negotiating."
    )
    db.add(sys_msg)
    await notify_t(db, offer.proposer_id, "offer_rejected", "offer_rejected", {"thread_id": thread.id, "offer_id": offer.id})
    
    thread.updated_at = datetime.utcnow()
    await db.commit()
    
    # Re-fetch with eager loads so caller can access .proposer without lazy-load crash
    result = await db.execute(
        select(NegotiationOffer)
        .options(
            selectinload(NegotiationOffer.thread),
            selectinload(NegotiationOffer.proposer)
        )
        .where(NegotiationOffer.id == offer_id)
    )
    return result.scalars().first()

# ── DEAL CONFIRMATION ────────────────────────────────────────────────────────

async def confirm_deal(thread_id: uuid.UUID, farmer_id: uuid.UUID, data: ConfirmDealRequest, db: AsyncSession) -> Deal:
    thread = await get_thread_by_id(thread_id, farmer_id, db)
    
    if farmer_id != thread.seller_id:
        raise ValueError("Only the farmer can confirm a deal")
        
    if thread.status == "deal_made":
        raise ValueError("A deal has already been confirmed for this thread")
        
    result = await db.execute(
        select(NegotiationOffer)
        .where(NegotiationOffer.thread_id == thread_id)
        .where(NegotiationOffer.status == "accepted")
        .order_by(NegotiationOffer.created_at.desc())
        .limit(1)
    )
    accepted_offer = result.scalars().first()
    
    if not accepted_offer:
        raise ValueError("No accepted offer found. The other party must accept your offer first before you can confirm.")
        
    deal = await create_deal_from_offer(
        db, thread, accepted_offer, pickup_address=data.pickup_address, payment_method=data.payment_method,
        farmer_phone_for_coordination=data.farmer_phone_for_coordination,
        preferred_pickup_date=data.preferred_pickup_date, special_instructions=data.special_instructions)

    try:
        await db.commit()
        await db.refresh(deal)
    except IntegrityError:
        await db.rollback()
        raise ValueError("A deal already exists for this thread (race condition). Please refresh and try again.")
        
    await _invalidate_listing_cache(thread.listing_id)
    return deal


async def _invalidate_listing_cache(listing_id: uuid.UUID) -> None:
    try:
        redis = get_redis()
        await redis.delete(f"zarailink:listing:{listing_id}")
        await cache_delete_pattern("zarailink:listing:browse:*")
    except Exception:
        pass  # cache invalidation failure shouldn't fail the deal


async def create_deal_from_offer(db: AsyncSession, thread: NegotiationThread, accepted_offer: NegotiationOffer, *,
                                 pickup_address: str, payment_method: str, farmer_phone_for_coordination: str,
                                 preferred_pickup_date=None, special_instructions=None, by_agent: bool = False) -> Deal:
    """Deal from an accepted offer, inside the caller's transaction (no commit). Used by the farmer's
    confirm-deal and by ZaraiAgent. Locks the listing row so a quantity can't be sold twice (FR12 FE-3)."""
    listing = (await db.execute(select(Listing).where(Listing.id == thread.listing_id).with_for_update()
                                .execution_options(populate_existing=True))).scalars().first()
    if listing.status == "removed":
        raise ValueError("This listing was removed by the farmer.")
    if accepted_offer.offered_quantity_maund > listing.quantity_available_maund:
        raise ValueError("Quantity is no longer available. The listing may have been partially sold.")

    deal = Deal(
        listing_id=thread.listing_id,
        thread_id=thread.id,
        offer_id=accepted_offer.id,
        farmer_id=thread.seller_id,
        buyer_id=thread.buyer_id,
        agreed_price=accepted_offer.offered_price_pkr,
        agreed_quantity=accepted_offer.offered_quantity_maund,
        status="confirmed",
        pickup_address=pickup_address,
        preferred_pickup_date=preferred_pickup_date,
        payment_method=payment_method,
        farmer_phone_for_coordination=farmer_phone_for_coordination,
        special_instructions=special_instructions
    )
    db.add(deal)
    listing.quantity_available_maund = round(listing.quantity_available_maund - accepted_offer.offered_quantity_maund, 4)
    if listing.quantity_available_maund < listing.min_partition_size_maund:
        listing.status = "sold"
    thread.status = "deal_made"

    summary = (f"Rs. {accepted_offer.offered_price_pkr}/maund x {accepted_offer.offered_quantity_maund} maund. "
               f"Pickup: {pickup_address}.")
    db.add(NegotiationMessage(thread_id=thread.id, sender_id=thread.seller_id, message_type="deal_confirmed",
                              text_content=f"Deal confirmed! {summary}", by_agent=by_agent))
    deal.id = deal.id or uuid.uuid4()  # the column default only fires at flush; the notification needs it now
    for uid in (thread.buyer_id, thread.seller_id):
        await notify_t(db, uid, "deal_confirmed", "deal_confirmed", {"deal_id": deal.id, "thread_id": thread.id},
                       p=accepted_offer.offered_price_pkr, q=accepted_offer.offered_quantity_maund, pickup=pickup_address)
    await zarai_agent.after_deal(db, listing, thread.id)  # Module 12 coordinator: tell the other buyers
    return deal
