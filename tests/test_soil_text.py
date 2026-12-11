"""Module 2 soil texts: every message exists in en/ur/pa/skr with the same placeholders, renders without error,
keeps the numbers, and English localisation equals the engine's own English."""
import re
import string

import pytest

from app.schemas.soil import LabInput
from app.services.soil_area import engine_context, lookup
from app.services.soil_engine import advise
from app.services.soil_text import LANGS, T, localize, localize_area, t

ARABIC = re.compile(r"[\u0600-\u06FF]")


@pytest.mark.parametrize("key", sorted(T))
def test_same_placeholders_in_every_language(key):
    fields = {lang: {f for _, f, _, _ in string.Formatter().parse(T[key][lang]) if f} for lang in LANGS}
    assert all(v == fields["en"] for v in fields.values()), fields


@pytest.mark.parametrize("key", [k for k in T if k not in ("bag_item",)])
def test_non_english_is_written_in_urdu_script(key):
    for lang in ("ur", "pa", "skr"):
        if ARABIC.search(T[key]["en"]) is None and any(c.isalpha() for c in T[key]["en"].replace("pH", "")):
            assert ARABIC.search(T[key][lang]) or key.startswith("res_") or key in ("used_classes",), (key, lang)


CASES = [
    dict(ph=8.1, ec=1.2, om_pct=0.62, p_mgkg=5.5, k_mgkg=150, crop="wheat", zn_mgkg=0.3),
    dict(ph=8.2, crop="wheat"),
    dict(ph=7.9, crop="wheat", irrigated=False),
    dict(ph=8.1, om_pct=0.8, p_mgkg=8, k_mgkg=130, crop="rice", variety="basmati"),
    dict(ph=8.2, om_pct=0.5, p_mgkg=5, k_mgkg=85, crop="cotton", district="Multan", b_mgkg=0.1),
    dict(ph=9.0, ec=2.5, esp=28, cec=12, crop="wheat"),
    dict(ph=9.2, ec=2.0, gypsum_req_t_acre=2.5, crop="rice", variety="coarse"),
    dict(ph=9.1, ec=1.8, crop="wheat"),
    dict(ph=8.2, ec=6.0, crop="wheat", oc_pct=0.4, p_method="ab_dtpa"),
    dict(ph=12.0, ec=2400, crop="maize", variety="opv"),
    dict(ph=8.1, om_pct=0.6, crop="wheat", province="sindh"),
    dict(ph=7.8, crop="sugarcane", variety="ratoon", province="balochistan"),
    dict(ph=8.0, om_pct=0.7, p_mgkg=6, k_mgkg=120),
    dict(ph=8.1, ec=2.0, ec_iw=1800, sar_iw=12, rsc=3.0, crop="sugarcane", variety="spring"),
]


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("lang", LANGS)
def test_engine_output_localises(case, lang):
    area = engine_context(lookup(31.42, 73.08))                 # Faisalabad: FFC averages fill the gaps
    out = advise(LabInput(**case), area)
    loc = localize(out, lang)
    assert len(loc.warnings_text) == len(out.warnings) and len(loc.needs_input_text) == len(out.needs_input)
    for a, a0 in zip(loc.advice, out.advice):
        assert a.text and "{" not in a.text
        if lang == "en":
            assert a.text == a0.text_en                          # one source of English
        else:
            assert ARABIC.search(a.text)
        if "target_npk" in a0.extras:                             # the numbers survive translation
            assert all(str(x) in a.text for x in a0.extras["target_npk"])
    for r in loc.results:
        assert r.label and (r.status is None or r.status_text)


@pytest.mark.parametrize("lang", LANGS)
def test_area_localises(lang):
    for pt in ((30.07, 71.19), (31.42, 73.08), (33.91, 73.39), (24.86, 67.0), (30.20, 71.47)):
        a = localize_area(lookup(*pt), lang)
        texts = [a.get("message"), a.get("disclaimer"), (a.get("soil_type") or {}).get("text"),
                 (a.get("ph") or {}).get("text"), (a.get("sodic_risk") or {}).get("text"), a.get("parent_text")]
        for x in filter(None, texts):
            assert "{" not in x and (lang == "en" or ARABIC.search(x))


def test_english_wording_unchanged_for_known_messages():
    assert t("gyp_test") == ("Sodicity present: gypsum is needed. Get a gypsum-requirement (GR) test; "
                             "no quantity is guessed here.")
    assert t("micro_untested", els_and=["Zn", "B"], facts=["x", "y"]).startswith("Zn and B not tested. Punjab surveys: x; y.")
    assert t("crop_plan", crop={"k": "crop_wheat"}, n=64, p=46, k=25, used={"k": "used_single"},
             bags=[{"k": "bag_item", "name": "DAP", "bags": "2"}, {"k": "bag_item", "name": "SOP", "bags": "1"}],
             dn=64, dp=46, dk=25, timing={"k": "timing_wheat_irrigated"}).startswith(
        "Wheat target 64-46-25 kg/acre N-P2O5-K2O (single dose (no fertility class in K1)). Bags (50 kg) per acre: DAP 2, SOP 1;")
