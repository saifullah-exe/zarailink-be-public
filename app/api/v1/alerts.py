# Module 3 server-made crop alerts (FR3.5) and the dismissal log.
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_farmer
from app.core.database import get_db
from app.models.user import User
from app.schemas.crop import AlertList, AlertLogIn
from app.services import crop_service as svc

router = APIRouter()


@router.get("", response_model=AlertList)
async def list_alerts(active: bool = True, crop_id: Optional[uuid.UUID] = None,
                      user: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    """Your alerts, red first then newest. `active=true`: not dismissed and not expired."""
    return AlertList(data=await svc.list_alerts(db, user, active, crop_id))


@router.post("/log", status_code=204, response_class=Response)
async def log_dismissal(body: AlertLogIn, user: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    """Log the dismissal of an alert the phone made; a server alert with the same id is dismissed too."""
    await svc.log_dismissal(db, user, body)


@router.post("/{alert_id}/dismiss", status_code=204, response_class=Response)
async def dismiss(alert_id: str, user: User = Depends(get_current_farmer), db: AsyncSession = Depends(get_db)):
    """Dismiss a server alert (idempotent) and log it."""
    await svc.dismiss_alert(db, user, alert_id)
