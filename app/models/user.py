from typing import List, Optional
import uuid
from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, ARRAY, JSONB
from sqlalchemy.sql import func
from sqlalchemy import String, Boolean, Float, CheckConstraint, Text

from app.core.database import Base

class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    phone_number: Mapped[Optional[str]] = mapped_column(String(20), unique=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), unique=True)
    hashed_password: Mapped[Optional[str]] = mapped_column(String)
    full_name: Mapped[Optional[str]] = mapped_column(String(255))
    roles: Mapped[List[str]] = mapped_column(ARRAY(String(20)), nullable=False, server_default='{}')
    profile_photo_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    gender: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    business_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    business_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    crop_preferences: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    cnic_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default='false')
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default='true')
    fcm_token: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    bio: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # contributor bio (SDS 9.3), shown on the reels profile
    province: Mapped[Optional[str]] = mapped_column(String(100))
    district: Mapped[Optional[str]] = mapped_column(String(100))
    village: Mapped[Optional[str]] = mapped_column(String(100))
    preferred_language: Mapped[str] = mapped_column(String(20), server_default='ur')
    reliability_score: Mapped[float] = mapped_column(Float, server_default='5.0')
    is_verified: Mapped[bool] = mapped_column(Boolean, server_default='false')
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    listings: Mapped[List["Listing"]] = relationship(back_populates="farmer")
    disease_detections: Mapped[List["DiseaseDetection"]] = relationship(back_populates="farmer")
    farm_plots: Mapped[List["FarmPlot"]] = relationship(back_populates="farmer")
    bids: Mapped[List["Bid"]] = relationship(back_populates="buyer")
    soil_analyses: Mapped[List["SoilAnalysis"]] = relationship(back_populates="farmer")
