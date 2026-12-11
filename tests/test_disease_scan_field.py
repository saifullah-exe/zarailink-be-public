"""App doc 08 (2026-12-10): scan day = scanned_at as a Pakistan date; a scan tied to a crop counts only for it;
scanned_at range check. DB-backed parts (idempotent id, PATCH, 404/422 on crop) run in the live suite / Postman."""
import asyncio
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from app.services import advisory_jobs as J
from app.services import advisory_logic as L
from app.services import disease_service as S

A, B = uuid.uuid4(), uuid.uuid4()


def test_offline_scan_counts_from_the_day_it_was_scanned():
    e = J.scan_event(datetime(2026, 12, 10, 8), "Yellow Rust", {}, scanned_at=datetime(2026, 12, 8, 4))
    assert e["at"] == datetime(2026, 12, 8, 9)                       # 8 Dec, not the upload day
    assert L.ymd(e["at"].date()) == "20261208"                       # course id yellow-rust_20261208


def test_scan_day_is_a_pakistan_day():
    e = J.scan_event(datetime(2026, 12, 10), "Yellow Rust", {}, scanned_at=datetime(2026, 12, 9, 20, 30))
    assert e["at"].date() == datetime(2026, 12, 10).date()           # 01:30 PKT on the 10th


def test_columns_win_over_metadata():
    e = J.scan_event(datetime(2026, 12, 10), "x", {"label_key": "Old", "is_unsure": False},
                     label_key="Yellow Rust", is_unsure=True)
    assert e["label"] == "Yellow Rust" and e["unsure"]


def test_a_scan_tied_to_another_crop_never_counts():
    evs = [{"crop_id": A}, {"crop_id": B}, {"crop_id": None}]
    assert J.scans_for(evs, A) == [{"crop_id": A}, {"crop_id": None}]
    assert J.scans_for(evs, B) == [{"crop_id": B}, {"crop_id": None}]


@pytest.mark.parametrize("delta", [timedelta(days=-31), timedelta(hours=1)])
def test_scanned_at_out_of_range_is_422(delta):
    pr = {"label_key": "Yellow Rust", "display_label": None, "confidence": 0.9, "top3": None, "is_unsure": False}
    with pytest.raises(HTTPException) as ei:
        asyncio.run(S.run_disease_detection(uuid.uuid4(), None, "wheat", None, None, None, pr,
                                            scanned_at=datetime.utcnow() + delta))
    assert ei.value.status_code == 422
