# ZaraiDost chat: auth/limits happen in the route; this enriches, asks zarai_brain (in-process with Gemini, or the
# self-hosted one behind ZARAI_BRAIN_URL), logs.
import asyncio
import logging
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Optional

import httpx
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.core import redis as rds
from app.core.config import get_settings
from app.models.chat_message import ChatMessage
from app.models.chat_session import ChatSession
from app.models.crop import Crop
from app.models.crop_action import CropAction
from app.models.crop_alert import CropAlert
from app.models.deal import Deal
from app.models.disease_detection import DiseaseDetection
from app.models.farm_plot import FarmPlot
from app.models.user import User
from app.schemas.soil import Output
from app.services.soil_service import latest_for_plot, overall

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


def _day(d) -> Optional[str]:
    return d.date().isoformat() if hasattr(d, "date") and callable(d.date) else (d.isoformat() if d else None)


def _soil_summary(row) -> dict:
    """Latest lab analysis of the plot: date, overall level, key values, the crop plan line (English)."""
    out = Output.model_validate(row.result_json)
    res = {r.name: r for r in out.results}
    plan = next((a for a in out.advice if a.layer == "crop"), None)
    # "2 bags DAP" (number before unit) so the brain's dose guard finds the amount in its grounding
    per_acre = [f"{p.bags_per_acre:g} bag{'s' if p.bags_per_acre != 1 else ''} {p.name}" if p.bags_per_acre
                else f"{p.kg_per_acre:g} kg {p.name}" for a in out.advice for p in a.products
                if p.bags_per_acre or p.kg_per_acre]
    return {"tested_on": _day(row.sample_date) or _day(row.created_at), "overall": overall(out.results),
            "values": {n: {"value": res[n].value, "status": res[n].status}
                       for n in ("ph", "ece", "om_pct", "p_mgkg", "k_mgkg", "zn_mgkg", "b_mgkg") if n in res},
            "fertiliser_per_acre": list(dict.fromkeys(per_acre)),
            "timing": plan.products[0].timing if plan and plan.products else None,
            "fertiliser_plan": plan.text_en[:300] if plan else None}


async def crop_memory(db: AsyncSession, user: User, focus) -> dict:
    """What the server knows about the crop the chat is about (api §19.3), ~500-1,500 tokens: its record, field
    actions, missed reminders, alerts, leaf scans, earlier crops on the same plot, and the plot's latest soil test.
    Best effort — never fails the chat."""
    try:
        cid = uuid.UUID(str(focus))
    except (ValueError, TypeError):
        return {}
    lang = user.preferred_language or "ur"
    try:
        async with db.begin_nested():
            crop = await db.get(Crop, cid)
            if not crop or crop.farmer_id != user.id or crop.deleted_at:
                return {}
            plot = await db.get(FarmPlot, crop.farm_plot_id) if crop.farm_plot_id else None
            actions = (await db.execute(select(CropAction).where(CropAction.crop_id == cid)
                                        .order_by(CropAction.completed_at.desc()).limit(15))).scalars().all()
            alerts = (await db.execute(select(CropAlert).where(CropAlert.farmer_id == user.id, CropAlert.crop_id == cid)
                                       .order_by(CropAlert.created_at.desc()).limit(10))).scalars().all()
            when = func.coalesce(DiseaseDetection.scanned_at, DiseaseDetection.created_at)   # the day it was scanned
            by_place = (DiseaseDetection.farm_plot_id == plot.id) if plot else (
                func.lower(DiseaseDetection.crop_type) == crop.crop_type.lower())
            # a scan tied to another crop never counts; one tied to none counts by plot / type (as before)
            scan_q = select(DiseaseDetection).where(
                DiseaseDetection.farmer_id == user.id, when >= crop.sowing_date,
                or_(DiseaseDetection.crop_id == cid, and_(DiseaseDetection.crop_id.is_(None), by_place)))
            scans = (await db.execute(scan_q.order_by(when.desc()).limit(5))).scalars().all()
            earlier = (await db.execute(select(Crop).where(
                Crop.farm_plot_id == plot.id, Crop.id != cid, Crop.deleted_at.is_(None))
                .order_by(Crop.sowing_date.desc()).limit(5))).scalars().all() if plot else []
            soil = await latest_for_plot(db, plot.id) if plot else None
        title = lambda a: (a.title or {}).get(lang) or (a.title or {}).get("en")
        out = {"crop_history": {
            "crop": {"crop_id": str(crop.id), "crop_type": crop.crop_type, "variety": crop.variety,
                     "plot": plot.plot_name if plot else None, "sowing_date": _day(crop.sowing_date),
                     "stage": crop.growth_stage, "status": crop.status, "health": crop.health_status,
                     "expected_harvest_date": _day(crop.expected_harvest_date), "area_acres": crop.area_acres},
            "actions_done": [{"type": a.action_type, "step": a.step_id, "date": _day(a.completed_at),
                              "disease": a.disease, "outcome": a.outcome, "notes": (a.notes or "")[:80] or None}
                             for a in actions],
            "missed_reminders": [title(a) for a in alerts if "_late" in a.id and not a.dismissed_at],
            "alerts": [{"type": a.alert_type, "severity": a.severity, "date": _day(a.created_at), "title": title(a),
                        "dismissed": a.dismissed_at is not None} for a in alerts],
            "leaf_scans": [{"result": s.disease_name, "confidence": s.confidence_score, "date": _day(s.scanned_at or s.created_at),
                            "mode": s.inference_mode} for s in scans],
            "earlier_crops_on_plot": [{"crop_type": c.crop_type, "variety": c.variety, "sowing_date": _day(c.sowing_date),
                                       "harvest_date": _day(c.actual_harvest_date), "status": c.status,
                                       "notes": (c.notes or "")[:80] or None} for c in earlier]}}
        if soil:
            out["soil"] = _soil_summary(soil)
        return out
    except Exception:
        log.warning("crop_memory failed", exc_info=True)
        return {}


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
APP = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def brain():
    """zarai_brain (copy of the app repo's, app/zarai_brain) with Gemini, built once per warm instance.
    Data files: the backend's own copies of the app's crop calendar and disease rules (same files)."""
    from app.zarai_brain.brain.config import Settings as BrainSettings
    from app.zarai_brain.brain.pipeline import Brain
    s = get_settings()
    return Brain(BrainSettings(
        llm_base_url=GEMINI_URL, llm_model=s.zarai_llm_model, llm_api_key=s.gemini_api_keys,
        llm_timeout_s=21.0,   # inside the phone's 30 s and this route's 25 s contract
        knowledge_dir=APP / "zarai_brain" / "knowledge", calendar_path=APP / "data" / "crop_calendar.json",
        disease_rules_path=APP / "data" / "disease_weather_rules.json", cache_dir=Path("/tmp/zarai_brain")))


async def ask_brain_here(payload: dict) -> dict:
    from app.zarai_brain.brain.schemas import ChatRequest
    try:
        req = ChatRequest.model_validate(payload)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False))
    # sync (httpx.Client inside): off the event loop. Never raises for a model failure: it answers from retrieval.
    return (await asyncio.to_thread(brain().answer, req)).model_dump(mode="json")


async def call_brain(payload: dict, transport: Optional[httpx.AsyncBaseTransport] = None) -> dict:
    s = get_settings()
    if getattr(s, "gemini_api_keys", None):
        return await ask_brain_here(payload)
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
    focus = payload.get("focus_crop_id") or ((payload.get("context") or {}).get("focus_crop") or {}).get("crop_id")
    body["context"]["server"].update(await crop_memory(db, user, focus))
    reply = await call_brain(body)
    await log_exchange(db, user, payload, reply, int((time.monotonic() - t0) * 1000))
    return reply
