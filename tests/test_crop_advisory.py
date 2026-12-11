"""Pure unit tests for Module 3: no DB, no network, no Redis.

The alert tests use the app team's own test vectors (zarailink-app test/module3/lifecycle_progress_test.dart,
crop_notify_test.dart, crop_engine_test.dart): same crop, same "now", same expected ids, so a server push and the
phone's own notification of the same event carry the same id and the phone shows it once.
"""
import asyncio
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.services import advisory_jobs as J
from app.services import advisory_logic as L
from app.services import zarai_bot

CAL = L.calendar()
RULES = L.rules_from_calendar(CAL)
TODAY = date(2026, 11, 18)                  # the app tests' `now` = 2026-11-18 10:00 local (PKT)
NOW_UTC = datetime(2026, 11, 18, 5)
TODAY_START = datetime(2026, 11, 17, 19)    # local midnight as naive UTC
CID = "aaaa1111-crop"


def spec(name="Wheat"):
    return L.crop_spec(CAL, name)


def did(typ, step, on):
    return {"type": typ, "step_id": step, "completed_at": on, "at": datetime.combine(on, datetime.min.time())}


def crop(name="Wheat", days_ago=0, actions=(), cid=CID):
    """Followed in the app since sowing (like the app tests), so its past steps are not "before tracking"."""
    sowing = TODAY - timedelta(days=days_ago)
    return {"id": cid, "crop_type": name, "sowing": sowing, "created": sowing, "created_at": NOW_UTC,
            "last_action": None, "actions": list(actions), "events": [], "soil": {}}


def plan(c, wx=None):
    return J.plan_alerts(c, wx, NOW_UTC, RULES, spec(c["crop_type"]) if c else None)


def reminders(c):
    """Water and fertiliser reminders, without the "do it with the next one" notes (the basal dose, missed at
    sowing, has its own `_merged` note; lifecycle_progress_test.dart filters it the same way)."""
    return [a for a in plan(c)["alerts"] if a["alert_type"] in ("irrigation", "fertilizer")
            and not a["id"].endswith("_merged")]


def wx(next24=0.0, last48=0.0):
    """An outlook with rain only (the schedule reads rain_next24, rain_last48 and the per-day forecast)."""
    return {"rain_next24": next24, "rain_last48": last48,
            "days": [{"date": TODAY + timedelta(days=i), "rain": next24 if i == 0 else 0.0, "wind_max": 10.0}
                     for i in range(3)]}


def sched(c, kind="irrigation", o=None):
    t = L.crop_tasks(c, spec(c["crop_type"]), RULES, TODAY, o)
    return t["irrigations" if kind == "irrigation" else "nutrients"]


def step(tasks, sid):
    return next(t for t in tasks if t["step"]["id"] == sid)


# ─── calendar (app/data/crop_calendar.json = the app's assets/crop_advisory/crop_calendar.json) ───

def test_calendar_rules_and_specs():
    assert CAL is not None, "app/data/crop_calendar.json is missing"
    assert RULES["rain_24h_mm"] == {"amber": 20, "red": 50} and RULES["due_window_days"] == 3
    assert RULES["missed_after_days"] == 10 and RULES["stale_after_days"] == 7 and RULES["window_hours"] == 48
    for name in ("Wheat", "wheat", "Sugarcane", "Chilli", "Mustard", "corn", "Canola"):  # app names, keys, aliases
        assert L.crop_spec(CAL, name) is not None, name
    assert L.crop_spec(CAL, "corn")["key"] == "maize" and L.crop_spec(CAL, "Mango") is None
    assert len(CAL["crops"]) == 11
    for key, s in CAL["crops"].items():
        assert s["irrigations"] and s["nutrients"] and s["stages"][-1]["to"] == s["duration_days"][1], key


# ─── schedule follows logged progress (lifecycle_progress_test.dart) ───

WHEAT40 = TODAY - timedelta(days=40)
IRR1, IRR2 = WHEAT40 + timedelta(days=22), WHEAT40 + timedelta(days=50)


def test_late_irrigation_moves_the_next_ones():
    t = step(sched(crop(days_ago=40, actions=[did("irrigation", "irr_1", IRR1 + timedelta(days=6))])), "irr_2")
    assert t["due"] == IRR2 + timedelta(days=6) and t["shift"] == 6


def test_early_irrigation_brings_the_next_forward_and_shift_is_capped():
    early = sched(crop(days_ago=40, actions=[did("irrigation", "irr_1", IRR1 - timedelta(days=4))]))
    assert step(early, "irr_2")["due"] == IRR2 - timedelta(days=4)
    capped = sched(crop(days_ago=40, actions=[did("irrigation", "irr_1", IRR1 + timedelta(days=40))]))
    assert step(capped, "irr_2")["shift"] == L.MAX_SCHEDULE_SHIFT_DAYS == 21


def test_fertiliser_with_an_irrigation_follows_it():
    late = IRR1 + timedelta(days=6)
    nut = sched(crop(days_ago=40, actions=[did("irrigation", "irr_1", late)]), "nutrient")
    n2 = step(nut, "nut_2")              # planned with the late irrigation; not logged for 12 days: renewed to today
    assert n2["planned"] == late and n2["state"] == "overdue" and n2["due"] == TODAY
    assert step(nut, "nut_3")["due"] == IRR2 + timedelta(days=6)


def test_nothing_logged_the_missed_step_gets_today_and_the_next_moves_with_it():
    tasks = sched(crop(days_ago=40))                     # irr_1 (day 22) 18 days late, never logged
    assert step(tasks, "irr_1")["due"] == TODAY and step(tasks, "irr_1")["planned"] == IRR1
    t = step(tasks, "irr_2")
    assert t["due"] == IRR2 + timedelta(days=18) and t["shift"] == 18
    assert step(sched(crop(days_ago=22)), "irr_2")["due"] == TODAY + timedelta(days=28)   # on time: calendar dates


def test_states_due_overdue_and_next_task():
    tasks = sched(crop(days_ago=22))
    assert step(tasks, "irr_1")["state"] == "due" and L.next_task(tasks)["step"]["id"] == "irr_1"
    late = step(sched(crop(days_ago=26)), "irr_1")                         # 4 days late: past its 3-day deadline
    assert late["state"] == "overdue" and late["due"] == TODAY             # ... so it gets a new date: today
    very = step(sched(crop(days_ago=33)), "irr_1")                         # 11 days late: never dropped
    assert very["state"] == "overdue" and very["due"] == TODAY
    done = sched(crop(days_ago=22, actions=[did("irrigation", "irr_1", TODAY)]))
    assert step(done, "irr_1")["state"] == "done" and L.next_task(done)["step"]["id"] == "irr_2"


# ─── deadline reminders: phone and FCM, same ids (lifecycle_progress_test.dart, crop_notify_test.dart) ───

def test_day_before_green_heads_up_for_irrigation_and_fertiliser():
    r = reminders(crop(days_ago=21))
    assert {a["id"] for a in r} >= {"irrigation_irr_1_aaaa1111_soon", "fertilizer_nut_2_aaaa1111_soon"}
    assert all(a["severity"] == "green" for a in r)
    assert "یوریا" in next(a for a in r if a["alert_type"] == "fertilizer")["message"]["ur"]   # the dose


def test_on_the_day_amber_with_the_dose():
    r = reminders(crop(days_ago=22))
    assert [a["id"] for a in r] == ["irrigation_irr_1_aaaa1111", "fertilizer_nut_2_aaaa1111"]
    assert all(a["severity"] == "amber" for a in r)
    assert r[0]["valid_until"] == TODAY_START + timedelta(days=1)


def test_not_logged_late_wording_and_a_nudge_every_3_days():
    one = reminders(crop(days_ago=23))[0]                                  # the day after: its own "missed" id
    assert one["id"] == "irrigation_irr_1_aaaa1111_missed" and "was due yesterday" in one["title"]["en"]
    two = reminders(crop(days_ago=24))[0]                                  # same id: notified once
    assert two["id"] == "irrigation_irr_1_aaaa1111_missed" and "2 days late" in two["title"]["en"]
    late1 = reminders(crop(days_ago=26))[0]                                 # past the deadline: the new date
    assert late1["id"] == "irrigation_irr_1_aaaa1111_late1" and "missed its deadline" in late1["title"]["en"]
    assert "New date: today" in late1["message"]["en"]
    assert reminders(crop(days_ago=29))[0]["id"] == "irrigation_irr_1_aaaa1111_late2"


def test_not_reminded_two_days_before_and_none_once_done():
    assert not [a for a in reminders(crop(days_ago=20)) if a["alert_type"] == "irrigation"]
    done = reminders(crop(days_ago=22, actions=[did("irrigation", "irr_1", TODAY)]))
    assert not [a for a in done if a["id"].startswith("irrigation_irr_1")]
    logged = reminders(crop(days_ago=22, actions=[did("fertilizer", "nut_2", TODAY)]))
    assert not [a for a in logged if "nut_2" in a["id"]]


def test_rain_postpones_irrigation_fr32_and_fertiliser_only_for_heavy_rain():
    t = L.next_task(sched(crop(days_ago=22), o=wx(12.0)))
    assert t["state"] == "postponed" and t["reason"] == "rain_next24" and t["due"] == TODAY + timedelta(days=1)
    a = L.task_reminder(spec(), CID, t, TODAY, TODAY_START)
    assert a["id"] == "irrigation_irr_1_aaaa1111_postponed" and a["severity"] == "green" and "12 mm" in a["message"]["en"]
    assert "New date: tomorrow" in a["message"]["en"]
    assert L.next_task(sched(crop(days_ago=22), o=wx(4.0)))["state"] == "due"            # needs > 5 mm
    assert L.next_task(sched(crop(days_ago=22), o=wx(0.0, 20.0)))["reason"] == "rain_last48"
    assert step(sched(crop(days_ago=30, cid=CID), "nutrient", wx(12.0)), "nut_3")["state"] != "postponed"  # <= 15 mm


def test_logging_a_step_clears_every_reminder_id_it_can_have():
    """crop_service.upsert_action expires every alert whose id starts with <kind>_<step>_<crop key>."""
    assert L.reminder_kind_of_action("fertilizer", "nut_2") == "fertilizer"
    assert L.reminder_kind_of_action("pesticide", "spray_yellow-rust_20261204_1") == "spray"
    assert L.reminder_kind_of_action("treatment", "care_x") == "care"
    assert L.reminder_kind_of_action("disease_check", "check_x") == "check"
    assert L.reminder_kind_of_action("note", "soil_test") == "soil"
    assert L.reminder_kind_of_action("note", "irr_1", "reschedule:flood") == "irrigation"   # a move retires old ids
    assert L.reminder_kind_of_action("note", "irr_1", "just a note") is None
    assert L.reminder_kind_of_action("irrigation", None) is None
    prefix = L.task_id("fertilizer", "nut_2", CID)
    for i in ("fertilizer_nut_2_aaaa1111", "fertilizer_nut_2_aaaa1111_soon", "fertilizer_nut_2_aaaa1111_late3",
              "fertilizer_nut_2_aaaa1111_merged", "fertilizer_nut_2_aaaa1111_m20261209_late1"):
        assert i.startswith(prefix)
    assert not "fertilizer_nut_20_aaaa1111".startswith(prefix)


def test_harvest_window_open_once_then_weekly():
    assert [a["id"] for a in plan(crop(days_ago=150))["alerts"] if a["alert_type"] == "harvest"] == ["harvest_open_aaaa1111"]
    late = [a for a in plan(crop(days_ago=175))["alerts"] if a["alert_type"] == "harvest"]
    assert [a["id"] for a in late] == ["harvest_overdue_aaaa1111_1"] and late[0]["severity"] == "amber"
    assert not [a for a in plan(crop(days_ago=60))["alerts"] if a["alert_type"] == "harvest"]


def test_every_crop_gets_reminders_on_its_own_dates():
    for key, s in CAL["crops"].items():
        c = crop(s["app_crop"], days_ago=s["irrigations"][0]["day"], cid=f"{key}-crop-id")
        assert [a for a in reminders(c) if a["alert_type"] == "irrigation"], key


# ─── stage, stale (crop_engine_test.dart) ───

def test_stage_status():
    st = L.stage_status(spec(), date(2026, 11, 1), date(2026, 12, 1))
    assert st["day"] == 30 and L.stage_code(st) == "tillering" and not st["planned"] and not st["harvest_due"]
    assert L.stage_status(spec(), date(2026, 12, 1), date(2026, 11, 16))["planned"]
    assert L.stage_code(L.stage_status(spec(), date(2026, 12, 1), date(2026, 11, 16))) == "planned"
    late = L.stage_status(spec(), date(2026, 1, 1), date(2026, 11, 16))
    assert late["harvest_due"] and late["overdue"] and L.stage_code(late) == spec()["stages"][-1]["code"]


def test_stage_alert_for_three_days_of_a_new_stage_not_the_first():
    till = next(s for s in spec()["stages"] if s["code"] == "tillering")["from"]   # 21
    for d in range(till, till + 4):
        assert any(a["id"] == "stage_tillering_aaaa1111" for a in plan(crop(days_ago=d))["alerts"]), d
    assert not any(a["alert_type"] == "stage" for a in plan(crop(days_ago=till + 4))["alerts"])
    assert not any(a["alert_type"] == "stage" for a in plan(crop(days_ago=0))["alerts"])   # first stage: none
    assert plan(crop(days_ago=30))["stage"] == "tillering"


def test_stale_from_creation_or_last_action_not_crop_edits():
    old = {**crop(days_ago=40), "created_at": NOW_UTC - timedelta(days=10)}
    assert [a["id"] for a in plan(old)["alerts"] if a["alert_type"] == "stale"] == ["stale_aaaa1111_1"]
    recent = {**old, "last_action": NOW_UTC - timedelta(days=2)}
    assert not [a for a in plan(recent)["alerts"] if a["alert_type"] == "stale"]


# ─── weather (crop_engine_test.dart weather alerts; outlookFrom) ───

def wxo(max_rain24=0.0, t_min=12.0, t_max=24.0, wind=10.0, rain_last14=10.0, tmax_mean14=25.0):
    now = datetime(2026, 11, 18, 10)
    return {"now": now, "rain_next24": max_rain24, "rain_last48": 0.0, "max_rain24": max_rain24, "t_min": t_min,
            "t_max": t_max, "wind_max": wind, "rain_last14": rain_last14, "tmax_mean14": tmax_mean14, "heavy_at": None,
            "frost_at": None, "heat_at": None, "wind_at": None}


def sev(alerts, kind):
    return next((a["severity"] for a in alerts if a["alert_type"] == kind), None)


def test_weather_thresholds_like_the_phone():
    w = lambda **k: L.weather_alerts(wxo(**k), RULES, NOW_UTC)  # noqa: E731
    assert w() == []
    assert sev(w(max_rain24=25), "rain") == "amber" and sev(w(max_rain24=60), "rain") == "red"
    assert sev(w(max_rain24=15), "rain") is None and sev(w(max_rain24=20), "rain") is None    # needs > 20
    assert sev(w(t_min=3), "frost") == "amber" and sev(w(t_min=-1), "frost") == "red"
    assert sev(w(t_min=0), "frost") == "red"                                                   # red at <= 0
    assert sev(w(wind=65), "wind") == "amber" and sev(w(wind=85), "wind") == "red" and sev(w(wind=60), "wind") is None
    assert sev(w(t_max=40), "heat") == "amber" and sev(w(t_max=45), "heat") == "red"           # >= 40, >= 45
    potato = L.weather_alerts(wxo(t_min=2), RULES, NOW_UTC, spec=spec("Potato"), crop_id=CID)
    assert sev(potato, "frost") == "red"                                                       # frost-sensitive crop
    assert sev(L.weather_alerts(wxo(t_min=2), RULES, NOW_UTC, spec=spec(), crop_id=CID), "frost") == "amber"


def test_weather_ids_stable_and_area_wide():
    a, b = L.weather_alerts(wxo(t_min=1), RULES, NOW_UTC), L.weather_alerts(wxo(t_min=1), RULES, NOW_UTC)
    assert a[0]["id"] == b[0]["id"] == "frost_20261118_all" and a[0]["title"]["ur"]
    own = L.weather_alerts(wxo(t_min=1), RULES, NOW_UTC, spec=spec(), crop_id=CID)
    assert own[0]["id"] == "frost_20261118_aaaa1111" and "Wheat" in own[0]["message"]["en"]


def test_dry_spell_only_for_a_growing_crop():
    dry = dict(rain_last14=1.0, tmax_mean14=36.0)
    assert sev(L.weather_alerts(wxo(**dry), RULES, NOW_UTC), "dry") is None                     # area-wide: never
    growing = L.stage_status(spec(), TODAY - timedelta(days=30), TODAY)
    assert sev(L.weather_alerts(wxo(**dry), RULES, NOW_UTC, spec=spec(), stage=growing, crop_id=CID), "dry") == "amber"
    assert sev(L.weather_alerts(wxo(rain_last14=3.0, tmax_mean14=36.0), RULES, NOW_UTC, spec=spec(), stage=growing,
                                crop_id=CID), "dry") is None


def open_meteo(rain_at=(), mm=0.0, temp=20.0, cold_at=(), cold=1.0):
    """Hourly Open-Meteo JSON (wall clock, PKT) from 14 days before to 3 days after local midnight of TODAY.
    rain_at / cold_at: hour offsets from that midnight."""
    start = datetime.combine(TODAY, datetime.min.time()) - timedelta(days=14)
    hours = range(17 * 24)
    off = lambda h: h - 14 * 24  # noqa: E731
    return {"utc_offset_seconds": 18000, "hourly": {
        "time": [(start + timedelta(hours=h)).isoformat(timespec="minutes") for h in hours],
        "temperature_2m": [cold if off(h) in cold_at else temp for h in hours],
        "relative_humidity_2m": [50.0 for _ in hours],
        "precipitation": [mm if off(h) in rain_at else 0.0 for h in hours],
        "wind_speed_10m": [5.0 for _ in hours]}}


def test_outlook_from_open_meteo():
    o = L.outlook(open_meteo(rain_at=range(30, 42), mm=3.0, cold_at=range(50, 53)), NOW_UTC)
    assert o["now"] == datetime(2026, 11, 18, 10)
    # like the phone, the rain alert is dated at the first wet hour of the wettest 24 h, not the window's dry start
    assert o["max_rain24"] == pytest.approx(36.0) and o["heavy_at"] == datetime(2026, 11, 19, 6)
    assert o["heavy_end"] == datetime(2026, 11, 19, 17)
    assert o["rain_next24"] == pytest.approx(15.0) and o["t_min"] == 1.0 and o["frost_at"] == datetime(2026, 11, 20, 2)
    assert L.outlook({"utc_offset_seconds": 18000, "hourly": {"time": []}}, NOW_UTC) is None


def test_plan_weather_alert_ids_per_crop_and_area_wide():
    j = open_meteo(rain_at=range(30, 42), mm=6.0)   # 72 mm on 19 Nov, 06:00-17:00: red, dated 19 Nov
    rain = [a for a in plan(crop(days_ago=30), j)["alerts"] if a["alert_type"] == "rain"]
    assert [(a["id"], a["severity"]) for a in rain] == [("rain_20261119_aaaa1111", "red")]
    assert rain[0]["title"]["en"] == "Heavy rain: about 72 mm tomorrow"
    area = [a for a in plan(None, j)["alerts"]]       # the heavy-rain day gets no second "rain ahead" alert
    assert [a["id"] for a in area] == ["rain_20261119_all"] and area[0]["crop_id"] is None
    wet = plan(crop(days_ago=22), open_meteo(rain_at=range(12, 20), mm=1.0))    # 8 mm in the next 24 h -> FR3.2
    assert [a["id"] for a in wet["alerts"] if a["alert_type"] == "irrigation"] == ["irrigation_irr_1_aaaa1111_postponed"]


# ─── push policy (crop_notify_test.dart pickNotifications, notificationCandidates) ───

def _alert(i, s, typ="pest", ts=0):
    return {"id": i, "severity": s, "alert_type": typ, "created_at": datetime(2026, 1, 1, 0, 0, ts),
            "title": {"en": "T", "ur": "ٹ"}, "message": {"en": "M", "ur": "م"}, "action": {"en": "A", "ur": "ا"},
            "crop_id": "3f1c2a9b-aaaa-bbbb-cccc-111122223333"}


def ids(xs):
    return [x["id"] for x in xs]


def test_cap_highest_severity_first_red_not_capped():
    a = [_alert("g1", "green"), _alert("a1", "amber"), _alert("a2", "amber"), _alert("r1", "red"), _alert("a3", "amber")]
    send, _ = L.select_pushes(a, quiet=False, sent_today=1)   # 1 amber already today: 2 more + red
    assert ids(send) == ["r1", "a1", "a2"]
    assert ids(L.select_pushes(a, quiet=False, sent_today=3)[0]) == ["r1"]


def test_quiet_hours_only_red():
    a = [_alert("r", "red"), _alert("a", "amber"), _alert("g", "green")]
    assert ids(L.select_pushes(a, quiet=True, sent_today=0)[0]) == ["r"]
    assert [L.is_quiet(h) for h in (5, 6, 20, 21, 23, 0)] == [True, False, False, True, True, True]


def test_one_push_per_weather_event_across_crops():
    a = [_alert("frost_20261218_aaaa1111", "amber", "frost"), _alert("frost_20261218_bbbb2222", "amber", "frost"),
         _alert("irrigation_irr_1_bbbb2222", "amber", "irrigation")]
    send, covered = L.select_pushes(a, quiet=False, sent_today=0)
    assert ids(send) == ["frost_20261218_aaaa1111", "irrigation_irr_1_bbbb2222"]
    assert ids(covered) == ["frost_20261218_bbbb2222"]
    later, covered = L.select_pushes(a[1:2], quiet=False, sent_today=0, pushed_events=frozenset({"frost_20261218"}))
    assert later == [] and ids(covered) == ["frost_20261218_bbbb2222"]      # pushed in an earlier run


def test_build_push_matches_frontend_contract():
    m = L.build_push(_alert("frost_20261218_3f1c2a9b", "red", "frost"))
    nl = chr(10)
    assert m["title"] == "T · ٹ" and m["body"] == f"M{nl}A{nl}{nl}م{nl}ا"     # English (message, action), then Urdu
    assert m["data"] == {"type": "weather_alert", "alert_id": "frost_20261218_3f1c2a9b", "severity": "red",
                         "crop_id": "3f1c2a9b-aaaa-bbbb-cccc-111122223333", "title_en": "T", "title_ur": "ٹ",
                         "body_en": f"M{nl}A", "body_ur": f"م{nl}ا"}
    same = L.build_push({**_alert("x", "amber"), "title": "T", "message": "M", "action": None})
    assert (same["title"], same["body"]) == ("T", "M")                     # same text both sides: said once
    assert m["android"] == {"priority": "high", "notification": {"tag": "frost_20261218_3f1c2a9b", "channel_id": "crop_alerts"}}
    types = {t: L.push_type(t) for t in ("rain", "frost", "heat", "wind", "dry", "pest", "stage", "stale",
                                         "irrigation", "fertilizer", "harvest")}
    assert set(types.values()) == {"weather_alert", "pest_alert", "crop_stage", "advisory_stale", "irrigation_reminder",
                                   "fertilizer_reminder", "harvest_reminder"}   # the app's cropAdvisoryPushTypes
    assert "crop_id" not in L.build_push({**_alert("x", "amber"), "crop_id": None})["data"]


def test_build_push_is_english_then_urdu():
    a = {**_alert("frost_20261218_3f1c2a9b", "red", "frost"), "title": {"en": "Frost risk tonight", "ur": "آج رات کہر کا خطرہ"},
         "message": {"en": "Wheat: give a light irrigation this evening.", "ur": "گندم: آج شام ہلکا پانی لگائیں۔"},
         "action": None}
    m = L.build_push(a)
    assert m["title"] == "Frost risk tonight · آج رات کہر کا خطرہ"
    assert m["body"] == "Wheat: give a light irrigation this evening." + chr(10) * 2 + "گندم: آج شام ہلکا پانی لگائیں۔"
    assert m["data"]["title_ur"] == "آج رات کہر کا خطرہ" and m["data"]["body_en"].startswith("Wheat")


def test_alert_ids_match_phone():
    assert L.pest_id("Late Blight", date(2026, 12, 16), "3f1c2a9b-x") == "pest_Late_Blight_20261216_3f1c2a9b"
    assert L.stage_id("tillering", "3f1c2a9b-x") == "stage_tillering_3f1c2a9b"
    assert L.stale_id("3f1c2a9b-x", 15) == "stale_3f1c2a9b_2"
    assert L.task_id("irrigation", "irr_2", "3f1c2a9b-x") == "irrigation_irr_2_3f1c2a9b"
    assert L.dround(2.5) == 3 and L.dround(-0.5) == -1 and L.dround(1.4) == 1   # Dart rounding, not banker's


# ─── chat proxy ───

def _settings(monkeypatch, url="https://brain.test", key="k"):
    monkeypatch.setattr(zarai_bot, "get_settings", lambda: SimpleNamespace(zarai_brain_url=url, zarai_brain_key=key, zarai_brain_timeout_s=5))


def _call(handler):
    return asyncio.run(zarai_bot.call_brain({"message": "hi"}, httpx.MockTransport(handler)))


def test_brain_ok_sends_key(monkeypatch):
    _settings(monkeypatch)
    seen = {}

    def h(req):
        seen["key"], seen["url"] = req.headers["x-brain-key"], str(req.url)
        return httpx.Response(200, json={"answer": "ok"})

    assert _call(h) == {"answer": "ok"}
    assert seen == {"key": "k", "url": "https://brain.test/api/v1/assistant/chat"}


def test_brain_unset_is_503(monkeypatch):
    _settings(monkeypatch, url=None)
    with pytest.raises(HTTPException) as e:
        _call(lambda r: httpx.Response(200, json={}))
    assert e.value.status_code == 503 and e.value.detail == "assistant_unavailable"


def test_brain_5xx_and_timeout_are_503(monkeypatch):
    _settings(monkeypatch)

    def boom(req):
        raise httpx.ConnectTimeout("t")

    for h in (lambda r: httpx.Response(502), boom):
        with pytest.raises(HTTPException) as e:
            _call(h)
        assert e.value.status_code == 503


def test_brain_auth_errors_are_503_not_401(monkeypatch):
    """A wrong brain key must not reach the phone as 401 (it would read it as its own login expiring)."""
    _settings(monkeypatch)
    for code in (401, 403, 404):
        with pytest.raises(HTTPException) as e:
            _call(lambda r, c=code: httpx.Response(c))
        assert e.value.status_code == 503


def test_brain_4xx_passes_through(monkeypatch):
    _settings(monkeypatch)
    with pytest.raises(HTTPException) as e:
        _call(lambda r: httpx.Response(422, text="bad"))
    assert e.value.status_code == 422


def test_enrich_overwrites_profile():
    u = SimpleNamespace(full_name="Real", roles=["farmer"], province="Punjab", district="Multan",
                        preferred_language="ur")
    out = zarai_bot.enrich({"message": "m", "context": {"user": {"province": "FAKE", "x": 1}}}, u)
    assert out["context"]["user"] == {"province": "Punjab", "x": 1, "name": "Real", "roles": ["farmer"],
                                      "district": "Multan"}
    assert out["context"]["server"]["profile"]["preferred_language"] == "ur"


# ─── ZaraiDost in-process with Gemini (2026-12-04) ───

def _gemini(monkeypatch, keys="g1,g2"):
    monkeypatch.setattr(zarai_bot, "get_settings", lambda: SimpleNamespace(
        gemini_api_keys=keys, zarai_llm_model="gemini-3.1-flash-lite", zarai_brain_url=None))
    zarai_bot.brain.cache_clear()


def test_with_gemini_keys_the_brain_runs_here_with_the_backends_data(monkeypatch):
    _gemini(monkeypatch)
    b = zarai_bot.brain()
    assert b.llm.keys == ["g1", "g2"] and b.llm.name == "gemini-3.1-flash-lite"
    assert b.llm.base_url == zarai_bot.GEMINI_URL and b.s.llm_timeout_s == 21.0
    assert b.s.calendar_path.is_file() and b.s.disease_rules_path.is_file() and b.s.knowledge_dir.is_dir()
    zarai_bot.brain.cache_clear()


def test_gemini_path_answers_without_the_proxy(monkeypatch):
    from app.zarai_brain.brain.llm import LLMReply
    from app.zarai_brain.brain.pipeline import Brain
    _gemini(monkeypatch)
    seen = {}

    class Fake:
        name = "gemini-3.1-flash-lite"

        def chat(self, messages, *, json_mode=True, timeout=None):
            seen["prompt"] = str(messages)
            return LLMReply(text='{"answer": "Give the first irrigation at the crown root stage.", "key_points": [], '
                                 '"actions": [], "follow_ups": [], "used_sources": [], "confidence": "high"}',
                            model=self.name, latency_ms=5)

        def health(self):
            return {}

    real = zarai_bot.brain()
    monkeypatch.setattr(zarai_bot, "brain", lambda: Brain(real.s, llm=Fake()))
    out = asyncio.run(zarai_bot.call_brain({"message": "When is the first irrigation of wheat?", "lang": "en",
                                            "context": {"user": {"name": "Ahmad Ali"}}}))
    assert out["source"] == "llm", out["flags"]
    assert "crown root" in out["answer"] and "Ahmad" not in seen["prompt"]
    with pytest.raises(HTTPException) as e:
        asyncio.run(zarai_bot.call_brain({"message": "", "lang": "en"}))
    assert e.value.status_code == 422


# ─── app 5d902f7 (2026-12-06): rain ahead, "missed", deadline reminders past the cap, new texts
#     (reminders_delivery_test.dart, lifecycle_progress_test.dart) ───

def rain_days(tomorrow=0.0, day_after=0.0):
    """Today (18 Nov) dry, then `tomorrow` and `day_after` mm of rain (rainDays in the app test)."""
    return [{"date": TODAY + timedelta(days=k), "t_min": 10, "t_max": 24, "rain": r, "wind_max": 10}
            for k, r in enumerate((0.0, tomorrow, day_after))]


def test_rain_two_days_ahead_like_the_phone():
    a = next(x for x in L.weather_alerts({**wxo(), "days": rain_days(day_after=8)}, RULES, NOW_UTC)
             if x["alert_type"] == "rain_ahead")
    assert a["id"] == "rain_ahead_20261120_all" and a["severity"] == "green"       # 8 mm < 20 // 2
    assert "in 2 days" in a["title"]["en"] and "20 Nov" in a["title"]["en"] and "پرسوں" in a["title"]["ur"]
    assert "do not water" in a["message"]["en"] and a["message"]["ur"]
    assert a["valid_until"] == datetime(2026, 11, 20, 19)                          # local midnight 21 Nov, as UTC
    t = [x for x in L.weather_alerts({**wxo(), "days": rain_days(tomorrow=6)}, RULES, NOW_UTC)
         if x["alert_type"] == "rain_ahead"]
    assert len(t) == 1 and "tomorrow" in t[0]["title"]["en"]
    assert not [x for x in L.weather_alerts({**wxo(), "days": rain_days(day_after=3)}, RULES, NOW_UTC)
                if x["alert_type"] == "rain_ahead"]                                 # drizzle does not count
    heavy = {**wxo(max_rain24=40), "days": rain_days(day_after=40), "heavy_at": datetime(2026, 11, 20, 6)}
    kinds = [x["alert_type"] for x in L.weather_alerts(heavy, RULES, NOW_UTC)]
    assert "rain" in kinds and "rain_ahead" not in kinds                           # heavy rain has its own alert
    assert L.push_type("rain_ahead") == "weather_alert"


def test_heavy_rain_across_midnight_says_both_days():
    o = {**wxo(max_rain24=30), "heavy_at": datetime(2026, 11, 18, 20), "heavy_end": datetime(2026, 11, 19, 8)}
    r = next(x for x in L.weather_alerts(o, RULES, NOW_UTC) if x["alert_type"] == "rain")
    assert r["id"] == "rain_20261118_all" and r["title"]["en"] == "Heavy rain: about 30 mm today and tomorrow"
    assert r["title"]["ur"].startswith("آج اور کل")


def test_deadline_reminders_are_never_capped():
    a = [_alert("i", "amber", "irrigation"), _alert("f", "amber", "fertilizer", 1), _alert("s", "amber", "spray", 2),
         _alert("p", "amber", "pest", 3), _alert("ra", "green", "rain_ahead", 4)]
    assert set(ids(L.select_pushes(a, quiet=False, sent_today=3)[0])) == {"i", "f", "s", "ra"}   # pest waits
    assert ids(L.select_pushes(a, quiet=True, sent_today=0)[0]) == []                               # quiet hours still


def test_stale_title_names_the_crop_and_late_soil_test_says_so():
    s = L.stale_alert(CID, NOW_UTC - timedelta(days=10), None, 7, NOW_UTC, spec(), "Wheat")
    assert s["title"]["en"] == "Wheat: advice may be out of date" and s["title"]["ur"].endswith("مشورہ پرانا ہو سکتا ہے")
    assert L.stale_alert(CID, NOW_UTC - timedelta(days=10), None, 7, NOW_UTC)["title"]["ur"].startswith("فصل:")
    assert L.soil_test_step(False)["name"]["en"] == "Get a soil test before sowing"
    late = L.soil_test_step(True)
    assert late["name"]["en"] == "Get a soil test (still useful now)" and late["detail"]["en"].startswith("Best done before")
