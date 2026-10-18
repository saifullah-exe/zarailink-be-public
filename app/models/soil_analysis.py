import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Float, ForeignKey, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.sql import func
from app.core.database import Base

class SoilAnalysis(Base):
    __tablename__ = "soil_analyses"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    farmer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    farm_plot_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("farm_plots.id", ondelete="SET NULL"), nullable=True)
    analysis_type: Mapped[str] = mapped_column(String(10), nullable=False)
    soil_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    sand_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    silt_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    clay_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    color_description: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    organic_matter_level: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    moisture_level: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    nitrogen: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    phosphorus: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    potassium: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ph: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    image_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    recommendations_json: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    confidence_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    farmer: Mapped["User"] = relationship(back_populates="soil_analyses")
    farm_plot: Mapped[Optional["FarmPlot"]] = relationship(back_populates="soil_analyses")
