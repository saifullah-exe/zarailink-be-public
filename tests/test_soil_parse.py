"""Module 2 report parser (app/services/soil_parse.py): layouts modelled on SFRI / FFC soil reports.
Offline; the phone sends ML Kit lines, these tests build the same shapes."""
import json

from app.services.soil_parse import parse


def L(*texts, conf=None):
    return [{"text": t, **({"confidence": conf} if conf is not None else {})} for t in texts]


def V(out, f):
    return out["fields"][f]["value"]


FFC = L("Fauji Fertilizer Company Limited",
        "Farm Advisory Centre Soil Testing Laboratory, Sahiwal",
        "Farmer Name: Muhammad Aslam", "Mobile No: 0300-1234567", "CNIC: 35202-1234567-1",
        "Date of Sampling: 12-10-2026", "Report Date: 25/10/2026",
        "Soil Analysis Report",
        "pH (1:2.5): 8.2", "EC (dS/m): 1.85", "Organic Matter (%): 0.62",
        "Available Phosphorus (Olsen) mg/kg: 6.4", "Available Potassium (mg/kg): 140",
        "Zinc (mg/kg): 0.8", "Boron (mg/kg): 0.4", "Saturation Percentage (SP): 38",
        "Recommended fertilizer: N 50 kg/acre, P2O5 30 kg/acre, K2O 25 kg/acre")


def test_label_value_lines():
    out = parse(FFC)
    assert out["is_soil_report"]
    assert (V(out, "ph"), V(out, "ec"), V(out, "om_pct"), V(out, "p_mgkg"), V(out, "k_mgkg")) == (8.2, 1.85, 0.62, 6.4, 140)
    assert (V(out, "zn_mgkg"), V(out, "b_mgkg"), V(out, "sat_pct")) == (0.8, 0.4, 38)
    assert V(out, "ph_method") == "1:2.5" and V(out, "p_method") == "olsen" and V(out, "ec_unit") == "dS/m"
    assert "n_total_pct" not in out["fields"]              # the recommendation line is not a lab value
    assert out["unreadable"] == [] and out["low_confidence"] == []
    assert out["meta"] == {"lab_name": "Farm Advisory Centre Soil Testing Laboratory, Sahiwal", "sample_date": "2026-10-12"}


def test_privacy_nothing_personal_echoed():
    dump = json.dumps(parse(FFC), ensure_ascii=False)
    for secret in ("Aslam", "1234567", "0300", "35202"):
        assert secret not in dump


def test_phone_label_is_not_ph():
    out = parse(L("Ph No: 0300-1234567", "Phone 042-35761234", "pH 7.9", "EC 2.1"))
    assert V(out, "ph") == 7.9


def _cell(text, x0, x1, y0, conf=None):
    return {"text": text, "box": [x0, y0, x1, y0 + 20], **({"confidence": conf} if conf else {})}


COLS = [("Depth (cm)", 0, 80), ("EC (dS/m)", 100, 180), ("pH", 200, 240), ("O.M (%)", 260, 330),
        ("P (mg/kg)", 350, 430), ("K (mg/kg)", 450, 530)]
TOP = ["0-15", "2.10", "8.4", "0.55", "5.2", "120"]
SUB = ["15-30", "1.60", "8.5", "0.41", "4.0", "110"]


def test_header_table_by_column_boxes_two_depths():
    lines = [_cell("Soil and Water Testing Laboratory for Research, Multan", 0, 500, 10)]
    lines += [_cell(t, x0, x1, 200) for t, x0, x1 in COLS]
    lines += [_cell(v, x0 + 5, x1 - 5, 232) for v, (_, x0, x1) in zip(TOP, COLS)]
    lines += [_cell(v, x0 + 5, x1 - 5, 262) for v, (_, x0, x1) in zip(SUB, COLS)]
    out = parse(lines)
    assert (V(out, "ec"), V(out, "ph"), V(out, "om_pct"), V(out, "p_mgkg"), V(out, "k_mgkg")) == (2.1, 8.4, 0.55, 5.2, 120)
    assert [w["key"] for w in out["warning_msgs"]] == ["pw_two_depths"]
    assert out["low_confidence"] == [] and out["meta"]["lab_name"].startswith("Soil and Water Testing Laboratory")


def test_header_table_columns_found_even_when_ml_kit_order_is_by_column():
    cols = [_cell(t, x0, x1, 200) for t, x0, x1 in COLS]
    vals = [_cell(v, x0 + 5, x1 - 5, 232) for v, (_, x0, x1) in zip(TOP, COLS)]
    lines = [x for pair in zip(cols, vals) for x in pair]        # label, value, label, value ...
    assert V(parse(lines), "k_mgkg") == 120


def test_header_table_without_boxes_maps_by_order_at_low_confidence():
    out = parse(L("Soil Analysis", "Depth  EC  pH  OM  P  K", "0-15  2.10  8.4  0.55  5.2  120"))
    assert (V(out, "ec"), V(out, "ph"), V(out, "om_pct"), V(out, "p_mgkg"), V(out, "k_mgkg")) == (2.1, 8.4, 0.55, 5.2, 120)
    assert set(out["low_confidence"]) == {"ec", "ph", "om_pct", "p_mgkg", "k_mgkg"}


def test_header_without_boxes_and_count_mismatch_is_unreadable_not_guessed():
    out = parse(L("Soil Analysis", "EC  pH  OM  P  K", "1  2.10  8.4  0.55  5.2  120"))
    assert set(out["unreadable"]) == {"ec", "ph", "om_pct", "p_mgkg", "k_mgkg"}
    assert all(out["fields"][f]["value"] is None for f in out["unreadable"])


def test_label_and_value_cells_on_one_row():
    lines = [_cell("Organic Matter (%)", 0, 150, 100), _cell("0.71", 300, 340, 104),
             _cell("Potassium (mg/kg)", 0, 150, 140), _cell("165", 300, 340, 143), _cell("Soil report", 0, 90, 10)]
    out = parse(lines)
    assert V(out, "om_pct") == 0.71 and V(out, "k_mgkg") == 165


def test_value_on_next_line():
    out = parse(L("Soil test", "pH", "8.1", "EC dS/m", "2.3"))
    assert V(out, "ph") == 8.1 and V(out, "ec") == 2.3
    assert set(out["low_confidence"]) == {"ph", "ec"}           # 0.9 x 0.85 < 0.80: highlighted


def test_confidence_thresholds():
    lines = [{"text": "pH 8.0", "confidence": 0.5}, {"text": "EC 1.1", "confidence": 0.7},
             {"text": "Organic matter 0.8", "confidence": 0.95}]
    out = parse(lines)
    assert out["fields"]["ph"]["value"] is None and out["unreadable"] == ["ph"]
    assert out["low_confidence"] == ["ec"] and V(out, "om_pct") == 0.8


def test_ocr_letter_o_in_number_is_fixed_but_flagged():
    out = parse(L("Soil Analysis", "pH 8.O", "EC 1.2"))
    assert V(out, "ph") == 8.0 and "ph" in out["low_confidence"]


def test_out_of_range_reading_is_unreadable():
    out = parse(L("Soil Analysis", "pH 78", "EC 1.2"))           # decimal point lost
    assert out["fields"]["ph"]["value"] is None and "ph" in out["unreadable"]


def test_label_without_value_is_unreadable():
    out = parse(L("Soil Analysis", "pH 8.2", "Zinc (mg/kg): -", "Boron (mg/kg): N.D."))
    assert set(out["unreadable"]) == {"zn_mgkg", "b_mgkg"}


def test_water_section():
    out = parse(L("Soil Analysis", "pH 8.0", "EC (dS/m) 1.2", "Irrigation Water Analysis",
                  "EC (dS/m) 1.45", "SAR 6.2", "RSC (me/L) 2.1"))
    assert V(out, "ec") == 1.2 and V(out, "ec_iw") == 1450 and V(out, "sar_iw") == 6.2 and V(out, "rsc") == 2.1
    assert "sar" not in out["fields"]


def test_water_ec_in_microsiemens_and_thousands_comma():
    out = parse(L("Soil Analysis", "pH 8.0", "EC 1.0", "Tube well water", "EC (µS/cm) 1,450"))
    assert V(out, "ec_iw") == 1450


def test_two_values_on_a_line_first_wins_and_is_flagged():
    out = parse(L("Soil Analysis", "pH 8.1 8.3", "EC 1.0 1.0"))
    assert V(out, "ph") == 8.1 and V(out, "ec") == 1.0
    assert [w["key"] for w in out["warning_msgs"]] == ["pw_two_values"]


def test_normal_ranges_are_not_values():
    out = parse(L("Soil Analysis", "Phosphorus (mg/kg) 5.5 Low (7-14)", "Potassium (mg/kg) 95 (80-180)"))
    assert V(out, "p_mgkg") == 5.5 and V(out, "k_mgkg") == 95 and out["warning_msgs"] == []


def test_comma_decimal():
    assert V(parse(L("Soil Analysis", "Organic Matter 0,62", "pH 8,1")), "om_pct") == 0.62


def test_not_a_soil_report():
    out = parse(L("Utility Store", "Sugar 2 kg 300", "Total 300"))
    assert not out["is_soil_report"] and [w["key"] for w in out["warning_msgs"]] == ["pw_not_soil"]


def test_sample_date_prefers_sampling_over_received():
    out = parse(L("Soil Analysis", "pH 8.0", "EC 1.0", "Received on 01/11/2026", "Date of sampling 28-10-2026"))
    assert out["meta"]["sample_date"] == "2026-10-28"


def test_future_or_ancient_dates_ignored():
    out = parse(L("Soil Analysis", "pH 8.0", "EC 1.0", "Date 12-12-2099"))
    assert out["meta"]["sample_date"] is None


def test_cnic_is_not_a_date():
    out = parse(L("Soil Analysis", "pH 8.0", "EC 1.0", "CNIC 35202-12-2026-1"))
    assert out["meta"]["sample_date"] is None


def test_empty():
    out = parse([])
    assert out["fields"] == {} and not out["is_soil_report"]
