from typing import Optional
import uuid
from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from sqlalchemy import ForeignKey, Float, Boolean, String

from app.core.database import Base

class ZaraiAgentMandate(Base):
    __tablename__ = "zarai_agent_mandates"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    listing_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("listings.id", ondelete="CASCADE"), unique=True)
    farmer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    reservation_price: Mapped[float] = mapped_column(Float)
    preferred_price: Mapped[float] = mapped_column(Float)
    deadline: Mapped[datetime] = mapped_column(server_default=func.now())
    split_order_allowed: Mapped[bool] = mapped_column(Boolean, server_default='false')
    min_buyer_score: Mapped[float] = mapped_column(Float, server_default='3.0')
    escalation_threshold: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    auto_accept_enabled: Mapped[bool] = mapped_column(Boolean, server_default='true')
    secondary_contact_phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)  # FR12.4
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    listing: Mapped["Listing"] = relationship(back_populates="mandate")
