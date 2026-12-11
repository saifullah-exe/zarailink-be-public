import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Float, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from app.core.database import Base

class CommodityPrice(Base):
    """One market's daily price for one commodity (AMIS scrape). region = district, city = market."""
    __tablename__ = "commodity_prices"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    crop_type: Mapped[str] = mapped_column(String(100), nullable=False)
    variety: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    region: Mapped[str] = mapped_column(String(100), nullable=False)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    price_pkr: Mapped[float] = mapped_column(Float, nullable=False)
    price_min: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    price_max: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    unit: Mapped[str] = mapped_column(String(20), server_default="maund", nullable=False)
    source: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    # variety + city are always set by the AMIS ingest, so NULLs can't slip past this
    __table_args__ = (UniqueConstraint('crop_type', 'variety', 'city', 'recorded_at', name='uq_prices_crop_variety_city_day'),)
