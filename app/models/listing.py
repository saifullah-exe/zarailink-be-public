from typing import List, Optional
import uuid
from datetime import datetime, date
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.sql import func
from sqlalchemy import ForeignKey, String, Float, Boolean, Date, Text, DateTime

from app.core.database import Base

class Listing(Base):
    __tablename__ = "listings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    farmer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    crop_type: Mapped[str] = mapped_column(String(100))
    variety: Mapped[Optional[str]] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(50))
    quantity_maund: Mapped[float] = mapped_column(Float)
    quantity_available_maund: Mapped[float] = mapped_column(Float, server_default='0')
    min_partition_size_maund: Mapped[float] = mapped_column(Float, server_default='0')
    unit_price_pkr: Mapped[float] = mapped_column(Float)
    quality_grade: Mapped[str] = mapped_column(String(20))
    description: Mapped[Optional[str]] = mapped_column(Text)
    image_url: Mapped[Optional[str]] = mapped_column(String(512))
    expected_harvest_dt: Mapped[Optional[date]] = mapped_column(Date)
    pickup_location: Mapped[Optional[str]] = mapped_column(String(255))
    payment_methods_accepted: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), server_default='draft')
    agent_auto_negotiate: Mapped[bool] = mapped_column(Boolean, server_default='false')
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    farmer: Mapped["User"] = relationship(back_populates="listings")
    bids: Mapped[List["Bid"]] = relationship(back_populates="listing", cascade="all, delete-orphan")
    mandate: Mapped[Optional["ZaraiAgentMandate"]] = relationship(back_populates="listing", uselist=False, cascade="all, delete-orphan")
    deals: Mapped[List["Deal"]] = relationship(back_populates="listing")
    threads: Mapped[List["NegotiationThread"]] = relationship(back_populates="listing", cascade="all, delete-orphan")
