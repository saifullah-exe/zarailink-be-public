from datetime import date, datetime
from typing import List, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator

# ── Request schemas ──────────────────────────────────────────────────────

class SendTextMessageRequest(BaseModel):
    text_content: str = Field(..., min_length=1, max_length=2000)

class SendOfferRequest(BaseModel):
    offered_price_pkr: float = Field(..., gt=0)
    offered_quantity_maund: float = Field(..., gt=0)
    message_to_other_party: Optional[str] = None

class ConfirmDealRequest(BaseModel):
    pickup_address: str
    payment_method: str  # 'cash'|'bank_transfer'|'jazzcash'|'easypaisa'
    farmer_phone_for_coordination: str
    preferred_pickup_date: Optional[date] = None
    special_instructions: Optional[str] = Field(None, max_length=1000)

    @field_validator('payment_method')
    @classmethod
    def validate_payment_method(cls, v):
        allowed = ['cash', 'bank_transfer', 'jazzcash', 'easypaisa']
        if v not in allowed:
            raise ValueError(f"payment_method must be one of: {', '.join(allowed)}")
        return v

class UpdateListingPartitionsRequest(BaseModel):
    min_partition_size_maund: float = Field(..., gt=0)

# ── Response schemas ─────────────────────────────────────────────────────

class OfferResponse(BaseModel):
    id: UUID
    thread_id: UUID
    proposer_id: UUID
    proposer_name: str
    offered_price_pkr: float
    offered_quantity_maund: float
    status: str
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)

class MessageResponse(BaseModel):
    id: UUID
    thread_id: UUID
    sender_id: UUID
    sender_name: str
    sender_role: str
    message_type: str
    text_content: Optional[str]
    audio_url: Optional[str]
    audio_duration_sec: Optional[float]
    offer: Optional[OfferResponse]
    created_at: datetime
    by_agent: bool = False  # Module 12: ZaraiAgent wrote it for the farmer
    model_config = ConfigDict(from_attributes=True)

class ThreadSummaryResponse(BaseModel):
    id: UUID
    listing_id: UUID
    listing_crop_type: str
    listing_image_url: Optional[str]
    other_party_id: UUID
    other_party_name: str
    other_party_role: str
    status: str
    last_message_preview: Optional[str]
    last_message_at: Optional[datetime]
    unread_count: int
    deal_id: Optional[UUID] = None  # set once the thread has a deal (status deal_made)
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)

class ThreadDetailResponse(BaseModel):
    id: UUID
    listing_id: UUID
    listing_crop_type: str
    listing_unit_price_pkr: float
    listing_quantity_available_maund: float
    listing_min_partition_size_maund: float
    listing_image_url: Optional[str]
    buyer_id: UUID
    buyer_name: str
    seller_id: UUID
    seller_name: str
    status: str
    messages: List[MessageResponse]
    active_offer: Optional[OfferResponse]
    deal_id: Optional[UUID] = None  # set once the thread has a deal (status deal_made)
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)

class DealConfirmedResponse(BaseModel):
    id: UUID
    listing_id: UUID
    thread_id: UUID
    farmer_id: UUID
    buyer_id: UUID
    agreed_price: float
    agreed_quantity: float
    pickup_address: str
    payment_method: str
    farmer_phone_for_coordination: str
    preferred_pickup_date: Optional[date]
    special_instructions: Optional[str]
    status: str
    confirmed_at: datetime
    model_config = ConfigDict(from_attributes=True)
