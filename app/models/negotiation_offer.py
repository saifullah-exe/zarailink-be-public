import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

class NegotiationOffer(Base):
    __tablename__ = "negotiation_offers"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("negotiation_threads.id", ondelete="CASCADE"), nullable=False)
    proposer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    offered_price_pkr: Mapped[float] = mapped_column(nullable=False)
    offered_quantity_maund: Mapped[float] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=datetime.utcnow)

    # Relationships
    thread: Mapped["NegotiationThread"] = relationship(back_populates="offers")
    proposer: Mapped["User"] = relationship()
