"""GET /crops/{id}/yield-estimate: loads one crop's calendar steps, actions, scans, soil report and season weather, runs
yield_logic.estimate and renders it in the farmer's language. Logic: yield_logic.py; texts: yield_text.py."""
import json
import logging
import uuid
from datetime import date, datetime, timedelta
from typing import Optional

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import redis as rds
from app.models.crop import Crop
from app.models.crop_action import CropAction
from app.models.disease_detection import DiseaseDetection
from app.models.farm_plot import FarmPlot
from app.models.user import User
from app.services import advisory_logic as L
from app.services import yield_logic as Y
from app.services import yield_text as T
from app.services.advisory_jobs import PKT, SCAN_DAYS, scan_event, scans_for, soil_status
from app.services.crop_service import _owned_crop
from app.services.soil_service import latest_for_plot
from app.services.zarai_agent_text import norm
from app.schemas.soil import Output

log = logging.getLogger(__name__)

ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
FORECAST = "https://api.open-meteo.com/v1/forecast"
DAILY = "temperature_2m_max,temperature_2m_min,precipitation_sum"
ARCHIVE_LAG_DAYS = 6     # ERA5 is complete about 5 days behind; the last week comes from the forecast API
RICE_COARSE = ("irri", "coarse", "hybrid")
# app crop -> the AMIS commodity whose price is per 40 kg (market_insights_service.CROPS keys, lower case)
PRICE_OF = {"wheat": "wheat", "cotton": "cotton", "maize": "maize", "potato": "potato", "onion": "onion",
            "tomato": "tomato", "gram": "gram", "mustard": "canola"}


def daily_from_open_meteo(j: dict) -> list[dict]:
    d = (j or {}).get("daily") or {}
    out = []
    for day, hi, lo, rain in zip(d.get("time") or [], d.get("temperature_2m_max") or [],
                                 d.get("temperature_2m_min") or [], d.get("precipitation_sum") or []):
        out.append({"date": date.fromisoformat(day), "tmax": hi, "tmin": lo, "rain": rain or 0.0})
    return out


async def season_weather(lat: float, lng: float, start: date, today: date) -> Optional[list[dict]]:
    """Daily Tmax / Tmin / rain from sowing to today: ERA5 archive up to 6 days ago, the forecast API's past days for
    the rest. Cached 6 h per 0.1° cell. None when Open-Meteo fails (the estimate then skips heat / frost / rain)."""
    cell = (round(lat, 1), round(lng, 1))
    key = rds.YIELD_WX_KEY.format(lat=cell[0], lng=cell[1], start=start, today=today)
    try:
        hit = await rds.cache_get(key)
        if hit:
            rows = json.loads(hit) if isinstance(hit, (str, bytes)) else hit
            return [{**r, "date": date.fromisoformat(r["date"])} for r in rows]
    except Exception:
        log.warning("yield weather cache read failed", exc_info=True)
    cut = today - timedelta(days=ARCHIVE_LAG_DAYS)
    rows: dict[date, dict] = {}
    try:
        async with httpx.AsyncClient(timeout=12) as c:
            if start <= cut:
                r = await c.get(ARCHIVE, params={"latitude": cell[0], "longitude": cell[1], "daily": DAILY,
                                                 "start_date": start.isoformat(), "end_date": cut.isoformat(),
                                                 "timezone": "auto"})
                r.raise_for_status()
                rows.update({x["date"]: x for x in daily_from_open_meteo(r.json())})
            r = await c.get(FORECAST, params={"latitude": cell[0], "longitude": cell[1], "daily": DAILY,
                                              "past_days": 7, "forecast_days": 1, "timezone": "auto"})
            r.raise_for_status()
            rows.update({x["date"]: x for x in daily_from_open_meteo(r.json()) if start <= x["date"] <= today})
    except Exception as e:
        log.warning("open-meteo season weather failed for %s: %r", cell, e)
        return None
    out = [rows[d] for d in sorted(rows)]
    try:
        await rds.cache_set(key, json.dumps([{**r, "date": r["date"].isoformat()} for r in out]), rds.TTL_YIELD_WX)
    except Exception:
        log.warning("yield weather cache write failed", exc_info=True)
    return out


async def _price(db: AsyncSession, crop_key: str, variety: Optional[str], harvest_in_days: int) -> Optional[dict]:
    from app.services import market_insights_service as mi    # imported late: pulls in the AMIS tables
    name = PRICE_OF.get(crop_key)
    if crop_key == "rice":
        name = "paddy irri" if any(k in (variety or "").lower() for k in RICE_COARSE) else "paddy basmati"
    if not name:
        return None
    try:
        fc = await mi.price_forecast(db, name)
    except HTTPException:
        return None
    except Exception:
        log.warning("yield: price lookup failed", exc_info=True)
        return None
    soon = harvest_in_days <= 30
    price = fc["next_month"]["mean"] if soon else fc["current_price"]
    return {"price": price, "low": fc["next_month"]["low"] if soon else price,
            "high": fc["next_month"]["high"] if soon else price,
            "basis": "basis_forecast" if soon else "basis_current"} if price else None


def _md(kg: float) -> float:
    return round(kg / Y.model()["maund_kg"], 1)


def _amounts(per_acre: dict, area: Optional[float]) -> tuple[dict, Optional[dict]]:
    keys = ("expected", "low", "high")
    pa = {f"{k}_kg": per_acre[f"{k}_kg"] for k in keys} | {f"{k}_maund": _md(per_acre[f"{k}_kg"]) for k in keys}
    pa |= {"baseline_kg": per_acre["baseline_kg"], "best_kg": per_acre["best_kg"],
           "province_avg_kg": per_acre["avg_kg"], "product": per_acre["product"]}
    if not area:
        return pa, None
    tot = {f"{k}_kg": round(per_acre[f"{k}_kg"] * area) for k in keys}
    return pa, tot | {f"{k}_maund": _md(tot[f"{k}_kg"]) for k in keys}


def render_factor(f: dict, lang: str) -> dict:
    p = {k: v for k, v in f["params"].items() if k != "key"}       # "key" would clash with t()'s own argument
    code = f["code"]
    if code == "disease":
        text_key = f"f_disease_{p['state']}" if p.get("name") else "f_disease_unclear"
        p["name"] = T.pick(p["name"], lang) if p.get("name") else ""
    elif code == "health_flag":
        text_key, p["status"] = "f_health_flag", T.t(f"s_{p['status']}", lang)
    else:
        text_key = "f_" + code
    return {"code": code, "loss_pct": f["loss_pct"], "min_pct": f["certain_pct"], "max_pct": f["max_pct"],
            "uncertain": f["max_pct"] > f["certain_pct"], "text": T.t(text_key, lang, **p)}


async def load(db: AsyncSession, user: User, crop_id: uuid.UUID):
    crop = await _owned_crop(db, user, crop_id)
    if crop.deleted_at:
        raise HTTPException(404, "Crop not found")
    plot = await db.get(FarmPlot, crop.farm_plot_id) if crop.farm_plot_id else None
    rows = (await db.execute(select(CropAction).where(CropAction.crop_id == crop.id)
                             .order_by(CropAction.completed_at))).scalars().all()
    scans = scans_for([scan_event(r.created_at, r.disease_name, r.metadata_payload or {}, r.scanned_at, r.crop_id,
                                  r.label_key, r.is_unsure) for r in (await db.execute(
        select(DiseaseDetection).where(DiseaseDetection.farmer_id == user.id,
                                       DiseaseDetection.crop_type.ilike(crop.crop_type),
                                       DiseaseDetection.inference_mode == "on_device",
                                       DiseaseDetection.created_at > datetime.utcnow() - timedelta(days=SCAN_DAYS))
        .order_by(DiseaseDetection.created_at))).scalars()], crop.id)
    soil_row = await latest_for_plot(db, plot.id) if plot else None
    return crop, plot, rows, scans, soil_row


def soil_input(row) -> Optional[dict]:
    if not row or not row.result_json:
        return None
    out = Output.model_validate(row.result_json)
    res = {r.name: r for r in out.results}
    val = lambda n: res[n].value if n in res else None   # noqa: E731
    return {"statuses": {r.name: r.status for r in out.results if r.status}, "ece": val("ece"), "ph": val("ph"),
            "esp": (row.values_json or {}).get("esp")}


async def estimate_for_crop(db: AsyncSession, user: User, crop_id: uuid.UUID, lang: Optional[str]) -> dict:
    lang = norm(lang or user.preferred_language)
    crop, plot, rows, scans, soil_row = await load(db, user, crop_id)
    cal = L.calendar()
    spec = L.crop_spec(cal, crop.crop_type) if cal else None
    if not spec or spec["key"] not in Y.model()["crops"]:
        raise HTTPException(404, "No yield model for this crop")
    now = datetime.utcnow()
    today = (now + PKT).date()
    actions = [{"type": a.action_type, "step_id": a.step_id, "completed_at": (a.completed_at + PKT).date(),
                "at": a.completed_at + PKT, "scheduled_for": a.scheduled_for, "notes": a.notes, "disease": a.disease,
                "outcome": a.outcome} for a in rows]
    harvest = next((a for a in reversed(rows) if a.action_type == "harvest" and a.quantity), None)
    if crop.status != "active":                       # a finished crop is judged as it stood when it ended
        ended = crop.actual_harvest_date or ((harvest.completed_at + PKT).date() if harvest else None)
        if ended:
            today = min(today, ended)
    soil = soil_status(soil_row) if soil_row else {}
    ctx = {"id": str(crop.id), "crop_type": crop.crop_type, "sowing": crop.sowing_date, "created_at": crop.created_at,
           "created": (crop.created_at + PKT).date(), "last_action": None, "actions": actions, "events": scans,
           "soil": soil}
    tasks = L.crop_tasks(ctx, spec, L.rules_from_calendar(cal), today, None)

    lat, lng = (plot.gps_lat, plot.gps_lng) if plot and plot.gps_lat is not None and plot.gps_lng is not None \
        else L.district_centre(user.district)
    daily = await season_weather(lat, lng, crop.sowing_date, today) if today > crop.sowing_date else None
    rain = {r["date"]: r["rain"] for r in daily} if daily else None
    area = crop.area_acres or (plot.area_acres if plot else None)

    est = Y.estimate(crop_key=spec["key"], variety=crop.variety, sowing=crop.sowing_date, today=today, spec=spec,
                     tasks=tasks, province=user.province, soil=soil_input(soil_row), daily=daily,
                     health_status=crop.health_status, rain=rain, tracked_from=ctx["created"])
    pa, total = _amounts(est, area)
    stage = L.stage_status(spec, crop.sowing_date, today)

    factors = [render_factor(f, lang) for f in est["factors"]]

    stake = [{"step_id": s["step_id"], "name": T.pick(s["name"], lang), "kind": s["kind"], "due": s["due"].isoformat(),
              "state": s["state"], "critical": s["critical"], "gain_pct": s["gain_pct"], "gain_kg_per_acre": s["gain_kg"],
              "text": T.t("stake", lang, name=T.pick(s["name"], lang), kg=s["gain_kg"], pct=s["gain_pct"])}
             for s in est["at_stake"]]

    income = None
    harvest_in = spec["duration_days"][0] - (today - crop.sowing_date).days
    if (price := await _price(db, spec["key"], crop.variety, harvest_in)):
        def pkr(kg, p):
            return round(kg / Y.model()["maund_kg"] * p * (area or 1))
        income = {"price_per_maund": round(price["price"]), "basis": price["basis"],
                  "basis_text": T.t(price["basis"], lang), "for": "total" if area else "per_acre",
                  "expected_pkr": pkr(est["expected_kg"], price["price"]), "low_pkr": pkr(est["low_kg"], price["low"]),
                  "high_pkr": pkr(est["high_kg"], price["high"])}

    actual = None
    if harvest and (kg := Y.kg_of(harvest.quantity, harvest.unit)):
        per = kg / area if area else None
        actual = {"kg": round(kg), "maund": _md(kg), "per_acre_kg": round(per) if per else None,
                  "vs_expected_pct": round((per / est["expected_kg"] - 1) * 100, 1) if per else None,
                  "recorded_on": (harvest.completed_at + PKT).date().isoformat()}

    tips = []
    if est["tracking"]["unlogged"] and est["tracking"]["unlogged"] >= est["tracking"]["done"]:
        tips.append(T.t("tip_log_steps", lang))
    if not area:
        tips.append(T.t("tip_area", lang))
    if not est["soil_used"]:
        tips.append(T.t("tip_soil", lang))
    if not est["weather_used"] and today > crop.sowing_date + timedelta(days=14):
        tips.append(T.t("tip_weather", lang))
    if est["progress_pct"] < 30:
        tips.append(T.t("tip_early", lang))
    if crop.status == "active" and est["progress_pct"] >= 80 and not actual:
        tips.append(T.t("tip_harvest", lang))

    rng = {"exp": pa["expected_maund"], "lo": pa["low_maund"], "hi": pa["high_maund"]}
    summary = T.t("summary_total", lang, area=round(area, 1), tot=total["expected_maund"], **rng) if total \
        else T.t("summary", lang, **rng)
    return {
        "crop_id": str(crop.id), "crop_type": crop.crop_type, "variety": crop.variety, "status": crop.status,
        "lang": lang, "as_of": today.isoformat(), "day": stage["day"], "stage": (stage["stage"] or {}).get("code"),
        "progress_pct": est["progress_pct"], "area_acres": area, "per_acre": pa, "total": total,
        "retained_pct": est["retained_pct"], "confidence": est["confidence"],
        "confidence_text": T.t(f"conf_{est['confidence']}", lang), "factors": factors, "at_stake": stake,
        "income": income, "actual": actual, "tracking": est["tracking"],
        "inputs_used": {"weather": est["weather_used"], "soil": est["soil_used"], "area": bool(area)},
        "summary": summary, "tips": tips, "disclaimer": T.t("disclaimer", lang), "model_version": Y.model()["version"],
    }
