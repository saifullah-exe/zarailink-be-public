import secrets
from typing import Optional

from fastapi import Header, HTTPException

from app.core.config import get_settings


def verify_cron(authorization: Optional[str] = Header(None)) -> None:
    """Vercel Cron sends `Authorization: Bearer $CRON_SECRET`."""
    secret = get_settings().cron_secret
    if not secret:
        raise HTTPException(503, "CRON_SECRET is not configured")
    if not secrets.compare_digest(authorization or "", f"Bearer {secret}"):
        raise HTTPException(401, "Invalid cron secret")
