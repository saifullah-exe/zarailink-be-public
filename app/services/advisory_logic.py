"""Pure Module 3 logic (no DB, no network): a line-by-line port of the phone's engine, so a server alert has the
same id, severity and text as the one the phone makes itself. The phone dedupes its notifications and its alert
list by alert id, so any drift here means a farmer gets the same warning twice.

  crop_engine.dart     stageOf, outlookFrom, weatherAlerts, pestRiskAlerts, stageAlert, staleAlert, scheduleSteps,
                       scheduleFor, nextTask, buildDashboard (the task part)
  crop_protection.dart protectionCourses, problemEventsFromActions, soilTasks
  crop_notify.dart     taskReminders, _reminder, _foldedOrClosed, harvestReminders, pushTypeFor,
                       reminderKindOfAction, notificationCandidates (one weather push per event), pickNotifications
  weather_features.dart + DiseaseRules.riskWatch   pest / disease risk

(app repo, lib/features/crop/; ported from branch `Shahmeer's-Work` @ d9682ae, 2026-12-04, updated to 5d902f7 2026-12-06). Every number comes from
app/data/crop_calendar.json and app/data/crop_protection.json, copies of the app's assets/crop_advisory/ files:
re-copy them whenever the app team changes them. RULES below is only the fallback if the calendar is missing.
"""
import json
import math
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Optional

from app.services.notice_text import bilingual

DATA = Path(__file__).resolve().parent.parent / "data"

# Fallback only (SDS Table 2.3 / FR3.2 defaults); the real numbers are read from crop_calendar.json.
RULES = {
    "rain_24h_mm": {"amber": 20, "red": 50},
    "frost_c": {"amber": 4, "red": 0},       # below
    "heat_c": {"amber": 40, "red": 45},      # at or above
    "wind_kmh": {"amber": 60, "red": 80},
    "dry_spell": {"days": 14, "rain_mm_max": 2, "tmax_mean_min_c": 35},
    "window_hours": 48,
    "skip_if_rain_next24_mm": 5,
    "skip_if_rain_last48_mm": 20,
    "due_window_days": 3,
    "missed_after_days": 10,
    "stale_after_days": 7,
    "fertilizer": {"skip_if_rain_next24_mm": 15, "skip_if_rain_last48_mm": 30, "due_window_days": 3,
                   "last_dose_useful_days": 20},
}

PUNJAB_CENTRE = (31.1704, 72.7097)
MAX_SCHEDULE_SHIFT_DAYS = 21      # kMaxScheduleShiftDays
NUDGE_EVERY_DAYS = 3              # kNudgeEveryDays
FROST_SENSITIVE = {"potato", "tomato", "chilli", "gram", "mustard", "onion"}


def push_type(alert_type: str) -> str:
    """pushTypeFor (crop_notify.dart): FCM data.type for an alert type."""
    return {"pest": "pest_alert", "stage": "crop_stage", "stale": "advisory_stale",
            "irrigation": "irrigation_reminder", "fertilizer": "fertilizer_reminder", "harvest": "harvest_reminder",
            "spray": "protection_reminder", "care": "protection_reminder", "check": "protection_reminder",
            "soil": "soil_reminder"}.get(alert_type, "weather_alert")


def dround(x: float) -> int:
    """Dart's num.round(): halves away from zero (Python's round() rounds halves to even)."""
    return int(math.floor(x + 0.5)) if x >= 0 else -int(math.floor(-x + 0.5))


def _t(en: str, ur: str) -> dict:
    return {"en": en, "ur": ur}


# ─── Alert ids (must match the phone byte-for-byte) ───

def crop_key(crop_id: Optional[str]) -> str:
    return str(crop_id)[:8] if crop_id else "all"


def ymd(d) -> str:
    return d.strftime("%Y%m%d")


def pest_id(rule_key: str, today: date, crop_id: Optional[str]) -> str:
    return f"pest_{rule_key.replace(' ', '_')}_{ymd(today)}_{crop_key(crop_id)}"


def stage_id(stage_code: str, crop_id: str) -> str:
    return f"stage_{stage_code}_{crop_key(crop_id)}"


def stale_id(crop_id: str, idle_days: int) -> str:
    return f"stale_{crop_key(crop_id)}_{idle_days // 7}"


def task_id(kind: str, step_id: str, crop_id: str, suffix: str = "") -> str:
    """taskAlertId: <kind>_<step>_<crop key>[_m<yyyymmdd>][_soon|_postponed|_missed|_late<n>|_merged|_closed]."""
    return f"{kind}_{step_id}_{crop_key(crop_id)}{suffix}"


def reminder_kind_of_action(action_type: str, step_id: Optional[str], notes: Optional[str] = None) -> Optional[str]:
    """reminderKindOfAction, plus a farmer's move (`note` + `reschedule:`) by its step id's prefix, so moving a step
    also retires the reminders of its old date."""
    if not step_id:
        return None
    if step_id.startswith("soil_"):
        return "soil"
    kind = {"irrigation": "irrigation", "fertilizer": "fertilizer", "pesticide": "spray", "treatment": "care",
            "disease_check": "check"}.get(action_type)
    if kind is None and action_type == "note" and (notes or "").startswith(RESCHEDULE):
        kind = next((k for p, k in (("irr_", "irrigation"), ("nut_", "fertilizer"), ("spray_", "spray"),
                                    ("care_", "care"), ("check_", "check")) if step_id.startswith(p)), None)
    return kind


# ─── Crop calendar (the app team's assets/crop_advisory/crop_calendar.json) ───
# Shape: {weather_alerts, irrigation_rules, stale_after_days, crops{<key>: {app_crop, aliases, name{en,ur}, day0,
# duration_days[min,max], stages[{code,from,to,name,tip}], irrigations[{id,day,critical,name}],
# nutrients[{id,day,name,detail}]}}}

@lru_cache(maxsize=1)
def calendar() -> Optional[dict]:
    p = DATA / "crop_calendar.json"
    return json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else None


def rules_from_calendar(cal: Optional[dict]) -> dict:
    """RULES with every number the calendar defines overriding the fallback (plan D3: nothing hard-coded)."""
    r = dict(RULES)
    if not cal:
        return r
    wa, ir = cal.get("weather_alerts") or {}, cal.get("irrigation_rules") or {}
    for k in ("rain_24h_mm", "frost_c", "heat_c", "wind_kmh", "dry_spell", "window_hours"):
        if k in wa:
            r[k] = wa[k]
    for k in ("skip_if_rain_next24_mm", "skip_if_rain_last48_mm", "due_window_days", "missed_after_days"):
        if k in ir:
            r[k] = ir[k]
    r["fertilizer"] = {**RULES["fertilizer"], **(cal.get("fertilizer_rules") or {})}
    if "stale_after_days" in cal:
        r["stale_after_days"] = cal["stale_after_days"]
    return r


CROP_ALIASES = {"corn": "maize", "canola": "mustard", "chickpea": "gram", "paddy": "rice"}  # specFor's own map


def crop_spec(cal: Optional[dict], crop_type: str) -> Optional[dict]:
    """specFor: the calendar entry for an app crop name (key 'wheat', `app_crop` 'Wheat' or an alias), with its
    `key` added (frost sensitivity is per key)."""
    if not cal:
        return None
    want = crop_type.strip().lower()
    want = CROP_ALIASES.get(want, want)
    crops = cal.get("crops") or {}
    if want in crops:
        return {**crops[want], "key": want}
    return next(({**s, "key": k} for k, s in crops.items() if str(s.get("app_crop", "")).lower() == want), None)


# ─── Growth stage (stageOf) ───

def stage_status(spec: dict, sowing: date, today: date) -> dict:
    d = (today - sowing).days
    stages = spec["stages"]
    dmin, dmax = spec["duration_days"]
    if d < 0:
        return {"day": d, "index": -1, "stage": None, "planned": True, "harvest_due": False, "overdue": False}
    i = next((k for k, s in enumerate(stages) if s["from"] <= d < s["to"]), len(stages) - 1)  # past the end: harvest
    return {"day": d, "index": i, "stage": stages[i], "planned": False, "harvest_due": d >= dmin, "overdue": d > dmax}


def stage_code(st: Optional[dict]) -> Optional[str]:
    if st is None:
        return None
    return st["stage"]["code"] if st["stage"] else "planned"


def stage_alert(spec: dict, st: dict, crop_id: str, now_utc: datetime) -> Optional[dict]:
    """Green milestone note for the first 3 days of a new stage (not the first stage)."""
    s = st["stage"]
    if s is None or st["index"] == 0 or st["day"] - s["from"] > 3:
        return None
    return {"id": stage_id(s["code"], crop_id), "crop_id": crop_id, "alert_type": "stage", "severity": "green",
            "title": _t(f"{spec['name']['en']} entered {s['name']['en']}", f"{spec['name']['ur']}: {s['name']['ur']} کا مرحلہ شروع"),
            "message": _t(s["tip"]["en"], s["tip"]["ur"]), "action": None,
            # the phone stops showing it after day `from` + 3
            "valid_until": now_utc + timedelta(days=4 - (st["day"] - s["from"]))}


# ─── Weather outlook (outlookFrom) ───

def now_wall(j: dict, now_utc: datetime) -> datetime:
    """'Now' as the place's wall-clock time (Open-Meteo `timezone=auto` times are wall clock)."""
    return now_utc + timedelta(seconds=int(j.get("utc_offset_seconds") or 0))


def _hours_between(a: datetime, b: datetime) -> float:
    """Dart `a.difference(b).inMinutes / 60.0` (inMinutes truncates toward zero)."""
    return int((a - b).total_seconds() / 60) / 60.0


def outlook(j: dict, now_utc: datetime, window_hours: int = 48, heavy_rain_mm: float = 20) -> Optional[dict]:
    """None when the forecast part is used up (fewer than 12 hours ahead), like the phone."""
    h = j.get("hourly") or {}
    times = [datetime.fromisoformat(t) for t in h.get("time") or []]
    if not times:
        return None
    now = now_wall(j, now_utc)

    def col(name):
        c = h.get(name) or []
        return [float(c[i]) if i < len(c) and c[i] is not None else None for i in range(len(times))]

    temp, rain, wind = col("temperature_2m"), col("precipitation"), col("wind_speed_10m")
    ahead, ahead24, last48, last14 = [], [], [], []
    for i, t in enumerate(times):
        dt = _hours_between(t, now)
        if 0 < dt <= window_hours:
            ahead.append(i)
        if 0 < dt <= 24:
            ahead24.append(i)
        if -48 < dt <= 0:
            last48.append(i)
        if -24 * 14 < dt <= 0:
            last14.append(i)
    if len(ahead) < 12:
        return None

    def sum_rain(idx):
        return sum(rain[i] or 0.0 for i in idx)

    def extreme(idx, c, mx):
        vals = [c[i] for i in idx if c[i] is not None]
        return (max(vals) if mx else min(vals)) if vals else None

    # Wettest rolling 24 h inside the window; heavy_at / heavy_end = its first and last wet hour (>= 0.1 mm), not
    # the window's dry start, so the alert says "today and tomorrow" when the rain crosses midnight.
    max24, heavy_at, heavy_end = 0.0, None, None
    for k in range(len(ahead)):
        start, s, first_wet, last_wet = times[ahead[k]], 0.0, None, None
        for jx in ahead[k:]:
            if (times[jx] - start).total_seconds() // 3600 >= 24:
                break
            r = rain[jx]
            if r is not None:
                s += r
                if r >= 0.1:
                    first_wet = first_wet or times[jx]
                    last_wet = times[jx]
        if s > max24:
            max24 = s
            if s >= heavy_rain_mm:
                heavy_at, heavy_end = first_wet or start, last_wet or start

    by_day = defaultdict(list)    # daily max temperature over the last 14 days (days with >= 18 hours)
    for i in last14:
        by_day[times[i].date()].append(i)
    tmaxes = [x for idx in by_day.values() if len(idx) >= 18 for x in [extreme(idx, temp, True)] if x is not None]

    def first(test):
        return next((times[i] for i in ahead if test(i)), None)

    days = []   # today and the next two days (wall-clock dates); today's rain counts from now on
    for k in range(3):
        dd = now.date() + timedelta(days=k)
        idx = [i for i, t in enumerate(times) if t.date() == dd]
        if idx:
            days.append({"date": dd, "t_min": extreme(idx, temp, False), "t_max": extreme(idx, temp, True),
                         "rain": sum_rain([i for i in idx if k or times[i] >= now]),
                         "wind_max": extreme(idx, wind, True)})

    return {"now": now, "rain_next24": sum_rain(ahead24), "rain_last48": sum_rain(last48), "max_rain24": max24,
            "t_min": extreme(ahead, temp, False), "t_max": extreme(ahead, temp, True), "wind_max": extreme(ahead, wind, True),
            "rain_last14": sum_rain(last14), "tmax_mean14": sum(tmaxes) / len(tmaxes) if tmaxes else None,
            "heavy_at": heavy_at, "heavy_end": heavy_end, "days": days,
            "frost_at": first(lambda i: temp[i] is not None and temp[i] < 4),
            "heat_at": first(lambda i: temp[i] is not None and temp[i] >= 40),
            "wind_at": first(lambda i: wind[i] is not None and wind[i] > 60)}


# ─── Weather alerts (weatherAlerts, SDS Table 2.3) ───

def _when(t: Optional[datetime], now: datetime, lang: str) -> str:
    if t is None:
        return "اگلے دو دن میں" if lang == "ur" else "in the next two days"
    days = (t.date() - now.date()).days
    if lang == "ur":
        return "آج" if days <= 0 else ("کل" if days == 1 else "پرسوں")
    return "today" if days <= 0 else ("tomorrow" if days == 1 else "the day after tomorrow")


def _when_span(t: Optional[datetime], end: Optional[datetime], now: datetime, lang: str) -> str:
    """_whenSpan: "today", or "today and tomorrow" when the rain runs past midnight."""
    a = _when(t, now, lang)
    if t is None or end is None or end.date() == t.date():
        return a
    return f"{a} اور {_when(end, now, lang)}" if lang == "ur" else f"{a} and {_when(end, now, lang)}"


RAIN_AHEAD_MM = 5.0   # kRainAheadMm: the level at which irrigation is held back (FR3.2)
MONTH_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTH_UR = ["جنوری", "فروری", "مارچ", "اپریل", "مئی", "جون", "جولائی", "اگست", "ستمبر", "اکتوبر", "نومبر", "دسمبر"]


def weather_alerts(o: dict, rules: dict, now_utc: datetime, spec: Optional[dict] = None, stage: Optional[dict] = None,
                   crop_id: Optional[str] = None) -> list[dict]:
    """One alert per kind for the whole window, dated at the first hour the threshold is crossed. No spec/stage =
    area-wide (key `all`; no dry-spell alert, which needs a growing crop)."""
    now, key = o["now"], crop_key(crop_id)
    until = now_utc + timedelta(hours=rules["window_hours"])
    crop_en = spec["name"]["en"] if spec else "your crop"
    crop_ur = spec["name"]["ur"] if spec else "فصل"
    out: list[dict] = []

    def make(kind, sev, at, title, msg, act):
        out.append({"id": f"{kind}_{ymd(at or now)}_{key}", "crop_id": crop_id, "alert_type": kind, "severity": sev,
                    "title": title, "message": msg, "action": act, "valid_until": until})

    r = rules
    rain = o["max_rain24"]
    if rain > r["rain_24h_mm"]["amber"]:
        mm = str(dround(rain))
        harvest = stage is not None and ((stage["stage"] or {}).get("code") == "harvest" or stage["harvest_due"])
        at, end = o["heavy_at"], o.get("heavy_end")
        make("rain", "red" if rain >= r["rain_24h_mm"]["red"] else "amber", at,
             _t(f"Heavy rain: about {mm} mm {_when_span(at, end, now, 'en')}",
                f"{_when_span(at, end, now, 'ur')} تقریباً {mm} ملی میٹر تیز بارش متوقع"),
             _t(f"About {mm} mm of rain is forecast within a day. Hold irrigation and sprays; open drains so water does not stand.",
                f"ایک دن میں تقریباً {mm} ملی میٹر بارش کی پیشگوئی ہے۔ پانی اور سپرے روک دیں؛ نالیاں کھولیں تاکہ پانی کھڑا نہ ہو۔"),
             _t("Harvest ready produce before the rain and keep it under cover.",
                "جو فصل تیار ہے اسے بارش سے پہلے کاٹ لیں اور ڈھانپ کر رکھیں۔")
             if harvest else _t("If an irrigation is due in the next two days, skip it.",
                                "اگر اگلے دو دن میں پانی لگانا ہے تو نہ لگائیں۔"))

    t_min = o["t_min"]
    if t_min is not None and t_min < r["frost_c"]["amber"]:
        sensitive = spec is not None and spec.get("key") in FROST_SENSITIVE
        red = t_min <= r["frost_c"]["red"] or (sensitive and t_min <= 2)
        c = str(dround(t_min))
        make("frost", "red" if red else "amber", o["frost_at"],
             _t(f"Frost risk: {c}°C {_when(o['frost_at'], now, 'en')}", f"کہر کا خطرہ: {_when(o['frost_at'], now, 'ur')} {c}°C"),
             _t(f"Night temperature may fall to {c}°C. Frost burns leaves and flowers of {crop_en}.",
                f"رات کا درجہ حرارت {c}°C تک گر سکتا ہے۔ کہر {crop_ur} کے پتے اور پھول جلا دیتا ہے۔"),
             _t("Give a light irrigation in the evening before the cold night; do not spray then.",
                "ٹھنڈی رات سے پہلے شام کو ہلکا پانی لگائیں؛ اس وقت سپرے نہ کریں۔"))

    t_max = o["t_max"]
    if t_max is not None and t_max >= r["heat_c"]["amber"]:
        c = str(dround(t_max))
        make("heat", "red" if t_max >= r["heat_c"]["red"] else "amber", o["heat_at"],
             _t(f"Heatwave: {c}°C {_when(o['heat_at'], now, 'en')}", f"شدید گرمی: {_when(o['heat_at'], now, 'ur')} {c}°C"),
             _t(f"Temperature may reach {c}°C. Heat dries the soil fast and can drop flowers.",
                f"درجہ حرارت {c}°C تک جا سکتا ہے۔ گرمی زمین جلد خشک کرتی ہے اور پھول گرا سکتی ہے۔"),
             _t("Irrigate in the evening or early morning; spray only before 10 am.",
                "شام یا صبح سویرے پانی لگائیں؛ سپرے صرف صبح 10 بجے سے پہلے کریں۔"))

    wind = o["wind_max"]
    if wind is not None and wind > r["wind_kmh"]["amber"]:
        k = str(dround(wind))
        make("wind", "red" if wind >= r["wind_kmh"]["red"] else "amber", o["wind_at"],
             _t(f"Strong wind: {k} km/h {_when(o['wind_at'], now, 'en')}", f"تیز ہوا: {_when(o['wind_at'], now, 'ur')} {k} کلومیٹر فی گھنٹہ"),
             _t(f"Winds up to {k} km/h can flatten tall crops, worst on freshly watered fields.",
                f"{k} کلومیٹر فی گھنٹہ تک ہوا اونچی فصل گرا سکتی ہے، خاص طور پر تازہ پانی لگے کھیت میں۔"),
             _t("Do not irrigate or spray until the wind drops.", "ہوا تھمنے تک پانی اور سپرے نہ کریں۔"))

    ds, t_mean = r["dry_spell"], o["tmax_mean14"]
    growing = stage is not None and not stage["planned"] and (stage["stage"] or {}).get("code") != "harvest"
    if growing and o["rain_last14"] <= ds["rain_mm_max"] and t_mean is not None and t_mean >= ds["tmax_mean_min_c"]:
        make("dry", "amber", now,
             _t(f"Dry spell: no rain for {ds['days']} days", f"خشک موسم: {ds['days']} دن سے بارش نہیں ہوئی"),
             _t(f"Hot days (about {dround(t_mean)}°C) and no rain dry the root zone of {crop_en} quickly.",
                f"گرم دن (تقریباً {dround(t_mean)}°C) اور بارش نہ ہونے سے {crop_ur} کی جڑوں کی نمی جلد ختم ہوتی ہے۔"),
             _t("Check soil moisture and do not delay the next irrigation.", "زمین کی نمی دیکھیں اور اگلا پانی دیر سے نہ لگائیں۔"))

    # Rain ahead: the first of the next two days with real rain, as early as the forecast shows it, so watering,
    # sprays and urea can be planned around it. A day that already has the heavy-rain alert gets no second one.
    has_rain = any(a["alert_type"] == "rain" for a in out)
    heavy_day = o["heavy_at"].date() if o["heavy_at"] else None
    ahead = next((d for d in o.get("days") or [] if 1 <= (d["date"] - now.date()).days <= 2 and d["rain"] >= RAIN_AHEAD_MM
                  and not (has_rain and heavy_day == d["date"])), None)
    if ahead:
        dd, mm = ahead["date"], dround(ahead["rain"])
        n = (dd - now.date()).days
        when_en, when_ur = ("tomorrow", "کل") if n == 1 else ("in 2 days", "پرسوں")
        date_en, date_ur = f"{dd.day} {MONTH_EN[dd.month - 1]}", f"{dd.day} {MONTH_UR[dd.month - 1]}"
        out.append({"id": f"rain_ahead_{ymd(dd)}_{key}", "crop_id": crop_id, "alert_type": "rain_ahead",
                    "severity": "amber" if mm >= int(r["rain_24h_mm"]["amber"] // 2) else "green",
                    "title": _t(f"Rain {when_en} ({date_en}): about {mm} mm",
                                f"{when_ur} ({date_ur}) بارش متوقع: تقریباً {mm} ملی میٹر"),
                    "message": _t(f"Plan {crop_en} work around it: do not water the day before, finish any spray or urea "
                                  "at least a day before the rain, and keep the drains open.",
                                  f"{crop_ur} کا کام اس کے حساب سے رکھیں: بارش سے ایک دن پہلے پانی نہ لگائیں، سپرے یا یوریا "
                                  "بارش سے کم از کم ایک دن پہلے مکمل کریں، اور نالیاں کھلی رکھیں۔"),
                    "action": _t("The app moves irrigation that falls on a rainy day by itself.",
                                 "بارش والے دن آنے والا پانی ایپ خود آگے کر دیتی ہے۔"),
                    # local midnight after the rain day, as naive UTC like now_utc
                    "valid_until": now_utc + (datetime.combine(dd + timedelta(days=1), datetime.min.time()) - now)})
    return out


# ─── Pest / disease risk (pestRiskAlerts) ───

def pest_alerts(risks: list[tuple[str, dict]], crop_id: Optional[str], today: date, now_utc: datetime) -> list[dict]:
    out = []
    for key, e in risks[:3]:
        name = e.get("name") or {}
        en, ur = name.get("en") or key.replace("_", " "), name.get("ur") or name.get("en") or key
        why = e.get("why_supports") or {}
        out.append({"id": pest_id(key, today, crop_id), "crop_id": crop_id, "alert_type": "pest", "severity": "amber",
                    "title": _t(f"Weather favours {en}", f"خطرہ: موسم {ur} پھیلنے کے لیے موافق ہے"),
                    "message": _t(why.get("en") or f"Last week's weather suits {en}.",
                                  why.get("ur") or f"پچھلے ہفتے کا موسم {ur} پھیلنے کے لیے موافق رہا ہے۔"),
                    "action": _t("Walk the field and check leaves; scan a suspicious leaf with Disease Detection.",
                                 'کھیت میں جا کر پتے دیکھیں۔ جس پتے پر شک ہو، ایپ میں "بیماری کی پہچان" سے اس کی تصویر جانچیں۔'),
                    "valid_until": now_utc + timedelta(hours=24)})
    return out


# ─── Staleness (staleAlert): nothing logged for the crop for more than `days` ───

def stale_alert(crop_id: str, created_at: datetime, last_action: Optional[datetime], days: int,
                now_utc: datetime, spec: Optional[dict] = None, crop_type: str = "") -> Optional[dict]:
    """Counts from the crop's creation or its latest field action, like the phone. (Not from crops.updated_at: the
    phone re-sends the crop on every stage / health refresh, which would keep the clock at zero.)"""
    last = max(x for x in (created_at, last_action) if x)
    idle = (now_utc - last).days
    if idle <= days:
        return None
    return {"id": stale_id(crop_id, idle), "crop_id": crop_id, "alert_type": "stale", "severity": "amber",
            "title": _t(f"{spec['name']['en'] if spec else crop_type}: advice may be out of date",
                        f"{spec['name']['ur'] if spec else 'فصل'}: مشورہ پرانا ہو سکتا ہے"),
            "message": _t(f"Nothing has been logged for this crop for {idle} days, so advice is based on the calendar only.",
                          f"اس فصل کے لیے {idle} دن سے کچھ درج نہیں ہوا، اس لیے مشورہ صرف کیلنڈر پر مبنی ہے۔"),
            "action": _t("Do a quick disease check or log your last irrigation.",
                          "ایک پتے کی تصویر سے بیماری جانچیں، یا آخری بار لگایا گیا پانی ایپ میں درج کریں۔"),
            "valid_until": None}


# ─── Dated steps (scheduleSteps / scheduleFor, crop_engine.dart) ───
# Every step not done always has a date to act on. A task is a dict:
#   step {id, day, name{en,ur}, detail?}, kind (irrigation | nutrient | spray | care | check | soil),
#   due (the date to do it), state, done_on, planned (its date before a missed deadline or the weather moved it;
#   the farmer's date when they moved it), deadline (planned + due window), reason / mm (weather hold),
#   shift (days moved from the calendar), rain_expected, merged_into (step), closed, moved (farmer's reason), course.
# state: done | due | overdue (missed its deadline, has a new date) | postponed (weather, has a new date) |
#        upcoming | missed (no date of its own: merged_into the next step, or closed too_late | phi | before_tracking).

ACTION_TYPE = {"irrigation": "irrigation", "nutrient": "fertilizer", "spray": "pesticide", "care": "treatment",
               "check": "disease_check", "soil": "fertilizer"}                       # actionTypeOf
REMINDER_KIND = {"irrigation": "irrigation", "nutrient": "fertilizer", "spray": "spray", "care": "care",
                 "check": "check", "soil": "soil"}                                    # reminderKind
RESCHEDULE = "reschedule:"                                                            # kRescheduleNote
OPEN_STATES = ("due", "overdue", "postponed")
CHECK_AFTER_SPRAY_MIN_DAYS = 3                                                        # kCheckAfterSprayMinDays


def is_move(a: dict) -> bool:
    """A farmer moving a step: action `note`, the step's step_id, scheduled_for = the new date."""
    return a.get("type") == "note" and (a.get("notes") or "").startswith(RESCHEDULE)


def _clamp(days: int) -> int:
    return max(-MAX_SCHEDULE_SHIFT_DAYS, min(MAX_SCHEDULE_SHIFT_DAYS, days))


# What the weather allows for one kind (StepWeather): held when rain next 24 h > r24, rain last 48 h >= r48 (reason
# `why48`) or that day's wind > `wind`; the new date is the first day the same limits allow.
def irrigation_weather(rules: dict) -> dict:
    return {"r24": rules["skip_if_rain_next24_mm"], "r48": rules["skip_if_rain_last48_mm"], "why48": "rain_last48",
            "wind": None}


def fertilizer_weather(f: dict) -> dict:
    return {"r24": f["skip_if_rain_next24_mm"], "r48": f["skip_if_rain_last48_mm"], "why48": "waterlogged",
            "wind": None}


def spray_weather(s: dict) -> dict:
    return {"r24": s["rain_max_mm"], "r48": math.inf, "why48": None, "wind": s["wind_max_kmh"]}


def hold_today(w: dict, o: dict) -> tuple[Optional[str], Optional[float]]:
    if o["rain_next24"] > w["r24"]:
        return "rain_next24", o["rain_next24"]
    if o["rain_last48"] >= w["r48"]:
        return w["why48"], o["rain_last48"]
    wind = o["days"][0]["wind_max"] if w["wind"] is not None and o.get("days") else None
    if wind is not None and wind > w["wind"]:
        return "wind", wind
    return None, None


def good_day(w: dict, start: date, o: Optional[dict]) -> date:
    """_goodDay: the first forecast day from `start` within the limits; beyond the forecast, the day after it ends;
    no weather: `start`."""
    days = (o or {}).get("days") or []
    if not days:
        return start
    for i, d in enumerate(days):
        if d["date"] < start:
            continue
        soon = o["rain_next24"] if i == 0 else d["rain"]
        before = o["rain_last48"] if i == 0 else days[i - 1]["rain"] + (days[i - 2]["rain"] if i >= 2 else 0)
        calm = w["wind"] is None or d["wind_max"] is None or d["wind_max"] <= w["wind"]
        if soon <= w["r24"] and before < w["r48"] and calm:
            return d["date"]
    return max(days[-1]["date"] + timedelta(days=1), start)


def _rain_on(w: dict, o: Optional[dict], d: date) -> Optional[float]:
    return next((x["rain"] for x in (o or {}).get("days") or [] if x["date"] == d and x["rain"] > w["r24"]), None)


def schedule_steps(steps: list[dict], start: date, kind: str, actions: list[dict], window: int, today: date,
                   created: date, o: Optional[dict] = None, w: Optional[dict] = None, merge_late: bool = True,
                   last_useful=None, anchors: Optional[dict] = None, follow: Optional[dict] = None,
                   course: Optional[str] = None, closed_after: Optional[str] = None) -> list[dict]:
    """scheduleSteps. actions = this crop's [{type, step_id, completed_at: local date, scheduled_for, notes}], oldest
    first. created = the local date the crop was added. last_useful(step, is_last) -> date | None."""
    typ = ACTION_TYPE[kind]
    out, shift = [], 0
    for i, s in enumerate(steps):
        last = i == len(steps) - 1
        planned = start + timedelta(days=int(s["day"]))
        due = (anchors or {}).get(int(s["day"])) or planned + timedelta(days=shift)
        done = next((a for a in actions if a["type"] == typ and a.get("step_id") == s["id"] and not is_move(a)), None)
        if done:
            out.append(_task(s, kind, due, "done", done_on=done["completed_at"], shift=(due - planned).days,
                             deadline=due + timedelta(days=window), course=course))
            shift = _clamp((done["completed_at"] - planned).days)
            continue
        moves = [a for a in actions if is_move(a) and a.get("step_id") == s["id"] and a.get("scheduled_for")]
        move = moves[-1] if moves else None        # actions are oldest first: the farmer's latest move
        if move:
            due = move["scheduled_for"]
        diff = (due - today).days                  # + future, - past
        when, merged, closed = due, None, None
        if diff > window:
            state = "upcoming"
        elif diff >= -window:
            state = "due"
        else:                                      # past its deadline and not logged
            nxt = None if last else start + timedelta(days=int(steps[i + 1]["day"]) + shift)
            limit = last_useful(s, last) if last_useful else None
            if merge_late and nxt is not None and nxt <= today + timedelta(days=window):
                state, merged, when = "missed", steps[i + 1], nxt
            elif move is None and due < created:   # dated before the crop was added: asked once in the app
                state, closed = "missed", "before_tracking"
            elif limit is not None and today > limit:
                state, closed = "missed", closed_after or "too_late"
            else:
                state, when = "overdue", good_day(w, today, o) if w else today
        reason = mm = None
        if w and o and state in ("due", "overdue"):
            r, rain = hold_today(w, o)
            if r and when <= today:
                reason, mm, state = r, rain, "postponed"
                when = max(good_day(w, today, o), due)
        linked = (follow or {}).get(int(s["day"]))  # given "with" an irrigation that moved: on its new date
        if linked is not None and state not in ("missed", "upcoming"):
            when = linked
        limit = last_useful(s, last) if last_useful else None
        if limit is not None and state != "missed" and when > limit and kind == "spray":
            state, closed = "missed", closed_after or "too_late"
        if state != "missed" and when != planned:  # a new date moves the later steps too, keeping the gaps
            shift = _clamp((when - planned).days)
        rain_then = _rain_on(w, o, when) if w and state not in ("postponed", "missed") else None
        out.append(_task(s, kind, when, state, reason=reason, mm=mm, shift=(due - planned).days, planned=due,
                         deadline=due + timedelta(days=window), rain_expected=rain_then, merged_into=merged,
                         closed=closed, moved=move["notes"][len(RESCHEDULE):] if move else None, course=course))
    for i in range(len(out) - 1, -1, -1):          # folded into the next step: on that step's real date
        if (m := out[i]["merged_into"]) and (target := next((x for x in out if x["step"]["id"] == m["id"]), None)):
            out[i]["due"] = target["due"]
    return out


def _task(step, kind, due, state, done_on=None, reason=None, mm=None, shift=0, planned=None, deadline=None,
          rain_expected=None, merged_into=None, closed=None, moved=None, course=None) -> dict:
    return {"step": step, "kind": kind, "due": due, "state": state, "done_on": done_on, "reason": reason, "mm": mm,
            "shift": shift, "planned": planned or due, "deadline": deadline or due, "rain_expected": rain_expected,
            "merged_into": merged_into, "closed": closed, "moved": moved, "course": course}


def schedule_for(spec: dict, sowing: date, created: date, actions: list[dict], rules: dict, today: date,
                 kind: str = "irrigation", o: Optional[dict] = None, anchors: Optional[dict] = None,
                 follow: Optional[dict] = None) -> list[dict]:
    """scheduleFor: irrigation or fertiliser. A last irrigation is useful until a week before harvest; a last dose for
    `last_dose_useful_days` after its date."""
    irrigation = kind == "irrigation"
    f = rules["fertilizer"]
    harvest_from = sowing + timedelta(days=spec["duration_days"][0])

    def last_useful(s, last):
        if not last:
            return None
        return harvest_from - timedelta(days=7) if irrigation else \
            sowing + timedelta(days=int(s["day"]) + f["last_dose_useful_days"])
    return schedule_steps(spec.get("irrigations" if irrigation else "nutrients") or [], sowing, kind, actions,
                          rules["due_window_days"] if irrigation else f["due_window_days"], today, created, o,
                          irrigation_weather(rules) if irrigation else fertilizer_weather(f),
                          last_useful=last_useful, anchors=anchors, follow=follow)


def next_task(tasks: list[dict]) -> Optional[dict]:
    """The first open step, else the first upcoming one."""
    return next((t for t in tasks if t["state"] in OPEN_STATES), None) or \
        next((t for t in tasks if t["state"] == "upcoming"), None)


# ─── Plant protection (crop_protection.dart; app/data/crop_protection.json) ───

@lru_cache(maxsize=1)
def protection_book() -> Optional[dict]:
    """ProtectionBook with the app's defaults filled in."""
    p = DATA / "crop_protection.json"
    if not p.exists():
        return None
    j = json.loads(p.read_text(encoding="utf-8-sig"))
    return {"spray": {"due_window_days": 2, "rain_max_mm": 2, "wind_max_kmh": 20, **(j.get("spray_rules") or {})},
            "care_window": int((j.get("care_rules") or {}).get("due_window_days", 3)),
            "soil": {"due_window_days": 7, "test_every_years": 3, "test_before_sowing_days": 21,
                     **(j.get("soil_rules") or {})},
            "products": j.get("products") or {},
            "crops": {c: {k: {"sprays": 0, "every_days": 0, "recheck_after_days": 7, "products": [], "care": [],
                              **v, "key": k} for k, v in probs.items()} for c, probs in (j.get("crops") or {}).items()}}


def problem_norm(s: str) -> str:
    """'Yellow Rust' / 'Yellow_Rust' / 'yellow rust' -> 'yellow rust'."""
    return re.sub(r"[_\-\s]+", " ", s).strip().lower()


def find_problem(book: dict, crop_key_: str, label: Optional[str]) -> Optional[dict]:
    if label is None:
        return None
    n = problem_norm(label)
    return next((p for p in (book["crops"].get(crop_key_) or {}).values()
                 if problem_norm(p["key"]) == n or problem_norm(p["name"]["en"]) == n), None)


def _has_sprays(p: dict) -> bool:
    return p["sprays"] > 0 and bool(p["products"])


def _slug(s: str) -> str:
    return re.sub(r"^-|-$", "", re.sub(r"[^a-z0-9]+", "-", s.lower()))


def events_from_actions(actions: list[dict]) -> list[dict]:
    """problemEventsFromActions: a farmer's report or check (disease_check) and the cure sheet (treatment with an
    outcome, no step) as events {at: local datetime, source, label, unsure, healthy, outcome}."""
    out = []
    for a in actions:
        if a["type"] == "disease_check":
            out.append({"at": a["at"], "source": "report" if a.get("notes") == "reported" else "check",
                        "label": a.get("disease"), "healthy": a.get("outcome") == "healthy",
                        "unsure": a.get("disease") is None and a.get("outcome") != "healthy"})
        elif a["type"] == "treatment" and a.get("step_id") is None and a.get("outcome") is not None:
            out.append({"at": a["at"], "source": "outcome", "label": a.get("disease"), "outcome": a["outcome"]})
    return out


class _Course:
    """_Draft: one treatment course while the events are read."""

    def __init__(self, problem: Optional[dict], start: date, source: str, round_: int, previous: Optional[dict]):
        self.problem, self.start, self.source, self.round, self.previous = problem, start, source, round_, previous
        self.status, self.closed_at, self.product = "active", None, None

    @property
    def key(self) -> Optional[str]:
        return self.problem["key"] if self.problem else None

    @property
    def id(self) -> str:
        return f"{_slug(self.problem['key']) if self.problem else 'unclear'}_{ymd(self.start)}"

    def close(self, status: str, at: date):
        self.status, self.closed_at = status, at

    def sprays_done(self, actions: list[dict]) -> int:
        # ponytail: this crop's actions only; the phone counts the farmer's other crops too (same course id only when
        # two crops of one type share the scans), which changes nothing but a rare "healthy" / "not_working" close.
        return sum(1 for a in actions if a["type"] == "pesticide" and (a.get("step_id") or "").startswith(f"spray_{self.id}_"))

    def choices(self, env: dict) -> list[dict]:
        """Medicines allowed from the start (harvest - waiting time not passed), rotated by round, another resistance
        group than last time first."""
        book = env["book"]
        everything = [{**book["products"][i], "id": i} for i in self.problem["products"] if i in book["products"]]
        if not everything:
            return []
        r = (self.round - 1) % len(everything)
        allowed = [p for p in everything[r:] + everything[:r]
                   if env["harvest_from"] - timedelta(days=int(p.get("phi_days") or 0)) >= self.start]
        fresh = [p for p in allowed if self.previous is None or p.get("group") != self.previous.get("group")]
        return fresh + [p for p in allowed if p not in fresh]

    def sprays(self, env: dict) -> list[dict]:
        p = self.problem
        if not p or not _has_sprays(p):
            return []
        ch = self.choices(env)
        self.product = ch[0] if ch else None
        if not self.product:
            return []
        prod, n_all = self.product, p["sprays"]
        steps = [{"id": f"spray_{self.id}_{n}", "day": (n - 1) * p["every_days"], "detail": prod["dose"],
                  "name": _t(f"Spray {prod['name']['en']}", f"{prod['name']['ur']} کا سپرے") if n_all == 1 else
                  _t(f"Spray {n} of {n_all}: {prod['name']['en']}", f"سپرے {n} از {n_all}: {prod['name']['ur']}")}
                 for n in range(1, n_all + 1)]
        until = env["harvest_from"] - timedelta(days=int(prod.get("phi_days") or 0))
        b = env["book"]["spray"]
        return schedule_steps(steps, self.start, "spray", env["actions"], int(b["due_window_days"]), env["today"],
                              env["created"], env["o"], spray_weather(b), merge_late=False,
                              last_useful=lambda s, last: until, course=self.id, closed_after="phi")

    def active_until(self, env: dict) -> date:
        """The day after which seeing it again means it came back."""
        sp = self.sprays(env)
        if not sp:
            return self.start + timedelta(days=self.problem["recheck_after_days"] if self.problem else 3)
        last = next((t for t in reversed(sp) if t["closed"] is None), sp[0])
        return (last["done_on"] or last["due"]) + timedelta(days=CHECK_AFTER_SPRAY_MIN_DAYS)

    def build(self, env: dict, events: list[dict]) -> dict:
        p, hf, tasks = self.problem, env["harvest_from"], []
        common = dict(today=env["today"], created=env["created"], o=env["o"], merge_late=False,
                      last_useful=lambda s, last: hf, course=self.id)
        if p and p["care"]:                       # field work, all in one step, due the day it was found
            tasks += schedule_steps([{"id": f"care_{self.id}", "day": 0,
                                      "name": _t(f"{p['name']['en']}: work in the field", f"{p['name']['ur']}: کھیت میں کام"),
                                      "detail": _t("\n".join(f"• {c['en']}" for c in p["care"]),
                                                   "\n".join(f"• {c['ur']}" for c in p["care"]))}],
                                    self.start, "care", env["actions"], env["book"]["care_window"], **common)
        sp = self.sprays(env)
        tasks += sp
        until = self.active_until(env)            # the check: recheck_after_days after the last spray (or the find)
        check_id = f"check_{self.id}"
        seen = next((e for e in events if e["source"] != "outcome" and
                     (e["at"].date() > self.start if not sp else e["at"].date() >= until)), None)
        name = _t("Scan the leaf again (the last result was not clear)", "پتا دوبارہ اسکین کریں (پچھلا نتیجہ واضح نہیں تھا)") \
            if p is None else _t(f"Check {p['name']['en']} again: scan a leaf", f"{p['name']['ur']} دوبارہ دیکھیں: پتا اسکین کریں")
        detail = _t("Take a clear photo of one leaf in daylight. If it is still unclear, ask ZaraiDost or your agriculture officer.",
                    "دن کی روشنی میں ایک پتے کی صاف تصویر لیں۔ پھر بھی واضح نہ ہو تو زرعی دوست یا محکمہ زراعت کے افسر سے پوچھیں۔") \
            if p is None else _t("Healthy: the treatment ends. Still there: the next round uses a medicine from another group.",
                                 "صحت مند: علاج مکمل۔ بیماری باقی: اگلی بار دوسرے گروپ کی دوا دی جائے گی۔")
        acts = env["actions"] + ([{"type": "disease_check", "step_id": check_id, "completed_at": seen["at"].date()}]
                                 if seen else [])
        tasks += schedule_steps([{"id": check_id, "day": p["recheck_after_days"] if p else 0, "name": name, "detail": detail}],
                                self.start if not sp else until - timedelta(days=CHECK_AFTER_SPRAY_MIN_DAYS),
                                "check", acts, 3, **common)
        status = self.status
        if status == "active" and all(t["state"] == "done" or t["closed"] for t in tasks):
            status = "finished"
        return {"id": self.id, "problem": p, "start": self.start, "source": self.source, "round": self.round,
                "product": self.product, "status": status, "closed_at": self.closed_at,
                "too_close": bool(p and _has_sprays(p) and not self.product),
                "tasks": [t for t in tasks if status == "active" or t["state"] == "done"]}


def protection_courses(crop: dict, spec: dict, book: dict, events: list[dict], today: date,
                       o: Optional[dict] = None) -> list[dict]:
    """protectionCourses: every treatment course of the crop this season, oldest first. events = scans and the
    farmer's reports / checks / cure sheets ({at: local datetime, source, label, unsure, healthy, outcome})."""
    day0 = crop["sowing"]
    env = {"book": book, "actions": crop["actions"], "today": today, "created": crop["created"], "o": o,
           "harvest_from": day0 + timedelta(days=spec["duration_days"][0])}
    evs = sorted((e for e in events if e["at"].date() >= day0), key=lambda e: e["at"])
    drafts: list[_Course] = []

    def open_(p, at, source):
        k = p["key"] if p else None
        prev = next((d.product for d in reversed(drafts) if d.key == k and d.product), None)
        return _Course(p, at, source, sum(1 for d in drafts if d.key == k) + 1, prev)

    for e in evs:
        at = e["at"].date()
        if e["source"] == "outcome":
            for d in [d for d in drafts if d.status == "active" and d.start <= at]:
                if e.get("outcome") == "cured":
                    d.close("cured", at)
                elif e.get("outcome") in ("same", "worse") and d.problem and d.sprays_done(env["actions"]) > 0:
                    d.close("not_working", at)
                    drafts.append(open_(d.problem, at, "outcome"))
            continue
        if e.get("healthy"):
            # one healthy leaf right after a diagnosis proves little: it closes a course once a spray was given,
            # or when there is nothing to spray, or from the check date on
            for d in [d for d in drafts if d.status == "active" and d.start < at]:
                p = d.problem
                check_due = d.start + timedelta(days=p["recheck_after_days"] if p else 0)
                if p is None or not _has_sprays(p) or d.sprays_done(env["actions"]) > 0 or at >= check_due:
                    d.close("healthy", at)
            continue
        p = None if e.get("unsure") else find_problem(book, spec["key"], e.get("label"))
        if p is None:
            if not any(d.problem is None and d.status == "active" for d in drafts):
                drafts.append(open_(None, at, e["source"]))
            continue
        running = next((d for d in reversed(drafts) if d.key == p["key"] and d.status == "active"), None)
        if running:
            if at <= running.active_until(env):   # seen again while its course runs: the same infection
                continue
            running.close("finished", at)         # came back after the course: a new round
        drafts.append(open_(p, at, e["source"]))
    return [d.build(env, evs) for d in drafts]


# ─── Soil steps (soilTasks): a soil test when the field has none recent, and the latest report's fixes ───

def _num(v: float) -> str:
    return str(int(v)) if v == round(v) else f"{v:.1f}"


def soil_test_step(late: bool) -> dict:
    """The soil-test step. Normally before sowing; a crop added after sowing can only be tested now (`late`), and the
    text says so, so a date after sowing does not look like a mistake."""
    pre_en, pre_ur = ("Best done before sowing; your crop is already in the field, so test now to set the remaining "
                      "fertiliser. ", "یہ ٹیسٹ بوائی سے پہلے بہتر ہے؛ فصل کھیت میں ہے، اس لیے اب ٹیسٹ کروا کر باقی کھاد طے کریں۔ ")         if late else ("", "")
    return {"id": "soil_test", "day": 0,
            "name": _t("Get a soil test (still useful now)", "مٹی کا ٹیسٹ کروائیں (اب بھی فائدہ مند)") if late
            else _t("Get a soil test before sowing", "بوائی سے پہلے مٹی کا ٹیسٹ کروائیں"),
            "detail": _t(
                pre_en + "Take a soil sample from 8–10 spots of the field (0–15 cm deep), mix it, and take about half a "
                "kilo to a soil lab. Then scan or type the report in Soil Analysis: the fertiliser doses follow it.",
                pre_ur + "کھیت کی 8 سے 10 جگہوں سے (0 سے 15 سینٹی میٹر گہرائی) مٹی لیں، ملا کر تقریباً آدھا کلو مٹی لیبارٹری لے جائیں۔ "
                "پھر رپورٹ مٹی کے تجزیے میں اسکین کریں یا لکھیں: کھاد کی مقدار اسی کے مطابق ہو گی۔")}


def soil_tasks(crop: dict, spec: dict, rules: dict, soil: dict, today: date) -> list[dict]:
    """soil = {last_test: date | None, analysis_id, fixes: [{name, bags_per_acre, kg_per_acre, timing}]} of the crop's
    plot's latest lab analysis ({} when none). The test is logged as a `note` with step_id soil_test (or by a new
    analysis), a fix as `fertilizer` with its step id."""
    day0, added, acts = crop["sowing"], crop["created"], crop["actions"]
    hf = day0 + timedelta(days=spec["duration_days"][0])
    last = soil.get("last_test")
    fresh = last is not None and last >= today - timedelta(days=365 * int(rules["test_every_years"]))
    test_acts = [{**a, "type": "fertilizer"} for a in acts
                 if a["type"] == "note" and a.get("step_id") == "soil_test" and not is_move(a)]
    test_acts += [a for a in acts if is_move(a)]
    if fresh:
        test_acts.append({"type": "fertilizer", "step_id": "soil_test", "completed_at": last})
    window = int(rules["due_window_days"])
    test_start = max(day0 - timedelta(days=int(rules["test_before_sowing_days"])), added)
    out = schedule_steps([soil_test_step(test_start > day0)], test_start,
                         "soil", test_acts, window, today, crop["created"], merge_late=False,
                         last_useful=lambda s, l: hf)
    fixes = soil.get("fixes") or []
    if fixes:
        short = re.sub(r"[^A-Za-z0-9]", "", soil.get("analysis_id") or "report")[:8]
        steps = []
        for i, f in enumerate(fixes):
            parts = []
            if f.get("bags_per_acre") is not None:
                parts.append((f"{_num(f['bags_per_acre'])} bags per acre", f"{_num(f['bags_per_acre'])} بوری فی ایکڑ"))
            elif f.get("kg_per_acre") is not None:
                parts.append((f"{_num(f['kg_per_acre'])} kg per acre", f"{_num(f['kg_per_acre'])} کلو فی ایکڑ"))
            if (timing := (f.get("timing") or "").strip()):
                parts.append((timing, timing))
            steps.append({"id": f"soil_fix_{i + 1}_{short}", "day": 0,
                          "name": _t(f"Soil report: {f['name']}", f"مٹی کی رپورٹ: {f['name']}"),
                          "detail": _t(" · ".join(x[0] for x in parts), " · ".join(x[1] for x in parts)) if parts else None})
        out += schedule_steps(steps, max([day0, added] + ([last] if last else [])), "soil", acts, window, today,
                              crop["created"], merge_late=False, last_useful=lambda s, l: hf - timedelta(days=14))
    return out


def crop_tasks(crop: dict, spec: dict, rules: dict, today: date, o: Optional[dict] = None) -> dict:
    """The dated steps of buildDashboard. crop = {id, crop_type, sowing, created: local date, actions, events, soil}."""
    sowing, created, acts = crop["sowing"], crop["created"], crop["actions"]
    irr = schedule_for(spec, sowing, created, acts, rules, today, "irrigation", o)
    anchors = {int(t["step"]["day"]): t["done_on"] or t["planned"] for t in irr}   # fertiliser "with" an irrigation
    follow = {int(t["step"]["day"]): t["due"] for t in irr
              if not t["done_on"] and t["state"] != "missed" and t["due"] != t["planned"]}
    nut = schedule_for(spec, sowing, created, acts, rules, today, "nutrient", o, anchors, follow)
    book = protection_book()
    courses = protection_courses(crop, spec, book, list(crop.get("events") or []) + events_from_actions(acts),
                                 today, o) if book else []
    soil = soil_tasks(crop, spec, book["soil"], crop.get("soil") or {}, today) if book else []
    return {"irrigations": irr, "nutrients": nut, "courses": courses, "soil": soil,
            "protection": [t for c in courses if c["status"] == "active" for t in c["tasks"]]}


# ─── Step reminders (taskReminders / _reminder / _foldedOrClosed, crop_notify.dart) ───

MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTHS_UR = ["جنوری", "فروری", "مارچ", "اپریل", "مئی", "جون", "جولائی", "اگست", "ستمبر", "اکتوبر", "نومبر", "دسمبر"]
DO = {"irrigation": ("Water the field", "کھیت کو پانی لگائیں"), "nutrient": ("Apply it", "کھاد ڈالیں"),
      "spray": ("Spray it on a calm, dry morning or evening", "پرسکون اور خشک صبح یا شام کو سپرے کریں"),
      "care": ("Do it", "یہ کام کریں"), "check": ("Scan a leaf", "پتا اسکین کریں"), "soil": ("Do it", "یہ کام کریں")}


def _on_day(d: date, today: date) -> dict:
    """'today', 'tomorrow' or 'on 12 Dec'."""
    n = (d - today).days
    if n == 0:
        return _t("today", "آج")
    if n == 1:
        return _t("tomorrow", "کل")
    return _t(f"on {d.day} {MONTHS_EN[d.month - 1]}", f"{d.day} {MONTHS_UR[d.month - 1]} کو")


def late_days(t: dict, today: date) -> int:
    """Days past its (planned) date without being logged."""
    return 0 if t["state"] == "done" else max((today - t["planned"]).days, 0)


def _alert(t: dict, crop_id: str, kind: str, suffix: str, severity: str, title: dict, message: dict,
           today_start: datetime) -> dict:
    return {"id": task_id(kind, t["step"]["id"], crop_id, suffix), "crop_id": crop_id, "alert_type": kind,
            "severity": severity, "title": title, "message": message, "action": None,
            "valid_until": today_start + timedelta(days=1)}


def task_reminder(spec: dict, crop_id: str, t: Optional[dict], today: date, today_start: datetime) -> Optional[dict]:
    """_reminder: green `_soon` the day before, amber on the date, amber `_missed` the day after, `_late<n>` every 3 days (soil: 7) while not
    logged (past the deadline: with its new date), green `_postponed` when the weather holds it. `_m<date>` after
    the crop key when the farmer moved it."""
    if t is None:
        return None
    days, state = (t["due"] - today).days, t["state"]
    soon = state != "postponed" and days == 1 and state != "overdue"
    if state not in OPEN_STATES and not soon:
        return None
    if state == "due" and days > 1:              # "due" spans ±window; remind the day before and from the date on
        return None
    kind, k = REMINDER_KIND[t["kind"]], t["kind"]
    cen, cur = spec["name"]["en"], spec["name"]["ur"]
    step, dose = t["step"]["name"], t["step"].get("detail")
    den, dur = (f" {dose['en']}", f" {dose['ur']}") if dose else ("", "")
    postponed = state == "postponed"
    mm = dround(t["mm"] or 0)
    late = late_days(t, today)
    is_late = not postponed and late > 0
    nudge = late // (7 if k == "soil" else NUDGE_EVERY_DAYS) if is_late else 0
    suffix = (f"_m{ymd(t['planned'])}" if t["moved"] else "") + \
        ("_soon" if soon else "_postponed" if postponed else f"_late{nudge}" if nudge > 0 else "_missed" if is_late else "")
    do_en, do_ur = DO[k]
    on, by = _on_day(t["due"], today), _on_day(t["deadline"], today)
    if postponed and k != "irrigation":
        title = _t(f"{cen}: spray postponed", f"{cur}: سپرے ابھی نہ کریں") if k == "spray" else \
            _t(f"{cen}: fertiliser postponed", f"{cur}: کھاد ابھی نہ ڈالیں")
        why = {"wind": _t(f"Strong wind (about {mm} km/h) would blow the spray away.",
                          f"تیز ہوا (تقریباً {mm} کلومیٹر فی گھنٹہ) سپرے اڑا دے گی۔"),
               "waterlogged": _t(f"About {mm} mm of rain fell in two days; the field is too wet.",
                                 f"دو دن میں تقریباً {mm} ملی میٹر بارش ہوئی؛ کھیت بہت گیلا ہے۔")}.get(
            t["reason"], _t(f"About {mm} mm of rain is expected within a day and would wash it off.",
                            f"ایک دن میں تقریباً {mm} ملی میٹر بارش متوقع ہے جو اسے بہا لے جائے گی۔"))
        message = _t(f"{why['en']} Skip {step['en']} for now. New date: {on['en']}.",
                     f"{why['ur']} ابھی {step['ur']} نہ کریں۔ نئی تاریخ: {on['ur']}۔")
    elif postponed:
        title = _t(f"{cen}: irrigation postponed", f"{cur}: پانی ابھی نہ لگائیں")
        message = _t(f"About {mm} mm of rain fell in the last two days. Skip {step['en']} for now. New date: {on['en']}.",
                     f"پچھلے دو دن میں تقریباً {mm} ملی میٹر بارش ہوئی۔ ابھی {step['ur']} نہ لگائیں۔ نئی تاریخ: {on['ur']}۔") \
            if t["reason"] == "rain_last48" else \
            _t(f"About {mm} mm of rain is expected within a day. Skip {step['en']} and save water. New date: {on['en']}.",
               f"ایک دن میں تقریباً {mm} ملی میٹر بارش متوقع ہے۔ {step['ur']} نہ لگائیں، پانی بچائیں۔ نئی تاریخ: {on['ur']}۔")
    elif soon:
        title = _t(f"{cen}: {step['en']} tomorrow", f"{cur}: کل {step['ur']} کا دن ہے")
        message = _t("Get ready for tomorrow." + den, "کل کے لیے تیاری کر لیں۔" + dur)
    elif state == "overdue":
        title = _t(f"{cen}: {step['en']} missed its deadline", f"{cur}: {step['ur']} کی آخری تاریخ گزر گئی")
        message = _t(f"It was due by {by['en']}. New date: {on['en']}. {do_en} then and mark it done; the next dates "
                     "move with it. If you already did it, mark it done with the real date.",
                     f"یہ {by['ur']} تک ہونا تھا۔ نئی تاریخ: {on['ur']}۔ اس دن {do_ur} اور ایپ میں درج کریں؛ اگلی تاریخیں "
                     "بھی اسی حساب سے بدل جائیں گی۔ اگر پہلے کر چکے ہیں تو اصل تاریخ کے ساتھ درج کریں۔")
    elif is_late:
        title = _t(f"{cen}: {step['en']} was due yesterday", f"{cur}: {step['ur']} کل ہونا تھا") if late == 1 else \
            _t(f"{cen}: {step['en']} is {late} days late", f"{cur}: {step['ur']} میں {late} دن کی تاخیر")
        message = _t(f"{do_en} by {by['en']} at the latest, then mark it done in the app. If you already did, mark it "
                     "done so the next dates are set correctly.",
                     f'زیادہ سے زیادہ {by["ur"]} تک {do_ur}، پھر ایپ میں "کام ہو گیا" دبائیں۔ اگر پہلے کر چکے ہیں تو بھی '
                     "درج کریں تاکہ اگلی تاریخیں درست ہو جائیں۔")
    elif t["moved"]:
        title = _t(f"{cen}: {step['en']} is due today", f"{cur}: آج {step['ur']} کا دن ہے")
        message = _t(f"This is the new date you chose. {do_en} and mark it done in the app." + den,
                     f'یہ آپ کی چنی ہوئی نئی تاریخ ہے۔ {do_ur} اور ایپ میں "کام ہو گیا" دبائیں۔' + dur)
    else:
        title = _t(f"{cen}: {step['en']} is due today", f"{cur}: آج {step['ur']} کا دن ہے")
        message = _t(f"{do_en} and mark it done in the app." + den, f'{do_ur} اور ایپ میں "کام ہو گیا" دبائیں۔' + dur)
    return _alert(t, crop_id, kind, suffix, "green" if postponed or soon else "amber", title, message, today_start)


def folded_or_closed(spec: dict, crop_id: str, t: dict, today: date, today_start: datetime) -> Optional[dict]:
    """_foldedOrClosed: one note when a step stops having its own date: folded into the next one (amber `_merged`,
    while that step is between 3 days ago and 7 days ahead), or too late / too close to harvest (green `_closed`,
    within 14 days of its date)."""
    if t["state"] != "missed":
        return None
    kind = REMINDER_KIND[t["kind"]]
    cen, cur, step = spec["name"]["en"], spec["name"]["ur"], t["step"]["name"]
    if (target := t["merged_into"]):
        days = (t["due"] - today).days
        if days < -3 or days > 7:
            return None
        on = _on_day(t["due"], today)
        return _alert(t, crop_id, kind, "_merged", "amber",
                      _t(f"{cen}: {step['en']} was missed", f"{cur}: {step['ur']} رہ گیا"),
                      _t(f"Its time has passed and the next one is due, so do it together with {target['name']['en']} "
                         f"{on['en']}. Do not do it twice. If you already did it, mark it done.",
                         f"اس کا وقت گزر گیا اور اگلا کام آ گیا ہے، اس لیے اسے {target['name']['ur']} کے ساتھ {on['ur']} "
                         'کریں۔ دو بار نہ کریں۔ اگر کر چکے ہیں تو ایپ میں "کام ہو گیا" دبائیں۔'), today_start)
    if t["closed"] in ("too_late", "phi"):
        if (today - t["planned"]).days > 14:
            return None
        if t["closed"] == "phi":
            return _alert(t, crop_id, kind, "_closed", "green", _t(f"{cen}: do not spray now", f"{cur}: اب سپرے نہ کریں"),
                          _t(f"{step['en']}: harvest is too close for this medicine's waiting time. Do not spray it; "
                             "ask ZaraiDost what is safe now.",
                             f"{step['ur']}: اس دوا کے انتظار کے وقت کے لحاظ سے کٹائی بہت قریب ہے۔ یہ سپرے نہ کریں؛ "
                             "زرعی دوست سے پوچھیں کہ اب کیا محفوظ ہے۔"), today_start)
        return _alert(t, crop_id, kind, "_closed", "green",
                      _t(f"{cen}: too late for {step['en']}", f"{cur}: {step['ur']} کا وقت نکل گیا"),
                      _t("It no longer helps the crop this season. Follow the next steps in the plan.",
                         "اس سیزن میں اب اس کا فائدہ نہیں۔ منصوبے کے اگلے کام کریں۔"), today_start)
    return None


def task_reminders(spec: dict, crop_id: str, tasks: dict, today: date, today_start: datetime) -> list[dict]:
    """taskReminders: the next water and fertiliser step, every open spray / field work / check / soil step, and one
    note for each step folded or closed: nothing goes quiet without the farmer being told."""
    every = tasks["irrigations"] + tasks["nutrients"] + tasks["protection"] + tasks["soil"]
    cands = [next_task(tasks["irrigations"]), next_task(tasks["nutrients"]), *tasks["protection"], *tasks["soil"]]
    out = [task_reminder(spec, crop_id, t, today, today_start) for t in cands]
    out += [folded_or_closed(spec, crop_id, t, today, today_start) for t in every]
    return [a for a in out if a]


def harvest_reminders(spec: dict, crop_id: str, st: Optional[dict], today_start_utc: datetime) -> list[dict]:
    """Green once when the harvest window opens; amber weekly once past the longest duration and not harvested."""
    if st is None or not st["harvest_due"]:
        return []
    key, dmax = crop_key(crop_id), spec["duration_days"][1]
    en, ur = spec["name"]["en"], spec["name"]["ur"]
    if st["overdue"]:
        week = (st["day"] - dmax) // 7
        return [{"id": f"harvest_overdue_{key}_{week}", "crop_id": crop_id, "alert_type": "harvest", "severity": "amber",
                 "title": _t(f"{en}: past harvest time", f"{ur}: کٹائی کا وقت گزر رہا ہے"),
                 "message": _t(f'Day {st["day"]} of {dmax}. Harvest soon. If you already have, tap "Mark harvested" so reminders stop.',
                               f'بوائی کو {st["day"]} دن ہو گئے (مدت {dmax} دن)۔ جلد کٹائی کریں۔ اگر کٹائی ہو چکی ہے تو "کٹائی ہو گئی" دبائیں تاکہ یاد دہانیاں بند ہوں۔'),
                 "action": None, "valid_until": today_start_utc + timedelta(days=7)}]
    return [{"id": f"harvest_open_{key}", "crop_id": crop_id, "alert_type": "harvest", "severity": "green",
             "title": _t(f"{en}: harvest window is open", f"{ur}: کٹائی کا وقت شروع"),
             "message": _t("Your crop has reached harvest age. Check that it is ready, avoid cutting before rain, then mark it harvested.",
                           'فصل کٹائی کی عمر کو پہنچ گئی ہے۔ دیکھیں کہ فصل تیار ہے۔ بارش آنے والی ہو تو کٹائی بارش گزرنے تک روک لیں۔ '
                           'کٹائی کے بعد "کٹائی ہو گئی" دبائیں۔'),
             "action": None, "valid_until": today_start_utc + timedelta(days=3)}]


# ─── Locations ───

@lru_cache(maxsize=1)
def district_coords() -> dict:
    """{'lahore': (lat, lng)}; keys are lowercase letters only (same file the phone uses)."""
    raw = json.loads((DATA / "district_coords.json").read_text(encoding="utf-8"))["coords"]
    return {k: (v[0], v[1]) for k, v in raw.items()}


def district_centre(district: Optional[str]) -> tuple[float, float]:
    return district_coords().get(re.sub(r"[^a-z]", "", (district or "").lower()), PUNJAB_CENTRE)


# ─── Push policy (pickNotifications / notificationCandidates) ───

RANK = {"red": 0, "amber": 1, "green": 2}


# kDeadlineTypes: reminders the farmer asked for (and the rain heads-up): never dropped by the daily cap.
DEADLINE_TYPES = {"irrigation", "fertilizer", "spray", "care", "check", "soil", "harvest", "rain_ahead"}


def is_quiet(hour_pkt: int) -> bool:
    """21:00–06:00 Pakistan time: only red is pushed."""
    return hour_pkt >= 21 or hour_pkt < 6


def weather_event(alert_id: str) -> str:
    """frost_20261218_3f1c2a9b -> frost_20261218: the same weather event on another crop of the farmer."""
    return alert_id.rsplit("_", 1)[0]


def select_pushes(alerts: list[dict], quiet: bool, sent_today: int, cap: int = 3,
                  pushed_events: frozenset = frozenset()) -> tuple[list[dict], list[dict]]:
    """alerts = unpushed, undismissed, still-valid alerts of one farmer -> (push now, covered). Red first, then
    amber, then green, newest first. Red is never limited; amber/green wait out quiet hours, and stop at `cap` per day
    (`sent_today` already counted) unless they are deadline reminders (DEADLINE_TYPES). A weather event already pushed for another of the farmer's crops (now or
    earlier, `pushed_events`) is not pushed again: it is returned as `covered` so the job can mark it handled."""
    ordered = sorted(alerts, key=lambda a: (RANK.get(a["severity"], 2), -a["created_at"].timestamp()))
    out, covered, room = [], [], 0 if quiet else max(cap - sent_today, 0)
    events = set(pushed_events)
    for a in ordered:
        weather = push_type(a["alert_type"]) == "weather_alert"
        if weather and weather_event(a["id"]) in events:
            covered.append(a)
            continue
        if a["severity"] == "red" or (not quiet and a["alert_type"] in DEADLINE_TYPES):
            out.append(a)
        elif room > 0:
            out.append(a)
            room -= 1
        else:
            continue
        if weather:
            events.add(weather_event(a["id"]))
    return out, covered


def build_push(alert: dict) -> dict:
    """FCM pieces for one alert, English then Urdu (app team's 07-bilingual-notifications; body = message, then the
    action on a new line, per language). `tag` = alert id and `channel_id` make the phone's own notification of the
    same alert replace this one instead of duplicating it (frontend FCM guide §4)."""
    texts = {}
    for lang in ("en", "ur"):
        texts[f"title_{lang}"] = _pick(alert["title"], lang)
        texts[f"body_{lang}"] = _pick(alert["message"], lang) + (
            "\n" + _pick(alert["action"], lang) if alert.get("action") else "")
    title, body = bilingual(**texts)
    data = {"type": push_type(alert["alert_type"]), "alert_id": alert["id"], "severity": alert["severity"], **texts}
    if alert.get("crop_id"):
        data["crop_id"] = str(alert["crop_id"])
    return {"title": title, "body": body, "data": data,
            "android": {"priority": "high", "notification": {"tag": alert["id"], "channel_id": "crop_alerts"}}}


def _pick(d, lang: str) -> str:
    """{en, ur} -> text for `lang`, falling back to ur then en; plain strings pass through."""
    if not isinstance(d, dict):
        return str(d)
    return d.get(lang) or d.get("ur") or d.get("en", "")


# ─── Pest-risk weather features (weather_features.dart), from Open-Meteo hourly wall-clock times ───

def hours_from_open_meteo(j: dict) -> list[tuple]:
    """-> [(time, temp, rh, rain, wind)] oldest first; hours without temp or rh are skipped (weather_features.dart)."""
    h = j["hourly"]
    out = []
    for i, t in enumerate(h["time"]):
        temp, rh = h["temperature_2m"][i], h["relative_humidity_2m"][i]
        if temp is None or rh is None:
            continue
        out.append((datetime.fromisoformat(t), float(temp), float(rh),
                    float(h["precipitation"][i] or 0), float(h["wind_speed_10m"][i] or 0)))
    return out


def _is_wet(r) -> bool:
    return r[2] >= 90 or r[3] >= 0.1


def _past(rows, now, hours):
    return [r for r in rows if r[0] <= now and now - r[0] < timedelta(hours=hours)]


def features(rows: list[tuple], now: datetime) -> tuple[dict, list[tuple]]:
    """Port of WeatherFeatures.compute. -> (values, past7 rows). values is {} when < 120 h of the last 7 days exist."""
    past7, past14 = _past(rows, now, 168), _past(rows, now, 336)
    v: dict[str, float] = {}
    if len(past7) < 120:
        return v, past7

    def mean(x):
        return sum(x) / len(x) if x else math.nan

    temps = [r[1] for r in past7]
    v["temp_mean_7d"], v["temp_min_7d"], v["temp_max_7d"] = mean(temps), min(temps), max(temps)
    v["rh_mean_7d"] = mean([r[2] for r in past7])
    v["rh90_hours_7d"] = float(sum(r[2] >= 90 for r in past7))
    v["rh85_hours_7d"] = float(sum(r[2] > 85 for r in past7))
    v["wet_hours_7d"] = float(sum(_is_wet(r) for r in past7))
    v["rain_mm_7d"] = sum(r[3] for r in past7)
    v["rain_mm_14d"] = sum(r[3] for r in past14)
    v["wind_max_7d"] = max(r[4] for r in past7)

    today = now.date()
    days = []
    for k in range(7, 0, -1):
        d = today - timedelta(days=k)
        dr = [r for r in rows if r[0].date() == d]
        if len(dr) >= 20:
            days.append(dr)

    def humid(dr):
        return sum(r[2] >= 90 for r in dr) >= 6

    v["tmin_daily_mean_7d"] = mean([min(r[1] for r in dr) for dr in days])
    v["tmax_daily_mean_7d"] = mean([max(r[1] for r in dr) for dr in days])
    v["rain_days_7d"] = float(sum(sum(r[3] for r in dr) >= 1.0 for dr in days))
    v["humid_days_7d"] = float(sum(humid(dr) for dr in days))
    run = best = 0
    for dr in days:  # Hutton: consecutive days with min >= 10 °C and >= 6 h at RH >= 90 %
        run = run + 1 if min(r[1] for r in dr) >= 10 and humid(dr) else 0
        best = max(best, run)
    v["hutton_days_7d"] = float(best)
    return v, past7


def _wet_hours_in_range(past7, lo, hi) -> int:
    return sum(1 for r in past7 if _is_wet(r) and lo <= r[1] <= hi)


def _longest_wet_spell(past7, lo, hi) -> int:
    best = i = 0
    while i < len(past7):
        if not _is_wet(past7[i]):
            i += 1
            continue
        j, total = i, 0.0
        while j < len(past7) and _is_wet(past7[j]) and (
                j == i or (past7[j][0] - past7[j - 1][0]) // timedelta(hours=1) == 1):
            total += past7[j][1]
            j += 1
        n = j - i
        if lo <= total / n <= hi and n > best:
            best = n
        i = j
    return best


def eval_cond(c: dict, v: dict, past7: list) -> bool:
    """Port of DiseaseRules.evalCond. Missing data never fires a rule."""
    if "all" in c:
        return all(eval_cond(x, v, past7) for x in c["all"])
    if "any" in c:
        return any(eval_cond(x, v, past7) for x in c["any"])
    if "f" in c:
        value = v.get(c["f"], math.nan)
    elif "wet_hours" in c:
        value = float(_wet_hours_in_range(past7, *c["wet_hours"]))
    elif "wet_spell" in c:
        value = float(_longest_wet_spell(past7, *c["wet_spell"]))
    else:
        raise ValueError(f"Unknown condition: {c}")
    if math.isnan(value):
        return False
    op, t = c["op"], c["v"]
    if op == ">=":
        return value >= t
    if op == "<=":
        return value <= t
    if op == ">":
        return value > t
    if op == "<":
        return value < t
    if op == "between":
        return t[0] <= value <= t[1]
    raise ValueError(f"Unknown op: {op}")


@lru_cache(maxsize=1)
def disease_rules() -> dict:
    """{crop: [(key, entry)]} in file order, `same_as` resolved like DiseaseRules.parse."""
    raw = json.loads((DATA / "disease_weather_rules.json").read_text(encoding="utf-8-sig"))["crops"]

    def resolve(e):
        ref = e.get("same_as")
        if not ref:
            return e
        crop, key = ref.split("/")
        out = {**resolve(raw[crop][key]), **e}
        out.pop("same_as")
        return out

    return {crop: [(k, resolve(e)) for k, e in classes.items()] for crop, classes in raw.items()}


def risk_watch(crop_type: str, v: dict, past7: list, rules: Optional[dict] = None) -> list[tuple[str, dict]]:
    """Port of DiseaseRules.riskWatch: entries whose `supports` holds. Like the phone, `against` is not checked."""
    if not v:
        return []
    out = []
    for key, e in (rules or disease_rules()).get(crop_type.strip().lower(), []):
        no_link = e.get("fit") == "no_link" or (e.get("supports") is None and e.get("against") is None)
        if e.get("kind", "disease") == "healthy" or no_link or e.get("supports") is None:
            continue
        if eval_cond(e["supports"], v, past7):
            out.append((key, e))
    return out
