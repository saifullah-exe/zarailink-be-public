from datetime import date
from typing import Optional
import json
import uuid
from datetime import datetime
from fastapi import Response, APIRouter, Depends, HTTPException, Query, status, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.auth import get_current_farmer
from app.models.user import User
from app.schemas.disease import DiseaseDetectionPatch, DiseaseDetectionResponse, DiseaseHistoryResponse, DiseaseHistoryListItem
from app.services import disease_service

router = APIRouter()

@router.post("/detect", response_model=DiseaseDetectionResponse, status_code=status.HTTP_201_CREATED)
async def detect_disease(
    image: UploadFile = File(...),
    crop_type: str = Form(...),
    farm_plot_id: Optional[uuid.UUID] = Form(None),
    days_since_sowing: Optional[int] = Form(None),
    # the phone's own on-device result (api §19.3), required: the server has no disease model
    label_key: Optional[str] = Form(None, max_length=60),
    display_label: Optional[str] = Form(None, max_length=100),
    confidence: Optional[float] = Form(None, ge=0, le=1),
    top3: Optional[str] = Form(None, max_length=2000),
    inference_mode: Optional[str] = Form(None, max_length=20),
    is_unsure: Optional[bool] = Form(None),
    client_scan_id: Optional[str] = Form(None, max_length=64),
    scanned_at: Optional[datetime] = Form(None),
    crop_id: Optional[uuid.UUID] = Form(None),
    response: Response = None,
    current_farmer: User = Depends(get_current_farmer),
    db: AsyncSession = Depends(get_db)
):
    phone_result = _phone_result(label_key, display_label, confidence, top3, inference_mode, is_unsure)
    if image.content_type not in ["image/jpeg", "image/png"]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Only JPEG and PNG images accepted.")
        
    if image.size and image.size > 10 * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Image size exceeds 10MB.")
        
    try:
        result, created = await disease_service.run_disease_detection(
            farmer_id=current_farmer.id,
            farm_plot_id=farm_plot_id,
            crop_type=crop_type,
            days_since_sowing=days_since_sowing,
            image_file=image,
            db=db,
            phone_result=phone_result,
            client_scan_id=client_scan_id, scanned_at=scanned_at, crop_id=crop_id,
        )
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    
    if not created:
        response.status_code = status.HTTP_200_OK   # same client_scan_id again: the stored scan
    return DiseaseDetectionResponse.model_validate(result)

def _phone_result(label_key, display_label, confidence, top3, inference_mode, is_unsure) -> dict:
    if label_key is None and confidence is None and inference_mode is None:
        raise HTTPException(422, "Send the phone's result (label_key, confidence): the server has no disease model")
    if inference_mode not in (None, "on_device"):
        raise HTTPException(422, "inference_mode must be on_device")
    if not label_key or confidence is None:
        raise HTTPException(422, "label_key and confidence are both needed for an on-device result")
    top = None
    if top3:
        try:
            top = json.loads(top3)
        except ValueError:
            raise HTTPException(422, "top3 must be a JSON list")
        if isinstance(top, list):   # the app sends {label_key, p}; the contract says {label_key, confidence}
            top = [{"label_key": t.get("label_key"), "confidence": t.get("confidence", t.get("p"))}
                   if isinstance(t, dict) else t for t in top]
        if not (isinstance(top, list) and len(top) <= 5 and all(
                isinstance(t, dict) and isinstance(t.get("label_key"), str)
                and isinstance(t.get("confidence"), (int, float)) for t in top)):
            raise HTTPException(422, "top3 must be a list of {label_key, confidence} (or {label_key, p})")
    return {"label_key": label_key, "display_label": display_label, "confidence": confidence, "top3": top,
            "is_unsure": is_unsure}


@router.get("/history", response_model=DiseaseHistoryResponse)
async def get_history(
    crop_type: Optional[str] = None,
    disease_name: Optional[str] = Query(None, max_length=100, description="part of the disease name"),
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1),
    current_farmer: User = Depends(get_current_farmer),
    db: AsyncSession = Depends(get_db)
):
    skip = (page - 1) * limit
    items, total = await disease_service.get_disease_history(current_farmer.id, crop_type, skip, limit, db,
                                                             disease_name, date_from, date_to)
    return {
        "items": [DiseaseHistoryListItem.model_validate(i) for i in items],
        "total": total
    }

@router.patch("/{detection_id}", response_model=DiseaseDetectionResponse)
async def set_detection_field(
    detection_id: uuid.UUID,
    body: DiseaseDetectionPatch,
    current_farmer: User = Depends(get_current_farmer),
    db: AsyncSession = Depends(get_db)
):
    d = await disease_service.set_scan_field(db, current_farmer.id, detection_id, body.crop_id,
                                             body.farm_plot_id, body.days_since_sowing)
    return DiseaseDetectionResponse.model_validate(d)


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
