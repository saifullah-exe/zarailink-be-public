import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.core.database import Base


class DealDispute(Base):
    """Module 9 FR9.4: a deal flagged as unfulfilled. One per deal (unique deal_id)."""
    __tablename__ = "deal_disputes"
    __table_args__ = (
        UniqueConstraint("deal_id", name="uq_deal_disputes_deal_id"),
        CheckConstraint("status IN ('open','upheld','dismissed')", name="ck_deal_disputes_status"),
        CheckConstraint("reason IN ('not_delivered','not_picked_up','not_paid','quality','other')", name="ck_deal_disputes_reason"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    deal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("deals.id", ondelete="CASCADE"),
                                               nullable=False)
    raised_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    against_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
                                                       nullable=False, index=True)
    # not_delivered | not_picked_up | not_paid | quality | other
    reason: Mapped[str] = mapped_column(String(30), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    previous_status: Mapped[str] = mapped_column(String(30), nullable=False)  # deal status restored if dismissed
    # open | upheld | dismissed
    status: Mapped[str] = mapped_column(String(20), server_default="open", nullable=False)
    resolution_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)
