# Yield estimate against the LIVE database + real Open-Meteo: a wheat crop with logged steps, a scan and a soil report ->
# GET /crops/{id}/yield-estimate service -> shape, numbers, languages; a harvested crop with its real yield.
# One transaction, ROLLED BACK at the end. Off by default:
#     ZARAI_LIVE_DB=1 venv/Scripts/python.exe -m pytest tests/test_yield_live.py -v -s
import json
import os
from datetime import datetime, timedelta

import pytest

from app.api.v1.disease import _phone_result
from app.models.disease_detection import DiseaseDetection
from app.schemas.crop import CropIn
from app.schemas.crop_action import CropActionIn
from app.schemas.soil import AnalysisIn
from app.services import advisory_jobs as J
from app.services import crop_service, soil_service, yield_service
from tests.test_soil_live import crop_in, farmer_with_plot, live

pytestmark = pytest.mark.skipif(os.getenv("ZARAI_LIVE_DB") != "1",
                                reason="set ZARAI_LIVE_DB=1 to run against the live DB (rolled back)")

import uuid


def act(typ, step, when, **kw):
    return CropActionIn(id=uuid.uuid4(), action_type=typ, step_id=step, completed_at=when, **kw)


@live
async def test_estimate_end_to_end_then_actual_harvest(db):
    now = datetime.utcnow()
    today = (now + J.PKT).date()
    u, plot = await farmer_with_plot(db)
    plot.area_acres = 3.0
    sow = today - timedelta(days=75)
    crop, _ = await crop_service.upsert_crop(db, u, CropIn(**{**crop_in(plot).model_dump(), "sowing_date": sow,
                                                              "area_acres": 3.0}))
    for typ, step, d in (("irrigation", "irr_1", 22), ("irrigation", "irr_2", 50), ("fertilizer", "nut_1", 0),
                         ("fertilizer", "nut_2", 22)):
        await crop_service.upsert_action(db, u, crop.id, act(typ, step, datetime.combine(sow + timedelta(days=d), datetime.min.time())))
    pr = _phone_result("Yellow Rust", "Yellow rust", 0.93, json.dumps([{"label_key": "Yellow Rust", "p": 0.93}]),
                       "on_device", None)
    db.add(DiseaseDetection(farmer_id=u.id, farm_plot_id=plot.id, crop_type="wheat", inference_mode="on_device",
                            disease_name=pr["display_label"], confidence_score=pr["confidence"],
                            metadata_payload={"crop_type": "wheat", **{k: pr[k] for k in ("label_key", "top3", "is_unsure")}}))
    await soil_service.save(db, u, AnalysisIn(
        values={"ph": 8.4, "ec": 2600, "ec_unit": "uS/cm", "om_pct": 0.55, "p_mgkg": 5.2, "k_mgkg": 120, "p_method": "olsen"},
        crop="wheat", farm_plot_id=plot.id, input_type="scan", sample_date=today - timedelta(days=10),
        lab_name="SWTL Bahawalpur", lang="en"))
    await db.flush()

    out = await yield_service.estimate_for_crop(db, u, crop.id, "en")
    print("\n", json.dumps({k: out[k] for k in ("summary", "per_acre", "total", "confidence", "retained_pct", "income",
                                                  "inputs_used", "tracking")}, indent=1, default=str))
    for f in out["factors"]:
        print("  factor", f["code"], f["loss_pct"], f["text"])
    for s in out["at_stake"]:
        print("  at stake", s["text"])
    pa = out["per_acre"]
    assert pa["low_kg"] < pa["expected_kg"] < pa["high_kg"] and out["total"]["expected_kg"] == round(pa["expected_kg"] * 3)
    assert out["inputs_used"]["weather"] and out["inputs_used"]["soil"] and out["inputs_used"]["area"]
    codes = {f["code"] for f in out["factors"]}
    assert "disease" in codes and codes & {"soil_phosphorus", "soil_organic", "soil_ph"}, codes
    assert all(f["text"] for f in out["factors"]) and out["summary"] and out["disclaimer"]
    ur = await yield_service.estimate_for_crop(db, u, crop.id, "ur")
    assert ur["summary"] != out["summary"] and ur["lang"] == "ur"

    # the farmer harvests and records the real yield (maund)
    await crop_service.upsert_action(db, u, crop.id, act("harvest", None, now, quantity=120, unit="maund"))
    done = await yield_service.estimate_for_crop(db, u, crop.id, "en")
    assert done["actual"]["kg"] == 4800 and done["actual"]["per_acre_kg"] == 1600
