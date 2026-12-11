"""Yield estimate (rule-based, pure: no DB, no network). Data + sources: app/data/yield_model.json,
design + research: .dev/modules/crop-advisory/yield-estimate.md.

estimate = baseline kg/acre x product of (1 - loss) for each thing that went right or wrong this season:
  sowing date vs the calendar window, irrigations, fertiliser doses, diseases / pests (treatment course quality),
  soil report (salt, P, K, organic matter, pH, sodicity), heat at the sensitive stage, frost, crop health flag.
Steps not yet due count as done on time (the "if you follow the plan" figure) and are listed in `at_stake` with what
skipping them would cost. A step that is overdue / missed but not logged is uncertain (the farmer may have done it
and not logged it): it counts `unlogged_weight` in the expected figure, in full in `low`, not at all in `high`.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Optional

from app.services import advisory_logic as L

DATA = Path(__file__).resolve().parent.parent / "data" / "yield_model.json"
OPEN_STATES = ("due", "overdue", "postponed", "upcoming")
PROVINCE_KEYS = {"punjab": "Punjab", "sindh": "Sindh", "kp": "KPK", "kpk": "KPK", "khyber pakhtunkhwa": "KPK",
                 "khyber": "KPK"}
CONF_ORDER = ["low", "medium", "high"]
UNIT_KG = {"kg": 1.0, "kgs": 1.0, "kilo": 1.0, "maund": 40.0, "mann": 40.0, "mund": 40.0, "ton": 1000.0,
           "tonne": 1000.0, "tons": 1000.0, "quintal": 100.0}


@lru_cache(maxsize=1)
def model() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def kg_of(quantity: Optional[float], unit: Optional[str]) -> Optional[float]:
    """A harvest action's quantity in kg (unit kg / maund / ton / quintal); None when unknown."""
    if quantity is None or quantity <= 0:
        return None
    k = UNIT_KG.get((unit or "kg").strip().lower())
    return quantity * k if k else None


def frac(x: float, lo: float, hi: float) -> float:
    """0 up to `lo`, 1 from `hi`, linear between."""
    return 0.0 if x <= lo else 1.0 if x >= hi else (x - lo) / (hi - lo)


def _md(year: int, s: str, after: Optional[date] = None) -> date:
    m, d = int(s[:2]), int(s[3:])
    out = date(year, m, d)
    return out.replace(year=year + 1) if after and out < after else out


def sowing_delay_days(spec: dict, sowing: date, province: Optional[str]) -> Optional[int]:
    """Days after the end of the best sowing window (0 = in or before it). Windows can wrap the new year (onion)
    and a crop can have two (spring / autumn): the nearest one wins."""
    wins = (spec.get("sowing") or {})
    key = PROVINCE_KEYS.get((province or "").strip().lower(), "Punjab")
    ws = wins.get(key) or wins.get("Punjab") or next(iter(wins.values()), None)
    if not ws:
        return None
    best = None
    for w in ws:
        for y in (sowing.year - 1, sowing.year, sowing.year + 1):
            start = _md(y, w["start"])
            best_end = _md(y, w["best_end"], after=start)
            gap = 0 if start <= sowing <= best_end else (start - sowing).days if sowing < start else (sowing - best_end).days
            if best is None or gap < best[0]:
                best = (gap, max(0, (sowing - best_end).days) if sowing > best_end else 0)
    return best[1] if best else None


def _loss(pct: float, certain: Optional[float] = None, **params) -> dict:
    """A factor. `pct` = loss if everything uncertain is real; `certain` = the part that is certain."""
    certain = pct if certain is None else certain
    return {"max_pct": round(pct, 1), "certain_pct": round(certain, 1), "params": params}


def sowing_factor(ym_crop: dict, spec: dict, sowing: date, province: Optional[str]) -> Optional[dict]:
    late = sowing_delay_days(spec, sowing, province)
    if not late:
        return None
    s = ym_crop["sowing"]
    pct = min(s["cap_pct"], late * s["loss_pct_per_day"])
    return {"code": "sowing_late", **_loss(pct, days=late)}


def _rain_near(rain: Optional[dict], d: date, before: int = 3, after: int = 4) -> float:
    return sum(rain.get(d + timedelta(days=i), 0.0) for i in range(-before, after + 1)) if rain else 0.0


def step_factor(code: str, tasks: list[dict], sowing: date, today: date, max_loss: float, grace: int, full: int,
                weights: Optional[tuple], cover_mm: Optional[float], rain: Optional[dict], gates: dict,
                kind_word: str, tracked_from: Optional[date] = None) -> tuple[Optional[dict], dict]:
    """Water or nutrient steps. Returns (factor | None, stats): stats = {done, unlogged, late, pending: [...]}.
    Loss of one step = max_loss x its weight share x lateness fraction (a missed critical one costs most)."""
    wts, rows = [], []
    for t in tasks:
        s = t["step"]
        w = (weights[0] if s.get("critical") else weights[1]) if weights else 1
        wts.append(w)
        rows.append((t, s, w))
    total = sum(wts) or 1
    certain = uncertain = 0.0
    n_bad = n_crit_bad = 0
    stats = {"done": 0, "unlogged": 0, "late": 0, "untracked": 0, "pending": []}
    for t, s, w in rows:
        orig = sowing + timedelta(days=int(s["day"]))
        state, f, sure = t["state"], 0.0, True
        if state in ("missed", "overdue") and tracked_from and orig < tracked_from:
            stats["untracked"] += 1             # dated before the crop was added to the app: nobody could log it
            continue
        if state == "done":
            stats["done"] += 1
            late = (t["done_on"] - orig).days
            f = frac(late, grace, full)
            stats["late"] += f > 0
        elif state == "missed":
            if t.get("closed") == "before_tracking":
                stats["untracked"] += 1
                continue
            f, sure = 1.0, False
            stats["unlogged"] += 1
        elif state == "overdue":
            f, sure = frac((today - orig).days, grace, full), False
            stats["unlogged"] += 1
        else:                                   # due / postponed / upcoming: still to do
            stats["pending"].append((t, s, w, max_loss * w / total))
            continue
        if f and cover_mm and _rain_near(rain, orig) >= cover_mm:
            f *= gates["rain_cover_factor"]     # rain did (part of) the watering
        loss = max_loss * w / total * f
        if not loss:
            continue
        if sure:
            certain += loss
        else:
            uncertain += loss
        n_bad += 1
        n_crit_bad += bool(s.get("critical"))
    if not (certain or uncertain):
        return None, stats
    return {"code": code, **_loss(certain + uncertain, certain, n=n_bad, critical=n_crit_bad, kind=kind_word)}, stats


def _stage_mult(book_stage: dict, spec: dict, sowing: date, at: date) -> float:
    st = L.stage_status(spec, sowing, at)["stage"]
    return book_stage.get(st["code"] if st else "sowing", 1.0)


def _course_loss(c: dict, ym: dict, spec: dict, sowing: date, today: date, pessimistic: bool) -> tuple[float, dict]:
    d = ym["disease"]
    p = c["problem"]
    if p is None:
        return d["unclear_course_pct"], {"name": None, "state": "unclear"}
    potential = d["by_problem_pct"].get(p["key"]) or d["untreated_loss_pct"].get(p.get("kind"), d["untreated_loss_pct"]["unknown"])
    potential *= _stage_mult(d["stage_multiplier"], spec, sowing, c["start"])
    sprays = [t for t in c["tasks"] if t["kind"] == "spray" and not t.get("closed")]
    care = [t for t in c["tasks"] if t["kind"] == "care" and not t.get("closed")]

    def counted(t):             # pending steps count as done; overdue / missed only count when we are optimistic
        return t["state"] == "done" or t["state"] in ("upcoming", "due", "postponed") or (
            not pessimistic and t["state"] in ("overdue", "missed"))

    if sprays:
        cover = sum(1 for t in sprays if counted(t)) / len(sprays)
        first = sprays[0]
        if first["state"] == "done":
            delay = (first["done_on"] - c["start"]).days
        elif first["state"] in ("overdue", "missed") and pessimistic:
            delay = (today - c["start"]).days
        else:
            delay = 0
        timely = 1 - frac(delay, d["first_spray_full_days"], d["first_spray_zero_days"])
        eff = cover * (0.35 + 0.65 * timely)
    elif care:
        eff = 0.6 * sum(1 for t in care if counted(t)) / len(care)
    else:
        eff = 0.0
    if c["status"] in ("cured", "healthy"):
        eff = max(eff, 0.9)
    elif c["status"] == "not_working":
        eff *= 0.5
    keeps = d["treated_keeps_pct"] / 100
    return potential * (1 - (1 - keeps) * eff), {"name": p["name"], "key": p["key"], "state": c["status"]}


def disease_factors(courses: list[dict], health_status: Optional[str], ym: dict, spec: dict, sowing: date,
                    today: date) -> list[dict]:
    """One factor per problem (a repeat round of the same infection keeps the worse figure)."""
    out: dict = {}
    for c in courses or []:
        hi, info = _course_loss(c, ym, spec, sowing, today, True)
        lo, _ = _course_loss(c, ym, spec, sowing, today, False)
        k = info.get("key") or "_unclear"
        if k not in out or hi > out[k][0]:
            out[k] = (hi, min(lo, hi), info)
    res = [{"code": "disease", **_loss(hi, lo, **info)} for hi, lo, info in out.values() if hi >= 0.5]
    if not res:
        pct = ym["disease"]["health_status_pct"].get(health_status or "")
        if pct:
            res.append({"code": "health_flag", **_loss(pct, 0.0, status=health_status)})
    return res


def soil_factors(ym_crop: dict, ym: dict, soil: Optional[dict], fix_done: float) -> list[dict]:
    """soil = {statuses: {p_mgkg: 'Low', ...}, ece, ph, esp, date} from the plot's latest lab analysis."""
    if not soil:
        return []
    s, out = ym["soil"], []
    sal = ym_crop.get("salinity")
    ece = soil.get("ece")
    if sal and ece is not None and ece > sal["threshold"]:
        out.append({"code": "soil_salinity", **_loss(min(70.0, sal["slope"] * (ece - sal["threshold"])), ece=round(ece, 1))})
    st = soil.get("statuses") or {}
    recover = 1 - s["fix_recovers"] * fix_done

    def add(code, pct, **params):
        if pct:
            out.append({"code": code, **_loss(pct * recover, pct * recover, **params)})
    add("soil_phosphorus", {"Low": s["p_low_pct"], "Medium": s["p_medium_pct"]}.get(st.get("p_mgkg"), 0))
    add("soil_potassium", {"Low": s["k_low_pct"], "Medium": s["k_medium_pct"]}.get(st.get("k_mgkg"), 0))
    add("soil_organic", s["om_low_pct"] if st.get("om_pct") == "Low" else 0)
    ph, esp = soil.get("ph"), soil.get("esp")
    if esp is not None and esp > s["sodic_esp"]:
        add("soil_sodic", s["sodic_pct"], esp=round(esp))
    elif ph is not None and ph > 8.5:
        out.append({"code": "soil_ph", **_loss(s["ph_very_high_pct"], ph=round(ph, 1))})
    elif ph is not None and ph > 8.2:
        out.append({"code": "soil_ph", **_loss(s["ph_high_pct"], ph=round(ph, 1))})
    total = sum(f["max_pct"] for f in out)
    if total > s["max_pct"]:                      # one soil can't take more than max_pct, keep proportions
        k = s["max_pct"] / total
        for f in out:
            f["max_pct"], f["certain_pct"] = round(f["max_pct"] * k, 1), round(f["certain_pct"] * k, 1)
    return out


def heat_factor(ym_crop: dict, spec: dict, sowing: date, daily: list[dict]) -> Optional[dict]:
    h = ym_crop.get("heat")
    if not h or not daily:
        return None
    pct, days, worst = 0.0, 0, 0.0
    for r in daily:
        if r.get("tmax") is None or r["date"] < sowing:
            continue
        st = L.stage_status(spec, sowing, r["date"])["stage"]
        if not st or st["code"] not in h["stages"] or r["tmax"] <= h["threshold_c"]:
            continue
        ex = r["tmax"] - h["threshold_c"]
        pct += h["loss_pct_per_day"] + h["per_deg_pct"] * ex
        days += 1
        worst = max(worst, r["tmax"])
    pct = min(h["cap_pct"], pct)
    return {"code": "heat", **_loss(pct, days=days, temp=h["threshold_c"], max=round(worst))} if pct >= 0.5 else None


def frost_factor(crop_key: str, ym: dict, sowing: date, daily: list[dict]) -> Optional[dict]:
    if crop_key not in L.FROST_SENSITIVE or not daily:
        return None
    f, pct, nights = ym["frost"], 0.0, 0
    for r in daily:
        if r.get("tmin") is None or (r["date"] - sowing).days < f["from_day"]:
            continue
        if r["tmin"] <= -2:
            pct += f["hard_loss_per_day_pct"]
        elif r["tmin"] <= 0:
            pct += f["loss_per_day_pct"]
        else:
            continue
        nights += 1
    pct = min(f["cap_pct"], pct)
    return {"code": "frost", **_loss(pct, nights=nights)} if pct >= 0.5 else None


def combine(losses: list[float]) -> float:
    r = 1.0
    for x in losses:
        r *= 1 - max(0.0, min(x, 95.0)) / 100
    return r


def confidence_of(crop_conf: str, stats: dict, sowing_age: int, weather_ok: bool) -> str:
    i = CONF_ORDER.index(crop_conf)
    judged = stats["done"] + stats["unlogged"]
    if judged >= 2 and stats["unlogged"] / judged > 0.5:
        i -= 1
    if not weather_ok and sowing_age > 60:
        i -= 1
    return CONF_ORDER[max(i, 0)]


def estimate(*, crop_key: str, variety: Optional[str], sowing: date, today: date, spec: dict, tasks: dict,
             province: Optional[str], soil: Optional[dict], daily: Optional[list], health_status: Optional[str],
             rain: Optional[dict] = None, tracked_from: Optional[date] = None) -> Optional[dict]:
    """Per-acre estimate and the factors behind it; None for a crop the model has no baseline for."""
    ym = model()
    yc = ym["crops"].get(crop_key)
    if not yc:
        return None
    g = ym["gates"]
    mult = next((m for k, m in (yc.get("variety_mult") or {}).items() if k in (variety or "").lower()), 1.0)
    base, best = yc["baseline_kg_acre"] * mult, yc["best_kg_acre"] * mult
    ww = ym["water_weights"]
    day = (today - sowing).days
    dur = spec["duration_days"][0]
    progress = max(0.0, min(1.0, day / dur))

    factors: list[dict] = []
    if (f := sowing_factor(yc, spec, sowing, province)):
        factors.append(f)
    water, wstats = step_factor("water", tasks["irrigations"], sowing, today, yc["water"]["max_loss_pct"],
                                g["late_grace_days"], g["late_full_days"], (ww["critical"], ww["normal"]),
                                yc["water"]["rain_cover_mm"], rain, g, "irrigation", tracked_from)
    nut, nstats = step_factor("nutrient", tasks["nutrients"], sowing, today, yc["nutrient"]["max_loss_pct"],
                              g["fert_grace_days"], g["fert_full_days"], None, None, rain, g, "fertiliser", tracked_from)
    factors += [x for x in (water, nut) if x]
    factors += disease_factors(tasks["courses"], health_status, ym, spec, sowing, today)
    fixes = [t for t in tasks.get("soil") or [] if str(t["step"]["id"]).startswith("soil_fix_")]
    fix_done = sum(1 for t in fixes if t["state"] == "done") / len(fixes) if fixes else 0.0
    factors += soil_factors(yc, ym, soil, fix_done)
    if daily:
        factors += [x for x in (heat_factor(yc, spec, sowing, daily), frost_factor(crop_key, ym, sowing, daily)) if x]

    w = g["unlogged_weight"]
    exp_losses, lo_losses, hi_losses = [], [], []
    for f in factors:
        sure, mx = f["certain_pct"], f["max_pct"]
        f["loss_pct"] = round(sure + w * (mx - sure), 1)
        exp_losses.append(f["loss_pct"])
        lo_losses.append(mx)
        hi_losses.append(sure)
    keep, keep_lo, keep_hi = (max(g["min_retained"], combine(x)) for x in (exp_losses, lo_losses, hi_losses))

    stats = {k: wstats[k] + nstats[k] for k in ("done", "unlogged", "late", "untracked")}
    weather_ok = bool(daily)
    conf = confidence_of(yc["confidence"], stats, day, weather_ok)
    width = g["spread"][conf] + g["unknown_future_pct"] / 100 * (1 - progress)   # wide early, narrow near harvest
    expected = base * keep
    low = base * (1 - width) * keep_lo
    high = min(best, base * (1 + width * 0.7) * keep_hi)
    expected = max(low, min(expected, high))

    stake = []
    for t, s, wgt, pct in sorted(wstats["pending"] + nstats["pending"], key=lambda r: r[0]["due"]):
        if pct >= 1.0:
            stake.append({"step_id": s["id"], "name": s.get("name"), "kind": t["kind"], "due": t["due"],
                          "state": t["state"], "critical": bool(s.get("critical")),
                          "gain_pct": round(pct * keep, 1), "gain_kg": round(expected * pct / 100)})
    stake = sorted(stake, key=lambda r: ({"overdue": 0, "due": 1, "postponed": 1}.get(r["state"], 2), r["due"]))[:4]

    factors.sort(key=lambda f: -f["loss_pct"])
    return {"baseline_kg": round(base), "best_kg": round(best), "avg_kg": round(yc["avg_kg_acre"] * mult),
            "expected_kg": round(expected), "low_kg": round(low), "high_kg": round(high),
            "retained_pct": round(keep * 100, 1), "progress_pct": round(progress * 100),
            "confidence": conf, "baseline_confidence": yc["confidence"], "factors": factors, "at_stake": stake,
            "tracking": stats, "weather_used": weather_ok, "soil_used": bool(soil), "product": yc["product"],
            "source": yc["source"]}
