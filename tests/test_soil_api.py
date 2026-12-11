"""Module 2 API logic + the §19.3 changes, offline (no DB): response shapes, overall level, labs, phone disease
result, plot update validation, ZaraiDost crop memory guards. DB paths: tests/test_soil_live.py."""
import asyncio
import json
import re
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1.disease import _phone_result
from app.schemas.soil import AdviceIn, AnalysisIn, LabInput, ParseIn
from app.schemas.user import FarmPlotUpdate
from app.services import soil_engine, soil_service as S, zarai_bot

USER = SimpleNamespace(preferred_language="ur", id=None)


def _view(lang="ur", **values):
    return S.view(soil_engine.advise(LabInput(**values), None), lang)


def test_view_shape_and_language():
    v = _view(ph=8.3, ec=2.1, om_pct=0.6, p_mgkg=5.5, k_mgkg=140, crop="wheat")
    assert set(v) == {"results", "advice", "warnings", "warnings_text", "needs_input", "needs_input_text",
                      "overall", "overall_text", "lang"}
    assert v["lang"] == "ur" and v["overall"] == "Low" and v["overall_text"] == "کم"
    a = v["advice"][0]
    assert "msg" not in a and "text_ur" not in a and a["text"] != a["text_en"]
    assert all(r["label"] for r in v["results"])


@pytest.mark.parametrize("om,p,k,want", [(1.5, 20, 200, "Optimal"), (1.0, 20, 200, "Medium"), (1.5, 5, 200, "Low"),
                                          (None, None, None, None)])
def test_overall(om, p, k, want):
    assert _view("en", om_pct=om, p_mgkg=p, k_mgkg=k, ph=8.0)["overall"] == want


def test_no_crop_asks_for_one():
    v = _view("en", ph=8.0, om_pct=0.7)
    assert "crop" in v["needs_input"] and v["needs_input_text"]


def test_values_validation_is_field_level_422():
    with pytest.raises(ValidationError) as e:
        AdviceIn(values={"ph": 15, "k_mgkg": -1})
    locs = {tuple(x["loc"]) for x in e.value.errors()}
    assert ("values", "ph") in locs and ("values", "k_mgkg") in locs


def test_analysis_needs_plot_and_input_type_and_sane_date():
    with pytest.raises(ValidationError):
        AnalysisIn(values={"ph": 8})
    with pytest.raises(ValidationError):
        AnalysisIn(values={"ph": 8}, farm_plot_id="7f1b8a6e-0000-4000-8000-000000000001", input_type="scan",
                   sample_date="2099-01-01")
    ok = AnalysisIn(values={"ph": 8}, farm_plot_id="7f1b8a6e-0000-4000-8000-000000000001", input_type="manual")
    assert ok.input_type == "manual"


def test_parse_route_shape():
    out = S.parse_report(ParseIn(lines=[{"text": "Soil Analysis"}, {"text": "pH 8.1 8.3"}, {"text": "EC 1.2"}]), USER)
    assert set(out) == {"is_soil_report", "fields", "low_confidence", "unreadable", "meta", "warnings",
                        "warnings_text", "lang"}
    assert out["warnings"][0].startswith("pH:") and out["warnings_text"][0] != out["warnings"][0]


def test_parse_body_limits():
    with pytest.raises(ValidationError):
        ParseIn(lines=[])
    with pytest.raises(ValidationError):
        ParseIn(lines=[{"text": "x", "confidence": 1.5}])
    with pytest.raises(ValidationError):
        ParseIn(lines=[{"text": "x", "box": [1, 2, 3]}])


def test_labs_nearest_first_with_office_numbers_only():
    out = S.nearest_labs(29.40, 71.68, 3)                     # Bahawalpur
    assert [x["district"] for x in out["items"]][0] == "Bahawalpur" and len(out["items"]) == 3
    assert out["items"] == sorted(out["items"], key=lambda x: x["distance_km"])
    assert out["helpline"] == "0800-17000"
    for lab in S._labs()["labs"]:
        assert set(lab) == {"name", "kind", "district", "address", "phone"}
        assert lab["phone"] is None or not re.match(r"03\d\d", lab["phone"])   # no mobile numbers
    assert len(S._labs()["labs"]) == 37


def test_labs_limit():
    assert len(S.nearest_labs(31.5, 74.3, 20)["items"]) == 20


def test_point_needs_plot_location_or_coordinates():
    with pytest.raises(HTTPException) as e:
        S._point(SimpleNamespace(gps_lat=None, gps_lng=None), None, None)
    assert e.value.status_code == 422 and e.value.detail == "plot_has_no_location"
    with pytest.raises(HTTPException):
        S._point(None, 31.5, None)
    assert S._point(None, 31.5, 74.3) == (31.5, 74.3)


def test_phone_disease_result():
    r = _phone_result("Yellow Rust", None, 0.91, json.dumps([{"label_key": "Yellow Rust", "confidence": 0.91}]),
                      "on_device", False)
    assert r["label_key"] == "Yellow Rust" and r["top3"][0]["confidence"] == 0.91
    # what the app really sends (detect_upload.dart phoneResultFields): {label_key, p}
    app = _phone_result("Curl_Virus", "Not sure - confirm with an expert", 0.41,
                        json.dumps([{"label_key": "Curl_Virus", "p": 0.41}, {"label_key": "Healthy", "p": 0.3}]),
                        "on_device", None)
    assert app["top3"] == [{"label_key": "Curl_Virus", "confidence": 0.41}, {"label_key": "Healthy", "confidence": 0.3}]
    for bad in [(None, None, None, None, None, None),  # 2026-12-06: no placeholder model any more -> 422
                ("Rust", None, None, None, None, None), (None, None, 0.5, None, None, None),
                ("Rust", None, 0.5, None, "server", None), ("Rust", None, 0.5, "not json", None, None),
                ("Rust", None, 0.5, json.dumps([{"x": 1}]), None, None)]:
        with pytest.raises(HTTPException) as e:
            _phone_result(*bad)
        assert e.value.status_code == 422


def test_plot_update_validation():
    assert FarmPlotUpdate(plot_name="North").model_dump(exclude_unset=True) == {"plot_name": "North"}
    assert FarmPlotUpdate(boundary_json=None).model_dump(exclude_unset=True) == {"boundary_json": None}
    for bad in ({"plot_name": ""}, {"gps_lat": 91}, {"gps_lng": -181}, {"area_acres": -1}):
        with pytest.raises(ValidationError):
            FarmPlotUpdate(**bad)


def test_crop_memory_ignores_missing_or_bad_focus():
    for focus in (None, "", "not-a-uuid", 12):
        assert asyncio.run(zarai_bot.crop_memory(None, USER, focus)) == {}
