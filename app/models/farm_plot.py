from typing import Optional, List
import uuid
from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy import text
from sqlalchemy.sql import func
from sqlalchemy import ForeignKey, String, Float

from app.core.database import Base

class FarmPlot(Base):
    __tablename__ = "farm_plots"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    farmer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    plot_name: Mapped[str] = mapped_column(String(255))
    area_acres: Mapped[Optional[float]] = mapped_column(Float)
    soil_type: Mapped[Optional[str]] = mapped_column(String(100))
    gps_lat: Mapped[Optional[float]] = mapped_column(Float)
    gps_lng: Mapped[Optional[float]] = mapped_column(Float)
    boundary_json: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    farmer: Mapped["User"] = relationship(back_populates="farm_plots")
    soil_analyses: Mapped[List["SoilAnalysis"]] = relationship(back_populates="farm_plot")
