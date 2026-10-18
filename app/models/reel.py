import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, Text, text, CheckConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.sql import func
from app.core.database import Base

class Reel(Base):
    __tablename__ = "reels"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    contributor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    video_url: Mapped[str] = mapped_column(String(512), nullable=False)
    thumbnail_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    duration_sec: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), server_default="pending_review", nullable=False)
    crop_tags: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    topic_tags: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    view_count: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    like_count: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    save_count: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    share_count: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    comment_count: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    cloudinary_public_id: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True)
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)
    reviewed_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now(), nullable=False)

    # lazy="raise": an accidental lazy load fails loudly instead of MissingGreenlet
    contributor: Mapped["User"] = relationship(foreign_keys=[contributor_id], lazy="raise")

    __table_args__ = (
        CheckConstraint("status IN ('pending_review','active','rejected')", name="ck_reels_status"),
        Index("idx_reels_status_created", "status", text("created_at DESC"), text("id DESC")),
        Index("idx_reels_contributor_created", "contributor_id", text("created_at DESC"), text("id DESC")),
        Index("idx_reels_crop_tags", "crop_tags", postgresql_using="gin"),
        Index("idx_reels_topic_tags", "topic_tags", postgresql_using="gin"),
    )
