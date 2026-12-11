# FCM push (HTTP v1). Optional: with FIREBASE_SERVICE_ACCOUNT_JSON unset every call is a no-op,
# so in-app notifications keep working without Firebase. No Google SDK: the OAuth token is a
# service-account JWT signed with PyJWT and exchanged at Google's token endpoint.
import json
import logging
import time
from typing import Optional

import httpx
import jwt
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.user import User

log = logging.getLogger(__name__)

FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_token_cache: dict = {}  # {"token": str, "exp": float} per warm serverless instance


def _service_account() -> Optional[dict]:
    raw = get_settings().firebase_service_account_json
    if not raw:
        return None
    try:
        sa = json.loads(raw)
        return sa if {"project_id", "client_email", "private_key"} <= sa.keys() else None
    except ValueError:
        log.warning("FIREBASE_SERVICE_ACCOUNT_JSON is not valid JSON; push disabled")
        return None


def build_assertion(sa: dict, now: Optional[int] = None) -> str:
    now = int(now or time.time())
    claims = {"iss": sa["client_email"], "scope": FCM_SCOPE,
              "aud": sa.get("token_uri", "https://oauth2.googleapis.com/token"), "iat": now, "exp": now + 3600}
    return jwt.encode(claims, sa["private_key"], algorithm="RS256")


async def _access_token(client: httpx.AsyncClient, sa: dict) -> str:
    if _token_cache.get("exp", 0) > time.time() + 60:
        return _token_cache["token"]
    r = await client.post(sa.get("token_uri", "https://oauth2.googleapis.com/token"), data={
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": build_assertion(sa)})
    r.raise_for_status()
    body = r.json()
    _token_cache.update(token=body["access_token"], exp=time.time() + int(body.get("expires_in", 3600)))
    return _token_cache["token"]


def classify(status: int, body: dict) -> str:
    """'sent', 'invalid_token' (drop it from the user) or 'error' (transient / our fault, keep the token)."""
    if status == 200:
        return "sent"
    details = (body.get("error") or {}).get("details") or []
    codes = {d.get("errorCode") for d in details if isinstance(d, dict)}
    if status == 404 or "UNREGISTERED" in codes or (status == 400 and "INVALID_ARGUMENT" in codes):
        return "invalid_token"
    return "error"


async def send(client: httpx.AsyncClient, sa: dict, token: str, title: str, body: str, data: dict,
               android: Optional[dict] = None) -> str:
    msg = {"message": {"token": token, "notification": {"title": title, "body": body},
                       "data": {k: str(v) for k, v in (data or {}).items()}}}
    if android:  # e.g. {"priority": "high", "notification": {"tag": ..., "channel_id": ...}} (Module 3 crop alerts)
        msg["message"]["android"] = android
    r = await client.post(f"https://fcm.googleapis.com/v1/projects/{sa['project_id']}/messages:send",
                          headers={"Authorization": f"Bearer {await _access_token(client, sa)}"}, json=msg)
    try:
        payload = r.json()
    except ValueError:
        payload = {}
    return classify(r.status_code, payload)


async def flush(db: AsyncSession) -> None:
    """Send the pushes notify() queued on this session. Called by get_db after a successful commit."""
    pending = db.info.pop("pending_push", None)
    sa = _service_account()
    if not pending or not sa:
        return
    try:
        rows = await db.execute(select(User.id, User.fcm_token).where(
            User.id.in_({p[0] for p in pending}), User.fcm_token.isnot(None)))
        tokens = {uid: tok for uid, tok in rows}
        dead = set()
        async with httpx.AsyncClient(timeout=5) as client:
            for user_id, title, body, data in pending:
                tok = tokens.get(user_id)
                if tok and tok not in dead and await send(client, sa, tok, title, body, data) == "invalid_token":
                    dead.add(tok)
        if dead:
            await db.execute(update(User).where(User.fcm_token.in_(dead)).values(fcm_token=None))
            await db.commit()
    except Exception:  # a push failure must never fail the request whose event already committed
        log.warning("FCM push failed", exc_info=True)
