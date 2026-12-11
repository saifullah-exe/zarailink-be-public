"""Yield estimate (Module 3 add-on), offline: the factor rules, the model data, the texts. The route + DB path runs in
tests/test_yield_live.py (ZARAI_LIVE_DB=1). Numbers are the ones in app/data/yield_model.json."""
import re
from datetime import date, datetime, timedelta

import pytest

from app.services import advisory_logic as L
from app.services import yield_logic as Y
from app.services import yield_service as S
from app.services import yield_text as T

CAL = L.calendar()
RULES = L.rules_from_calendar(CAL)
SOW = date(2026, 11, 15)          # wheat: inside the best window (best_end 20 Nov)


def run(crop="wheat", sow=SOW, today=None, acts=(), events=(), soil=None, daily=None, health="healthy",
        variety=None, province="Punjab", soil_ctx=None):
    spec = L.crop_spec(CAL, crop)
    today = today or sow + timedelta(days=60)
    a = [{"type": t, "step_id": s, "completed_at": d, "at": datetime.combine(d, datetime.min.time()),
          "scheduled_for": None, "notes": None, "disease": None, "outcome": None} for t, s, d in acts]
    ctx = {"id": "c1", "crop_type": crop, "sowing": sow, "created_at": datetime.combine(sow, datetime.min.time()),
           "created": sow, "last_action": None, "actions": a, "events": list(events), "soil": soil_ctx or {}}
    tasks = L.crop_tasks(ctx, spec, RULES, today, None)
    return Y.estimate(crop_key=spec["key"], variety=variety, sowing=sow, today=today, spec=spec, tasks=tasks,
                      province=province, soil=soil, daily=daily, health_status=health)


def on_time(sow=SOW, upto=100):
    irr = [("irrigation", f"irr_{i}", sow + timedelta(days=d)) for i, d in [(1, 22), (2, 50), (3, 80), (4, 100)] if d <= upto]
    nut = [("fertilizer", f"nut_{i}", sow + timedelta(days=d)) for i, d in [(1, 0), (2, 22), (3, 50)] if d <= upto]
    return irr + nut


def factor(r, code):
    return next((f for f in r["factors"] if f["code"] == code), None)


# ── data ──
def test_every_calendar_crop_has_a_sane_model_entry():
    ym = Y.model()
    assert set(CAL["crops"]) <= set(ym["crops"])
    for k, c in ym["crops"].items():
        assert 0 < c["avg_kg_acre"] <= c["best_kg_acre"] and c["baseline_kg_acre"] <= c["best_kg_acre"], k
        assert c["confidence"] in Y.CONF_ORDER and c["source"]
        assert 0 < c["water"]["max_loss_pct"] <= 70 and 0 < c["nutrient"]["max_loss_pct"] <= 50


def test_units():
    assert Y.kg_of(50, "maund") == 2000 and Y.kg_of(2, "tonne") == 2000 and Y.kg_of(30, None) == 30
    assert Y.kg_of(5, "bag") is None and Y.kg_of(0, "kg") is None and Y.kg_of(None, "kg") is None


# ── sowing date ──
@pytest.mark.parametrize("crop,day,late", [("wheat", date(2026, 11, 10), 0), ("wheat", date(2026, 12, 20), 30),
                                           ("onion", date(2027, 1, 10), 0), ("onion", date(2027, 2, 20), 31),
                                           ("potato", date(2026, 12, 1), 0), ("cotton", date(2026, 6, 15), 31)])
def test_sowing_delay(crop, day, late):
    assert Y.sowing_delay_days(L.crop_spec(CAL, crop), day, "Punjab") == late


def test_late_wheat_loses_about_one_percent_a_day_and_is_capped():
    r = run(sow=date(2026, 12, 20), acts=[("fertilizer", "nut_1", date(2026, 12, 20))], today=date(2026, 12, 21))
    assert factor(r, "sowing_late")["loss_pct"] == 30.0          # 30 days x 1 %
    r = run(sow=date(2027, 2, 15), today=date(2027, 2, 16))
    assert factor(r, "sowing_late")["loss_pct"] == 45.0          # cap


# ── on time = baseline ──
def test_all_steps_on_time_gives_the_baseline():
    r = run(acts=on_time(), today=SOW + timedelta(days=101))
    assert r["expected_kg"] == r["baseline_kg"] == 1600 and not r["factors"]
    assert r["low_kg"] < r["expected_kg"] < r["high_kg"] <= r["best_kg"]
    assert any(s["step_id"] == "irr_5" for s in r["at_stake"])     # the one still to do


def test_pending_steps_are_not_a_loss_but_show_what_is_at_stake():
    r = run(today=SOW + timedelta(days=10), acts=[("fertilizer", "nut_1", SOW)])
    assert not r["factors"]
    top = r["at_stake"][0]
    assert top["step_id"] == "irr_1" and top["critical"] and top["gain_pct"] > 10 and top["gain_kg"] > 100


# ── water / fertiliser ──
def test_missed_critical_irrigation_costs_more_than_a_normal_one():
    base = [a for a in on_time() if a[1] not in ("irr_1", "irr_2")]
    no_crit = run(acts=base + [("irrigation", "irr_2", SOW + timedelta(days=50))], today=SOW + timedelta(days=101))
    no_norm = run(acts=base + [("irrigation", "irr_1", SOW + timedelta(days=22))], today=SOW + timedelta(days=101))
    assert factor(no_crit, "water")["max_pct"] > factor(no_norm, "water")["max_pct"] > 0


def test_a_late_logged_irrigation_is_a_certain_loss_a_missing_one_is_uncertain():
    late = [a if a[1] != "irr_1" else ("irrigation", "irr_1", SOW + timedelta(days=22 + 12)) for a in on_time()]
    f = factor(run(acts=late, today=SOW + timedelta(days=101)), "water")
    assert f and f["certain_pct"] == f["max_pct"] > 0                 # logged late: certain
    nothing = factor(run(today=SOW + timedelta(days=101)), "water")
    assert nothing["certain_pct"] == 0 and nothing["max_pct"] > 20    # not logged: could be a missed log
    assert 0 < nothing["loss_pct"] < nothing["max_pct"]


def test_range_is_ordered_and_unlogged_widens_it_and_lowers_confidence():
    logged = run(acts=on_time(), today=SOW + timedelta(days=101))
    unlogged = run(today=SOW + timedelta(days=101))
    assert unlogged["low_kg"] < unlogged["expected_kg"] < unlogged["high_kg"]
    assert (unlogged["high_kg"] - unlogged["low_kg"]) > (logged["high_kg"] - logged["low_kg"])
    assert Y.CONF_ORDER.index(unlogged["confidence"]) < Y.CONF_ORDER.index(logged["confidence"]) or \
        unlogged["confidence"] == "low"


def test_heavy_rain_around_the_date_covers_a_missed_irrigation():
    t = SOW + timedelta(days=22)
    rain = {t + timedelta(days=i): 12.0 for i in range(-1, 3)}      # 48 mm around irr_1
    spec = L.crop_spec(CAL, "wheat")
    ctx = {"id": "c", "crop_type": "wheat", "sowing": SOW, "created_at": datetime(2026, 11, 15), "created": SOW,
           "last_action": None, "actions": [], "events": [], "soil": {}}
    tasks = L.crop_tasks(ctx, spec, RULES, SOW + timedelta(days=45), None)
    kw = dict(crop_key="wheat", variety=None, sowing=SOW, today=SOW + timedelta(days=45), spec=spec, tasks=tasks,
              province="Punjab", soil=None, daily=None, health_status="healthy")
    dry, wet = Y.estimate(**kw), Y.estimate(**kw, rain=rain)
    assert factor(wet, "water")["max_pct"] < factor(dry, "water")["max_pct"] * 0.5


def test_fertiliser_late_or_missed_counts():
    acts = [a for a in on_time() if a[0] != "fertilizer"]
    f = factor(run(acts=acts, today=SOW + timedelta(days=101)), "nutrient")
    assert f and f["max_pct"] == pytest.approx(30.0, abs=0.1) and f["certain_pct"] == 0


def test_steps_dated_before_the_crop_was_added_are_not_held_against_the_farmer():
    spec = L.crop_spec(CAL, "wheat")
    added = SOW + timedelta(days=70)                                  # app crop added at day 70
    ctx = {"id": "c", "crop_type": "wheat", "sowing": SOW, "created_at": datetime.combine(added, datetime.min.time()),
           "created": added, "last_action": None, "actions": [], "events": [], "soil": {}}
    tasks = L.crop_tasks(ctx, spec, RULES, added, None)
    r = Y.estimate(crop_key="wheat", variety=None, sowing=SOW, today=added, spec=spec, tasks=tasks, province=None,
                   soil=None, daily=None, health_status="healthy", tracked_from=added)
    assert not factor(r, "water") and r["tracking"]["untracked"] >= 1


# ── disease ──
RUST = {"at": datetime(2027, 1, 10, 9), "source": "scan", "label": "Yellow Rust", "healthy": False, "unsure": False}


def test_untreated_rust_costs_more_than_treated_and_cured_costs_least():
    today = date(2027, 1, 20)
    base = [a for a in on_time(upto=50)]
    untreated = run(today=today, acts=base, events=[RUST])
    f_un = factor(untreated, "disease")
    cid = "yellow-rust_20270110"
    treated = run(today=today, events=[RUST], acts=base + [("pesticide", f"spray_{cid}_1", date(2027, 1, 11))])
    f_tr = factor(treated, "disease")
    cured_ev = RUST | {}
    cured = run(today=today, events=[RUST, {"at": datetime(2027, 1, 18, 9), "source": "scan", "label": "healthy wheat",
                                            "healthy": True, "unsure": False}],
                acts=base + [("pesticide", f"spray_{cid}_1", date(2027, 1, 11))])
    f_cu = factor(cured, "disease")
    assert f_un["max_pct"] > f_tr["max_pct"] >= (f_cu["max_pct"] if f_cu else 0)
    assert f_un["max_pct"] > 20 and f_tr["loss_pct"] < 8                # yellow rust: 35 % potential, 15 % kept
    assert untreated["expected_kg"] < treated["expected_kg"]


def test_a_late_first_spray_helps_less():
    base = on_time(upto=50)
    cid = "yellow-rust_20270110"
    early = run(today=date(2027, 2, 5), events=[RUST], acts=base + [("pesticide", f"spray_{cid}_1", date(2027, 1, 11))])
    late = run(today=date(2027, 2, 5), events=[RUST], acts=base + [("pesticide", f"spray_{cid}_1", date(2027, 1, 30))])
    assert factor(late, "disease")["max_pct"] > factor(early, "disease")["max_pct"]


def test_an_unclear_scan_is_a_tiny_loss_and_a_healthy_scan_none():
    unsure = {"at": datetime(2027, 1, 10, 9), "source": "scan", "label": "Not sure", "healthy": False, "unsure": True}
    f = factor(run(today=date(2027, 1, 12), acts=on_time(upto=50), events=[unsure]), "disease")
    assert f and f["max_pct"] <= 3
    ok = {"at": datetime(2027, 1, 10, 9), "source": "scan", "label": "healthy", "healthy": True, "unsure": False}
    assert not factor(run(today=date(2027, 1, 12), acts=on_time(upto=50), events=[ok]), "disease")


def test_crop_health_flag_is_only_a_fallback():
    assert factor(run(health="critical", acts=on_time(), today=SOW + timedelta(days=101)), "health_flag")["max_pct"] == 10
    with_course = run(health="critical", today=date(2027, 1, 12), acts=on_time(upto=50), events=[RUST])
    assert not factor(with_course, "health_flag")


# ── soil ──
def test_salinity_follows_maas_hoffman():
    soil = {"statuses": {}, "ece": 4.5, "ph": 7.5, "esp": None}
    maize = run("maize", date(2026, 3, 1), date(2026, 3, 2), soil=soil)
    assert factor(maize, "soil_salinity")["max_pct"] == pytest.approx(12 * (4.5 - 1.7), abs=0.1)
    assert not factor(run(soil=soil), "soil_salinity")                       # wheat tolerates up to 6 dS/m
    assert factor(run(soil=soil | {"ece": 8.0}), "soil_salinity")["max_pct"] == pytest.approx(7.1 * 2.0, abs=0.1)


def test_low_phosphorus_loss_shrinks_when_the_soil_report_fixes_are_applied():
    soil = {"statuses": {"p_mgkg": "Low"}, "ece": None, "ph": None, "esp": None}
    assert factor(run(soil=soil), "soil_phosphorus")["max_pct"] == 10
    ym, yc = Y.model(), Y.model()["crops"]["wheat"]
    done = Y.soil_factors(yc, ym, soil, 1.0)
    assert done[0]["max_pct"] == pytest.approx(10 * (1 - 0.7), abs=0.1)


def test_high_ph_and_sodic_and_the_soil_cap():
    ym, yc = Y.model(), Y.model()["crops"]["wheat"]
    assert Y.soil_factors(yc, ym, {"statuses": {}, "ph": 8.7}, 0)[0]["max_pct"] == 10
    assert Y.soil_factors(yc, ym, {"statuses": {}, "ph": 8.3}, 0)[0]["max_pct"] == 5
    assert Y.soil_factors(yc, ym, {"statuses": {}, "esp": 22, "ph": 9}, 0)[0]["code"] == "soil_sodic"
    bad = {"statuses": {"p_mgkg": "Low", "k_mgkg": "Low", "om_pct": "Low"}, "ece": 12, "ph": 8.9, "esp": None}
    assert sum(f["max_pct"] for f in Y.soil_factors(Y.model()["crops"]["maize"], ym, bad, 0)) <= 45.1
    assert Y.soil_factors(yc, ym, None, 0) == []


# ── weather ──
def hot(start, n, tmax):
    return [{"date": start + timedelta(days=i), "tmax": tmax, "tmin": 20, "rain": 0.0} for i in range(n)]


def test_heat_counts_only_at_the_sensitive_stage():
    grain_fill = SOW + timedelta(days=125)
    r = run(today=grain_fill + timedelta(days=9), daily=hot(grain_fill, 8, 38))
    f = factor(r, "heat")
    assert f["params"]["days"] == 8 and f["max_pct"] == pytest.approx(8 * (0.1 + 0.05 * 5), abs=0.1)  # small by design: backtest found no heat signal
    early = run(today=SOW + timedelta(days=40), daily=hot(SOW + timedelta(days=30), 8, 38))
    assert not factor(early, "heat")                                       # tillering: heat is not the problem
    assert not factor(run(today=grain_fill, daily=hot(grain_fill, 8, 31)), "heat")  # under the threshold


def test_frost_hits_sensitive_crops_only():
    nights = [{"date": date(2027, 1, 10) + timedelta(days=i), "tmax": 14, "tmin": -1, "rain": 0.0} for i in range(3)]
    potato = run("potato", date(2026, 12, 1), date(2027, 1, 14), daily=nights)
    assert factor(potato, "frost")["max_pct"] == 18
    assert not factor(run(today=date(2027, 1, 14), daily=nights), "frost")  # wheat takes frost


def test_without_weather_the_estimate_still_works_and_old_crops_lose_confidence():
    r = run(acts=on_time(), today=SOW + timedelta(days=101))
    assert not r["weather_used"]
    r2 = run(acts=on_time(), today=SOW + timedelta(days=101), daily=hot(SOW, 3, 25))
    assert r2["weather_used"] and Y.CONF_ORDER.index(r2["confidence"]) >= Y.CONF_ORDER.index(r["confidence"])


def test_open_meteo_daily_parser_skips_nothing_and_defaults_rain():
    j = {"daily": {"time": ["2026-12-01", "2026-12-02"], "temperature_2m_max": [20.5, 22.0],
                   "temperature_2m_min": [5.0, None], "precipitation_sum": [None, 3.2]}}
    rows = S.daily_from_open_meteo(j)
    assert rows[0] == {"date": date(2026, 12, 1), "tmax": 20.5, "tmin": 5.0, "rain": 0.0}
    assert rows[1]["tmin"] is None and rows[1]["rain"] == 3.2
    assert S.daily_from_open_meteo({}) == []


# ── combining ──
def test_combine_is_multiplicative_and_floored():
    assert Y.combine([10, 10]) == pytest.approx(0.81)
    assert Y.combine([]) == 1.0 and Y.combine([200]) == pytest.approx(0.05)
    awful = run("maize", date(2026, 3, 1), date(2026, 6, 20), soil={"statuses": {"p_mgkg": "Low"}, "ece": 14},
                health="critical")
    assert awful["retained_pct"] >= 12 and awful["expected_kg"] >= awful["low_kg"] > 0


def test_variety_changes_the_baseline_and_progress_narrows_the_range():
    basmati = run("rice", date(2026, 6, 10), date(2026, 6, 12))
    irri = run("rice", date(2026, 6, 10), date(2026, 6, 12), variety="IRRI-6")
    assert irri["baseline_kg"] == round(basmati["baseline_kg"] * 1.4)
    wx = hot(SOW, 3, 22)                                  # same confidence for both: weather present
    early = run(today=SOW + timedelta(days=5), acts=on_time(upto=0), daily=wx)
    late = run(today=SOW + timedelta(days=140), acts=on_time(), daily=wx)
    assert (early["high_kg"] - early["low_kg"]) > (late["high_kg"] - late["low_kg"])


def test_a_crop_with_no_model_returns_none():
    spec = L.crop_spec(CAL, "wheat")
    assert Y.estimate(crop_key="mango", variety=None, sowing=SOW, today=SOW, spec=spec,
                      tasks={"irrigations": [], "nutrients": [], "courses": []}, province=None, soil=None,
                      daily=None, health_status="healthy") is None


# ── area / amounts ──
def test_amounts_per_acre_and_total():
    est = {"expected_kg": 1600, "low_kg": 1200, "high_kg": 1800, "baseline_kg": 1600, "best_kg": 2400,
           "avg_kg": 1250, "product": "grain"}
    pa, total = S._amounts(est, 2.5)
    assert pa["expected_maund"] == 40.0 and total["expected_kg"] == 4000 and total["expected_maund"] == 100.0
    assert S._amounts(est, None)[1] is None


# ── texts ──
def test_every_text_has_four_languages_with_the_same_placeholders():
    holes = lambda s: sorted(re.findall(r"\{(\w+)\}", s))   # noqa: E731
    for k, d in T.T.items():
        assert set(d) == {"en", "ur", "pa", "skr"}, k
        assert all(holes(d[l]) == holes(d["en"]) for l in d), k


def test_every_factor_code_has_a_text():
    keys = {"f_" + c for c in ("sowing_late", "water", "nutrient", "health_flag", "soil_salinity", "soil_phosphorus",
                              "soil_potassium", "soil_organic", "soil_ph", "soil_sodic", "heat", "frost")}
    keys |= {f"f_disease_{s}" for s in ("active", "finished", "cured", "healthy", "not_working", "unclear")}
    assert keys <= set(T.T)
    assert T.t("f_water", "skr", n=2, critical=1) and T.t("summary", "pa", exp=40, lo=30, hi=48)
    assert T.pick({"en": "Wheat", "ur": "گندم"}, "pa") == "گندم" and T.pick({"en": "Wheat"}, "ur") == "Wheat"


def test_every_factor_renders_in_every_language():
    """The route's own renderer, on real factors (a disease param named `key` once clashed with t())."""
    soil = {"statuses": {"p_mgkg": "Low", "k_mgkg": "Low", "om_pct": "Low"}, "ece": 9, "ph": 8.9, "esp": None}
    wx = [{"date": SOW + timedelta(days=125 + i), "tmax": 39, "tmin": 18, "rain": 0.0} for i in range(5)]
    cid = "yellow-rust_20270110"
    r = run(today=date(2027, 4, 1), events=[RUST], soil=soil, daily=wx, health="critical",
            acts=on_time(upto=50) + [("pesticide", f"spray_{cid}_1", date(2027, 1, 11))])
    r2 = run("potato", date(2026, 12, 1), date(2027, 1, 14), health="attention", daily=[
        {"date": date(2027, 1, 10), "tmax": 14, "tmin": -1, "rain": 0.0}])
    codes = set()
    for res in (r, r2, run(sow=date(2026, 12, 20), today=date(2027, 4, 1))):
        for f in res["factors"]:
            codes.add(f["code"])
            for lang in ("en", "ur", "pa", "skr"):
                out = S.render_factor(f, lang)
                assert out["text"] and "{" not in out["text"], (f["code"], lang)
    assert {"disease", "heat", "water", "nutrient", "sowing_late", "frost", "soil_salinity"} <= codes
