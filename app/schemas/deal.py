from datetime import date, datetime
from typing import Optional, List
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field

class DealResponse(BaseModel):
    id: UUID
    listing_id: UUID
    thread_id: Optional[UUID] = None
    offer_id: Optional[UUID] = None
    farmer_id: UUID
    buyer_id: UUID
    agreed_price: float
    agreed_quantity: float
    status: str
    pickup_address: Optional[str] = None
    preferred_pickup_date: Optional[date] = None
    payment_method: Optional[str] = None
    farmer_phone_for_coordination: Optional[str] = None
    special_instructions: Optional[str] = None
    confirmed_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class DealStatusUpdateRequest(BaseModel):
    status: str = Field(..., description="The new status of the deal. Allowed values: 'ready_for_pickup', 'picked_up', 'completed', 'cancelled'")

class FeedbackCreateRequest(BaseModel):
    target_user_id: UUID
    rating: int = Field(..., ge=1, le=5)
    comment: Optional[str] = Field(None, max_length=1000)

class FeedbackResponse(BaseModel):
    id: UUID
    reviewer_id: UUID
    target_user_id: UUID
    deal_id: Optional[UUID] = None
    rating: int
    comment: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
