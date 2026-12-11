import uuid
from datetime import datetime, date
from typing import Optional
from sqlalchemy import String, Float, Date, DateTime, ForeignKey, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from app.core.database import Base


class SavedSearch(Base):
    """A buyer's saved listing search: a push when a new listing that matches goes live."""
    __tablename__ = "saved_searches"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    crop_type: Mapped[str] = mapped_column(String(100))
    district: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    max_price_pkr: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    min_quantity_maund: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class PriceAlert(Base):
    """'Tell me when <crop> in <district / Punjab> goes above / below Rs X a maund'. One-shot: triggered_on is set
    when it fires and the alert stops."""
    __tablename__ = "price_alerts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    crop_type: Mapped[str] = mapped_column(String(100))
    district: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    direction: Mapped[str] = mapped_column(String(10))
    target_price_pkr: Mapped[float] = mapped_column(Float)
    triggered_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    triggered_price_pkr: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
