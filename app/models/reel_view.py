import uuid
from datetime import datetime
from sqlalchemy import Integer, SmallInteger, ForeignKey, CheckConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from app.core.database import Base

class ReelView(Base):
    """One row per (reel, viewer). Storage is bounded by viewers x reels, not by plays."""
    __tablename__ = "reel_views"

    reel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("reels.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    max_watch_pct: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    play_count: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
    first_viewed_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    last_viewed_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("max_watch_pct BETWEEN 0 AND 100", name="ck_reel_views_pct"),
        Index("idx_reel_views_user", "user_id"),
    )
