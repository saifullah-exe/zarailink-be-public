"""Module 3 daily advisory job (GET /api/v1/advisory/cron/daily, Vercel Cron 01:00 UTC = 06:00 PKT, ±59 min).

For every farmer with an active crop (and farmers with a district but no crop: area-wide alerts) it fetches Open-Meteo
once per 0.1° cell, makes weather / pest / stale / stage alerts and irrigation / fertiliser / harvest reminders
exactly like the phone (advisory_logic.py; deterministic ids, ON CONFLICT DO NOTHING, so reruns are harmless),
including the treatment-course (spray / field work / check) and soil steps built from the crop's scans, actions and
its plot's latest soil analysis,
then pushes what policy allows (one push per weather event), then purges 90-day-old chat logs.
`plan_alerts` is pure (no DB, no network) and holds all the decisions; `run_daily` is the I/O around it.
"""
import asyncio
import json
import logging
import time
from collections import defaultdict
from datetime import datetime, time as dtime, timedelta
from typing import Awaitable, Callable, Optional

import httpx
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import redis as rds
from app.models.chat_message import ChatMessage
from app.models.crop import Crop
from app.models.crop_action import CropAction
from app.models.crop_alert import CropAlert, NotificationLog
from app.models.disease_detection import DiseaseDetection
from app.models.farm_plot import FarmPlot
from app.models.user import User
from app.schemas.soil import Output
from app.services import advisory_logic as L
from app.services import push_service
from app.services.soil_service import latest_by_plot

log = logging.getLogger(__name__)

PKT = timedelta(hours=5)
OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
HOURLY = "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m"
CHAT_KEEP_DAYS = 90
PUSH_BUDGET_S = 240  # Hobby functions are cut at 300 s; stop sending before that, the rest goes next run
SCAN_DAYS = 400      # the phone keeps a year of scans (ScanHistory)
NOT_SURE = "not sure"   # every model's "Not sure - confirm with an expert" label (stored as disease_name)

Fetch = Callable[[httpx.AsyncClient, float, float], Awaitable[Optional[dict]]]


# ─── Pure planning (the phone's buildDashboard + notificationCandidates, per crop) ───

def plan_alerts(crop: Optional[dict], wx: Optional[dict], now_utc: datetime, rules: dict,
                spec: Optional[dict] = None) -> dict:
    """-> {"alerts": [dict], "stage": code|None}.
    crop = {id, crop_type, sowing, created_at, created: local date, last_action, actions: [{type, step_id,
    completed_at: local date, at: local datetime, scheduled_for, notes, disease, outcome}], events: scans
    [{at, source: "scan", label, unsure, healthy}], soil: soil_status()}, or None for an area-wide pass (weather only,
    key `all`). wx = the Open-Meteo JSON, None when the fetch failed
    (then: no weather / pest alerts and nothing is postponed for rain, like the phone without weather)."""
    offset = timedelta(seconds=int(wx.get("utc_offset_seconds") or 0)) if wx else PKT
    wall = now_utc + offset
    today = wall.date()
    today_start = datetime.combine(today, dtime.min) - offset  # local midnight as naive UTC
    cid = crop["id"] if crop else None
    o = L.outlook(wx, now_utc, rules["window_hours"], rules["rain_24h_mm"]["amber"]) if wx else None
    st = L.stage_status(spec, crop["sowing"], today) if crop and spec else None
    out: list[dict] = []
    if o:
        out += L.weather_alerts(o, rules, now_utc, spec=spec, stage=st, crop_id=cid)
    if not crop:
        return {"alerts": out, "stage": None}

    if wx:
        v, past7 = L.features(L.hours_from_open_meteo(wx), wall)
        out += L.pest_alerts(L.risk_watch(crop["crop_type"], v, past7), cid, today, now_utc)
    if (s := L.stale_alert(cid, crop["created_at"], crop["last_action"], rules["stale_after_days"], now_utc,
                               spec, crop["crop_type"])):
        out.append(s)
    if spec:
        if (a := L.stage_alert(spec, st, cid, now_utc)):
            out.append(a)
        out += L.task_reminders(spec, cid, L.crop_tasks(crop, spec, rules, today, o), today, today_start)
        out += L.harvest_reminders(spec, cid, st, today_start)
    return {"alerts": out, "stage": L.stage_code(st)}


def scan_event(created_at: datetime, disease_name: Optional[str], meta: dict, scanned_at: Optional[datetime] = None,
               crop_id=None, label_key: Optional[str] = None, is_unsure: Optional[bool] = None) -> dict:
    """A stored phone scan as a problem event (problemEventsFromScans). Unsure: the phone's `is_unsure` when it sent
    one, else its "Not sure" label; healthy: the model's class says so (disease_scan_provider.dart)."""
    key = label_key or meta.get("label_key") or disease_name or ""
    unsure = is_unsure if is_unsure is not None else meta.get("is_unsure")
    # the scan's day is when the leaf was scanned (an offline scan uploaded later), as a Pakistan date
    return {"at": (scanned_at or created_at) + PKT, "crop_id": crop_id, "source": "scan", "label": key, "healthy": "healthy" in key.lower(),
            "unsure": bool(unsure) if unsure is not None else (disease_name or "").lower().startswith(NOT_SURE)}


def scans_for(events: list, crop_id) -> list:
    """LastScan.isFor: a scan counts for a crop when it names that crop, or names none (then by crop type)."""
    return [e for e in events if e.get("crop_id") in (None, crop_id)]


def soil_status(s) -> dict:
    """A plot's latest lab analysis as the phone's SoilStatus (cropSoilProvider): test date = sample date, else the
    day it was saved (UTC, as the phone parses it); fixes = every advice product, in order."""
    out = Output.model_validate(s.result_json)
    return {"last_test": s.sample_date or s.created_at.date(), "analysis_id": str(s.id),
            "fixes": [{"name": p.name, "bags_per_acre": p.bags_per_acre, "kg_per_acre": p.kg_per_acre,
                       "timing": p.timing} for a in out.advice for p in a.products if p.name]}


# ─── Weather (Open-Meteo, cached 1 h in Upstash per 0.1° cell) ───

async def fetch_weather(client: httpx.AsyncClient, lat: float, lng: float) -> Optional[dict]:
    key = rds.ADVISORY_WX_KEY.format(lat=lat, lng=lng)
    try:
        hit = await rds.cache_get(key)
        if hit:
            return json.loads(hit) if isinstance(hit, (str, bytes)) else hit
    except Exception:
        log.warning("weather cache read failed", exc_info=True)
    try:
        r = await client.get(OPEN_METEO, params={"latitude": lat, "longitude": lng, "hourly": HOURLY,
                                                 "past_days": 14, "forecast_days": 3, "timezone": "auto"})
        r.raise_for_status()
        j = r.json()
    except Exception as e:
        log.warning("open-meteo failed for %s,%s: %r", lat, lng, e)
        return None
    try:
        await rds.cache_set(key, json.dumps(j), rds.TTL_ADVISORY_WX)
    except Exception:
        log.warning("weather cache write failed", exc_info=True)
    return j


# ─── The job ───

async def run_daily(db: AsyncSession, now_utc: Optional[datetime] = None, fetch: Fetch = fetch_weather) -> dict:
    t0 = time.monotonic()
    now_utc = now_utc or datetime.utcnow()
    cal = L.calendar()
    rules = L.rules_from_calendar(cal)

    crops = (await db.execute(
        select(Crop, FarmPlot.gps_lat, FarmPlot.gps_lng, User.district)
        .join(User, User.id == Crop.farmer_id).outerjoin(FarmPlot, FarmPlot.id == Crop.farm_plot_id)
        .where(Crop.status == "active", Crop.deleted_at.is_(None), User.is_active))).all()
    owners = {c.farmer_id for c, *_ in crops}
    cropless = (await db.execute(
        select(User.id, User.district).where(User.roles.contains(["farmer"]), User.is_active, User.district.isnot(None),
                                             User.id.notin_(owners)))).all()
    crop_ids = [c.id for c, *_ in crops]

    last_action: dict = {}
    actions: dict = defaultdict(list)
    scans: dict = defaultdict(list)     # (farmer, crop type) -> scan events
    soil: dict = {}
    if crop_ids:
        for cid, typ, step, done_at, sched, notes, disease, outcome in await db.execute(
                select(CropAction.crop_id, CropAction.action_type, CropAction.step_id, CropAction.completed_at,
                       CropAction.scheduled_for, CropAction.notes, CropAction.disease, CropAction.outcome)
                .where(CropAction.crop_id.in_(crop_ids)).order_by(CropAction.completed_at)):
            last_action[cid] = done_at  # ordered: the last one wins
            actions[cid].append({"type": typ, "step_id": step, "completed_at": (done_at + PKT).date(),
                                 "at": done_at + PKT, "scheduled_for": sched, "notes": notes, "disease": disease,
                                 "outcome": outcome})
        for fid, ctype, at, name, meta, sat, scid, lkey, unsure in await db.execute(
                select(DiseaseDetection.farmer_id, DiseaseDetection.crop_type, DiseaseDetection.created_at,
                       DiseaseDetection.disease_name, DiseaseDetection.metadata_payload, DiseaseDetection.scanned_at,
                       DiseaseDetection.crop_id, DiseaseDetection.label_key, DiseaseDetection.is_unsure)
                .where(DiseaseDetection.farmer_id.in_(owners), DiseaseDetection.inference_mode == "on_device",
                       DiseaseDetection.created_at > now_utc - timedelta(days=SCAN_DAYS))
                .order_by(DiseaseDetection.created_at)):
            scans[(fid, (ctype or "").lower())].append(scan_event(at, name, meta or {}, sat, scid, lkey, unsure))
        soil = {pid: soil_status(s) for pid, s in
                (await latest_by_plot(db, {c.farm_plot_id for c, *_ in crops if c.farm_plot_id})).items()}

    # targets: (farmer_id, crop-or-None, location cell)
    targets = []
    for c, lat, lng, district in crops:
        clat, clng = (lat, lng) if lat is not None and lng is not None else L.district_centre(district)
        targets.append((c.farmer_id, c, (round(clat, 1), round(clng, 1))))
    for uid, district in cropless:
        clat, clng = L.district_centre(district)
        targets.append((uid, None, (round(clat, 1), round(clng, 1))))

    wx: dict = {}
    async with httpx.AsyncClient(timeout=12) as client:
        sem = asyncio.Semaphore(5)

        async def one(loc):
            async with sem:
                return loc, await fetch(client, *loc)
        wx = dict(await asyncio.gather(*(one(loc) for loc in {t[2] for t in targets})))
    failures = sum(1 for v in wx.values() if v is None)

    farmers = {t[0] for t in targets}
    dismissed: dict = defaultdict(set)
    if farmers:
        for fid, aid in await db.execute(select(NotificationLog.farmer_id, NotificationLog.alert_id).where(
                NotificationLog.farmer_id.in_(farmers))):
            dismissed[fid].add(aid)

    new_alerts: dict = defaultdict(list)
    stage_updates = []
    for fid, c, loc in targets:
        ctx = None
        if c:
            ctx = {"id": str(c.id), "crop_type": c.crop_type, "sowing": c.sowing_date, "created_at": c.created_at,
                   "created": (c.created_at + PKT).date(), "last_action": last_action.get(c.id),
                   "actions": actions.get(c.id, []), "events": scans_for(scans.get((fid, c.crop_type.lower()), []), c.id),
                   "soil": soil.get(c.farm_plot_id, {})}
        plan = plan_alerts(ctx, wx.get(loc), now_utc, rules, L.crop_spec(cal, c.crop_type) if c else None)
        new_alerts[fid] += [a for a in plan["alerts"] if a["id"] not in dismissed[fid]]
        if c and plan["stage"] and plan["stage"] != c.growth_stage:
            stage_updates.append((c.id, plan["stage"]))

    created = 0
    for fid, alerts in new_alerts.items():
        if alerts:
            r = await db.execute(pg_insert(CropAlert).values([{"farmer_id": fid, **a} for a in alerts])
                                 .on_conflict_do_nothing(index_elements=["farmer_id", "id"]).returning(CropAlert.id))
            created += len(r.all())
    for cid, code in stage_updates:  # keep updated_at: a server stage refresh must not reset the staleness clock
        await db.execute(update(Crop).where(Crop.id == cid).values(growth_stage=code, updated_at=Crop.updated_at))
    await db.commit()

    pushed = await push_pending(db, farmers, now_utc, t0)
    purged = (await db.execute(delete(ChatMessage).where(
        ChatMessage.created_at < now_utc - timedelta(days=CHAT_KEEP_DAYS)))).rowcount
    return {"crops": len(crops), "area_only_farmers": len(cropless), "locations": len(wx), "weather_failures": failures,
            "alerts_created": created, "stage_updates": len(stage_updates), "pushed": pushed,
            "chat_messages_purged": purged, "seconds": round(time.monotonic() - t0, 1)}


async def push_pending(db: AsyncSession, farmer_ids: set, now_utc: datetime, t0: float) -> int:
    """Push the unpushed alerts of these farmers per policy (frontend FCM guide §5). No-op without FCM credentials."""
    sa = push_service._service_account()
    if not sa or not farmer_ids:
        return 0
    now_pk = now_utc + PKT
    day_start = datetime.combine(now_pk.date(), dtime.min) - PKT
    users = {u.id: u for u in (await db.execute(select(User).where(
        User.id.in_(farmer_ids), User.fcm_token.isnot(None), User.fcm_token != ""))).scalars()}
    if not users:
        return 0
    cands = (await db.execute(
        select(CropAlert).outerjoin(Crop, Crop.id == CropAlert.crop_id)
        .where(CropAlert.farmer_id.in_(users), CropAlert.pushed_at.is_(None), CropAlert.dismissed_at.is_(None),
               (CropAlert.valid_until.is_(None)) | (CropAlert.valid_until > now_utc),
               (CropAlert.crop_id.is_(None)) | ((Crop.status == "active") & Crop.deleted_at.is_(None))))).scalars().all()
    sent_today = dict((await db.execute(
        select(CropAlert.farmer_id, func.count()).where(
            CropAlert.farmer_id.in_(users), CropAlert.pushed_at >= day_start, CropAlert.severity != "red")
        .group_by(CropAlert.farmer_id))).all())
    # weather events already pushed (for another crop, an earlier run) and still valid: not pushed again
    pushed_events: dict = defaultdict(set)
    for fid, aid, typ in await db.execute(
            select(CropAlert.farmer_id, CropAlert.id, CropAlert.alert_type).where(
                CropAlert.farmer_id.in_(users), CropAlert.pushed_at.isnot(None),
                (CropAlert.valid_until.is_(None)) | (CropAlert.valid_until > now_utc))):
        if L.push_type(typ) == "weather_alert":
            pushed_events[fid].add(L.weather_event(aid))
    by_farmer: dict = defaultdict(list)
    for a in cands:
        by_farmer[a.farmer_id].append({"id": a.id, "crop_id": a.crop_id, "alert_type": a.alert_type,
                                       "severity": a.severity, "title": a.title, "message": a.message,
                                       "action": a.action, "created_at": a.created_at})
    pushed = 0
    async with httpx.AsyncClient(timeout=8) as client:
        for fid, items in by_farmer.items():
            u = users[fid]
            send, covered = L.select_pushes(items, L.is_quiet(now_pk.hour), sent_today.get(fid, 0),
                                            pushed_events=frozenset(pushed_events[fid]))
            if covered:  # same weather event as a push the farmer already got: handled, not pushed twice
                await db.execute(update(CropAlert).where(CropAlert.farmer_id == fid,
                                                         CropAlert.id.in_([a["id"] for a in covered]))
                                 .values(pushed_at=now_utc))
            for a in send:
                if time.monotonic() - t0 > PUSH_BUDGET_S:
                    return pushed
                m = L.build_push(a)
                try:
                    res = await push_service.send(client, sa, u.fcm_token, m["title"], m["body"], m["data"], m["android"])
                except Exception:
                    log.warning("push failed", exc_info=True)
                    continue
                if res == "sent":
                    await db.execute(update(CropAlert).where(CropAlert.farmer_id == fid, CropAlert.id == a["id"])
                                     .values(pushed_at=now_utc))
                    pushed += 1
                elif res == "invalid_token":
                    await db.execute(update(User).where(User.id == fid).values(fcm_token=None))
                    break
    await db.commit()
    return pushed
