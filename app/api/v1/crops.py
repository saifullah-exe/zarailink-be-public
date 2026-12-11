# Module 3 crop sync (FR3.4). The phone is offline-first and makes every id; these are upserts.
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_farmer
from app.core.database import get_db
from app.models.user import User
from app.schemas.crop import CropIn, CropList, CropOut
from app.schemas.crop_action import CropActionIn, CropActionOut
from app.services import crop_service as svc, yield_service

router = APIRouter()


@router.get("", response_model=CropList)
async def list_crops(user: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    """Your crops that aren't deleted, newest first."""
    return CropList(data=await svc.list_crops(db, user))


@router.post("", response_model=CropOut, status_code=201,
             responses={200: {"description": "Updated"}, 409: {"description": "Id belongs to another user"},
                        410: {"description": "Crop was deleted"}})
async def upsert_crop(body: CropIn, response: Response, user: User = Depends(get_current_farmer),
                      db: AsyncSession = Depends(get_db)):
    """Insert or update by `id` (201 created, 200 updated)."""
    out, created = await svc.upsert_crop(db, user, body)
    if not created:
        response.status_code = 200
    return out


@router.delete("/{crop_id}", status_code=204, response_class=Response)
async def delete_crop(crop_id: uuid.UUID, user: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    """Soft delete; its open alerts are removed."""
    await svc.delete_crop(db, user, crop_id)


@router.post("/{crop_id}/actions", response_model=CropActionOut, status_code=201)
async def upsert_action(crop_id: uuid.UUID, body: CropActionIn, user: User = Depends(get_current_farmer),
                        db: AsyncSession = Depends(get_db)):
    """Insert or update a field action by `id`; also marks the crop as recently updated."""
    return await svc.upsert_action(db, user, crop_id, body)


@router.delete("/{crop_id}/actions/{action_id}", status_code=204, response_class=Response)
async def delete_action(crop_id: uuid.UUID, action_id: uuid.UUID, user: User = Depends(get_current_farmer),
                        db: AsyncSession = Depends(get_db)):
    """Undo an action. 204 also when it's already gone."""
    await svc.delete_action(db, user, crop_id, action_id)


@router.get("/{crop_id}/yield-estimate")
async def yield_estimate(crop_id: uuid.UUID, lang: Optional[str] = Query(None, max_length=5),
                         user: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    """Expected yield of this crop (per acre and for the field) from its calendar, logged steps, scans, soil report and
    season weather, with the factors behind it and what is still at stake. Rule-based; see yield-estimate.md."""
    return await yield_service.estimate_for_crop(db, user, crop_id, lang)
