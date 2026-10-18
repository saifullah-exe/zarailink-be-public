from typing import Optional
import uuid
from datetime import datetime, date
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from sqlalchemy import ForeignKey, String, Float, Boolean, Date, Text

from app.core.database import Base

class Deal(Base):
    __tablename__ = "deals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    listing_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("listings.id"))
    winning_bid_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("bids.id"), nullable=True)
    thread_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("negotiation_threads.id"), nullable=True)
    offer_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("negotiation_offers.id"), nullable=True)
    farmer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    buyer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    agreed_price: Mapped[float] = mapped_column(Float)
    agreed_quantity: Mapped[float] = mapped_column(Float)
    # status: 'confirmed' | 'ready_for_pickup' | 'picked_up' | 'completed' | 'cancelled'
    status: Mapped[str] = mapped_column(String(30), server_default='confirmed')
    farmer_contact_revealed: Mapped[bool] = mapped_column(Boolean, server_default='true')
    buyer_contact_revealed: Mapped[bool] = mapped_column(Boolean, server_default='true')
    pickup_address: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    preferred_pickup_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    payment_method: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    farmer_phone_for_coordination: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    special_instructions: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    confirmed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    listing: Mapped["Listing"] = relationship(back_populates="deals")
    thread: Mapped[Optional["NegotiationThread"]] = relationship(back_populates="deal")
