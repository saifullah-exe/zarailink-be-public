from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.cron import verify_cron
from app.core.database import get_db
from app.models.user import User
from app.services import advisory_jobs, zarai_bot

router = APIRouter()


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="allow")  # phone's context packet etc. passes through untouched
    message: str = Field(min_length=1, max_length=2000)
    history: list[dict] = Field(default_factory=list, max_length=40)
    conversation_id: Optional[str] = None
    lang: Optional[str] = None
    input_mode: Optional[str] = None
    context: Optional[dict] = None


@router.post("/chat")
async def chat(request: Request, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """ZaraiDost proxy: forwards the phone's question + context to zarai_brain, returns its reply unchanged."""
    raw = await request.body()
    if len(raw) > zarai_bot.MAX_BODY_BYTES:
        raise HTTPException(413, "Request body too large")
    try:
        body = ChatIn.model_validate_json(raw)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False, include_input=False))
    return await zarai_bot.chat(db, user, body.model_dump(exclude_none=True))


@router.get("/cron/daily", dependencies=[Depends(verify_cron)])
async def cron_daily(db: AsyncSession = Depends(get_db)):
    """Vercel Cron (01:00 UTC): crop alerts for every farmer, pushes, 90-day chat purge."""
    return await advisory_jobs.run_daily(db)
