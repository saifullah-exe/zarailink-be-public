import uuid
from datetime import date, datetime
from typing import Optional
from sqlalchemy import Date, Float, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.sql import func
from app.core.database import Base

class SoilAnalysis(Base):
    __tablename__ = "soil_analyses"
    __table_args__ = (
        Index("ix_soil_analyses_farmer_created", "farmer_id", "created_at"),
        Index("ix_soil_analyses_plot", "farm_plot_id"),
    )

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
    # Module 2 lab-report analyses (migration a8d2c6e4f1b9); analysis_type is 'lab' for these
    input_type: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # 'scan' | 'manual'
    crop_type: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    variety: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    sample_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    lab_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    values_json: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)  # LabValues as entered
    result_json: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)  # engine Output (keyed texts, no rendered language)

    farmer: Mapped["User"] = relationship(back_populates="soil_analyses")
    farm_plot: Mapped[Optional["FarmPlot"]] = relationship(back_populates="soil_analyses")
