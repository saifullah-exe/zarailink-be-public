"""Module 3 v2 (2026-12-04): every step has a deadline and a new date when missed, the farmer can move steps,
weather holds fertiliser and sprays, a scan or report starts a treatment course, and soil steps.

Ported from the app team's own vectors (zarailink-app branch `Shahmeer's-Work`: test/module3/season_schedule_test.dart
and protection_test.dart): same "now" (2026-12-04 10:00 PKT), same crops, same expected dates and alert ids, so the
backend's pushes and the phone's own notifications agree.
"""
import json
from datetime import date, datetime, time, timedelta

from app.services import advisory_jobs as J
from app.services import advisory_logic as L

CAL = L.calendar()
RULES = L.rules_from_calendar(CAL)
BOOK = L.protection_book()
TODAY = date(2026, 12, 4)
NOW_UTC = datetime(2026, 12, 4, 5)
TODAY_START = datetime(2026, 12, 3, 19)
CID = "aaaa1111-crop"
D = timedelta


def spec(name="Wheat"):
    return L.crop_spec(CAL, name)


def crop(name="Wheat", days_ago=0, added_days_ago=None, sowing=None):
    sowing = sowing or TODAY - D(days=days_ago)
    return {"id": CID, "crop_type": name, "sowing": sowing,
            "created": TODAY - D(days=added_days_ago) if added_days_ago is not None else sowing}


def at(d, hour=9):
    return d if isinstance(d, datetime) else datetime.combine(d, time(hour))


def scan(label, days_ago, healthy=False, unsure=False):
    return {"at": at(TODAY - D(days=days_ago)), "source": "scan", "label": label, "healthy": healthy, "unsure": unsure}


def act(typ, step, on, notes=None, to=None, disease=None, outcome=None):
    return {"type": typ, "step_id": step, "completed_at": on.date() if isinstance(on, datetime) else on, "at": at(on),
            "scheduled_for": to, "notes": notes, "disease": disease, "outcome": outcome}


def dash(c, scans=(), actions=(), o=None, soil=None, today=TODAY, s=None):
    return L.crop_tasks({**c, "actions": list(actions), "events": list(scans), "soil": soil or {}},
                        s or spec(c["crop_type"]), RULES, today, o)


def wx(rain, next24=None, last48=0.0, wind=None):
    """Rain (mm) today, tomorrow and the day after, like the app tests' wx()."""
    return {"rain_next24": rain[0] if next24 is None else next24, "rain_last48": last48,
            "days": [{"date": TODAY + D(days=i), "rain": r, "wind_max": 10.0 if wind is None else wind[i]}
                     for i, r in enumerate(rain)]}


def step(tasks, sid):
    return next(t for t in tasks if t["step"]["id"] == sid)


def active(d):
    return [c for c in d["courses"] if c["status"] == "active"]


def sprays(course):
    return [t for t in course["tasks"] if t["kind"] == "spray"]


def reminders(d, s=None, today=TODAY, start=TODAY_START):
    return L.task_reminders(s or spec(), CID, d, today, start)


def ymd(d):
    return d.strftime("%Y%m%d")


# A three-irrigation crop: days 10, 15 and 30 (season_schedule_test.dart tight()).
TIGHT = {"key": "test", "name": {"en": "Test", "ur": "ٹیسٹ"}, "duration_days": [60, 70],
         "irrigations": [{"id": "i1", "day": 10, "name": {"en": "First", "ur": ""}},
                         {"id": "i2", "day": 15, "name": {"en": "Second", "ur": ""}},
                         {"id": "i3", "day": 30, "name": {"en": "Third", "ur": ""}}],
         "nutrients": [{"id": "n1", "day": 0, "name": {"en": "Basal", "ur": ""}, "detail": {"en": "dose", "ur": ""}}]}


def irr(days_ago, o=None):
    c = crop("Test", days_ago)
    return L.schedule_for(TIGHT, c["sowing"], c["created"], [], RULES, TODAY, "irrigation", o)


# ─── the data files ───

def test_new_calendar_sections_and_the_medicine_book():
    assert RULES["fertilizer"]["skip_if_rain_next24_mm"] == 15 and RULES["fertilizer"]["last_dose_useful_days"] == 20
    assert CAL["reschedule"]["max_days_ahead"] == 14
    assert BOOK["spray"]["due_window_days"] == 2 and BOOK["soil"]["due_window_days"] == 7 and BOOK["care_window"] == 3
    for key in CAL["crops"]:
        assert [p for p in BOOK["crops"][key].values() if p.get("can_report", True)], key
    for pid, p in BOOK["products"].items():
        assert p["name"]["ur"] and p["dose"]["ur"] and p["group"] and p["phi_days"] >= 0, pid
    for probs in BOOK["crops"].values():
        for p in probs.values():
            assert all(i in BOOK["products"] for i in p["products"]), p["key"]
            assert (p["sprays"] > 0 and p["products"]) or p["care"], p["key"]
            if p["sprays"] > 1:
                assert p["every_days"] > 0, p["key"]


def test_every_disease_the_scanner_names_has_a_treatment():
    rules = json.loads((L.DATA / "disease_weather_rules.json").read_text(encoding="utf-8-sig"))
    for crop_key_, labels in rules["crops"].items():
        if crop_key_ not in CAL["crops"]:
            continue
        for label in labels:
            if label != "Healthy":
                assert L.find_problem(BOOK, crop_key_, label), (crop_key_, label)
                assert L.find_problem(BOOK, crop_key_, label.replace("_", " ")), (crop_key_, label)


# ─── season_schedule_test.dart ───

def test_sown_today_every_date_from_the_calendar():
    d = dash(crop(days_ago=0))
    for t in d["irrigations"]:
        s = next(x for x in spec()["irrigations"] if x["id"] == t["step"]["id"])
        assert t["due"] == TODAY + D(days=s["day"]) and t["due"] == t["planned"]
        assert t["deadline"] == t["due"] + D(days=RULES["due_window_days"])
    assert step(d["nutrients"], "nut_1")["state"] == "due"                       # basal dose on day 0
    assert step(d["nutrients"], "nut_2")["due"] == step(d["irrigations"], "irr_1")["due"]
    assert not [t for t in d["irrigations"] + d["nutrients"] if L.late_days(t, TODAY) > 0]


def test_two_days_late_is_inside_the_window():
    t = step(dash(crop(days_ago=24))["irrigations"], "irr_1")
    assert t["state"] == "due" and t["due"] == TODAY - D(days=2)
    assert L.late_days(t, TODAY) == 2 and t["deadline"] == TODAY + D(days=1)


def test_five_days_late_new_date_today_and_the_rest_move():
    d = dash(crop(days_ago=27))                                                  # irr_1 on day 22
    i1 = step(d["irrigations"], "irr_1")
    assert i1["state"] == "overdue" and i1["due"] == TODAY
    assert i1["planned"] == TODAY - D(days=5) and i1["deadline"] == TODAY - D(days=2)
    i2 = step(d["irrigations"], "irr_2")                                         # day 50 = 23 days from now
    assert i2["due"] == TODAY + D(days=23 + 5) and i2["shift"] == 5
    assert step(d["nutrients"], "nut_2")["due"] == TODAY                         # nitrogen goes with irrigation 1
    assert step(d["nutrients"], "nut_3")["due"] == i2["due"]


def test_logging_today_keeps_the_new_gaps_the_real_date_restores_them():
    c = crop(days_ago=27)
    assert step(dash(c, actions=[act("irrigation", "irr_1", TODAY)])["irrigations"], "irr_2")["shift"] == 5
    assert step(dash(c, actions=[act("irrigation", "irr_1", TODAY - D(days=5))])["irrigations"], "irr_2")["shift"] == 0


def test_very_late_still_renewed():
    d = dash(crop(days_ago=33))
    t, i2 = step(d["irrigations"], "irr_1"), step(d["irrigations"], "irr_2")
    assert t["state"] == "overdue" and t["due"] == TODAY
    assert i2["shift"] == 11 and i2["state"] == "upcoming"


def test_skipped_when_the_next_step_is_already_due():
    l = irr(19)                                                                  # i1 9 days late, i2 4 days late
    assert l[0]["state"] == "missed" and l[0]["merged_into"]["id"] == "i2"
    assert l[1]["state"] == "overdue" and l[1]["due"] == TODAY
    assert l[2]["due"] == TODAY + D(days=11 + 4)


def test_missed_deadline_and_rain_today_the_first_dry_day():
    l = irr(20, wx([12, 1, 0]))
    assert l[1]["state"] == "overdue" and l[1]["due"] == TODAY + D(days=1)
    assert l[2]["due"] == TODAY + D(days=10 + 6)


def test_after_heavy_rain_beyond_the_forecast():
    assert irr(20, wx([25, 0, 0], next24=25))[1]["due"] == TODAY + D(days=3)


def test_due_today_with_rain_coming_held_back():
    l = irr(10, wx([8, 0, 0], next24=8))
    assert l[0]["state"] == "postponed" and l[0]["reason"] == "rain_next24" and l[0]["due"] == TODAY + D(days=1)
    assert l[1]["due"] == TODAY + D(days=5 + 1)


def test_coming_on_a_rainy_day_is_flagged_not_moved():
    l = irr(8, wx([0, 0, 15], next24=0))
    assert l[0]["due"] == TODAY + D(days=2) and l[0]["rain_expected"] == 15 and l[0]["state"] == "due"


def test_no_weather_missed_steps_are_dated_today():
    assert L.good_day(L.irrigation_weather(RULES), TODAY, None) == TODAY


def test_reminder_for_a_missed_deadline_gives_the_new_date():
    a = next(a for a in reminders(dash(crop(days_ago=27))) if a["alert_type"] == "irrigation")
    assert a["id"] == "irrigation_irr_1_aaaa1111_late1"
    assert "missed its deadline" in a["title"]["en"] and "New date: today" in a["message"]["en"]


def test_rain_hold_reminder_says_when():
    c = crop(days_ago=spec()["irrigations"][0]["day"])
    a = next(a for a in reminders(dash(c, o=wx([9, 0, 0], next24=9))) if a["alert_type"] == "irrigation")
    assert a["id"].endswith("_postponed") and "New date: tomorrow" in a["message"]["en"]


def test_crop_added_late_past_steps_are_not_renewed():
    """lifecycle_progress_test.dart: dated before the crop was added = asked once in the app, never pushed."""
    d = dash(crop(days_ago=27, added_days_ago=0))
    i1 = step(d["irrigations"], "irr_1")
    assert i1["state"] == "missed" and i1["closed"] == "before_tracking"
    assert not [a for a in reminders(d) if a["id"].startswith("irrigation_irr_1_")]


# ─── protection_test.dart: a scan finds a disease ───

def test_yellow_rust_today_field_work_two_sprays_then_a_check():
    course, = active(dash(crop(days_ago=60), scans=[scan("Yellow Rust", 0)]))
    assert "Yellow" in course["problem"]["name"]["en"]
    assert course["product"]["id"] == "propiconazole" and "200 ml per acre" in course["product"]["dose"]["en"]
    assert next(t for t in course["tasks"] if t["kind"] == "care")["due"] == TODAY
    s = sprays(course)
    assert len(s) == 2 and s[0]["due"] == TODAY and s[0]["state"] == "due" and s[1]["due"] == TODAY + D(days=15)
    assert next(t for t in course["tasks"] if t["kind"] == "check")["due"] == TODAY + D(days=15 + 7)
    assert course["id"] == "yellow-rust_20261204" and s[1]["step"]["id"] == "spray_yellow-rust_20261204_2"


def test_spray_missed_its_deadline_new_date_and_a_protection_reminder():
    d = dash(crop(days_ago=60), scans=[scan("Yellow Rust", 5)])
    s = sprays(active(d)[0])
    assert s[0]["state"] == "overdue" and s[0]["due"] == TODAY and s[0]["planned"] == TODAY - D(days=5)
    assert s[1]["due"] == TODAY + D(days=15)                                     # gap kept
    r, = [a for a in reminders(d) if a["alert_type"] == "spray"]
    assert "New date: today" in r["message"]["en"] and L.push_type(r["alert_type"]) == "protection_reminder"
    assert r["id"] == f"spray_spray_yellow-rust_{ymd(TODAY - D(days=5))}_1_aaaa1111_late1"


def test_spray_logged_the_next_is_15_days_after_it_was_done():
    cid = f"yellow-rust_{ymd(TODAY - D(days=20))}"
    s = sprays(active(dash(crop(days_ago=60), scans=[scan("Yellow Rust", 20)],
                           actions=[act("pesticide", f"spray_{cid}_1", TODAY - D(days=18))]))[0])
    assert s[0]["state"] == "done" and s[1]["planned"] == TODAY - D(days=3)
    assert s[1]["state"] == "overdue" and s[1]["due"] == TODAY                   # 3 days late > the 2-day window


def test_rain_or_wind_the_spray_waits_for_a_calm_dry_day():
    s = sprays(active(dash(crop(days_ago=60), scans=[scan("Yellow Rust", 0)], o=wx([6, 0, 0])))[0])[0]
    assert s["state"] == "postponed" and s["due"] == TODAY + D(days=1)
    s = sprays(active(dash(crop(days_ago=60), scans=[scan("Yellow Rust", 0)], o=wx([0, 0, 0], wind=[30, 25, 10])))[0])[0]
    assert s["state"] == "postponed" and s["reason"] == "wind" and s["due"] == TODAY + D(days=2)
    r = next(a for a in reminders(dash(crop(days_ago=60), scans=[scan("Yellow Rust", 0)], o=wx([0, 0, 0], wind=[30, 25, 10])))
             if a["alert_type"] == "spray")
    assert r["id"].endswith("_postponed") and "Strong wind" in r["message"]["en"] and r["severity"] == "green"


def test_a_healthy_leaf_closes_the_course_only_after_a_spray():
    assert len(active(dash(crop(days_ago=60), scans=[scan("Yellow Rust", 2), scan("Healthy", 1, healthy=True)]))) == 1
    cid = f"yellow-rust_{ymd(TODAY - D(days=10))}"
    d = dash(crop(days_ago=60), scans=[scan("Yellow Rust", 10), scan("Healthy", 0, healthy=True)],
             actions=[act("pesticide", f"spray_{cid}_1", TODAY - D(days=9))])
    assert not active(d) and [c["status"] for c in d["courses"]] == ["healthy"]


def test_back_after_the_course_round_2_another_group():
    first = f"yellow-rust_{ymd(TODAY - D(days=40))}"
    d = dash(crop(days_ago=90), scans=[scan("Yellow Rust", 40), scan("Yellow Rust", 0)],
             actions=[act("pesticide", f"spray_{first}_1", TODAY - D(days=40)),
                      act("pesticide", f"spray_{first}_2", TODAY - D(days=25))])
    now, = active(d)
    assert now["round"] == 2 and now["product"]["group"] != "FRAC 3" and d["courses"][0]["status"] == "finished"


def test_seen_again_during_the_course_is_the_same_course():
    assert len(dash(crop(days_ago=60), scans=[scan("Yellow Rust", 4), scan("Yellow Rust", 1)])["courses"]) == 1


def test_worse_after_spraying_a_new_round_now():
    cid = f"yellow-rust_{ymd(TODAY - D(days=8))}"
    d = dash(crop(days_ago=60), scans=[scan("Yellow Rust", 8)],
             actions=[act("pesticide", f"spray_{cid}_1", TODAY - D(days=8)),
                      act("treatment", None, datetime.combine(TODAY, time(9)), outcome="worse", disease="Yellow rust")])
    assert d["courses"][0]["status"] == "not_working" and active(d)[0]["round"] == 2


def test_close_to_harvest_only_a_medicine_whose_waiting_time_fits():
    course, = active(dash(crop(days_ago=125), scans=[scan("Yellow Rust", 0)]))  # harvest from day 145: 20 days left
    assert course["product"]["id"] == "azoxy_difeno"
    s = sprays(course)
    assert s[0]["state"] == "due" and s[-1]["closed"] == "phi"
    r = [a for a in reminders(dash(crop(days_ago=125), scans=[scan("Yellow Rust", 0)])) if a["id"].endswith("_closed")]
    assert r and r[0]["severity"] == "green" and "do not spray" in r[0]["title"]["en"]
    course, = active(dash(crop(days_ago=140), scans=[scan("Yellow Rust", 0)]))  # 5 days left: nothing may be sprayed
    assert course["too_close"] and not sprays(course)


def test_a_virus_field_work_and_the_insect_that_carries_it():
    course, = active(dash(crop("Cotton", 70), scans=[scan("Curl_Virus", 0)]))
    assert course["problem"]["kind"] == "viral" and "no medicine" in course["tasks"][0]["step"]["detail"]["en"]
    assert course["product"]["id"] == "pyriproxyfen"
    assert {"care", "spray", "check"} <= {t["kind"] for t in course["tasks"]}


def test_a_soil_borne_disease_no_spray():
    course, = active(dash(crop("Sugarcane", 120), scans=[scan("Red_Rot", 0)]))
    assert not sprays(course) and course["product"] is None and course["problem"]["prevent"]


def test_an_unclear_scan_scan_again_renewed_until_done():
    course, = active(dash(crop(days_ago=60), scans=[scan("Possible virus problem", 5, unsure=True)]))
    t, = course["tasks"]
    assert t["kind"] == "check" and t["state"] == "overdue" and t["due"] == TODAY
    assert course["id"] == f"unclear_{ymd(TODAY - D(days=5))}"


def test_rice_has_no_scanner_a_reported_problem_starts_the_course():
    course, = active(dash(crop("Rice", 60), actions=[act("disease_check", None, datetime.combine(TODAY, time(10)),
                                                          notes="reported", disease="Blast")]))
    assert course["source"] == "report" and course["product"]["id"] == "tricyclazole"


# ─── every missed date gets a new one, for any reason ───

def test_the_farmer_moves_a_step_and_gets_fresh_reminder_ids():
    c, to = crop(days_ago=22), TODAY + D(days=4)                                 # irr_1 due today
    moves = [act("note", "irr_1", datetime.combine(TODAY, time(10)), notes="reschedule:no_canal_water", to=to)]
    d = dash(c, actions=moves)
    assert d["irrigations"][0]["due"] == to and d["irrigations"][0]["moved"] == "no_canal_water"
    assert d["irrigations"][1]["shift"] == 4
    on_new = dash(c, actions=moves, today=to)
    r = next(a for a in reminders(on_new, today=to, start=TODAY_START + D(days=4)) if a["alert_type"] == "irrigation")
    assert r["id"] == f"irrigation_irr_1_aaaa1111_m{ymd(to)}" and "new date you chose" in r["message"]["en"]


def test_a_moved_step_missed_again_gets_a_new_date_again():
    to = TODAY - D(days=8)
    t = dash(crop(days_ago=40), actions=[act("note", "irr_1", to, notes="reschedule:flood", to=to)])["irrigations"][0]
    assert t["state"] == "overdue" and t["due"] == TODAY


def test_fertiliser_heavy_rain_or_a_soaked_field_holds_it():
    c = crop("Potato", 30)                                                       # nut_2 (day 30), not with an irrigation
    n = step(dash(c, o=wx([20, 0, 0]))["nutrients"], "nut_2")
    assert n["state"] == "postponed" and n["reason"] == "rain_next24" and n["due"] == TODAY + D(days=1)
    n = step(dash(c, o=wx([0, 0, 0], last48=35))["nutrients"], "nut_2")
    assert n["state"] == "postponed" and n["reason"] == "waterlogged"
    assert step(dash(c, o=wx([3, 0, 0]))["nutrients"], "nut_2")["state"] == "due"   # light rain helps urea in
    r = next(a for a in reminders(dash(c, o=wx([20, 0, 0])), spec("Potato")) if a["alert_type"] == "fertilizer")
    assert r["id"] == "fertilizer_nut_2_aaaa1111_postponed" and "fertiliser postponed" in r["title"]["en"]
    wd = dash(crop(days_ago=22), o=wx([20, 0, 0]))                               # a dose "with" an irrigation follows it
    assert step(wd["nutrients"], "nut_2")["due"] == wd["irrigations"][0]["due"]


def test_folded_into_the_next_step_one_note():
    d = dash(crop(days_ago=48))                                                  # irr_1 (day 22) long late, irr_2 due
    t = d["irrigations"][0]
    assert t["state"] == "missed" and t["merged_into"]["id"] == "irr_2" and t["due"] == d["irrigations"][1]["due"]
    assert "irrigation_irr_1_aaaa1111_merged" in {a["id"] for a in reminders(d)}


# ─── soil ───

def test_no_soil_report_a_soil_test_step_a_recent_report_completes_it():
    t, = dash(crop(days_ago=10))["soil"]
    assert t["step"]["id"] == "soil_test" and t["state"] != "done"
    t, = dash(crop(days_ago=10), soil={"last_test": TODAY - D(days=30)})["soil"]
    assert t["state"] == "done"
    done, = dash(crop(days_ago=10), actions=[act("note", "soil_test", TODAY - D(days=1))])["soil"]   # logged by hand
    assert done["state"] == "done"


def test_a_planned_crop_soil_test_3_weeks_before_sowing():
    c = crop(sowing=TODAY + D(days=40), added_days_ago=0)
    assert dash(c)["soil"][0]["due"] == TODAY + D(days=19)


def test_the_soil_reports_fixes_become_dated_steps():
    d = dash(crop(days_ago=10), soil={"last_test": TODAY - D(days=2), "analysis_id": "abcdef123456",
                                      "fixes": [{"name": "Gypsum", "bags_per_acre": 8, "timing": "Before the next irrigation"}]})
    fix = next(t for t in d["soil"] if t["step"]["id"].startswith("soil_fix_"))
    assert fix["step"]["id"] == "soil_fix_1_abcdef12" and fix["step"]["name"]["en"] == "Soil report: Gypsum"
    assert fix["step"]["detail"]["en"] == "8 bags per acre · Before the next irrigation"
    assert fix["due"] == TODAY - D(days=2)
    r = next(a for a in reminders(d) if a["alert_type"] == "soil")
    assert r["id"] == "soil_soil_fix_1_abcdef12_aaaa1111_missed" and L.push_type("soil") == "soil_reminder"


def test_soil_nudges_are_weekly():
    d = dash(crop(days_ago=40), soil={"last_test": TODAY - D(days=20), "analysis_id": "abcdef123456",
                                      "fixes": [{"name": "Gypsum", "kg_per_acre": 250.0}]})
    r = next(a for a in reminders(d) if a["id"].startswith("soil_soil_fix_1"))
    assert r["id"].endswith("_late2")                                            # 20 days late: 20 // 7


# ─── the daily job: scans and soil from the DB rows ───

def test_scan_rows_become_events():
    e = J.scan_event(datetime(2026, 12, 4, 4), "Yellow rust", {"label_key": "Yellow Rust", "top3": []})
    assert e == {"at": datetime(2026, 12, 4, 9), "crop_id": None, "source": "scan", "label": "Yellow Rust", "healthy": False, "unsure": False}
    assert J.scan_event(datetime(2026, 12, 4), "Not sure - confirm with an expert", {"label_key": "Curl_Virus"})["unsure"]
    assert J.scan_event(datetime(2026, 12, 4), "x", {"label_key": "Curl_Virus", "is_unsure": True})["unsure"]
    assert J.scan_event(datetime(2026, 12, 4), "Healthy cotton", {"label_key": "Healthy"})["healthy"]


def test_daily_plan_pushes_the_treatment_with_medicine_and_dose():
    c = {**crop(days_ago=60), "created_at": NOW_UTC - D(days=60), "last_action": None, "actions": [],
         "events": [scan("Yellow Rust", 0)], "soil": {"last_test": TODAY - D(days=100)}}
    alerts = J.plan_alerts(c, None, NOW_UTC, RULES, spec())["alerts"]
    ids = {a["id"] for a in alerts}
    assert {"care_care_yellow-rust_20261204_aaaa1111", "spray_spray_yellow-rust_20261204_1_aaaa1111"} <= ids
    spray = next(a for a in alerts if a["alert_type"] == "spray")
    assert "Propiconazole" in spray["title"]["en"] and "200 ml" in spray["message"]["en"]
    assert L.build_push(spray)["data"]["type"] == "protection_reminder"
    assert not [a for a in alerts if a["alert_type"] == "soil"]                  # tested 100 days ago: fresh
