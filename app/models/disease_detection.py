from typing import Optional, List
import uuid
from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.sql import func
from sqlalchemy import ForeignKey, String, Float, Integer, Text

from app.core.database import Base

class DiseaseDetection(Base):
    __tablename__ = "disease_detections"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    farmer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    farm_plot_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("farm_plots.id", ondelete="SET NULL"))
    crop_type: Mapped[str] = mapped_column(String(100))
    days_since_sowing: Mapped[Optional[int]] = mapped_column(Integer)
    image_url: Mapped[Optional[str]] = mapped_column(String(512))
    inference_mode: Mapped[str] = mapped_column(String(20))
    disease_name: Mapped[Optional[str]] = mapped_column(String(255))
    disease_name_ur: Mapped[Optional[str]] = mapped_column(String(255))
    confidence_score: Mapped[Optional[float]] = mapped_column(Float)
    severity: Mapped[Optional[str]] = mapped_column(String(20))
    symptom_description: Mapped[Optional[str]] = mapped_column(Text)
    treatment_steps: Mapped[Optional[dict]] = mapped_column(JSONB)
    visual_only_score: Mapped[Optional[float]] = mapped_column(Float)
    full_modal_score: Mapped[Optional[float]] = mapped_column(Float)
    metadata_payload: Mapped[Optional[dict]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    farmer: Mapped["User"] = relationship(back_populates="disease_detections")
