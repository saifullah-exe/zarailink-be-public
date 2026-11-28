"""Pure Module 3 logic (no DB, no network): a line-by-line port of the phone's engine, so a server alert has the
same id, severity and text as the one the phone makes itself. The phone dedupes its notifications and its alert
list by alert id, so any drift here means a farmer gets the same warning twice.

  crop_engine.dart   stageOf, outlookFrom, weatherAlerts, pestRiskAlerts, stageAlert, staleAlert, scheduleFor, nextTask
  crop_notify.dart   taskReminders (irrigation + fertiliser), harvestReminders, reminderIdsFor, pushTypeFor,
                     notificationCandidates (one weather push per event), pickNotifications (cap, quiet hours)
  weather_features.dart + DiseaseRules.riskWatch   pest / disease risk

(app repo, lib/features/crop/engine/ and lib/features/disease_detection/context/). Every number comes from
app/data/crop_calendar.json, a copy of the app's assets/crop_advisory/crop_calendar.json: re-copy it whenever the
app team changes it. RULES below is only the fallback if that file is missing.
"""
import json
import math
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Optional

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
}

PUNJAB_CENTRE = (31.1704, 72.7097)
MAX_SCHEDULE_SHIFT_DAYS = 21      # kMaxScheduleShiftDays
NUDGE_EVERY_DAYS = 3              # kNudgeEveryDays
FROST_SENSITIVE = {"potato", "tomato", "chilli", "gram", "mustard", "onion"}


def push_type(alert_type: str) -> str:
    """pushTypeFor (crop_notify.dart): FCM data.type for an alert type."""
    return {"pest": "pest_alert", "stage": "crop_stage", "stale": "advisory_stale",
            "irrigation": "irrigation_reminder", "fertilizer": "fertilizer_reminder",
            "harvest": "harvest_reminder"}.get(alert_type, "weather_alert")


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
    """taskAlertId: <irrigation|fertilizer>_<step>_<crop key>[_soon|_postponed|_late<n>]."""
    return f"{kind}_{step_id}_{crop_key(crop_id)}{suffix}"


def reminder_ids_for(kind: str, step_id: str, crop_id: str) -> list[str]:
    """reminderIdsFor: every reminder id a step can have, so logging the step clears all of them."""
    return [task_id(kind, step_id, crop_id, s)
            for s in ("", "_soon", "_postponed", *(f"_late{n}" for n in range(1, 5)))]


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

    max24, heavy_at = 0.0, None   # wettest rolling 24 h inside the window
    for k in range(len(ahead)):
        start, s = times[ahead[k]], 0.0
        for jx in ahead[k:]:
            if (times[jx] - start).total_seconds() // 3600 >= 24:
                break
            s += rain[jx] or 0.0
        if s > max24:
            max24 = s
            if s >= heavy_rain_mm and heavy_at is None:
                heavy_at = start

    by_day = defaultdict(list)    # daily max temperature over the last 14 days (days with >= 18 hours)
    for i in last14:
        by_day[times[i].date()].append(i)
    tmaxes = [x for idx in by_day.values() if len(idx) >= 18 for x in [extreme(idx, temp, True)] if x is not None]

    def first(test):
        return next((times[i] for i in ahead if test(i)), None)

    return {"now": now, "rain_next24": sum_rain(ahead24), "rain_last48": sum_rain(last48), "max_rain24": max24,
            "t_min": extreme(ahead, temp, False), "t_max": extreme(ahead, temp, True), "wind_max": extreme(ahead, wind, True),
            "rain_last14": sum_rain(last14), "tmax_mean14": sum(tmaxes) / len(tmaxes) if tmaxes else None,
            "heavy_at": heavy_at,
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
        make("rain", "red" if rain >= r["rain_24h_mm"]["red"] else "amber", o["heavy_at"],
             _t(f"Heavy rain {mm} mm {_when(o['heavy_at'], now, 'en')}", f"{_when(o['heavy_at'], now, 'ur')} {mm} ملی میٹر تیز بارش"),
             _t(f"About {mm} mm of rain is forecast within a day. Hold irrigation and sprays; open drains so water does not stand.",
                f"ایک دن میں تقریباً {mm} ملی میٹر بارش کی پیشگوئی ہے۔ پانی اور سپرے روک دیں؛ نالیاں کھولیں تاکہ پانی کھڑا نہ ہو۔"),
             _t("Harvest ready produce before the rain and keep it under cover.", "تیار فصل بارش سے پہلے کاٹ کر ڈھانپ کر رکھیں۔")
             if harvest else _t("Skip the next irrigation.", "اگلا پانی نہ لگائیں۔"))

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
             _t(f"Dry spell: no rain for {ds['days']} days", f"خشک سالی: {ds['days']} دن سے بارش نہیں"),
             _t(f"Hot days (about {dround(t_mean)}°C) and no rain dry the root zone of {crop_en} quickly.",
                f"گرم دن (تقریباً {dround(t_mean)}°C) اور بارش نہ ہونے سے {crop_ur} کی جڑوں کی نمی جلد ختم ہوتی ہے۔"),
             _t("Check soil moisture and do not delay the next irrigation.", "زمین کی نمی دیکھیں اور اگلا پانی لیٹ نہ کریں۔"))
    return out


# ─── Pest / disease risk (pestRiskAlerts) ───

def pest_alerts(risks: list[tuple[str, dict]], crop_id: Optional[str], today: date, now_utc: datetime) -> list[dict]:
    out = []
    for key, e in risks[:3]:
        name = e.get("name") or {}
        en, ur = name.get("en") or key.replace("_", " "), name.get("ur") or name.get("en") or key
        why = e.get("why_supports") or {}
        out.append({"id": pest_id(key, today, crop_id), "crop_id": crop_id, "alert_type": "pest", "severity": "amber",
                    "title": _t(f"Weather favours {en}", f"موسم {ur} کے لیے سازگار ہے"),
                    "message": _t(why.get("en") or f"Last week's weather suits {en}.",
                                  why.get("ur") or f"پچھلے ہفتے کا موسم {ur} کے لیے موافق ہے۔"),
                    "action": _t("Walk the field and check leaves; scan a suspicious leaf with Disease Detection.",
                                 "کھیت میں جا کر پتے دیکھیں؛ مشکوک پتے کی تصویر بیماری کی پہچان سے جانچیں۔"),
                    "valid_until": now_utc + timedelta(hours=24)})
    return out


# ─── Staleness (staleAlert): nothing logged for the crop for more than `days` ───

def stale_alert(crop_id: str, created_at: datetime, last_action: Optional[datetime], days: int,
                now_utc: datetime) -> Optional[dict]:
    """Counts from the crop's creation or its latest field action, like the phone. (Not from crops.updated_at: the
    phone re-sends the crop on every stage / health refresh, which would keep the clock at zero.)"""
    last = max(x for x in (created_at, last_action) if x)
    idle = (now_utc - last).days
    if idle <= days:
        return None
    return {"id": stale_id(crop_id, idle), "crop_id": crop_id, "alert_type": "stale", "severity": "amber",
            "title": _t("Data may be outdated", "معلومات پرانی ہو سکتی ہیں"),
            "message": _t(f"Nothing has been logged for this crop for {idle} days, so advice is based on the calendar only.",
                          f"اس فصل کے لیے {idle} دن سے کچھ درج نہیں ہوا، اس لیے مشورہ صرف کیلنڈر پر مبنی ہے۔"),
            "action": _t("Do a quick disease check or log your last irrigation.", "بیماری کی جلد جانچ کریں یا آخری پانی درج کریں۔"),
            "valid_until": None}


# ─── Schedule that follows the farmer's logged progress (scheduleFor / nextTask) ───

def schedule_for(spec: dict, sowing: date, actions: list[dict], rules: dict, today: date, kind: str = "irrigation",
                 rain: Optional[tuple[float, float]] = None, anchors: Optional[dict] = None) -> list[dict]:
    """kind 'irrigation' | 'nutrient'. actions = this crop's [{type, step_id, completed_at: local date}], oldest
    first. A step done late / early moves every later step by the same days (±21). `anchors` {calendar day: date}
    pins fertiliser "with" an irrigation to that irrigation's real date. `rain` = (next 24 h, last 48 h) mm or None
    (no weather: never postponed). Each task: {step, kind, due, state, done_on, reason, mm, shift}."""
    steps = spec.get("irrigations" if kind == "irrigation" else "nutrients") or []
    typ = "irrigation" if kind == "irrigation" else "fertilizer"
    mine = [a for a in actions if a.get("type") == typ]
    out, shift = [], 0
    for s in steps:
        planned = sowing + timedelta(days=int(s["day"]))
        due = (anchors or {}).get(int(s["day"])) or planned + timedelta(days=shift)
        moved = (due - planned).days
        done = next((a for a in mine if a.get("step_id") == s["id"]), None)
        if done:
            out.append({"step": s, "kind": kind, "due": due, "state": "done", "done_on": done["completed_at"],
                        "reason": None, "mm": None, "shift": moved})
            shift = max(-MAX_SCHEDULE_SHIFT_DAYS, min(MAX_SCHEDULE_SHIFT_DAYS, (done["completed_at"] - planned).days))
            continue
        diff = (due - today).days  # + future, - past
        if diff > rules["due_window_days"]:
            state = "upcoming"
        elif diff >= -rules["due_window_days"]:
            state = "due"
        elif diff >= -rules["missed_after_days"]:
            state = "overdue"
        else:
            state = "missed"
        reason = mm = None
        if kind == "irrigation" and rain is not None and state in ("due", "overdue"):  # FR3.2
            nxt, last = rain
            if nxt > rules["skip_if_rain_next24_mm"]:
                reason, mm = "rain_next24", nxt
            elif last >= rules["skip_if_rain_last48_mm"]:
                reason, mm = "rain_last48", last
            if reason:
                state = "postponed"
        out.append({"step": s, "kind": kind, "due": due, "state": state, "done_on": None, "reason": reason, "mm": mm,
                    "shift": moved})
    return out


OPEN_STATES = ("due", "overdue", "postponed")


def next_task(tasks: list[dict]) -> Optional[dict]:
    """The first open step, else the first upcoming one."""
    return next((t for t in tasks if t["state"] in OPEN_STATES), None) or \
        next((t for t in tasks if t["state"] == "upcoming"), None)


def anchors_from(irrigations: list[dict]) -> dict:
    """{calendar day: real date} of the irrigations, for the fertiliser schedule."""
    return {int(t["step"]["day"]): t["done_on"] or t["due"] for t in irrigations}


# ─── Deadline reminders (taskReminders / _reminder) ───

def task_reminder(spec: dict, crop_id: str, t: Optional[dict], today: date, today_start_utc: datetime) -> Optional[dict]:
    """Green the day before, amber on the due date, amber `_late<n>` every 3 days while not logged, green
    `_postponed` when FR3.2 holds watering back (fertiliser is never postponed)."""
    if t is None:
        return None
    days = (t["due"] - today).days
    state = t["state"]
    soon = state != "postponed" and days == 1
    if state not in OPEN_STATES and not soon:
        return None
    if state == "due" and days > 1:  # "due" spans ±3 days; remind the day before and from the due date on
        return None
    irrigation = t["kind"] == "irrigation"
    kind = "irrigation" if irrigation else "fertilizer"
    crop_en, crop_ur = spec["name"]["en"], spec["name"]["ur"]
    step = t["step"]["name"]
    dose = t["step"].get("detail")
    late = -days
    postponed = state == "postponed"
    mm = dround(t["mm"] or 0)
    is_late = not postponed and days < 0
    nudge = late // NUDGE_EVERY_DAYS if is_late else 0
    suffix = "_soon" if soon else ("_postponed" if postponed else (f"_late{nudge}" if nudge > 0 else ""))
    do_en = "Water the field" if irrigation else "Apply it"
    do_ur = "کھیت کو پانی لگائیں" if irrigation else "کھاد ڈالیں"
    if postponed:
        title = _t(f"{crop_en}: irrigation postponed", f"{crop_ur}: پانی ابھی نہ لگائیں")
        message = (_t(f"About {mm} mm of rain fell in the last two days. Skip {step['en']} for now.",
                      f"پچھلے دو دن میں تقریباً {mm} ملی میٹر بارش ہوئی۔ ابھی {step['ur']} نہ لگائیں۔")
                   if t["reason"] == "rain_last48" else
                   _t(f"About {mm} mm of rain is expected within a day. Skip {step['en']} and save water.",
                      f"ایک دن میں تقریباً {mm} ملی میٹر بارش متوقع ہے۔ {step['ur']} نہ لگائیں، پانی بچائیں۔"))
    elif soon:
        title = _t(f"{crop_en}: {step['en']} tomorrow", f"{crop_ur}: کل {step['ur']} کا دن ہے")
        message = _t("Get ready for tomorrow." + (f" {dose['en']}" if dose else ""),
                     "کل کے لیے تیاری کر لیں۔" + (f" {dose['ur']}" if dose else ""))
    elif is_late:
        title = _t(f"{crop_en}: {step['en']} is {late} days late", f"{crop_ur}: {step['ur']} میں {late} دن کی تاخیر")
        message = _t(f"{do_en} as soon as you can, then mark it done in the app. If you already did, mark it done so "
                     "the next dates are set correctly.",
                     f'جلد از جلد {do_ur}، پھر ایپ میں "کام ہو گیا" دبائیں۔ اگر پہلے کر چکے ہیں تو بھی درج کریں تاکہ اگلی تاریخیں درست ہو جائیں۔')
    else:
        title = _t(f"{crop_en}: {step['en']} is due today", f"{crop_ur}: آج {step['ur']} کا دن ہے")
        message = _t(f"{do_en} and mark it done in the app." + (f" {dose['en']}" if dose else ""),
                     f'{do_ur} اور ایپ میں "کام ہو گیا" دبائیں۔' + (f" {dose['ur']}" if dose else ""))
    return {"id": task_id(kind, t["step"]["id"], crop_id, suffix), "crop_id": crop_id, "alert_type": kind,
            "severity": "green" if postponed or soon else "amber", "title": title, "message": message, "action": None,
            "valid_until": today_start_utc + timedelta(days=1)}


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
                           'فصل کٹائی کی عمر کو پہنچ گئی ہے۔ دیکھیں کہ تیار ہے، بارش سے پہلے کٹائی سے بچیں، پھر "کٹائی ہو گئی" دبائیں۔'),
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


def is_quiet(hour_pkt: int) -> bool:
    """21:00–06:00 Pakistan time: only red is pushed."""
    return hour_pkt >= 21 or hour_pkt < 6


def weather_event(alert_id: str) -> str:
    """frost_20261218_3f1c2a9b -> frost_20261218: the same weather event on another crop of the farmer."""
    return alert_id.rsplit("_", 1)[0]


def select_pushes(alerts: list[dict], quiet: bool, sent_today: int, cap: int = 3,
                  pushed_events: frozenset = frozenset()) -> tuple[list[dict], list[dict]]:
    """alerts = unpushed, undismissed, still-valid alerts of one farmer -> (push now, covered). Red first, then
    amber, then green, newest first. Red is never limited; amber/green stop at `cap` per day (`sent_today` already
    counted) and wait out quiet hours. A weather event already pushed for another of the farmer's crops (now or
    earlier, `pushed_events`) is not pushed again: it is returned as `covered` so the job can mark it handled."""
    ordered = sorted(alerts, key=lambda a: (RANK.get(a["severity"], 2), -a["created_at"].timestamp()))
    out, covered, room = [], [], 0 if quiet else max(cap - sent_today, 0)
    events = set(pushed_events)
    for a in ordered:
        weather = push_type(a["alert_type"]) == "weather_alert"
        if weather and weather_event(a["id"]) in events:
            covered.append(a)
            continue
        if a["severity"] == "red":
            out.append(a)
        elif room > 0:
            out.append(a)
            room -= 1
        else:
            continue
        if weather:
            events.add(weather_event(a["id"]))
    return out, covered


def build_push(alert: dict, lang: str) -> dict:
    """FCM pieces for one alert. `tag` = alert id and `channel_id` make the phone's own notification of the same
    alert replace this one instead of duplicating it (frontend FCM guide §4)."""
    body = _pick(alert["message"], lang)
    if alert.get("action"):
        body += "\n" + _pick(alert["action"], lang)
    data = {"type": push_type(alert["alert_type"]), "alert_id": alert["id"], "severity": alert["severity"]}
    if alert.get("crop_id"):
        data["crop_id"] = str(alert["crop_id"])
    return {"title": _pick(alert["title"], lang), "body": body, "data": data,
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
