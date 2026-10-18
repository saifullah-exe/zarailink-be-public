from typing import Optional
import uuid
from fastapi import APIRouter, Depends, HTTPException, Query, status, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.auth import get_current_farmer
from app.models.user import User
from app.schemas.disease import DiseaseDetectionResponse, DiseaseHistoryResponse, DiseaseHistoryListItem
from app.services import disease_service

router = APIRouter()

@router.post("/detect", response_model=DiseaseDetectionResponse, status_code=status.HTTP_201_CREATED)
async def detect_disease(
    image: UploadFile = File(...),
    crop_type: str = Form(...),
    farm_plot_id: Optional[uuid.UUID] = Form(None),
    days_since_sowing: Optional[int] = Form(None),
    current_farmer: User = Depends(get_current_farmer),
    db: AsyncSession = Depends(get_db)
):
    if image.content_type not in ["image/jpeg", "image/png"]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Only JPEG and PNG images accepted.")
        
    if image.size and image.size > 10 * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Image size exceeds 10MB.")
        
    try:
        result = await disease_service.run_disease_detection(
            farmer_id=current_farmer.id,
            farm_plot_id=farm_plot_id,
            crop_type=crop_type,
            days_since_sowing=days_since_sowing,
            image_file=image,
            db=db
        )
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    
    return DiseaseDetectionResponse.model_validate(result)

@router.get("/history", response_model=DiseaseHistoryResponse)
async def get_history(
    crop_type: Optional[str] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1),
    current_farmer: User = Depends(get_current_farmer),
    db: AsyncSession = Depends(get_db)
):
    skip = (page - 1) * limit
    items, total = await disease_service.get_disease_history(current_farmer.id, crop_type, skip, limit, db)
    return {
        "items": [DiseaseHistoryListItem.model_validate(i) for i in items],
        "total": total
    }

@router.get("/{detection_id}", response_model=DiseaseDetectionResponse)
async def get_detection(
    detection_id: uuid.UUID,
    current_farmer: User = Depends(get_current_farmer),
    db: AsyncSession = Depends(get_db)
):
    from sqlalchemy.future import select
    from app.models.disease_detection import DiseaseDetection
    
    result = await db.execute(
        select(DiseaseDetection)
        .where(DiseaseDetection.id == detection_id)
        .where(DiseaseDetection.farmer_id == current_farmer.id)
    )
    detection = result.scalars().first()
    if not detection:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Detection not found")
        
    return DiseaseDetectionResponse.model_validate(detection)
