import uuid
from datetime import datetime, date
from typing import Optional, List
from sqlalchemy import String, Float, ForeignKey, Date, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from app.core.database import Base

class Crop(Base):
    __tablename__ = "crops"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    farmer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    farm_plot_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("farm_plots.id", ondelete="SET NULL"), nullable=True)
    crop_type: Mapped[str] = mapped_column(String(100), nullable=False)
    variety: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    sowing_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    expected_harvest_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    actual_harvest_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    growth_stage: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    health_status: Mapped[str] = mapped_column(String(20), server_default="healthy", nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default="active", nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now(), nullable=False)

    farmer: Mapped["User"] = relationship()
    farm_plot: Mapped[Optional["FarmPlot"]] = relationship()
    crop_actions: Mapped[List["CropAction"]] = relationship(back_populates="crop", cascade="all, delete-orphan")
