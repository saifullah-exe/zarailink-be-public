from typing import Optional
import uuid
from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from sqlalchemy import ForeignKey, String, Float, Integer, Text

from app.core.database import Base

class Bid(Base):
    __tablename__ = "bids"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    listing_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("listings.id", ondelete="CASCADE"))
    buyer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    round_number: Mapped[int] = mapped_column(Integer, server_default='1')
    buyer_offer_price: Mapped[float] = mapped_column(Float)
    agent_counter_price: Mapped[Optional[float]] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(30), server_default='pending')
    buyer_message: Mapped[Optional[str]] = mapped_column(Text)
    agent_message: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    listing: Mapped["Listing"] = relationship(back_populates="bids")
    buyer: Mapped["User"] = relationship(back_populates="bids")
