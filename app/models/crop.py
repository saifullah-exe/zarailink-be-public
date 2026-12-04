import uuid
from datetime import datetime, date
from typing import Optional, List
from sqlalchemy import String, Float, ForeignKey, Date, Index, Numeric, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from app.core.database import Base

class Crop(Base):
    __tablename__ = "crops"
    __table_args__ = (
        Index("ix_crops_farmer_live", "farmer_id", postgresql_where=text("deleted_at IS NULL")),
        Index("ix_crops_status_sowing_live", "status", "sowing_date", postgresql_where=text("deleted_at IS NULL")),
        # one sown crop per plot (migration a8d2c6e4f1b9); crop_service answers 409 first, this stops races
        Index("uq_crops_one_active_per_plot", "farm_plot_id", unique=True,
              postgresql_where=text("status = 'active' AND deleted_at IS NULL AND farm_plot_id IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    farmer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    farm_plot_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("farm_plots.id", ondelete="SET NULL"), nullable=True)
    crop_type: Mapped[str] = mapped_column(String(100), nullable=False)
    variety: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    sowing_date: Mapped[date] = mapped_column(Date, nullable=False)  # day 0: sowing or transplanting
    expected_harvest_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    actual_harvest_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    growth_stage: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    health_status: Mapped[str] = mapped_column(String(20), server_default="healthy", nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default="active", nullable=False)
    area_acres: Mapped[Optional[float]] = mapped_column(Numeric(8, 2, asdecimal=False), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)  # soft delete: a stale phone can't resurrect it
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now(), nullable=False)

    farmer: Mapped["User"] = relationship()
    farm_plot: Mapped[Optional["FarmPlot"]] = relationship()
    crop_actions: Mapped[List["CropAction"]] = relationship(back_populates="crop", cascade="all, delete-orphan")
