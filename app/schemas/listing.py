from typing import Optional, List
import uuid
from datetime import datetime, date, timezone
from pydantic import BaseModel, ConfigDict, Field, field_validator

class ListingCreateRequest(BaseModel):
    crop_type: str = Field(..., max_length=100)
    variety: Optional[str] = None
    category: str
    quantity_maund: float = Field(..., gt=0)
    min_partition_size_maund: float = Field(..., gt=0)
    unit_price_pkr: float = Field(..., gt=0)
    quality_grade: str
    description: Optional[str] = None
    expected_harvest_dt: Optional[date] = None
    pickup_location: Optional[str] = None
    payment_methods_accepted: Optional[List[str]] = None
    expires_at: Optional[datetime] = None
    
    @field_validator('category')
    @classmethod
    def validate_category(cls, v):
        if v not in ['grains', 'fruits', 'vegetables', 'livestock']:
            raise ValueError("category must be one of: 'grains', 'fruits', 'vegetables', 'livestock'")
        return v
        
    @field_validator('quality_grade')
    @classmethod
    def validate_quality_grade(cls, v):
        if v not in ['Premium', 'Standard', 'Economy']:
            raise ValueError("quality_grade must be one of: 'Premium', 'Standard', 'Economy'")
        return v

class MandateCreateRequest(BaseModel):
    reservation_price: float = Field(..., gt=0)
    preferred_price: float = Field(..., gt=0)
    deadline: datetime
    split_order_allowed: bool = False
    min_buyer_score: float = Field(3.0, ge=0, le=5)  # reliability scores run 0-5; above 5 nobody could buy
    escalation_threshold: Optional[float] = Field(None, gt=0)
    auto_accept_enabled: bool = True
    secondary_contact_phone: Optional[str] = Field(None, max_length=20)  # a ZaraiLink user; gets unanswered alerts
    
    @field_validator('preferred_price')
    @classmethod
    def check_preferred_price(cls, v, info):
        if 'reservation_price' in info.data and v < info.data['reservation_price']:
            raise ValueError("Preferred price must be >= reservation price")
        return v
        
    @field_validator('deadline')
    @classmethod
    def check_deadline(cls, v):
        naive_utc = v.astimezone(timezone.utc).replace(tzinfo=None) if v.tzinfo else v  # "+05:00" from the app
        if naive_utc <= datetime.utcnow():
            raise ValueError("Deadline must be in the future")
        return naive_utc  # stored as naive UTC like every other timestamp

class ListingResponse(BaseModel):
    id: uuid.UUID
    farmer_id: uuid.UUID
    crop_type: str
    variety: Optional[str] = None
    category: str
    quantity_maund: float
    quantity_available_maund: float
    min_partition_size_maund: float
    unit_price_pkr: float
    quality_grade: str
    description: Optional[str] = None
    image_url: Optional[str] = None
    expected_harvest_dt: Optional[date] = None
    pickup_location: Optional[str] = None
    payment_methods_accepted: Optional[List[str]] = None
    expires_at: Optional[datetime] = None
    status: str
    agent_auto_negotiate: bool
    created_at: datetime
    
    model_config = ConfigDict(from_attributes=True)

class ListingWithAvailabilityResponse(ListingResponse):
    farmer_name: Optional[str] = None
    farmer_reliability_score: Optional[float] = None

class MandateResponse(BaseModel):
    id: uuid.UUID
    listing_id: uuid.UUID
    reservation_price: float
    preferred_price: float
    deadline: datetime
    split_order_allowed: bool
    min_buyer_score: float
    escalation_threshold: Optional[float] = None
    auto_accept_enabled: bool
    secondary_contact_phone: Optional[str] = None
    created_at: datetime
    confirmation_text: Optional[str] = None  # FR12.3: read aloud by the app, in the farmer's language
    
    model_config = ConfigDict(from_attributes=True)

class BidSummaryResponse(BaseModel):
    id: uuid.UUID
    buyer_id: uuid.UUID
    round_number: int
    buyer_offer_price: float
    agent_counter_price: Optional[float] = None
    status: str
    buyer_message: Optional[str] = None
    agent_message: Optional[str] = None
    created_at: datetime
    
    model_config = ConfigDict(from_attributes=True)

class FarmerBidListResponse(BaseModel):
    listing_id: uuid.UUID
    listing_crop_type: str
    bids: List[BidSummaryResponse]

class ListingBrowseItem(BaseModel):
    id: uuid.UUID
    crop_type: str
    variety: Optional[str] = None
    category: str
    quantity_maund: float
    unit_price_pkr: float
    quality_grade: str
    image_url: Optional[str] = None
    expected_harvest_dt: Optional[date] = None
    pickup_location: Optional[str] = None
    status: str
    created_at: datetime
    farmer_id: uuid.UUID
    farmer_name: Optional[str] = None
    
    model_config = ConfigDict(from_attributes=True)

class ListingBrowseResponse(BaseModel):
    items: List[ListingWithAvailabilityResponse]
    total: int
    page: int
    limit: int

class PlaceBidRequest(BaseModel):
    buyer_offer_price: float = Field(..., gt=0)
    buyer_message: Optional[str] = Field(None, max_length=500)

class PlaceBidResponse(BaseModel):
    bid: BidSummaryResponse
    zarai_agent_response: str

class DealTrackingResponse(BaseModel):
    id: uuid.UUID
    listing_id: uuid.UUID
    crop_type: str
    agreed_price: float
    agreed_quantity: float
    status: str
    confirmed_at: datetime
    farmer_contact: Optional[str] = None
    farmer_name: Optional[str] = None
    
    model_config = ConfigDict(from_attributes=True)

class BuyerOrdersResponse(BaseModel):
    confirmed_orders: List[DealTrackingResponse]  # every in-progress deal: confirmed, ready_for_pickup, picked_up, completed_by_*
    completed_orders: List[DealTrackingResponse]
    cancelled_orders: List[DealTrackingResponse] = []
