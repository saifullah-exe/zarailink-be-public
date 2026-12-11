import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, UploadFile, Form, File, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_buyer, get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.negotiation import (
    SendTextMessageRequest,
    SendOfferRequest,
    ConfirmDealRequest,
    OfferResponse,
    MessageResponse,
    ThreadSummaryResponse,
    ThreadDetailResponse,
    DealConfirmedResponse
)
from app.services import negotiation_service
from app.core.cron import verify_cron
from app.services import zarai_agent

_NOT_FOUND = {"Listing not found", "Thread not found", "Offer not found"}
_FORBIDDEN = {"Access denied", "Forbidden"}


def _raise_lookup_error(e: ValueError) -> None:
    """Missing / not-yours errors are 404 / 403 on every route; other ValueErrors keep each route's own code."""
    if str(e) in _NOT_FOUND:
        raise HTTPException(status_code=404, detail=str(e))
    if str(e) in _FORBIDDEN:
        raise HTTPException(status_code=403, detail=str(e))


router = APIRouter()

def format_thread_detail(thread):
    listing = thread.listing
    buyer_name = thread.buyer.full_name if hasattr(thread, 'buyer') and thread.buyer else "Buyer"
    seller_name = thread.seller.full_name if hasattr(thread, 'seller') and thread.seller else "Seller"
    
    formatted_messages = []
    for msg in thread.messages:
        is_seller = (msg.sender_id == thread.seller_id)
        sender_role = "farmer" if is_seller else "buyer"
        sender_name = seller_name if is_seller else buyer_name
        
        offer_data = None
        if msg.offer:
            offer_data = {
                "id": msg.offer.id,
                "thread_id": msg.offer.thread_id,
                "proposer_id": msg.offer.proposer_id,
                "proposer_name": sender_name,
                "offered_price_pkr": msg.offer.offered_price_pkr,
                "offered_quantity_maund": msg.offer.offered_quantity_maund,
                "status": msg.offer.status,
                "created_at": msg.offer.created_at
            }
            
        formatted_messages.append({
            "id": msg.id,
            "thread_id": msg.thread_id,
            "sender_id": msg.sender_id,
            "sender_name": sender_name,
            "sender_role": sender_role,
            "message_type": msg.message_type,
            "text_content": msg.text_content,
            "audio_url": msg.audio_url,
            "audio_duration_sec": msg.audio_duration_sec,
            "offer": offer_data,
            "created_at": msg.created_at,
            "by_agent": bool(msg.by_agent),
        })
        
    active_offer_obj = next((o for o in thread.offers if o.status == "pending"), None)
    active_offer_data = None
    if active_offer_obj:
        # We need proposer_name — look up in the already-loaded buyer/seller
        proposer_name = seller_name if active_offer_obj.proposer_id == thread.seller_id else buyer_name
        active_offer_data = {
            "id": active_offer_obj.id,
            "thread_id": active_offer_obj.thread_id,
            "proposer_id": active_offer_obj.proposer_id,
            "proposer_name": proposer_name,
            "offered_price_pkr": active_offer_obj.offered_price_pkr,
            "offered_quantity_maund": active_offer_obj.offered_quantity_maund,
            "status": active_offer_obj.status,
            "created_at": active_offer_obj.created_at
        }

    return {
        "id": thread.id,
        "listing_id": listing.id,
        "listing_crop_type": listing.crop_type,
        "listing_unit_price_pkr": listing.unit_price_pkr,
        "listing_quantity_available_maund": listing.quantity_available_maund,
        "listing_min_partition_size_maund": listing.min_partition_size_maund,
        "listing_image_url": listing.image_url,
        "buyer_id": thread.buyer_id,
        "buyer_name": buyer_name,
        "seller_id": thread.seller_id,
        "seller_name": seller_name,
        "status": thread.status,
        "deal_id": thread.deal.id if thread.deal else None,
        "messages": formatted_messages,
        "active_offer": active_offer_data,
        "created_at": thread.created_at
    }


@router.post("/listings/{listing_id}/start", response_model=ThreadDetailResponse)
async def start_negotiation(
    listing_id: uuid.UUID,
    response: Response,
    current_user: User = Depends(get_current_buyer),  # farmers can't buy; hybrid farmer+buyer accounts can
    db: AsyncSession = Depends(get_db)
):
    try:
        thread, is_new = await negotiation_service.get_or_create_thread(listing_id, current_user.id, db)
        
        if is_new:
            response.status_code = status.HTTP_201_CREATED
        else:
            response.status_code = status.HTTP_200_OK
        
        return format_thread_detail(thread)
    except ValueError as e:
        _raise_lookup_error(e)
        if str(e) == "Cannot negotiate on your own listing":
            raise HTTPException(status_code=403, detail=str(e))
        elif str(e) == "This listing is no longer accepting negotiations":
            raise HTTPException(status_code=409, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))

@router.get("/{thread_id}", response_model=ThreadDetailResponse)
async def get_thread(
    thread_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        thread = await negotiation_service.get_thread_by_id(thread_id, current_user.id, db)
        
        return format_thread_detail(thread)
    except ValueError as e:
        _raise_lookup_error(e)
        if str(e) == "Access denied":
            raise HTTPException(status_code=403, detail=str(e))
        raise HTTPException(status_code=404, detail=str(e))

@router.get("/mine/", response_model=List[ThreadSummaryResponse])
async def get_my_threads(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    user_roles = current_user.roles or []
    threads_seen = {}

    # Fetch as buyer
    if "buyer" in user_roles:
        buyer_threads = await negotiation_service.list_threads_for_user(current_user.id, "buyer", db)
        for t in buyer_threads:
            threads_seen[t.id] = (t, "buyer")

    # Fetch as farmer (may overlap for dual-role users — deduplicated via dict)
    if "farmer" in user_roles:
        farmer_threads = await negotiation_service.list_threads_for_user(current_user.id, "farmer", db)
        for t in farmer_threads:
            if t.id not in threads_seen:
                threads_seen[t.id] = (t, "farmer")

    summaries = []
    for t, role_hint in threads_seen.values():
        is_farmer = current_user.id == t.seller_id
        other_party = t.buyer if is_farmer else t.seller
        
        last_message_preview = None
        if t.messages:
            last_msg = t.messages[-1]
            if last_msg.message_type == "text":
                last_message_preview = last_msg.text_content[:60] if last_msg.text_content else ""
            elif last_msg.message_type == "voice":
                last_message_preview = "[Voice message]"
            elif last_msg.message_type == "offer":
                last_message_preview = "[Offer]"
            else:
                last_message_preview = f"[{last_msg.message_type}]"
                
        summaries.append({
            "id": t.id,
            "listing_id": t.listing_id,
            "listing_crop_type": t.listing.crop_type if t.listing else "Unknown",
            "listing_image_url": t.listing.image_url if t.listing else None,
            "other_party_id": other_party.id if other_party else uuid.UUID(int=0),
            "other_party_name": other_party.full_name if other_party else "Unknown",
            "other_party_role": "buyer" if is_farmer else "farmer",
            "status": t.status,
            "last_message_preview": last_message_preview,
            "last_message_at": t.messages[-1].created_at if t.messages else None,
            "unread_count": 0,
            "deal_id": t.deal.id if t.deal else None,
            "created_at": t.created_at
        })
    return summaries

@router.get("/listings/{listing_id}/all", response_model=List[ThreadSummaryResponse])
async def get_listing_threads(
    listing_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        threads = await negotiation_service.list_threads_for_listing(listing_id, current_user.id, db)
        summaries = []
        for t in threads:
            other_party = t.buyer
            
            last_message_preview = None
            if t.messages:
                last_msg = t.messages[-1]
                if last_msg.message_type == "text":
                    last_message_preview = last_msg.text_content[:60] if last_msg.text_content else ""
                elif last_msg.message_type == "voice":
                    last_message_preview = "[Voice message]"
                elif last_msg.message_type == "offer":
                    last_message_preview = "[Offer]"
                else:
                    last_message_preview = f"[{last_msg.message_type}]"
                    
            summaries.append({
                "id": t.id,
                "listing_id": t.listing_id,
                "listing_crop_type": t.listing.crop_type if t.listing else "Unknown",
                "listing_image_url": t.listing.image_url if t.listing else None,
                "other_party_id": other_party.id if other_party else uuid.uuid4(),
                "other_party_name": other_party.full_name if other_party else "Unknown",
                "other_party_role": "buyer",
                "status": t.status,
                "last_message_preview": last_message_preview,
                "last_message_at": t.messages[-1].created_at if t.messages else None,
                "unread_count": 0,
                "deal_id": t.deal.id if t.deal else None,
                "created_at": t.created_at
            })
        return summaries
    except ValueError as e:
        _raise_lookup_error(e)
        raise HTTPException(status_code=403, detail=str(e))

@router.post("/{thread_id}/messages/text", response_model=MessageResponse, status_code=201)
async def send_text_message(
    thread_id: uuid.UUID,
    request: SendTextMessageRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        msg = await negotiation_service.send_text_message(thread_id, current_user.id, request.text_content, db)
        
        # Populate extra fields
        sender_role = "farmer" if msg.sender_id == msg.thread.seller_id else "buyer"
        return {
            "id": msg.id,
            "thread_id": msg.thread_id,
            "sender_id": msg.sender_id,
            "sender_name": current_user.full_name,
            "sender_role": sender_role,
            "message_type": msg.message_type,
            "text_content": msg.text_content,
            "audio_url": msg.audio_url,
            "audio_duration_sec": msg.audio_duration_sec,
            "offer": msg.offer,
            "created_at": msg.created_at
        }
    except ValueError as e:
        _raise_lookup_error(e)
        raise HTTPException(status_code=409, detail=str(e))

@router.post("/{thread_id}/messages/voice", response_model=MessageResponse, status_code=201)
async def send_voice_message(
    thread_id: uuid.UUID,
    audio: UploadFile = File(...),
    audio_duration_sec: Optional[float] = Form(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        msg = await negotiation_service.send_voice_message(thread_id, current_user.id, audio, audio_duration_sec, db)
        
        sender_role = "farmer" if msg.sender_id == msg.thread.seller_id else "buyer"
        return {
            "id": msg.id,
            "thread_id": msg.thread_id,
            "sender_id": msg.sender_id,
            "sender_name": current_user.full_name,
            "sender_role": sender_role,
            "message_type": msg.message_type,
            "text_content": msg.text_content,
            "audio_url": msg.audio_url,
            "audio_duration_sec": msg.audio_duration_sec,
            "offer": msg.offer,
            "created_at": msg.created_at
        }
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    except ValueError as e:
        _raise_lookup_error(e)
        if "Invalid audio format" in str(e):
            raise HTTPException(status_code=422, detail=str(e))
        raise HTTPException(status_code=409, detail=str(e))

@router.post("/{thread_id}/offers", response_model=MessageResponse, status_code=201)
async def send_offer(
    thread_id: uuid.UUID,
    request: SendOfferRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        msg, offer = await negotiation_service.send_offer(thread_id, current_user.id, request, db)
        
        sender_role = "farmer" if msg.sender_id == msg.thread.seller_id else "buyer"
        
        offer_data = {
            "id": offer.id,
            "thread_id": offer.thread_id,
            "proposer_id": offer.proposer_id,
            "proposer_name": current_user.full_name,
            "offered_price_pkr": offer.offered_price_pkr,
            "offered_quantity_maund": offer.offered_quantity_maund,
            "status": offer.status,
            "created_at": offer.created_at
        }
        
        return {
            "id": msg.id,
            "thread_id": msg.thread_id,
            "sender_id": msg.sender_id,
            "sender_name": current_user.full_name,
            "sender_role": sender_role,
            "message_type": msg.message_type,
            "text_content": msg.text_content,
            "audio_url": msg.audio_url,
            "audio_duration_sec": msg.audio_duration_sec,
            "offer": offer_data,
            "created_at": msg.created_at
        }
    except ValueError as e:
        _raise_lookup_error(e)
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/offers/{offer_id}/accept", response_model=OfferResponse)
async def accept_offer(
    offer_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        offer = await negotiation_service.accept_offer(offer_id, current_user.id, db)
        return {
            "id": offer.id,
            "thread_id": offer.thread_id,
            "proposer_id": offer.proposer_id,
            "proposer_name": offer.proposer.full_name if hasattr(offer, 'proposer') and offer.proposer else "Unknown",
            "offered_price_pkr": offer.offered_price_pkr,
            "offered_quantity_maund": offer.offered_quantity_maund,
            "status": offer.status,
            "created_at": offer.created_at
        }
    except ValueError as e:
        _raise_lookup_error(e)
        if str(e) == "You cannot accept your own offer" or str(e) == "Access denied":
            raise HTTPException(status_code=403, detail=str(e))
        if str(e) == "This offer is no longer available" or "another buyer just bought" in str(e) \
                or "no longer for sale" in str(e):
            raise HTTPException(status_code=409, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/offers/{offer_id}/reject", response_model=OfferResponse)
async def reject_offer(
    offer_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        offer = await negotiation_service.reject_offer(offer_id, current_user.id, db)
        return {
            "id": offer.id,
            "thread_id": offer.thread_id,
            "proposer_id": offer.proposer_id,
            "proposer_name": offer.proposer.full_name if hasattr(offer, 'proposer') and offer.proposer else "Unknown",
            "offered_price_pkr": offer.offered_price_pkr,
            "offered_quantity_maund": offer.offered_quantity_maund,
            "status": offer.status,
            "created_at": offer.created_at
        }
    except ValueError as e:
        _raise_lookup_error(e)
        if str(e) == "You cannot reject your own offer" or str(e) == "Access denied":
            raise HTTPException(status_code=403, detail=str(e))
        if str(e) == "This offer is no longer available":
            raise HTTPException(status_code=409, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/{thread_id}/confirm-deal", response_model=DealConfirmedResponse, status_code=201)
async def confirm_deal(
    thread_id: uuid.UUID,
    request: ConfirmDealRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        deal = await negotiation_service.confirm_deal(thread_id, current_user.id, request, db)
        return deal
    except ValueError as e:
        _raise_lookup_error(e)
        if str(e) == "No accepted offer found. The other party must accept your offer first before you can confirm." or "Only the farmer can confirm a deal" in str(e):
            raise HTTPException(status_code=400, detail=str(e))
        if "Quantity is no longer available" in str(e):
            raise HTTPException(status_code=409, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/{thread_id}/close", response_model=ThreadDetailResponse)
async def close_thread(
    thread_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        thread = await negotiation_service.close_thread(thread_id, current_user.id, db)
        return format_thread_detail(thread)
    except ValueError as e:
        _raise_lookup_error(e)
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/agent/cron/expire", dependencies=[Depends(verify_cron)])
async def agent_expire_cron(db: AsyncSession = Depends(get_db)):
    """Module 12 daily sweep: close agent listings whose deadline passed (also done on the next buyer offer),
    warn farmers with < 24 h left and no deal, forward unanswered alerts to the second contact, and expire
    offers (any listing) nobody answered within 48 h (SDS FR5.4)."""
    return await zarai_agent.sweep(db)
