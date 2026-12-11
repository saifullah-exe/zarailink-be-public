from typing import Optional, List
import uuid
from datetime import date, datetime
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.auth import get_current_farmer
from app.models.user import User
from app.schemas.listing import (
    ListingCreateRequest, ListingResponse, ListingUpdateRequest, MandateCreateRequest, 
    MandateResponse
)
from app.schemas.negotiation import UpdateListingPartitionsRequest
from app.models.listing import Listing
from app.services import listing_service, listing_rules, zarai_agent, zarai_agent_text
from app.core.cron import verify_cron

router = APIRouter()

@router.post("", response_model=ListingResponse, status_code=status.HTTP_201_CREATED)
async def create_listing(
    crop_type: str = Form(...),
    variety: Optional[str] = Form(None),
    category: str = Form(...),
    quantity_maund: float = Form(...),
    min_partition_size_maund: float = Form(...),
    unit_price_pkr: float = Form(...),
    quality_grade: str = Form(...),
    description: Optional[str] = Form(None),
    expected_harvest_dt: Optional[date] = Form(None),
    pickup_location: Optional[str] = Form(None),
    payment_methods_accepted: Optional[List[str]] = Form(None),
    expires_at: Optional[datetime] = Form(None),
    agent_auto_negotiate: bool = Form(False),
    image: Optional[UploadFile] = File(None),
    current_farmer: User = Depends(get_current_farmer),
    db: AsyncSession = Depends(get_db)
):
    try:
        data = ListingCreateRequest(
            crop_type=crop_type,
            variety=variety,
            category=category,
            quantity_maund=quantity_maund,
            min_partition_size_maund=min_partition_size_maund,
            unit_price_pkr=unit_price_pkr,
            quality_grade=quality_grade,
            description=description,
            expected_harvest_dt=expected_harvest_dt,
            pickup_location=pickup_location,
            payment_methods_accepted=payment_methods_accepted,
            expires_at=expires_at
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
        
    if image:
        if image.content_type not in ["image/jpeg", "image/png", "image/webp"]:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Only JPEG, PNG, or WebP images accepted.")
        if image.size and image.size > 10 * 1024 * 1024:
            raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Image size exceeds 10MB.")

    try:
        listing = await listing_service.create_listing(current_farmer.id, data, agent_auto_negotiate, image, db)
        return ListingResponse.model_validate(listing)
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.get("/my", response_model=List[ListingResponse])
async def get_my_listings(
    status: Optional[str] = None,
    current_farmer: User = Depends(get_current_farmer),
    db: AsyncSession = Depends(get_db)
):
    listings = await listing_service.get_farmer_listings(current_farmer.id, status, db)
    return [ListingResponse.model_validate(l) for l in listings]

def _lookup_error(e: ValueError) -> HTTPException:
    msg = str(e)
    code = 404 if msg == "Not found" else 403 if msg == "Forbidden" else 409 if "deal in progress" in msg else 400
    return HTTPException(status_code=code, detail=msg)


@router.patch("/{listing_id}", response_model=ListingResponse)
async def edit_listing(listing_id: uuid.UUID, body: ListingUpdateRequest,
                       current_farmer: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    """Owner only; draft, active or paused listings. Send only the fields to change (JSON). A new
    `quantity_maund` is the new total: what deals already took stays taken."""
    try:
        return ListingResponse.model_validate(await listing_service.update_listing(listing_id, current_farmer.id, body, db))
    except ValueError as e:
        raise _lookup_error(e)


@router.post("/{listing_id}/pause", response_model=ListingResponse)
async def pause_listing(listing_id: uuid.UUID, current_farmer: User = Depends(get_current_farmer),
                        db: AsyncSession = Depends(get_db)):
    """active -> paused: hidden from buyers; chats and deals in progress carry on."""
    try:
        return ListingResponse.model_validate(await listing_service.set_paused(listing_id, current_farmer.id, True, db))
    except ValueError as e:
        raise _lookup_error(e)


@router.post("/{listing_id}/resume", response_model=ListingResponse)
async def resume_listing(listing_id: uuid.UUID, current_farmer: User = Depends(get_current_farmer),
                         db: AsyncSession = Depends(get_db)):
    """paused -> active."""
    try:
        return ListingResponse.model_validate(await listing_service.set_paused(listing_id, current_farmer.id, False, db))
    except ValueError as e:
        raise _lookup_error(e)


@router.delete("/{listing_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_listing(listing_id: uuid.UUID, current_farmer: User = Depends(get_current_farmer),
                         db: AsyncSession = Depends(get_db)):
    """Owner only. 409 while a deal on it is in progress. Pending offers are rejected."""
    try:
        await listing_service.delete_listing(listing_id, current_farmer.id, db)
    except ValueError as e:
        raise _lookup_error(e)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/cron/expire", dependencies=[Depends(verify_cron)])
async def expire_cron(db: AsyncSession = Depends(get_db)):
    """Daily: active / paused listings past their harvest date or expires_at become `expired`."""
    n = await listing_rules.expire_due(db)
    await listing_service._invalidate_browse_cache()
    return {"expired": n}


@router.patch("/{listing_id}/partition-size", response_model=ListingResponse)
async def update_partition_size(
    listing_id: uuid.UUID,
    body: UpdateListingPartitionsRequest,
    current_farmer: User = Depends(get_current_farmer),
    db: AsyncSession = Depends(get_db)
):
    try:
        listing = await listing_service.update_listing_partition_size(
            listing_id, current_farmer.id, body.min_partition_size_maund, db
        )
        return ListingResponse.model_validate(listing)
    except ValueError as e:
        if str(e) == "Not found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
        if str(e) == "Forbidden":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

@router.get("/{listing_id}/mandate-suggestion")
async def get_mandate_suggestion(listing_id: uuid.UUID, current_farmer: User = Depends(get_current_farmer),
                                 db: AsyncSession = Depends(get_db)):
    """Pre-fills the ZaraiAgent form: `suggested_reservation_price` (lowest) and `suggested_preferred_price`
    (target) from today's Punjab market price and the 7-day forecast (`basis` = market), or from the asking
    price when the crop has no fresh market data (`basis` = asking_price). Owner only."""
    try:
        return await listing_service.mandate_suggestion(listing_id, current_farmer.id, db)
    except ValueError as e:
        raise _lookup_error(e)


@router.post("/{listing_id}/mandate", response_model=MandateResponse, status_code=status.HTTP_201_CREATED)
async def configure_mandate(
    listing_id: uuid.UUID,
    body: MandateCreateRequest,
    current_farmer: User = Depends(get_current_farmer),
    db: AsyncSession = Depends(get_db)
):
    try:
        mandate = await listing_service.configure_mandate(listing_id, current_farmer.id, body, db)
        listing = await db.get(Listing, listing_id)
        out = MandateResponse.model_validate(mandate)
        out.confirmation_text = zarai_agent_text.mandate_confirmation(  # FR12.3: the app reads it aloud
            mandate, listing.crop_type, mandate.secondary_contact_phone,
            zarai_agent_text.lang_of(current_farmer))
        return out
    except ValueError as e:
        if str(e) == "Not found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
        elif str(e).startswith("Secondary contact"):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))
        elif str(e) == "Forbidden":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        else:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))

@router.post("/{listing_id}/activate", response_model=ListingResponse)
async def activate_listing(
    listing_id: uuid.UUID,
    current_farmer: User = Depends(get_current_farmer),
    db: AsyncSession = Depends(get_db)
):
    try:
        listing = await listing_service.activate_listing(listing_id, current_farmer.id, db)
        return ListingResponse.model_validate(listing)
    except ValueError as e:
        if str(e) in ["Not found", "Forbidden"]:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND if str(e)=="Not found" else status.HTTP_403_FORBIDDEN, detail=str(e))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

@router.get("/{listing_id}/agent-log")
async def get_agent_log(listing_id: uuid.UUID, lang: Optional[str] = Query(None, description="ur | en | pa | skr; default: your language"),
                        current_farmer: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    """Module 12 FR12.9: every offer, counter, acceptance and rejection on this listing, oldest first,
    with `actor` = buyer | farmer | agent and a readable `summary` in the farmer's language. Owner only."""
    try:
        return await zarai_agent.agent_log(db, listing_id, current_farmer.id,
                                           lang=lang or current_farmer.preferred_language)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
