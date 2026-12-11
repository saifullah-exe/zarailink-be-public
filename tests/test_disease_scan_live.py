# App doc 08 scenarios against the LIVE database (rolled back; the photo upload is faked). Off by default:
#     ZARAI_LIVE_DB=1 venv/Scripts/python.exe -m pytest tests/test_disease_scan_live.py -v -s
import os
import uuid
from datetime import date, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.crop_alert import CropAlert
from app.models.disease_detection import DiseaseDetection
from app.models.farm_plot import FarmPlot
from app.schemas.crop import CropIn
from app.services import advisory_jobs as J
from app.services import crop_service, disease_service as S, storage_service
from tests.test_soil_live import farmer_with_plot, live

pytestmark = pytest.mark.skipif(os.getenv("ZARAI_LIVE_DB") != "1", reason="set ZARAI_LIVE_DB=1 (live DB, rolled back)")

PR = {"label_key": "Yellow Rust", "display_label": "Yellow Rust", "confidence": 0.91, "top3": None, "is_unsure": False}


async def two_wheat_crops(db):
    u, p1 = await farmer_with_plot(db)
    p2 = FarmPlot(farmer_id=u.id, plot_name="Plot 2")
    db.add(p2)
    await db.flush()
    cs = []
    for p, d in ((p1, 40), (p2, 36)):
        c, _ = await crop_service.upsert_crop(db, u, CropIn(id=uuid.uuid4(), farm_plot_id=p.id, crop_type="Wheat",
                                                            sowing_date=date.today() - timedelta(days=d), status="active"))
        cs.append(c)
    return u, cs[0], cs[1]


async def detect(db, u, monkeypatch, **kw):
    async def fake_upload(*a, **k):
        return "https://img/x.jpg"
    monkeypatch.setattr(storage_service, "upload_image", fake_upload)
    return await S.run_disease_detection(u.id, kw.pop("farm_plot_id", None), "wheat", None, None, db, PR, **kw)


@live
async def test_doc08_scenarios(db):
    mp = pytest.MonkeyPatch()
    try:
        u, A, B = await two_wheat_crops(db)
        now = datetime.utcnow()

        # 1 + 3: crop_id = A -> tied to A; same client_scan_id again -> the same row, created False
        d1, new1 = await detect(db, u, mp, crop_id=A.id, scanned_at=now, client_scan_id="wheat-1")
        d1b, new1b = await detect(db, u, mp, crop_id=A.id, scanned_at=now, client_scan_id="wheat-1")
        assert new1 and not new1b and d1b.id == d1.id and d1.crop_id == A.id and d1.farm_plot_id == A.farm_plot_id
        ev = J.scan_event(d1.created_at, d1.disease_name, d1.metadata_payload or {}, d1.scanned_at, d1.crop_id,
                          d1.label_key, d1.is_unsure)
        assert J.scans_for([ev], A.id) and not J.scans_for([ev], B.id)

        # 2: no crop_id -> counts for both; PATCH to B -> B only, A's pending course reminders expired
        d2, _ = await detect(db, u, mp, scanned_at=now, client_scan_id="wheat-2")
        ev2 = J.scan_event(d2.created_at, d2.disease_name, {}, d2.scanned_at, d2.crop_id, d2.label_key, d2.is_unsure)
        assert J.scans_for([ev2], A.id) and J.scans_for([ev2], B.id)
        day = ev2["at"].strftime("%Y%m%d")
        aid = f"spray_yellow-rust_{day}_1_{str(A.id)[:8]}"
        db.add(CropAlert(farmer_id=u.id, id=aid, crop_id=A.id, alert_type="protection_reminder", severity="amber",
                         title={"en": "x"}, message={"en": "x"}))
        await db.flush()
        d2 = await S.set_scan_field(db, u.id, d2.id, B.id, None, None)
        assert d2.crop_id == B.id and d2.farm_plot_id == B.farm_plot_id
        a = await db.get(CropAlert, (u.id, aid))
        await db.refresh(a)
        assert a.valid_until is not None and a.valid_until <= datetime.utcnow() + timedelta(seconds=5)

        # 4: scanned two days ago, uploaded now -> the scan's day is the 8th-style earlier day
        d4, _ = await detect(db, u, mp, crop_id=A.id, scanned_at=now - timedelta(days=2), client_scan_id="wheat-4")
        e4 = J.scan_event(d4.created_at, d4.disease_name, {}, d4.scanned_at, d4.crop_id)
        assert e4["at"].date() == (now - timedelta(days=2) + J.PKT).date()

        # 5: another farmer's crop -> 404; wrong type -> 422
        other = (await db.execute(select(CropIn.__mro__[0]) if False else
                                  select(__import__("app.models.crop", fromlist=["Crop"]).Crop)
                                  .where(__import__("app.models.crop", fromlist=["Crop"]).Crop.farmer_id != u.id).limit(1))).scalars().first()
        if other:
            with pytest.raises(HTTPException) as e:
                await detect(db, u, mp, crop_id=other.id)
            assert e.value.status_code == 404
        cot, _ = await crop_service.upsert_crop(db, u, CropIn(id=uuid.uuid4(), farm_plot_id=(await farmer_with_plot(db))[1].id,
                                                              crop_type="Cotton", sowing_date=date.today(), status="active"))
        with pytest.raises(HTTPException) as e:
            await detect(db, u, mp, crop_id=cot.id)
        assert e.value.status_code == 422

        # 6: out of range
        for delta in (timedelta(days=-31), timedelta(hours=1)):
            with pytest.raises(HTTPException) as e:
                await detect(db, u, mp, scanned_at=now + delta)
            assert e.value.status_code == 422
        # PATCH other-type / unknown
        with pytest.raises(HTTPException) as e:
            await S.set_scan_field(db, u.id, d1.id, cot.id, None, None)
        assert e.value.status_code == 422
        with pytest.raises(HTTPException) as e:
            await S.set_scan_field(db, u.id, uuid.uuid4(), A.id, None, None)
        assert e.value.status_code == 404
    finally:
        mp.undo()
