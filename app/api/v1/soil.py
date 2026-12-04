"""Module 2 soil analysis (.dev/api/15-soil-and-plots.md §19.2). Logic lives in app/services/soil_service.py."""
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_farmer
from app.core.database import get_db
from app.models.user import User
from app.schemas.soil import AdviceIn, AnalysisIn, ParseIn
from app.services import soil_service

router = APIRouter()
MAX_PARSE_BYTES = 64 * 1024
Lat = Query(None, ge=-90, le=90)
Lon = Query(None, ge=-180, le=180)
Lang = Query(None, max_length=5)


@router.get("/area-estimate")
async def area_estimate(plot_id: Optional[uuid.UUID] = None, lat: Optional[float] = Lat, lon: Optional[float] = Lon,
                        lang: Optional[str] = Lang, user: User = Depends(get_current_farmer),
                        db: AsyncSession = Depends(get_db)):
    """FR2.8: what is known about the soil around the plot (Punjab). Not a test of the field."""
    return await soil_service.area_estimate(db, user, plot_id, lat, lon, lang)


@router.post("/report/parse")
async def parse_report(request: Request, user: User = Depends(get_current_farmer)):
    """FR2.1-2.2: ML Kit lines from the phone -> report fields. The image never reaches the server."""
    raw = await request.body()
    if len(raw) > MAX_PARSE_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Request body too large")
    try:
        body = ParseIn.model_validate_json(raw)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False, include_input=False))
    return soil_service.parse_report(body, user)


@router.post("/advice")
async def advice(body: AdviceIn, user: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    """Preview: status per value + fertiliser plan. Nothing is saved."""
    return await soil_service.advice(db, user, body)


@router.post("/analyses", status_code=status.HTTP_201_CREATED)
async def create_analysis(body: AnalysisIn, user: User = Depends(get_current_farmer),
                          db: AsyncSession = Depends(get_db)):
    return await soil_service.save(db, user, body)


@router.get("/analyses")
async def list_analyses(plot_id: Optional[uuid.UUID] = None, page: int = Query(1, ge=1),
                        limit: int = Query(20, ge=1, le=50), lang: Optional[str] = Lang,
                        user: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    return await soil_service.list_analyses(db, user, plot_id, page, limit, lang)


@router.get("/analyses/{analysis_id}")
async def get_analysis(analysis_id: uuid.UUID, lang: Optional[str] = Lang, user: User = Depends(get_current_farmer),
                       db: AsyncSession = Depends(get_db)):
    return await soil_service.get_analysis(db, user, analysis_id, lang)


@router.delete("/analyses/{analysis_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_analysis(analysis_id: uuid.UUID, user: User = Depends(get_current_farmer),
                          db: AsyncSession = Depends(get_db)):
    await soil_service.delete_analysis(db, user, analysis_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/labs")
async def labs(plot_id: Optional[uuid.UUID] = None, lat: Optional[float] = Lat, lon: Optional[float] = Lon,
               limit: int = Query(5, ge=1, le=20), user: User = Depends(get_current_farmer),
               db: AsyncSession = Depends(get_db)):
    """Nearest government soil labs (Agriculture Dept, Punjab), office numbers only."""
    return await soil_service.labs(db, user, plot_id, lat, lon, limit)
