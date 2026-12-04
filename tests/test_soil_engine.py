"""Golden numbers below are typed from the SFRI PDF pages (NOT read from the YAML) so a YAML typo is caught."""
import itertools
import random

import pytest
from pydantic import ValidationError

from app.schemas.soil import LabInput
from app.services.soil_engine import K6, SFRI, advise, classify, ece_class, product_plan, salt_type, texture_class

# ---------- Table 7 / 8 : (key, cut_a, cut_b, poor_le) ----------
CUTS = [("om_pct", 0.86, 1.29, True), ("p_mgkg", 7, 14, False), ("k_mgkg", 80, 180, False),
        ("zn_mgkg", 0.5, 1.0, False), ("cu_mgkg", 0.1, 0.2, False), ("fe_mgkg", 2.0, 4.5, False),
        ("mn_mgkg", 0.5, 1.0, False), ("b_mgkg", 0.2, 0.5, False)]


@pytest.mark.parametrize("key,a,b,le", CUTS)
def test_yaml_cuts_match_pdf(key, a, b, le):
    r = SFRI["soil_tests"][key]
    assert r["cuts"] == [a, b] and r.get("poor_le", False) == le


@pytest.mark.parametrize("key,a,b,le", CUTS)
def test_boundaries(key, a, b, le):
    d = 0.001
    c = lambda v: classify(v, [a, b], le)  # noqa: E731
    assert c(a - d) == "poor"
    assert c(a) == ("poor" if le else "medium")       # convention: documented in rules + D-04
    assert c(a + d) == "medium"
    assert c(b) == "medium" and c(b + d) == "adequate"


def test_boron_high():
    assert classify(1.0, [0.2, 0.5], high_above=1.0) == "adequate"
    assert classify(1.01, [0.2, 0.5], high_above=1.0) == "high"


def test_texture_table1():
    for sat, name in [(19, "Sand"), (20, "Sandy Loam"), (30, "Sandy Loam"), (31, "Loam"), (45, "Loam"),
                      (46, "Clay Loam"), (60, "Clay Loam"), (61, "Clay")]:
        assert texture_class(sat)["en"] == name


def test_ece_table5():
    for v, c in [(1.99, "non_saline"), (2, "non_saline"), (2.01, "slight"), (4, "slight"), (4.1, "moderate"),
                 (8, "moderate"), (8.1, "high"), (16, "high"), (16.1, "extreme")]:
        assert ece_class(v) == c


def test_table6():
    assert salt_type(5, 8.0, 10, 10) == "saline"
    assert salt_type(2, 8.7, None, None) == "sodic"
    assert salt_type(6, 8.7, 20, 15) == "saline_sodic"
    assert salt_type(3, 7.8, 5, 5) == "normal"
    assert salt_type(None, 9, None, None) is None


# ---------- crop dose table (kg/acre N-P2O5-K2O ; bags urea/DAP/SOP) typed from K1 pp.12-15 ----------
DOSES = {
    ("wheat_irrigated", "poor"): (64, 46, 25), ("wheat_irrigated", "medium"): (54, 34, 25), ("wheat_irrigated", "fertile"): (46, 30, 25),
    ("wheat_barani", "low"): (34, 23, 12), ("wheat_barani", "medium"): (40, 28, 12), ("wheat_barani", "high"): (48, 34, 25),
    ("rice_coarse", "all"): (69, 41, 32), ("rice_basmati", "all"): (55, 36, 25),
    ("cotton_markazi", "poor"): (100, 40, 38), ("cotton_markazi", "medium"): (90, 35, 38), ("cotton_markazi", "fertile"): (80, 30, 38),
    ("cotton_sanvi", "poor"): (90, 40, 30), ("cotton_sanvi", "medium"): (80, 35, 30), ("cotton_sanvi", "fertile"): (70, 30, 30),
    ("maize_hybrid", "poor"): (119, 69, 50), ("maize_hybrid", "medium"): (92, 58, 37), ("maize_hybrid", "fertile"): (75, 46, 25),
    ("sugarcane_spring", "poor"): (120, 69, 50), ("sugarcane_spring", "medium"): (103, 57, 50), ("sugarcane_spring", "fertile"): (87, 46, 50),
    ("sugarcane_ratoon", "poor"): (156, 69, 50), ("sugarcane_ratoon", "medium"): (134, 57, 50), ("sugarcane_ratoon", "fertile"): (113, 46, 50),
}


@pytest.mark.parametrize("k,npk", DOSES.items())
def test_dose_table(k, npk):
    assert tuple(SFRI["crops"][k[0]]["classes"][k[1]]["npk"]) == npk


@pytest.mark.parametrize("k,npk", DOSES.items())
def test_bags_close_to_printed(k, npk):
    """Engine bags (from kg doses) vs the bags printed in K1: within 0.5 bag (rounding to 0.25 + D-09)."""
    row = SFRI["crops"][k[0]]["classes"][k[1]]
    bags = product_plan(*row["npk"])["bags"]
    for got, printed in zip((bags["Urea"], bags["DAP"], bags["SOP"]), row["bags"]):
        assert abs(got - printed) <= 0.5


@pytest.mark.parametrize("k,npk", DOSES.items())
def test_delivered_within_tolerance(k, npk):
    d = product_plan(*npk)["delivered"]
    # rounding to 0.25 bag moves N by <= ~6 kg (urea 11.5 kg/bag) and P2O5 by <= ~6 kg, K2O <= ~3 kg
    assert abs(d["N"] - npk[0]) <= 8 and abs(d["P2O5"] - npk[1]) <= 6 and abs(d["K2O"] - npk[2]) <= 4


def test_micronutrient_and_grades():
    g = SFRI["grades"]
    assert g["DAP"] == {"N": 18, "P2O5": 46} and g["Urea"] == {"N": 46} and g["SOP"] == {"K2O": 50}
    assert g["ZnSO4_H2O"]["Zn"] == 33 and g["Boric_acid"]["B"] == 17 and g["Borax"]["B"] == 11
    assert SFRI["crops"]["wheat_irrigated"]["micro_kg_acre"] == {"Zn": 2.0, "Fe": 4.0, "Mn": 4.0, "B": 0.5}
    assert SFRI["crops"]["cotton_markazi"]["micro_kg_acre"] == {"Zn": 2.0, "Cu": 2.0, "B": 0.5}
    assert SFRI["crops"]["maize_hybrid"]["micro_kg_acre"] == {"Zn": 2.0, "B": 0.5}
    assert len(SFRI["cotton_zones"]["markazi"]) == 11 and len(SFRI["cotton_zones"]["sanvi"]) == 10


# ---------- end-to-end ----------
def test_wheat_poor_soil_end_to_end():
    o = advise(LabInput(ph=8.0, ec=1.0, om_pct=0.5, p_mgkg=5, k_mgkg=60, crop="wheat", province="punjab", p_method="olsen", k_method="nh4oac"))
    a = next(x for x in o.advice if x.layer == "crop")
    assert a.extras["target_npk"] == [64, 46, 25]
    assert {p.name: p.bags_per_acre for p in a.products} == {"DAP": 2.0, "Urea": 2.0, "SOP": 1.0}
    assert [r.colour for r in o.results if r.name == "p_mgkg"] == ["red"]


def test_per_nutrient_columns_differ_from_single_class():
    o = advise(LabInput(om_pct=2.0, p_mgkg=3, k_mgkg=300, crop="wheat", province="punjab"))
    a = next(x for x in o.advice if x.layer == "crop")
    assert a.extras["target_npk"] == [46, 46, 25]       # N fertile (OM), P poor, K fertile
    assert any("Single-class" in w for w in o.warnings)


def test_no_crop_prompts():
    assert advise(LabInput(ph=7.5)).needs_input == ["crop"]


def test_cotton_needs_district_and_zone_choice():
    assert advise(LabInput(crop="cotton", province="punjab")).needs_input
    o = advise(LabInput(crop="cotton", province="punjab", district="Multan", om_pct=0.5, p_mgkg=3, k_mgkg=50))
    assert next(x for x in o.advice if x.layer == "crop").extras["target_npk"] == [100, 40, 38]
    o = advise(LabInput(crop="cotton", province="punjab", district="Sahiwal", om_pct=0.5, p_mgkg=3, k_mgkg=50))
    assert next(x for x in o.advice if x.layer == "crop").extras["target_npk"] == [90, 40, 30]


def test_barani_rainfall_boundaries():
    for rain, npk in [(349.9, [34, 23, 12]), (350, [40, 28, 12]), (600, [40, 28, 12]), (600.1, [48, 34, 25])]:
        o = advise(LabInput(crop="wheat", irrigated=False, rainfall_mm=rain, province="punjab"))
        assert next(x for x in o.advice if x.layer == "crop").extras["target_npk"] == npk
    assert advise(LabInput(crop="wheat", irrigated=False, province="punjab")).needs_input


def test_sodic_gypsum_no_guess():
    o = advise(LabInput(ph=9.0, ec=2.0))
    s = [a for a in o.advice if a.layer == "soil"]
    assert s and "gypsum" in s[0].text_en.lower() and not s[0].products
    o = advise(LabInput(ph=9.0, ec=2.0, gypsum_req_t_acre=1.5))
    assert o.advice[0].products[0].kg_per_acre == 1500


def test_zn_deficiency_products():
    o = advise(LabInput(zn_mgkg=0.3, crop="wheat", province="punjab"))
    z = next(a for a in o.advice if a.rule_ids[0] == "K1.T8.Zn.poor")
    assert z.products[0].kg_per_acre == pytest.approx(6.1, abs=0.05)   # 2 kg Zn / 0.33


def test_non_punjab_fallback_label_and_conversion():
    o = advise(LabInput(crop="wheat", province="sindh"))
    a = o.advice[0]
    assert any("FAO 2004" in w for w in o.warnings)
    assert a.extras["range_kg_acre"][0] == pytest.approx(130 * 0.4047, abs=0.05)
    assert advise(LabInput(crop="cotton", province="kp")).advice == []   # no K6 row -> warning only


def test_water_classes():
    o = advise(LabInput(ec_iw=1250, sar_iw=10, rsc=2.5))
    assert {r.name: r.band for r in o.results} == {"ec_iw": "marginal", "sar_iw": "marginal", "rsc": "marginal"}
    o = advise(LabInput(ec_iw=1250.1, sar_iw=10.1, rsc=2.51))
    assert {r.band for r in o.results} == {"unsuitable"}
    o = advise(LabInput(ec_iw=999, sar_iw=5.9, rsc=1.24))
    assert {r.band for r in o.results} == {"suitable"}


# ---------- validation (SDS FR2.5) ----------
@pytest.mark.parametrize("bad", [{"ph": -1}, {"ph": 15}, {"p_mgkg": -1}, {"k_mgkg": -5}, {"ph": "abc"}, {"om_pct": -0.1}])
def test_rejects_invalid(bad):
    with pytest.raises(ValidationError):
        LabInput(**bad)


def test_plausibility_warnings_not_errors():
    o = advise(LabInput(ph=11.0, p_mgkg=500))
    assert len([w for w in o.warnings if "outside the usual range" in w]) == 2


def test_ec_unit_mistake_detected_not_autofixed():
    o = advise(LabInput(ec=2400))
    assert any("uS/cm" in w for w in o.warnings)
    # 2026-12-01: kept as typed (not divided by 1000) but set aside until confirmed - never classified as salinity
    held = next(r for r in o.results if r.name == "ec")
    assert held.value == 2400 and held.colour == "grey" and "confirm ec" in o.needs_input


def test_ec_unit_invariance():
    a = advise(LabInput(ec=2.4, ec_unit="dS/m")).results
    b = advise(LabInput(ec=2400, ec_unit="uS/cm")).results
    c = advise(LabInput(ec=2.4, ec_unit="mS/cm")).results
    key = lambda rs: [(r.name, r.value, r.band, r.status) for r in rs]  # noqa: E731
    assert key(a) == key(b) == key(c)


# ---------- property tests ----------


# Property tests (hypothesis in the research repo) as deterministic grids + a seeded random sample.
GRID_P = [0, 0.5, 3, 6.99, 7, 7.01, 10, 14, 14.01, 20, 80, 300]
GRID_OM = [0, 0.3, 0.86, 0.861, 1.0, 1.29, 1.3, 2.5, 5]


@pytest.mark.parametrize("p1,p2", list(itertools.combinations(GRID_P, 2)))
def test_monotonic_p(p1, p2):
    lo, hi = sorted((p1, p2))
    d = lambda p: advise(LabInput(p_mgkg=p, om_pct=1.0, k_mgkg=100, crop="wheat", province="punjab")).advice[-1].extras["target_npk"][1]  # noqa: E731
    assert d(lo) >= d(hi)


@pytest.mark.parametrize("a,b", list(itertools.combinations(GRID_OM, 2)))
def test_monotonic_om(a, b):
    lo, hi = sorted((a, b))
    d = lambda v: advise(LabInput(om_pct=v, p_mgkg=10, k_mgkg=100, crop="maize", province="punjab")).advice[-1].extras["target_npk"][0]  # noqa: E731
    assert d(lo) >= d(hi)


def test_idempotent_and_non_negative():
    rng = random.Random(42)
    for _ in range(300):
        i = LabInput(ph=rng.uniform(0, 14), ec=rng.uniform(0, 50), om_pct=rng.uniform(0, 5), p_mgkg=rng.uniform(0, 300),
                     k_mgkg=rng.uniform(0, 2000), crop="sugarcane", variety="spring", province="punjab")
        o1, o2 = advise(i), advise(i)
        assert o1 == o2
        for a in o1.advice:
            assert all((x.bags_per_acre or 0) >= 0 and (x.kg_per_acre or 0) >= 0 for x in a.products)


def test_plan_no_negative():
    for n, p, k in itertools.product([0, 1, 46, 120, 600], [0, 0.5, 46, 400], [0, 12, 120]):
        assert all(v >= 0 for v in product_plan(n, p, k)["bags"].values())


def test_k6_ranges_sane():
    for crop, provs in K6["ranges_kg_ha"].items():
        for prov, r in provs.items():
            for lo, hi in zip(r[0::2], r[1::2]):
                assert (lo is None) == (hi is None) and (lo is None or lo <= hi)


# ---- gypsum from ESP + CEC (K5, added 2026-12-01)
from app.services.soil_engine import GR, gypsum_t_acre  # noqa: E402


def test_gypsum_formula_worked_example():
    # ESP 25 -> 15 on CEC 10 cmol/kg: 1.0 meq/100 g replaced; 1.7 * 1.0 * 0.5 ft * 1.1 / 0.70 = 1.34 t/acre
    assert gypsum_t_acre(25, 10) == 1.34
    # Colorado State example: CEC 18, 1 ft, pure gypsum, ESP 25->5 gives ~6 t; our 0.5 ft / ESP 15 / F / purity variant:
    assert gypsum_t_acre(15, 18) == 0          # already at the target: nothing to replace


def test_gypsum_monotonic_and_non_negative():
    vals = [gypsum_t_acre(e, 12) for e in range(0, 60, 5)]
    assert vals == sorted(vals) and min(vals) == 0
    assert gypsum_t_acre(40, 20) > gypsum_t_acre(40, 10)


def test_gypsum_advice_uses_formula_only_with_esp_and_cec():
    o = advise(LabInput(ph=9.1, ec=2.0, esp=30, cec=12))
    g = [a for a in o.advice if "K5.GR.formula" in a.rule_ids]
    assert g and g[0].products[0].kg_per_acre == round(gypsum_t_acre(30, 12) * 1000)
    assert "assumed 70% purity" in g[0].text_en and g[0].extras["assumptions"]["esp_target"] == GR["esp_target"]
    o = advise(LabInput(ph=9.1, ec=2.0, esp=30))            # CEC missing: no number
    assert not any("K5.GR.formula" in a.rule_ids for a in o.advice)
    assert any("no quantity is guessed" in a.text_en for a in o.advice)
    o = advise(LabInput(ph=9.1, ec=2.0, esp=30, cec=12, gypsum_req_t_acre=2.0))   # lab GR wins
    assert any("lab.GR" in a.rule_ids for a in o.advice) and not any("K5.GR.formula" in a.rule_ids for a in o.advice)


# ---- FR2.8 area context (added 2026-12-01): fills gaps only, always labelled
AREA = {"district": "Multan", "rainfall_mm": 300.0,
        "typical_class": {"om": {"class": "poor", "pct_low": 90, "basis": "punjab_wide"},
                          "p": {"class": "poor", "pct_low": 74, "basis": "punjab_wide"},
                          "k": {"class": "medium", "pct_low": 24, "basis": "punjab_wide"}}}


def test_area_fills_missing_classes_with_a_label_and_never_overrides_lab():
    o = advise(LabInput(ph=8.0, crop="wheat"), AREA)
    assert o.advice[0].extras["target_npk"] == [64, 46, 25]      # poor N, poor P, medium K -> 64-46-25
    assert sum("not in your report - estimated" in x for x in o.warnings) == 3
    lab = advise(LabInput(ph=8.0, crop="wheat", om_pct=1.5, p_mgkg=20, k_mgkg=200), AREA)
    assert lab.advice[0].extras["target_npk"] == [46, 30, 25] and not any("estimated" in x for x in lab.warnings)


def test_area_supplies_district_and_rainfall_with_a_note():
    o = advise(LabInput(ph=8.0, crop="cotton", om_pct=1.0, p_mgkg=10, k_mgkg=100), AREA)
    assert any("cotton_markazi" in r for r in o.advice[0].rule_ids) and any("plot location" in x for x in o.warnings)
    b = advise(LabInput(ph=8.0, crop="wheat", irrigated=False), AREA)
    assert b.advice[0].extras["class_used"] == "rainfall class low" and any("WorldClim" in x for x in b.warnings)
    assert "rainfall_mm" in advise(LabInput(ph=8.0, crop="wheat", irrigated=False)).needs_input[0]


def test_no_area_keeps_old_behaviour():
    assert advise(LabInput(ph=8.0, crop="wheat")).advice[0].extras["target_npk"] == [54, 34, 25]


def test_untested_zinc_boron_asks_for_a_test_without_a_dose():
    area = dict(AREA, micro_low_pct={"b": {"min": 41, "max": 92, "districts": ["Mandi Bahauddin", "Sargodha"]},
                                     "zn": {"min": 5, "max": 13, "districts": ["Mandi Bahauddin", "Sargodha"]}})
    o = advise(LabInput(ph=8.0, crop="wheat"), area)
    a = [x for x in o.advice if "area.micro.untested" in x.rule_ids]
    assert a and not a[0].products and "Zn and B not tested" in a[0].text_en and "41-92" in a[0].text_en
    tested = advise(LabInput(ph=8.0, crop="wheat", zn_mgkg=0.3, b_mgkg=0.1), area)
    assert not any("area.micro.untested" in x.rule_ids for x in tested.advice)
    assert any(x.products for x in tested.advice if "K1.T8.Zn.poor" in x.rule_ids)   # measured deficiency -> dose


# ---- found by the expert pack (2026-12-01): implausible values must not drive advice
def test_implausible_values_are_set_aside_not_used():
    o = advise(LabInput(ph=8.0, ec=2400, crop="wheat"))                 # EC typed in uS/cm as dS/m
    assert "confirm ec" in o.needs_input and not any("Saline" in a.text_en for a in o.advice)
    assert not any(r.name == "ece" for r in o.results)
    o = advise(LabInput(ph=12.0, crop="wheat"))
    assert "confirm ph" in o.needs_input and not any("gypsum" in a.text_en.lower() for a in o.advice)
    assert [r for r in o.results if r.name == "ph"][0].colour == "grey"


@pytest.mark.parametrize("ph,status,colour", [(7.2, "Optimal", "green"), (7.8, "Medium", "amber"), (8.3, "Medium", "amber"),
                                              (8.8, "High", "red"), (6.5, None, "grey")])
def test_ph_status_follows_sfri_table4(ph, status, colour):
    r = [x for x in advise(LabInput(ph=ph)).results if x.name == "ph"][0]
    assert (r.status, r.colour) == (status, colour)


# ---- found while porting (2026-12-01): SFRI says "DG Khan", the area estimate says "Dera Ghazi Khan"
@pytest.mark.parametrize("district,zone", [("Dera Ghazi Khan", "markazi"), ("D.G. Khan", "markazi"), ("Taunsa", "markazi"),
                                           ("Kot Addu", "markazi"), ("Vihari", "markazi"), ("Toba Tek Singh", "sanvi")])
def test_cotton_zone_district_aliases(district, zone):
    o = advise(LabInput(ph=8.0, om_pct=1.0, p_mgkg=10, k_mgkg=100, crop="cotton", district=district))
    assert any(f"cotton_{zone}" in r for r in o.advice[0].rule_ids), o.needs_input
