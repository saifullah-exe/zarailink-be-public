"""Module 2 FR2.8 area estimate (ported from the research repo): display rules from the frozen verdicts must hold for every Punjab tehsil."""
import pytest

from app.services.soil_area import _data, engine_context, lookup

POINTS = {"Muzaffargarh": (30.07, 71.19), "Faisalabad": (31.42, 73.08), "Chakwal": (32.93, 72.85),
          "Layyah": (30.96, 70.94), "Lahore": (31.52, 74.35), "Rahim Yar Khan": (28.42, 70.30)}


@pytest.mark.parametrize("district,pt", POINTS.items())
def test_known_points_land_in_their_district(district, pt):
    assert lookup(*pt)["district"] == district


def test_outside_punjab_is_refused_not_guessed():
    for pt in ((24.86, 67.0), (34.0, 71.5), (33.7, 73.05)):   # Karachi, Peshawar, Islamabad (ICT is not Punjab)
        a = lookup(*pt)
        assert a["available"] is False and "lab soil test" in a["message"]


def _all_tehsil_points():
    grid, meta, teh, *_ = _data()
    cells = {}
    for k, v in enumerate(grid):
        if v:
            cells.setdefault(v, []).append(k)
    for uid in teh:
        ks = cells.get(uid)
        if ks:
            r, c = divmod(ks[len(ks) // 2], meta["cols"])
            yield uid, meta["north"] - (r + 0.5) * meta["step"], meta["west"] + (c + 0.5) * meta["step"]


def test_rules_hold_for_every_tehsil():
    seen = 0
    for uid, lat, lon in _all_tehsil_points():
        a = lookup(lat, lon)
        if not a["available"]:
            continue
        seen += 1
        assert a["disclaimer"].startswith("Area estimate")
        assert a["soil_type"]["confidence"] in ("high", "medium") and a["soil_type"]["basis"] in ("survey", "map_model")
        assert "map" not in a["ph"]["basis"]                        # A4/A4b failed: no map pH number, ever
        assert "value" not in a["ph"] or a["ph"]["basis"] == "district_survey"
        if a["sodic_risk"]["basis"] != "district_survey":
            assert a["sodic_risk"]["level"] == "unknown"             # A2 provisional + A2c inconclusive + A2d failed
        for k, v in a["nutrients_low_share"].items():
            assert v["basis"] in ("district_survey", "district_average", "punjab_wide")
            if v["basis"] == "district_average":            # FFC atlas mean, only from >= 30 tests
                assert v["pct_low"] is None and v["district_average"]["n_tests"] >= 30
                assert v["district_average"]["class"] in ("poor", "medium", "adequate")
            else:
                assert 0 <= v["pct_low"] <= 100
            assert v["basis"] != "district_survey" or v["source"]["id"]
        assert a["rainfall"]["barani_wheat_class"] in ("low", "medium", "high")
    assert seen >= 130


def test_engine_context_never_claims_measurement():
    ctx = engine_context(lookup(*POINTS["Muzaffargarh"]))
    assert ctx["district"] == "Muzaffargarh" and ctx["rainfall_mm"] > 0
    assert all(v["class"] in ("poor", "medium") and v["basis"] for v in ctx["typical_class"].values())
    assert engine_context(lookup(24.86, 67.0)) == {}


def test_ffc_averages_and_parent_districts():
    a = lookup(31.42, 73.08)                                   # Faisalabad: FFC atlas only
    assert a["nutrients_low_share"]["om"]["basis"] == "district_average"
    assert a["ph"]["basis"] == "district_average" and a["ph"]["district_average"]["method"] == "1:2.5 water"
    assert a["salinity_average"]["ffc_class"] in ("normal", "slightly saline", "saline")
    ctx = engine_context(a)
    assert ctx["typical_class"]["p"]["class"] == "poor" and ctx["typical_class"]["p"]["n_tests"] >= 30
    m = lookup(33.91, 73.39)                                   # Murree: facts of Rawalpindi, labelled
    assert m["district"] == "Murree" and m["facts_from_parent_district"] == "Rawalpindi"


def test_copy_error_districts_never_show_ffc_averages():
    a = lookup(30.20, 71.47)                                   # Multan: identical averages in the source -> excluded
    assert all(v.get("district_average") is None for v in a["nutrients_low_share"].values())
