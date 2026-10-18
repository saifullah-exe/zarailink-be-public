import uuid
from datetime import datetime, date
from typing import Optional
from sqlalchemy import String, Float, Date, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from app.core.database import Base

class MarketForecast(Base):
    __tablename__ = "market_forecasts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    crop_type: Mapped[str] = mapped_column(String(100), nullable=False)
    region: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    forecast_date: Mapped[date] = mapped_column(Date, nullable=False)
    predicted_price_low: Mapped[float] = mapped_column(Float, nullable=False)
    predicted_price_high: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    recommendation: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    model_version: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    __table_args__ = (UniqueConstraint('crop_type', 'region', 'forecast_date', name='uq_forecasts_crop_region_date'),)
