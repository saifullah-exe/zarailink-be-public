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
    client_scan_id: Optional[str] = None
    scanned_at: Optional[datetime] = None
    crop_id: Optional[uuid.UUID] = None
    farm_plot_id: Optional[uuid.UUID] = None
    label_key: Optional[str] = None
    is_unsure: Optional[bool] = None

    model_config = ConfigDict(from_attributes=True)

class DiseaseHistoryListItem(BaseModel):
    id: uuid.UUID
    crop_type: str
    disease_name: Optional[str] = None
    confidence_score: Optional[float] = None
    severity: Optional[str] = None
    image_url: Optional[str] = None
    created_at: datetime
    client_scan_id: Optional[str] = None
    scanned_at: Optional[datetime] = None
    crop_id: Optional[uuid.UUID] = None
    farm_plot_id: Optional[uuid.UUID] = None
    label_key: Optional[str] = None
    is_unsure: Optional[bool] = None

    model_config = ConfigDict(from_attributes=True)

class DiseaseDetectionPatch(BaseModel):
    crop_id: uuid.UUID
    farm_plot_id: Optional[uuid.UUID] = None
    days_since_sowing: Optional[int] = None

class DiseaseHistoryResponse(BaseModel):
    items: List[DiseaseHistoryListItem]
    total: int
