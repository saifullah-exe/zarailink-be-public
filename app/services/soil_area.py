"""Module 2 area estimate (FR2.8, Punjab): lookup(lat, lon) -> what the farmer is shown for a location without a lab
report. Stdlib only; data in app/data/soil/ (exported by the research repo's export_backend.py). Every value says where
it came from and how sure it is. Display rules follow the frozen-criteria verdicts in the research repo
(Module 2 ML Model/three_pipelines/reports/REPORT_A_summary.md): soil type from surveys or the A1c map model; pH and
sodic risk only from district surveys (no map number); nutrients from district surveys or the Punjab-wide share."""
from __future__ import annotations

import csv
import gzip
import json
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "soil"
DISCLAIMER = "Area estimate for your location - not a test of your field. Only a lab soil test tells you your field."
# SFRI Guide-V Tables 7 (OM, Olsen P, NH4OAc K): class of a district AVERAGE (FFC atlas) - poor / medium / adequate
SFRI_CUTS = {"om": (0.86, 1.29, True), "p": (7, 14, False), "k": (80, 180, False)}
FFC_EC_CLASS = ((0.5, "normal"), (1.0, "slightly saline"), (1e9, "saline"))   # FFC criteria, EC 1:2.5 (atlas Annex IV)


def sfri_class(k: str, v: float) -> str:
    a, b, le = SFRI_CUTS[k]
    return "poor" if v < a or (le and v == a) else "medium" if v <= b else "adequate"


SOIL_TEXT = {"light": "Sandy loam (light soil)", "medium": "Loam (medium soil)", "heavy": "Clay loam (heavy soil)",
             "light/medium": "Sandy loam to loam"}


@lru_cache(maxsize=1)
def _data():
    meta = json.loads((DATA / "tehsil_grid.json").read_text(encoding="utf-8"))
    grid = gzip.decompress((DATA / "tehsil_grid.bin.gz").read_bytes())      # uint8, row-major
    with open(DATA / "area_tehsil.csv", encoding="utf-8") as f:
        teh = {int(r["unit_id"]): r for r in csv.DictReader(f)}
    d = json.loads((DATA / "area_district.json").read_text(encoding="utf-8"))
    pw = json.loads((DATA / "punjab_wide.json").read_text(encoding="utf-8"))
    return grid, meta, teh, d, pw


def _cell(grid, meta, r, c):
    return grid[r * meta["cols"] + c] if 0 <= r < meta["rows"] and 0 <= c < meta["cols"] else 0


def _tehsil_at(lat: float, lon: float):
    grid, meta, teh, *_ = _data()
    r, c = int((meta["north"] - lat) / meta["step"]), int((lon - meta["west"]) / meta["step"])
    if not (0 <= r < meta["rows"] and 0 <= c < meta["cols"]):
        return None
    uid = _cell(grid, meta, r, c)
    if uid == 0:                                       # border / river pixel: nearest non-zero within ~3 km
        near = [((dr * dr + dc * dc), _cell(grid, meta, r + dr, c + dc)) for dr in range(-3, 4) for dc in range(-3, 4)]
        near = [x for x in near if x[1] > 0]
        if not near:
            return None
        uid = min(near)[1]
    return teh.get(uid)


def _src(sid, d):
    s = d["sources"].get(sid, {})
    return {"id": sid, "n_samples": s.get("n") or None, "period": s.get("period") or None}


def lookup(lat: float, lon: float) -> dict:
    grid, meta, teh, D, pw = _data()
    t = _tehsil_at(lat, lon)
    if t is None:
        return {"available": False, "reason": "outside_punjab",
                "message": "No area estimate is available for this location yet (Punjab only). Get a lab soil test."}
    district = t["district"]
    info = D["districts"].get(district, {})
    f = info.get("facts", {})
    out = {"available": True, "district": district, "tehsil": t["tehsil"], "disclaimer": DISCLAIMER}
    if info.get("via_parent"):
        out["facts_from_parent_district"] = info["via_parent"]
    ffc = f.get("ffc", {})
    min_n = info.get("ffc_min_n", 30)

    def ffc_avg(var, unit):
        v = ffc.get(var)
        return None if not v else {"value": v["value"], "unit": unit, "n_tests": v["n"], "method": v["method"],
                                   "source": _src("S25", D)}

    # soil type: district survey/FAO class (high) > A1c model per tehsil (medium)
    if "texture" in f:
        c = f["texture"]["class"]
        out["soil_type"] = {"class": c, "text": SOIL_TEXT.get(c, c), "confidence": "high", "basis": "survey",
                            "source": _src(f["texture"]["source"], D)}
    elif t.get("a1c_class"):
        out["soil_type"] = {"class": t["a1c_class"], "text": SOIL_TEXT[t["a1c_class"]], "confidence": "medium",
                            "basis": "map_model", "source": {"id": "A1c (SoilGrids 2.0 + HWSD v2, calibrated on 23 surveys)"}}

    # pH / sodicity: survey only; else Punjab-wide statement (no map number)
    if "ph_mean" in f or "sodic" in f or "ph_gt85" in f or "ph_classes" in f:
        out["ph"] = {"basis": "district_survey", "confidence": "medium",
                     "mean": f.get("ph_mean", {}).get("value"),
                     "pct_above_8_5": f.get("ph_gt85", {}).get("pct"),
                     "classes": f.get("ph_classes", []),
                     "district_average": ffc_avg("ph", "pH"),
                     "source": _src((f.get("ph_mean") or f.get("ph_gt85") or f.get("sodic") or f["ph_classes"][0])["source"], D)}
    elif "ph" in ffc:
        out["ph"] = {"basis": "district_average", "confidence": "medium", "district_average": ffc_avg("ph", "pH"),
                     "band": "7.5-8.5 (alkaline)" if 7.5 <= ffc["ph"]["value"] <= 8.5 else
                             ">8.5 (strongly alkaline)" if ffc["ph"]["value"] > 8.5 else "<7.5"}
    else:
        lo, hi = pw["ph_7.5_8.5_range_pct"]
        out["ph"] = {"basis": "punjab_wide", "confidence": "low", "band": "7.5-8.5 (alkaline)",
                     "text": f"In Punjab soil surveys, {lo:.0f}-{hi:.0f} % of fields are pH 7.5-8.5 (alkaline).",
                     "text_params": {"lo": f"{lo:.0f}", "hi": f"{hi:.0f}"}}
    if "sodic" in f:
        s = f["sodic"]
        level = "high" if s["pct"] >= 20 else "medium" if s["pct"] >= 5 else "low"
        out["sodic_risk"] = {"level": level, "pct": s["pct"], "rule": s["rule"], "basis": "district_survey",
                             "source": _src(s["source"], D)}
    else:
        out["sodic_risk"] = {"level": "unknown", "basis": "none",
                             "text": "Sodic (kallar) patches occur in Punjab; no survey for this district - "
                                     "a lab test with pH and SAR/ESP tells you."}

    if "ec" in ffc:
        ec = ffc["ec"]["value"]
        out["salinity_average"] = {**ffc_avg("ec", "dS/m"), "ffc_class": next(c for lim, c in FFC_EC_CLASS if ec < lim)}

    # nutrients: district survey share > FFC district average (>= min_n tests) > Punjab-wide pooled share
    nut = {}
    for k, key, unit in (("om", "om_poor", "%"), ("p", "p_poor", "mg/kg"), ("k", "k_poor", "mg/kg")):
        avg = ffc_avg(k, unit)
        if avg:
            avg["class"] = sfri_class(k, avg["value"])
        if key in f:
            nut[k] = {"pct_low": f[key]["pct"], "basis": "district_survey", "class_rule": f[key]["class"],
                      "source": _src(f[key]["source"], D), "district_average": avg}
        elif avg and (avg["n_tests"] or 0) >= min_n:
            nut[k] = {"pct_low": None, "basis": "district_average", "district_average": avg}
        else:
            nut[k] = {"pct_low": pw[f"{k}_poor_pct"], "basis": "punjab_wide", "n_districts": pw["n_districts"][k],
                      "district_average": avg}
    out["nutrients_low_share"] = nut

    mic = pw.get("micro_low_pct", {})
    if mic:
        out["micronutrients"] = {"basis": "surveys_elsewhere_in_punjab", "low_pct_range": mic,
                                 "text": "Zinc and boron are often low in Punjab soils; ask the lab to test them."}
    rain = float(t["rain_mm"]) if t.get("rain_mm") else None
    out["rainfall"] = {"annual_mm": round(rain) if rain else None, "barani_wheat_class": t.get("barani_rain_class"),
                       "source": {"id": "WorldClim 2.1 bio12 (1970-2000 average)"}}
    out["cotton_zone"] = info.get("cotton_zone")
    return out


def engine_context(area: dict) -> dict:
    """What the lab-advice engine may use from an area estimate (never as if measured)."""
    if not area.get("available"):
        return {}
    ctx = {"district": area["district"], "rainfall_mm": area["rainfall"]["annual_mm"],
           "typical_class": {}}
    if "micronutrients" in area:
        ctx["micro_low_pct"] = area["micronutrients"]["low_pct_range"]
    for k, v in area["nutrients_low_share"].items():
        if v["basis"] == "district_average":
            a = v["district_average"]
            ctx["typical_class"][k] = {"class": a["class"], "pct_low": None, "basis": "district_average",
                                       "average": a["value"], "unit": a["unit"], "n_tests": a["n_tests"]}
        else:
            ctx["typical_class"][k] = {"class": "poor" if v["pct_low"] >= 50 else "medium", "pct_low": v["pct_low"],
                                       "basis": v["basis"]}
    return ctx
