"""Module 2 soil API logic (.dev/api/15-soil-and-plots.md §19.2). Routes stay thin; engine, area estimate, parser and
texts stay pure (soil_engine / soil_area / soil_parse / soil_text)."""
import json
import math
import re
import uuid
from datetime import datetime
from functools import lru_cache
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.farm_plot import FarmPlot
from app.models.soil_analysis import SoilAnalysis
from app.models.user import User
from app.schemas.soil import AdviceIn, AnalysisIn, CropContext, LabInput, Output, ParseIn
from app.services import soil_area, soil_engine, soil_parse, soil_text
from app.services.advisory_logic import district_coords

OVERALL_FROM = ("om_pct", "p_mgkg", "k_mgkg")
SUMMARY = ("om_pct", "p_mgkg", "k_mgkg", "ph", "ece")
EC_TO_DSM = {"dS/m": 1.0, "mS/cm": 1.0, "mmhos/cm": 1.0, "uS/cm": 0.001}
OM_LEVEL = {"Low": "low", "Medium": "medium", "Optimal": "high"}       # soil_analyses.organic_matter_level (reels)
ISLAMABAD = ("islamabad", "federal", "ict", "islamabad capital territory")
KIND_ORDER = {"reference": 0, "divisional": 1, "district": 2}


def lang_of(lang: Optional[str], user: User) -> str:
    return soil_text.norm(lang or user.preferred_language or "ur")


def _utc(d: datetime) -> str:
    return d.isoformat() + "Z"          # DB timestamps are naive UTC


async def owned_plot(db: AsyncSession, user: User, plot_id: uuid.UUID) -> FarmPlot:
    plot = await db.get(FarmPlot, plot_id)
    if not plot or plot.farmer_id != user.id:
        raise HTTPException(404, "Farm plot not found")
    return plot


def _point(plot: Optional[FarmPlot], lat: Optional[float], lon: Optional[float]) -> tuple[float, float]:
    if plot is not None:
        if plot.gps_lat is None or plot.gps_lng is None:
            raise HTTPException(422, "plot_has_no_location")
        return plot.gps_lat, plot.gps_lng
    if lat is None or lon is None:
        raise HTTPException(422, "Give plot_id, or lat and lon")
    return lat, lon


# ---- area estimate (FR2.8) ----
async def area_estimate(db: AsyncSession, user: User, plot_id, lat, lon, lang) -> dict:
    plot = await owned_plot(db, user, plot_id) if plot_id else None
    area = soil_area.lookup(*_point(plot, lat, lon))
    if area.get("district") == "Rawalpindi" and (user.province or "").strip().lower() in ISLAMABAD:
        area["region_note"] = "islamabad"  # the survey grid files the capital under Rawalpindi; say so
    return soil_text.localize_area(area, lang_of(lang, user))


# ---- report text -> fields (FR2.1-2.2) ----
def parse_report(body: ParseIn, user: User) -> dict:
    lang = lang_of(body.lang, user)
    out = soil_parse.parse([ln.model_dump() for ln in body.lines])
    msgs = out.pop("warning_msgs")
    out["warnings"] = [soil_text.t(m["key"], "en", **m["params"]) for m in msgs]
    out["warnings_text"] = [soil_text.t(m["key"], lang, **m["params"]) for m in msgs]
    out["lang"] = lang
    return out


# ---- advice / analyses (FR2.3-2.7) ----
def overall(results) -> Optional[str]:
    """Low if any of OM/P/K is Low, else Medium if any is Medium, else Optimal; None when none was measured."""
    st = {r.name: r.status for r in results if r.name in OVERALL_FROM and r.status}
    if not st:
        return None
    return "Low" if "Low" in st.values() else "Medium" if "Medium" in st.values() else "Optimal"


def view(out: Output, lang: str) -> dict:
    """AnalysisResult: engine output with texts in `lang` (English kept in text_en / warnings)."""
    d = soil_text.localize(out, lang).model_dump(mode="json")
    for k in ("pipeline", "version", "inputs_echo", "needs_retake", "warning_msgs"):
        d.pop(k, None)
    for a in d["advice"]:
        a.pop("msg", None)
        a.pop("text_ur", None)
    ov = overall(out.results)
    d["overall"], d["overall_text"] = ov, (soil_text.t(f"st_{ov}", lang) if ov else None)
    return d


async def _engine_input(db: AsyncSession, user: User, body: AdviceIn):
    plot = await owned_plot(db, user, body.farm_plot_id) if body.farm_plot_id else None
    area = None
    if plot and plot.gps_lat is not None and plot.gps_lng is not None:
        area = soil_area.engine_context(soil_area.lookup(plot.gps_lat, plot.gps_lng)) or None
    i = LabInput(**body.values.model_dump(), **body.model_dump(include=set(CropContext.model_fields)))
    return i, area, plot


async def advice(db: AsyncSession, user: User, body: AdviceIn) -> dict:
    i, area, _ = await _engine_input(db, user, body)
    return view(soil_engine.advise(i, area), lang_of(body.lang, user))


def _record(row: SoilAnalysis, plot_name: Optional[str], lang: str) -> dict:
    return {"id": str(row.id), "farm_plot_id": str(row.farm_plot_id) if row.farm_plot_id else None,
            "plot_name": plot_name, "input_type": row.input_type, "crop": row.crop_type, "variety": row.variety,
            "sample_date": row.sample_date.isoformat() if row.sample_date else None, "lab_name": row.lab_name,
            "values": row.values_json or {}, "result": view(Output.model_validate(row.result_json), lang),
            "created_at": _utc(row.created_at)}


async def save(db: AsyncSession, user: User, body: AnalysisIn) -> dict:
    i, area, plot = await _engine_input(db, user, body)
    out = soil_engine.advise(i, area)
    held = {n[8:] for n in out.needs_input if n.startswith("confirm ")}     # set aside as implausible
    om = next((r for r in out.results if r.name == "om_pct"), None)
    v = body.values
    row = SoilAnalysis(
        farmer_id=user.id, farm_plot_id=plot.id, analysis_type="lab", input_type=body.input_type,
        crop_type=body.crop, variety=body.variety, sample_date=body.sample_date, lab_name=body.lab_name,
        values_json=v.model_dump(exclude_none=True), result_json=out.model_dump(mode="json"),
        # the old columns stay filled because the reels feed reads them (reel_ranking.soil_topics)
        ph=None if "ph" in held else v.ph,
        ec=None if v.ec is None or "ec" in held else round(v.ec * EC_TO_DSM[v.ec_unit], 3),
        organic_matter_level=OM_LEVEL.get(om.status) if om else None,
        phosphorus=None if "p_mgkg" in held else v.p_mgkg, potassium=None if "k_mgkg" in held else v.k_mgkg)
    db.add(row)
    await db.commit()  # durable before the reply, so the very next GET /soil/analyses lists it
    await db.refresh(row)
    return _record(row, plot.plot_name, lang_of(body.lang, user))


def _lab_rows(user: User):
    return (select(SoilAnalysis, FarmPlot.plot_name)
            .outerjoin(FarmPlot, FarmPlot.id == SoilAnalysis.farm_plot_id)
            .where(SoilAnalysis.farmer_id == user.id, SoilAnalysis.analysis_type == "lab",
                   SoilAnalysis.result_json.is_not(None)))


async def list_analyses(db: AsyncSession, user: User, plot_id, page: int, limit: int, lang) -> dict:
    lang = lang_of(lang, user)
    q = _lab_rows(user)
    if plot_id:
        await owned_plot(db, user, plot_id)
        q = q.where(SoilAnalysis.farm_plot_id == plot_id)
    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    rows = await db.execute(q.order_by(SoilAnalysis.created_at.desc()).offset((page - 1) * limit).limit(limit))
    items = []
    for row, plot_name in rows:
        out = Output.model_validate(row.result_json)
        res = {r.name: r for r in out.results}
        ov = overall(out.results)
        items.append({
            "id": str(row.id), "farm_plot_id": str(row.farm_plot_id) if row.farm_plot_id else None,
            "plot_name": plot_name, "created_at": _utc(row.created_at),
            "sample_date": row.sample_date.isoformat() if row.sample_date else None,
            "input_type": row.input_type, "crop": row.crop_type,
            "overall": ov, "overall_text": soil_text.t(f"st_{ov}", lang) if ov else None,
            "summary": {n: ({"value": res[n].value, "status": res[n].status, "colour": res[n].colour}
                            if n in res else None) for n in SUMMARY}})
    return {"items": items, "total": total}


async def get_analysis(db: AsyncSession, user: User, analysis_id: uuid.UUID, lang) -> dict:
    found = (await db.execute(_lab_rows(user).where(SoilAnalysis.id == analysis_id))).first()
    if not found:
        raise HTTPException(404, "Soil analysis not found")
    return _record(found[0], found[1], lang_of(lang, user))


async def delete_analysis(db: AsyncSession, user: User, analysis_id: uuid.UUID) -> None:
    gone = await db.execute(delete(SoilAnalysis).where(SoilAnalysis.id == analysis_id,
                                                       SoilAnalysis.farmer_id == user.id))
    if not gone.rowcount:
        raise HTTPException(404, "Soil analysis not found")


async def latest_by_plot(db: AsyncSession, plot_ids) -> dict:
    """{plot id: its latest lab analysis} (the plot list's `latest_soil`, the Module 3 soil steps)."""
    if not plot_ids:
        return {}
    rows = await db.execute(
        select(SoilAnalysis).where(SoilAnalysis.farm_plot_id.in_(plot_ids), SoilAnalysis.analysis_type == "lab",
                                   SoilAnalysis.result_json.is_not(None))
        .order_by(SoilAnalysis.farm_plot_id, SoilAnalysis.created_at.desc())
        .distinct(SoilAnalysis.farm_plot_id))   # DISTINCT ON; prod pins SQLAlchemy 2.0 (no distinct_on)
    return {s.farm_plot_id: s for s in rows.scalars()}


async def latest_for_plot(db: AsyncSession, plot_id: uuid.UUID) -> Optional[SoilAnalysis]:
    return (await db.execute(select(SoilAnalysis).where(
        SoilAnalysis.farm_plot_id == plot_id, SoilAnalysis.analysis_type == "lab",
        SoilAnalysis.result_json.is_not(None)).order_by(SoilAnalysis.created_at.desc()).limit(1))).scalars().first()


# ---- soil labs ----
@lru_cache
def _labs() -> dict:
    return json.loads((soil_area.DATA / "labs.json").read_text(encoding="utf-8"))


def _km(a: tuple, b: tuple) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def nearest_labs(lat: float, lon: float, limit: int) -> dict:
    """Government soil labs (Agriculture Dept, Punjab), nearest first; distance = to the lab district's centre."""
    coords, data = district_coords(), _labs()
    items = []
    for lab in data["labs"]:
        c = coords[re.sub(r"[^a-z]", "", lab["district"].lower())]
        items.append({**lab, "distance_km": round(_km((lat, lon), c))})
    items.sort(key=lambda x: (x["distance_km"], KIND_ORDER.get(x["kind"], 9)))
    return {"items": items[:limit], "helpline": data["helpline"]}


async def labs(db: AsyncSession, user: User, plot_id, lat, lon, limit: int) -> dict:
    plot = await owned_plot(db, user, plot_id) if plot_id else None
    return nearest_labs(*_point(plot, lat, lon), limit)
