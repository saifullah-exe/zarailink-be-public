# Module 2 soil + plots / crops / ZaraiDost memory against the LIVE database, through the same service functions the
# routes call. One transaction per test, ROLLED BACK at the end. Off by default:
#     ZARAI_LIVE_DB=1 venv/Scripts/python.exe -m pytest tests/test_soil_live.py -v -s
import asyncio
import os
import uuid
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.models.crop import Crop
from app.models.crop_action import CropAction
from app.models.farm_plot import FarmPlot
from app.models.soil_analysis import SoilAnalysis
from app.models.user import User
from app.schemas.crop import CropIn
from app.schemas.soil import AnalysisIn
from app.schemas.user import FarmPlotUpdate
from app.services import crop_service, soil_service, user_service, zarai_bot

pytestmark = pytest.mark.skipif(os.getenv("ZARAI_LIVE_DB") != "1",
                                reason="set ZARAI_LIVE_DB=1 to run against the live DB (rolled back)")


def live(fn):
    def test():
        async def main():
            engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
            async with engine.connect() as conn:
                outer = await conn.begin()
                db = AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
                try:
                    await fn(db)
                finally:
                    await db.close()
                    await outer.rollback()
            await engine.dispose()
        asyncio.run(main())
    test.__name__ = fn.__name__
    return test


async def farmer_with_plot(db, gps=(29.40, 71.68)):            # Bahawalpur
    u = (await db.execute(select(User).where(User.roles.any("farmer")).order_by(User.created_at).limit(1))).scalars().first()
    plot = FarmPlot(farmer_id=u.id, plot_name="Soil test plot", gps_lat=gps[0] if gps else None,
                    gps_lng=gps[1] if gps else None)
    db.add(plot)
    await db.flush()
    return u, plot


def crop_in(plot, status="active", **kw):
    return CropIn(id=uuid.uuid4(), farm_plot_id=plot.id, crop_type="wheat", sowing_date=date.today() - timedelta(days=30),
                  status=status, **kw)


@live
async def test_analysis_save_list_detail_delete(db):
    u, plot = await farmer_with_plot(db)
    body = AnalysisIn(values={"ph": 8.4, "ec": 2600, "ec_unit": "uS/cm", "om_pct": 0.55, "p_mgkg": 5.2,
                              "k_mgkg": 120, "p_method": "olsen"}, crop="wheat", farm_plot_id=plot.id,
                      input_type="scan", sample_date=date.today() - timedelta(days=10), lab_name="SWTL Bahawalpur",
                      lang="en")
    rec = await soil_service.save(db, u, body)
    assert rec["result"]["overall"] == "Low" and rec["plot_name"] == "Soil test plot" and rec["crop"] == "wheat"
    assert any(w.startswith("District Bahawalpur taken from the plot") for w in rec["result"]["warnings"])
    row = await db.get(SoilAnalysis, uuid.UUID(rec["id"]))
    assert row.ph == 8.4 and row.ec == 2.6 and row.organic_matter_level == "low" and row.analysis_type == "lab"
    lst = await soil_service.list_analyses(db, u, plot.id, 1, 20, "ur")
    assert lst["total"] == 1 and lst["items"][0]["summary"]["p_mgkg"]["status"] == "Low"
    assert lst["items"][0]["overall_text"] == "کم"
    det = await soil_service.get_analysis(db, u, uuid.UUID(rec["id"]), "pa")
    assert det["result"]["lang"] == "pa" and det["values"]["k_mgkg"] == 120
    plots = await user_service.plots_out([plot], db)
    assert plots[0].latest_soil.overall == "Low"
    await soil_service.delete_analysis(db, u, uuid.UUID(rec["id"]))
    with pytest.raises(HTTPException) as e:
        await soil_service.get_analysis(db, u, uuid.UUID(rec["id"]), "en")
    assert e.value.status_code == 404


@live
async def test_implausible_value_not_stored_in_reels_columns(db):
    u, plot = await farmer_with_plot(db)
    rec = await soil_service.save(db, u, AnalysisIn(values={"ph": 12.5, "om_pct": 0.9}, farm_plot_id=plot.id,
                                                    input_type="manual"))
    row = await db.get(SoilAnalysis, uuid.UUID(rec["id"]))
    assert row.ph is None and "confirm ph" in rec["result"]["needs_input"]


@live
async def test_other_farmers_plot_is_404(db):
    u, plot = await farmer_with_plot(db)
    other = (await db.execute(select(User).where(User.id != u.id).limit(1))).scalars().first()
    with pytest.raises(HTTPException) as e:
        await soil_service.area_estimate(db, other, plot.id, None, None, "en")
    assert e.value.status_code == 404


@live
async def test_area_estimate_and_labs_for_plot(db):
    u, plot = await farmer_with_plot(db)
    a = await soil_service.area_estimate(db, u, plot.id, None, None, "ur")
    assert a["available"] and a["district"] == "Bahawalpur" and a["lang"] == "ur"
    labs = await soil_service.labs(db, u, plot.id, None, None, 2)
    assert labs["items"][0]["district"] == "Bahawalpur"
    _, no_gps = await farmer_with_plot(db, gps=None)
    with pytest.raises(HTTPException) as e:
        await soil_service.area_estimate(db, u, no_gps.id, None, None, "en")
    assert e.value.detail == "plot_has_no_location"


@live
async def test_one_active_crop_per_plot_and_plot_delete(db):
    u, plot = await farmer_with_plot(db)
    first, created = await crop_service.upsert_crop(db, u, crop_in(plot))
    assert created
    with pytest.raises(HTTPException) as e:
        await crop_service.upsert_crop(db, u, crop_in(plot))
    assert e.value.status_code == 409 and e.value.detail == "plot_has_active_crop"
    out = (await user_service.plots_out([plot], db))[0]
    assert out.active_crop.crop_id == first.id
    with pytest.raises(HTTPException) as e:
        await user_service.delete_farm_plot(u.id, plot.id, db)
    assert e.value.detail == "plot_has_active_crop"
    # harvest the old crop -> a new one may be sown; editing the active crop itself is not a conflict
    await crop_service.upsert_crop(db, u, CropIn(**{**crop_in(plot).model_dump(), "id": first.id, "status": "harvested"}))
    second, _ = await crop_service.upsert_crop(db, u, crop_in(plot))
    again, created = await crop_service.upsert_crop(db, u, CropIn(**{**crop_in(plot).model_dump(), "id": second.id,
                                                                       "notes": "edited"}))
    assert not created and again.notes == "edited"
    await crop_service.upsert_crop(db, u, CropIn(**{**crop_in(plot).model_dump(), "id": second.id, "status": "failed"}))
    await user_service.delete_farm_plot(u.id, plot.id, db)
    old = await db.get(Crop, first.id)
    await db.refresh(old)
    assert old.farm_plot_id is None                          # history kept, plot link cleared


@live
async def test_plot_update(db):
    u, plot = await farmer_with_plot(db)
    p = await user_service.update_farm_plot(u.id, plot.id, FarmPlotUpdate(plot_name="Renamed", gps_lat=31.5), db)
    assert p.plot_name == "Renamed" and p.gps_lat == 31.5 and p.gps_lng == 71.68
    with pytest.raises(HTTPException) as e:
        await user_service.update_farm_plot(u.id, uuid.uuid4(), FarmPlotUpdate(plot_name="x"), db)
    assert e.value.status_code == 404


@live
async def test_zaraidost_crop_memory(db):
    u, plot = await farmer_with_plot(db)
    old, _ = await crop_service.upsert_crop(db, u, crop_in(plot, status="harvested", notes="good yield 40 maund"))
    crop, _ = await crop_service.upsert_crop(db, u, crop_in(plot))
    db.add(CropAction(crop_id=crop.id, farmer_id=u.id, action_type="irrigation", step_id="irr_1",
                      completed_at=crop_service._now() - timedelta(days=5)))
    await soil_service.save(db, u, AnalysisIn(values={"ph": 8.2, "p_mgkg": 6, "k_mgkg": 150, "om_pct": 0.6},
                                              crop="wheat", farm_plot_id=plot.id, input_type="manual"))
    await db.flush()
    mem = await zarai_bot.crop_memory(db, u, str(crop.id))
    h = mem["crop_history"]
    assert h["crop"]["plot"] == "Soil test plot" and h["actions_done"][0]["step"] == "irr_1"
    assert h["earlier_crops_on_plot"][0]["notes"] == "good yield 40 maund"
    assert mem["soil"]["overall"] == "Low" and mem["soil"]["fertiliser_plan"].startswith("Wheat")
    other = (await db.execute(select(User).where(User.id != u.id).limit(1))).scalars().first()
    assert await zarai_bot.crop_memory(db, other, str(crop.id)) == {}     # not your crop
