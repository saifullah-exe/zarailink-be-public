# Module 3 v2 against the LIVE database: a phone scan + a soil report -> the daily job's treatment and soil reminders
# -> logging / moving a step retires them. One transaction, ROLLED BACK at the end; no pushes, no weather fetch.
# Off by default:
#     ZARAI_LIVE_DB=1 venv/Scripts/python.exe -m pytest tests/test_crop_protection_live.py -v -s
import json
import os
import uuid
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.api.v1.disease import _phone_result
from app.models.crop_alert import CropAlert
from app.models.disease_detection import DiseaseDetection
from app.schemas.crop import CropIn
from app.schemas.crop_action import CropActionIn
from app.schemas.soil import AnalysisIn
from app.services import advisory_jobs as J
from app.services import advisory_logic as L
from app.services import crop_service, push_service, soil_service
from tests.test_soil_live import crop_in, farmer_with_plot, live

pytestmark = pytest.mark.skipif(os.getenv("ZARAI_LIVE_DB") != "1",
                                reason="set ZARAI_LIVE_DB=1 to run against the live DB (rolled back)")


async def no_weather(client, lat, lng):
    return None


async def alerts(db, user, crop_id, now):
    rows = (await db.execute(select(CropAlert).where(CropAlert.farmer_id == user.id, CropAlert.crop_id == crop_id)
                             .execution_options(populate_existing=True))).scalars()
    return {a.id: a for a in rows if a.valid_until is None or a.valid_until > now}


@live
async def test_scan_and_soil_report_to_reminders_then_logging_retires_them(db):
    now = datetime.utcnow()
    today = (now + J.PKT).date()
    u, plot = await farmer_with_plot(db)
    crop, _ = await crop_service.upsert_crop(
        db, u, CropIn(**{**crop_in(plot).model_dump(), "sowing_date": today - timedelta(days=60)}))
    key = str(crop.id)[:8]
    # what the phone uploads after a scan (detect_upload.dart: top3 as {label_key, p}), stored like disease_service
    pr = _phone_result("Yellow Rust", "Yellow rust", 0.93, json.dumps([{"label_key": "Yellow Rust", "p": 0.93}]),
                       "on_device", None)
    db.add(DiseaseDetection(farmer_id=u.id, farm_plot_id=plot.id, crop_type="wheat", inference_mode="on_device",
                            disease_name=pr["display_label"], confidence_score=pr["confidence"],
                            metadata_payload={"crop_type": "wheat", **{k: pr[k] for k in ("label_key", "top3", "is_unsure")}}))
    rec = await soil_service.save(db, u, AnalysisIn(
        values={"ph": 8.4, "ec": 2600, "ec_unit": "uS/cm", "om_pct": 0.55, "p_mgkg": 5.2, "k_mgkg": 120,
                "p_method": "olsen"}, crop="wheat", farm_plot_id=plot.id, input_type="scan",
        sample_date=today - timedelta(days=10), lab_name="SWTL Bahawalpur", lang="en"))
    await db.flush()

    with patch.object(push_service, "_service_account", lambda: None):
        out = await J.run_daily(db, now_utc=now, fetch=no_weather)
    print("\n", out)
    a = await alerts(db, u, crop.id, now)
    course = f"yellow-rust_{today:%Y%m%d}"
    spray, care = f"spray_spray_{course}_1_{key}", f"care_care_{course}_{key}"
    assert spray in a and care in a, sorted(a)
    assert "Propiconazole" in a[spray].title["en"] and "200 ml" in a[spray].message["en"]
    assert L.push_type(a[spray].alert_type) == "protection_reminder"
    short = rec["id"].replace("-", "")[:8]
    soil_ids = [i for i in a if i.startswith(f"soil_soil_fix_1_{short}_")]
    assert soil_ids and L.push_type("soil") == "soil_reminder", sorted(a)
    assert not [i for i in a if i.startswith("soil_soil_test_")]               # tested 10 days ago: done
    print(" alerts:", sorted(a))

    # the farmer logs the spray: every reminder id of that step leaves the active list
    await crop_service.upsert_action(db, u, crop.id, CropActionIn(
        id=uuid.uuid4(), action_type="pesticide", step_id=f"spray_{course}_1", completed_at=now))
    # ... and moves the field work 3 days ("rain"): its old ids stop
    await crop_service.upsert_action(db, u, crop.id, CropActionIn(
        id=uuid.uuid4(), action_type="note", step_id=f"care_{course}", notes="reschedule:rain",
        scheduled_for=today + timedelta(days=3), completed_at=now))
    later = datetime.utcnow() + timedelta(seconds=1)   # after the expiry the updates stamped
    a = await alerts(db, u, crop.id, later)
    assert spray not in a and care not in a, sorted(a)
    assert soil_ids[0] in a                                                    # other steps untouched
