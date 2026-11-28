# ZaraiDost chat proxy: auth/limits happen in the route; this enriches, forwards to zarai_brain, logs.
import logging
import time
from typing import Optional

import httpx
from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.core import redis as rds
from app.core.config import get_settings
from app.models.chat_message import ChatMessage
from app.models.chat_session import ChatSession
from app.models.crop_alert import CropAlert
from app.models.deal import Deal
from app.models.user import User

log = logging.getLogger(__name__)
MAX_BODY_BYTES = 64 * 1024
OPEN_DEAL_STATUSES = ("confirmed", "ready_for_pickup", "picked_up")


def unavailable() -> HTTPException:
    return HTTPException(503, "assistant_unavailable")


async def check_rate(user: User) -> None:
    for window, limit, tag in ((60, 20, "dost_min"), (86400, 200, "dost_day")):
        key = rds.RATE_LIMIT_KEY.format(action=tag, user_id=user.id)
        if not await rds.rate_limit(key, limit, window):
            try:
                retry = max(int(await rds.get_redis().ttl(key)), 1)  # remaining time of the window
            except Exception:
                retry = window
            raise HTTPException(429, "Too many questions, slow down", headers={"Retry-After": str(retry)})


def enrich(payload: dict, user: User) -> dict:
    """Profile fields come from the DB, not the phone (D9). Never add phone/CNIC/address/payment data."""
    ctx = dict(payload.get("context") or {})
    prof = {"name": user.full_name, "roles": list(user.roles or []), "province": user.province,
            "district": user.district}
    ctx["user"] = {**(ctx.get("user") or {}), **prof}
    ctx["server"] = {"profile": {"preferred_language": user.preferred_language, "district": user.district}}
    return {**payload, "context": ctx}


async def server_facts(db: AsyncSession, user: User) -> dict:
    """D9: the user's own active alerts and open deals. Best effort — never fails the chat."""
    lang = user.preferred_language or "ur"
    try:
        async with db.begin_nested():
            alerts = (await db.execute(
                select(CropAlert).where(CropAlert.farmer_id == user.id, CropAlert.dismissed_at.is_(None),
                                        or_(CropAlert.valid_until.is_(None), CropAlert.valid_until > func.now()))
                .order_by(CropAlert.created_at.desc()).limit(5))).scalars().all()
            deals = (await db.execute(
                select(Deal).where(or_(Deal.farmer_id == user.id, Deal.buyer_id == user.id),
                                   Deal.status.in_(OPEN_DEAL_STATUSES)).order_by(Deal.confirmed_at.desc()).limit(5))
            ).scalars().all()
        return {"active_alerts": [{"id": a.id, "crop_id": str(a.crop_id) if a.crop_id else None,
                                   "type": a.alert_type, "severity": a.severity,
                                   "title": (a.title or {}).get(lang) or (a.title or {}).get("en")} for a in alerts],
                "open_deals": [{"id": str(d.id), "status": d.status, "your_role": "farmer" if d.farmer_id == user.id else "buyer",
                                "agreed_price": d.agreed_price, "agreed_quantity": d.agreed_quantity} for d in deals]}
    except Exception:
        log.warning("server_facts failed", exc_info=True)
        return {}


async def call_brain(payload: dict, transport: Optional[httpx.AsyncBaseTransport] = None) -> dict:
    s = get_settings()
    if not s.zarai_brain_url:
        raise unavailable()
    # ngrok-skip-browser-warning: the free ngrok tier can answer HTML interstitials instead of the API
    headers = {"ngrok-skip-browser-warning": "1"}
    if s.zarai_brain_key:
        headers["X-Brain-Key"] = s.zarai_brain_key
    try:
        async with httpx.AsyncClient(timeout=getattr(s, "zarai_brain_timeout_s", 25.0), transport=transport) as c:
            r = await c.post(s.zarai_brain_url.rstrip("/") + "/api/v1/assistant/chat", json=payload, headers=headers)
    except httpx.HTTPError as e:
        log.warning("zarai_brain unreachable: %r", e)
        raise unavailable()
    if r.status_code >= 500 or r.status_code in (401, 403, 404):
        # 401/403 = our brain key is wrong, 404 = tunnel up but nothing behind it: the phone must not see these
        # as ITS auth failing (it would log the farmer out), so all of them are "assistant unavailable".
        log.warning("zarai_brain %s", r.status_code)
        raise unavailable()
    if r.status_code >= 400:
        raise HTTPException(r.status_code, r.text[:300])
    try:
        return r.json()
    except ValueError:
        raise unavailable()


async def log_exchange(db: AsyncSession, user: User, payload: dict, reply: dict, latency_ms: int) -> None:
    """Best effort (D8): reuse chat_sessions/chat_messages; never log the context packet."""
    cid = str(payload.get("conversation_id") or "")
    try:
        async with db.begin_nested():
            sess = None
            if cid:
                sess = (await db.execute(select(ChatSession).where(
                    ChatSession.farmer_id == user.id,
                    ChatSession.context_json["conversation_id"].astext == cid))).scalars().first()
            if not sess:
                sess = ChatSession(farmer_id=user.id, title=payload["message"][:80],
                                   context_json={"conversation_id": cid})
                db.add(sess)
                await db.flush()
            meta = {"lang": payload.get("lang"), "input_mode": payload.get("input_mode")}
            db.add(ChatMessage(session_id=sess.id, role="user", content=payload["message"], metadata_json=meta))
            db.add(ChatMessage(session_id=sess.id, role="assistant", content=str(reply.get("answer", "")),
                               metadata_json={"source": reply.get("source"), "flags": reply.get("flags"),
                                              "latency_ms": latency_ms}))
    except Exception:
        log.exception("chat log failed")


async def chat(db: AsyncSession, user: User, payload: dict) -> dict:
    await check_rate(user)
    t0 = time.monotonic()
    body = enrich(payload, user)
    body["context"]["server"].update(await server_facts(db, user))
    reply = await call_brain(body)
    await log_exchange(db, user, payload, reply, int((time.monotonic() - t0) * 1000))
    return reply
