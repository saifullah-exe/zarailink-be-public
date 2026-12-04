from typing import Optional, Tuple, List
import uuid
import asyncio
from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import func
from app.models.disease_detection import DiseaseDetection
from app.models.farm_plot import FarmPlot
from app.services import storage_service

# ═══════════════════════════════════════════════════════════════════
# ML MODEL INFERENCE PLACEHOLDER                                     
# Replace this function body when the actual model is deployed.      
# The function signature and return type MUST NOT change.            
# MOCKED — DO NOT SHIP TO PRODUCTION AS-IS                           
# ═══════════════════════════════════════════════════════════════════
def _run_inference(image_bytes: bytes, metadata: dict) -> dict:      
    """Mocked model inference. Returns a deterministic fake result."""
    return {                                                         
        "disease_name": "Leaf Rust",                                 
        "disease_name_ur": "پتے کا زنگ",                              
        "confidence_score": 0.87,                                    
        "severity": "Moderate",                                      
        "symptom_description": "Orange-brown pustules on leaf surface.",
        "treatment_steps": [                                         
            "Remove and burn infected leaves immediately.",          
            "Apply Propiconazole fungicide spray (TIlt 250 EC).",    
            "Ensure adequate spacing between rows for air circulation."
        ],                                                           
        "visual_only_score": 0.72,                                   
        "full_modal_score": 0.87,                                    
    }                                                                

async def run_disease_detection(
    farmer_id: uuid.UUID,
    farm_plot_id: Optional[uuid.UUID],
    crop_type: str,
    days_since_sowing: Optional[int],
    image_file: UploadFile,
    db: AsyncSession,
    phone_result: Optional[dict] = None,
) -> DiseaseDetection:
    # Check the plot before uploading: an unknown id used to 500 on the FK and orphan the Cloudinary image
    if farm_plot_id:
        plot = await db.get(FarmPlot, farm_plot_id)
        if not plot or plot.farmer_id != farmer_id:
            raise HTTPException(status_code=404, detail="Farm plot not found")

    image_bytes = await image_file.read()
    await image_file.seek(0)
    
    image_url = await storage_service.upload_image(image_file, folder="zarailink/disease_scans")
    
    metadata = {
        "crop_type": crop_type,
        "days_since_sowing": days_since_sowing,
        "farm_plot_id": str(farm_plot_id) if farm_plot_id else None,
    }
    
    if phone_result:
        # the phone's on-device model decided; store its result, not the placeholder (api §19.3)
        metadata.update({k: phone_result[k] for k in ("label_key", "top3", "is_unsure")})
        result = {"disease_name": phone_result["display_label"] or phone_result["label_key"].replace("_", " "),
                  "confidence_score": phone_result["confidence"], "visual_only_score": phone_result["confidence"]}
        inference_mode = "on_device"
    else:
        result = _run_inference(image_bytes, metadata)
        inference_mode = "server_multimodal"
    
    detection = DiseaseDetection(
        farmer_id=farmer_id,
        farm_plot_id=farm_plot_id,
        crop_type=crop_type,
        days_since_sowing=days_since_sowing,
        inference_mode=inference_mode,
        image_url=image_url,
        disease_name=result.get("disease_name"),
        disease_name_ur=result.get("disease_name_ur"),
        confidence_score=result.get("confidence_score"),
        severity=result.get("severity"),
        symptom_description=result.get("symptom_description"),
        treatment_steps=result.get("treatment_steps"),
        visual_only_score=result.get("visual_only_score"),
        full_modal_score=result.get("full_modal_score"),
        metadata_payload=metadata
    )
    
    db.add(detection)
    await db.commit()
    await db.refresh(detection)
    return detection

async def get_disease_history(
    farmer_id: uuid.UUID,
    crop_type: Optional[str],
    skip: int,
    limit: int,
    db: AsyncSession
) -> Tuple[List[DiseaseDetection], int]:
    
    stmt = select(DiseaseDetection).where(DiseaseDetection.farmer_id == farmer_id)
    if crop_type:
        stmt = stmt.where(DiseaseDetection.crop_type == crop_type)
        
    count_stmt = select(func.count(DiseaseDetection.id)).where(DiseaseDetection.farmer_id == farmer_id)
    if crop_type:
        count_stmt = count_stmt.where(DiseaseDetection.crop_type == crop_type)
        
    total_result = await db.execute(count_stmt)
    total = total_result.scalar() or 0
    
    stmt = stmt.order_by(DiseaseDetection.created_at.desc()).offset(skip).limit(limit)
    result = await db.execute(stmt)
    items = list(result.scalars().all())
    
    return items, total
