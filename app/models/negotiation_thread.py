import uuid
from datetime import datetime
from typing import List, Optional

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

class NegotiationThread(Base):
    __tablename__ = "negotiation_threads"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    listing_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("listings.id", ondelete="CASCADE"), nullable=False)
    buyer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    seller_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (UniqueConstraint("listing_id", "buyer_id", name="uq_threads_listing_buyer"),)

    # Relationships
    listing: Mapped["Listing"] = relationship(back_populates="threads")
    buyer: Mapped["User"] = relationship(foreign_keys=[buyer_id])
    seller: Mapped["User"] = relationship(foreign_keys=[seller_id])
    messages: Mapped[List["NegotiationMessage"]] = relationship(
        back_populates="thread", cascade="all, delete-orphan", order_by="NegotiationMessage.created_at"
    )
    offers: Mapped[List["NegotiationOffer"]] = relationship(
        back_populates="thread", cascade="all, delete-orphan"
    )
    deal: Mapped[Optional["Deal"]] = relationship(back_populates="thread", uselist=False)
