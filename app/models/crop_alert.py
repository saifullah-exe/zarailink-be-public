import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.core.database import Base


class CropAlert(Base):
    """Server-made Module 3 alert. `id` is deterministic and built exactly like the phone's (advisory_logic).
    PK is (farmer_id, id), not id alone: area-wide ids end in `_all`, so two farmers would collide."""
    __tablename__ = "crop_alerts"
    __table_args__ = (Index("ix_crop_alerts_farmer_created", "farmer_id", "created_at"),)

    farmer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    crop_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("crops.id", ondelete="CASCADE"), nullable=True)
    alert_type: Mapped[str] = mapped_column(String(20), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)  # red | amber | green
    title: Mapped[dict] = mapped_column(JSONB, nullable=False)  # {"en", "ur"}
    message: Mapped[dict] = mapped_column(JSONB, nullable=False)
    action: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    valid_until: Mapped[Optional[datetime]] = mapped_column(nullable=True)
    dismissed_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)
    pushed_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)


class NotificationLog(Base):
    """FR3.5: every alert dismissal, of server-made (source=server) or phone-made (source=app) alerts."""
    __tablename__ = "notification_log"
    __table_args__ = (Index("ix_notification_log_farmer_dismissed", "farmer_id", "dismissed_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    farmer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    alert_id: Mapped[str] = mapped_column(Text, nullable=False)
    crop_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)  # may be a not-yet-synced phone crop
    alert_type: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    severity: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    title: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    dismissed_at: Mapped[datetime] = mapped_column(nullable=False)
    source: Mapped[str] = mapped_column(String(10), server_default="app", nullable=False)
