from typing import Optional, List
import uuid
from datetime import datetime
from pydantic import BaseModel, ConfigDict

class DiseaseDetectionResponse(BaseModel):
    id: uuid.UUID
    farmer_id: uuid.UUID
    crop_type: str
    inference_mode: str
    disease_name: Optional[str] = None
    disease_name_ur: Optional[str] = None
    confidence_score: Optional[float] = None
    severity: Optional[str] = None
    symptom_description: Optional[str] = None
    treatment_steps: Optional[List[str]] = None
    image_url: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

class DiseaseHistoryListItem(BaseModel):
    id: uuid.UUID
    crop_type: str
    disease_name: Optional[str] = None
    confidence_score: Optional[float] = None
    severity: Optional[str] = None
    image_url: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

class DiseaseHistoryResponse(BaseModel):
    items: List[DiseaseHistoryListItem]
    total: int
