import uuid
from datetime import date, datetime
from typing import Optional
from sqlalchemy import Date, Index, String, Float, ForeignKey, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from app.core.database import Base

class CropAction(Base):
    __tablename__ = "crop_actions"
    __table_args__ = (Index("ix_crop_actions_crop_completed", "crop_id", "completed_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    crop_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("crops.id", ondelete="CASCADE"), nullable=False)
    farmer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    action_type: Mapped[str] = mapped_column(String(50), nullable=False)
    step_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # calendar step done: irr_1.. / nut_1..
    scheduled_for: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)  # legacy, unused
    completed_at: Mapped[datetime] = mapped_column(nullable=False)  # naive UTC
    disease: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    outcome: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    quantity: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    unit: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    crop: Mapped["Crop"] = relationship(back_populates="crop_actions")
