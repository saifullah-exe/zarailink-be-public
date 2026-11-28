import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, ForeignKey, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

class NegotiationMessage(Base):
    __tablename__ = "negotiation_messages"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("negotiation_threads.id", ondelete="CASCADE"), nullable=False)
    sender_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    message_type: Mapped[str] = mapped_column(String(20), nullable=False)
    text_content: Mapped[Optional[str]] = mapped_column(Text)
    audio_url: Mapped[Optional[str]] = mapped_column(String(512))
    audio_duration_sec: Mapped[Optional[float]]
    offer_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("negotiation_offers.id", ondelete="SET NULL"))
    original_language: Mapped[Optional[str]] = mapped_column(String(10))
    # Module 12: written by ZaraiAgent on the farmer's behalf (sender_id is still the farmer)
    by_agent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=datetime.utcnow)

    # Relationships
    thread: Mapped["NegotiationThread"] = relationship(back_populates="messages")
    sender: Mapped["User"] = relationship()
    offer: Mapped[Optional["NegotiationOffer"]] = relationship()
