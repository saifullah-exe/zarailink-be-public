from typing import Optional, Tuple, List
import uuid
import asyncio
from datetime import date, datetime, time, timedelta
from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import func, or_, update
from app.models.disease_detection import DiseaseDetection
from app.models.crop import Crop
from app.models.crop_alert import CropAlert
from app.models.farm_plot import FarmPlot
from app.schemas.crop import naive_utc
from app.services import advisory_logic as L
from app.services import storage_service

PKT = timedelta(hours=5)  # history dates are Pakistan days; created_at is UTC

async def run_disease_detection(
    farmer_id: uuid.UUID,
    farm_plot_id: Optional[uuid.UUID],
    crop_type: str,
    days_since_sowing: Optional[int],
    image_file: UploadFile,
    db: AsyncSession,
    phone_result: dict,
    client_scan_id: Optional[str] = None,
    scanned_at: Optional[datetime] = None,
    crop_id: Optional[uuid.UUID] = None,
) -> Tuple[DiseaseDetection, bool]:
    """Stores the phone's own on-device result (api §19.3). The server has no disease model (decision
    2026-12-04), so a scan without one is refused at the route; there is no placeholder result any more."""
    # Idempotent retry (app doc 08): the same farmer + client_scan_id returns the stored scan, no second row
    if client_scan_id:
        old = (await db.execute(select(DiseaseDetection).where(
            DiseaseDetection.farmer_id == farmer_id, DiseaseDetection.client_scan_id == client_scan_id))).scalars().first()
        if old:
            return old, False
    scanned = naive_utc(scanned_at) if scanned_at else None
    if scanned:
        now = datetime.utcnow()
        if scanned > now + timedelta(minutes=10) or scanned < now - timedelta(days=30):
            raise HTTPException(422, "scanned_at must be within the last 30 days and not in the future")
    if crop_id:
        crop = await db.get(Crop, crop_id)
        if not crop or crop.farmer_id != farmer_id or crop.deleted_at is not None:
            raise HTTPException(404, "Crop not found")
        if (crop.crop_type or "").strip().lower() != crop_type.strip().lower():
            raise HTTPException(422, "The crop's type does not match the scan's crop_type")
        farm_plot_id = farm_plot_id or crop.farm_plot_id
    # Check the plot before uploading: an unknown id used to 500 on the FK and orphan the Cloudinary image
    if farm_plot_id:
        plot = await db.get(FarmPlot, farm_plot_id)
        if not plot or plot.farmer_id != farmer_id:
            raise HTTPException(status_code=404, detail="Farm plot not found")

    image_url = await storage_service.upload_image(image_file, folder="zarailink/disease_scans")
    
    metadata = {
        "crop_type": crop_type,
        "days_since_sowing": days_since_sowing,
        "farm_plot_id": str(farm_plot_id) if farm_plot_id else None,
    }
    
    metadata.update({k: phone_result[k] for k in ("label_key", "top3", "is_unsure")})
    result = {"disease_name": phone_result["display_label"] or phone_result["label_key"].replace("_", " "),
              "confidence_score": phone_result["confidence"], "visual_only_score": phone_result["confidence"]}
    inference_mode = "on_device"
    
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
        metadata_payload=metadata,
        client_scan_id=client_scan_id, scanned_at=scanned, crop_id=crop_id,
        label_key=phone_result["label_key"], is_unsure=phone_result.get("is_unsure"),
    )
    
    db.add(detection)
    await db.commit()
    await db.refresh(detection)
    return detection, True


async def set_scan_field(db: AsyncSession, farmer_id: uuid.UUID, detection_id: uuid.UUID, crop_id: uuid.UUID,
                         farm_plot_id: Optional[uuid.UUID], days_since_sowing: Optional[int]) -> DiseaseDetection:
    """PATCH: the farmer says which field the leaf came from. The scan's treatment course (id <problem slug>_<scan
    day>) stops being reminded on the farmer's other crops of that type; the next job run builds it on this crop."""
    d = await db.get(DiseaseDetection, detection_id)
    if not d or d.farmer_id != farmer_id:
        raise HTTPException(404, "Detection not found")
    crop = await db.get(Crop, crop_id)
    if not crop or crop.farmer_id != farmer_id or crop.deleted_at is not None:
        raise HTTPException(404, "Crop not found")
    if (crop.crop_type or "").strip().lower() != (d.crop_type or "").strip().lower():
        raise HTTPException(422, "The crop's type does not match the scan's crop_type")
    plot = farm_plot_id or crop.farm_plot_id
    if farm_plot_id:
        p = await db.get(FarmPlot, farm_plot_id)
        if not p or p.farmer_id != farmer_id:
            raise HTTPException(404, "Farm plot not found")
    d.crop_id, d.farm_plot_id = crop.id, plot
    if days_since_sowing is not None:
        d.days_since_sowing = days_since_sowing
    others = (await db.execute(select(Crop.id).where(
        Crop.farmer_id == farmer_id, Crop.id != crop.id, Crop.deleted_at.is_(None),
        func.lower(Crop.crop_type) == crop.crop_type.lower()))).scalars().all()
    if others and d.label_key:
        cid = f"{L._slug(d.label_key)}_{L.ymd(((d.scanned_at or d.created_at) + PKT).date())}"
        await db.execute(update(CropAlert).where(
            CropAlert.farmer_id == farmer_id, CropAlert.crop_id.in_(others), CropAlert.dismissed_at.is_(None),
            CropAlert.id.contains(f"_{cid}", autoescape=True),
            or_(CropAlert.valid_until.is_(None), CropAlert.valid_until > func.now()))
            .values(valid_until=func.now()))
    await db.commit()
    await db.refresh(d)
    return d

async def get_disease_history(
    farmer_id: uuid.UUID,
    crop_type: Optional[str],
    skip: int,
    limit: int,
    db: AsyncSession,
    disease_name: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
) -> Tuple[List[DiseaseDetection], int]:
    D = DiseaseDetection
    where = [D.farmer_id == farmer_id]  # SDS FR4.8: filter by crop, disease and date range (PKT days)
    if crop_type:
        where.append(D.crop_type == crop_type)
    if disease_name:
        where.append(D.disease_name.ilike(f"%{disease_name.strip()}%"))
    if date_from:
        where.append(D.created_at >= datetime.combine(date_from, time()) - PKT)
    if date_to:
        where.append(D.created_at < datetime.combine(date_to + timedelta(days=1), time()) - PKT)
    stmt = select(D).where(*where)
    count_stmt = select(func.count(D.id)).where(*where)

    total_result = await db.execute(count_stmt)
    total = total_result.scalar() or 0
    
    stmt = stmt.order_by(DiseaseDetection.created_at.desc()).offset(skip).limit(limit)
    result = await db.execute(stmt)
    items = list(result.scalars().all())
    
    return items, total
