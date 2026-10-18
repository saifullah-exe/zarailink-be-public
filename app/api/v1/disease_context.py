"""POST /api/v1/disease/context-text  (route handler only; logic in services/)."""
from fastapi import APIRouter, Depends

from app.core.auth import get_current_farmer
from app.core.redis import get_redis
from app.models.user import User
from app.schemas.disease_context import ContextTextRequest, ContextTextResponse
from app.services.disease_context_text import build_context_text

router = APIRouter()


@router.post("/context-text", response_model=ContextTextResponse)
async def disease_context_text(
    req: ContextTextRequest,
    current_farmer: User = Depends(get_current_farmer),
) -> ContextTextResponse:
    return await build_context_text(req, cache=get_redis())
