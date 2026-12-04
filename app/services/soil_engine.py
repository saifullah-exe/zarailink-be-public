"""Module 2 soil rule engine: lab values -> status labels + crop fertiliser plan (SDS FR2.3/FR2.4/FR2.5).
Deterministic; every number comes from app/data/soil/sfri_guide5.json (SFRI Guide-V, Punjab) or fao2004_k6.json
(outside Punjab, low confidence). Ported from Module 2 ML Model/three_pipelines/P3_lab_advice/src/engine.py, where the
rules were extracted and verified against the source PDFs (ledger: discrepancies D-01..D-16)."""
from __future__ import annotations

import json
from pathlib import Path

from app.schemas.soil import Advice, LabInput, Output, Product, Result
from app.services.soil_text import msg as _msg

DATA = Path(__file__).resolve().parent.parent / "data" / "soil"
SFRI = json.loads((DATA / "sfri_guide5.json").read_text(encoding="utf-8"))
K6 = json.loads((DATA / "fao2004_k6.json").read_text(encoding="utf-8"))
TIMING_KEY = {"rice_basmati": "timing_rice_coarse", "cotton_markazi": "timing_cotton", "cotton_sanvi": "timing_cotton"}


def _warn(out: Output, key: str, **p) -> None:
    """English warning + its {key, params} so soil_text.localize can render the farmer's language."""
    out.warnings.append(_msg(key, **p)["en"])
    out.warning_msgs.append({"key": key, "params": p})


def _advice(layer: str, key: str, p: dict, **kw) -> Advice:
    return Advice(layer=layer, text_en=_msg(key, **p)["en"], msg={"key": key, "params": p}, **kw)
OM_FACTOR = 1.72          # SFRI p.6 (brief says 1.724, see discrepancies D-06)
ACRE_PER_HA = 0.4047
STATUS = {"poor": ("Low", "red"), "medium": ("Medium", "amber"), "adequate": ("Optimal", "green"),
          "high": ("High", "red")}    # High colour = red is an ASSUMPTION (questions_for_saif)
CLASS_FOR_DOSE = {"poor": "poor", "medium": "medium", "adequate": "fertile"}


def classify(value: float, cuts, poor_le: bool = False, high_above=None) -> str:
    """Poor < a ; Medium a..b inclusive ; Adequate > b. poor_le: value == a is Poor."""
    a, b = cuts
    if high_above is not None and value > high_above:
        return "high"
    if value < a or (poor_le and value == a):
        return "poor"
    return "medium" if value <= b else "adequate"


def ece_class(ec: float) -> str:
    for row in SFRI["ece_classes"]:
        if row["max"] is None or ec <= row["max"]:
            return row["id"]


def texture_class(sat: float) -> dict:
    for row in SFRI["texture_by_saturation"]:
        if row["max"] is None or sat <= row["max"]:
            return row


def salt_type(ec, ph, esp, sar) -> str | None:
    """saline / sodic / saline_sodic / normal; None if EC unknown. ANY available sodicity indicator counts (D-04)."""
    s = SFRI["salt_affected"]
    if ec is None:
        return None
    flags = [x for x in (ph is not None and ph >= s["ph_sodic"], esp is not None and esp >= s["esp_sodic"],
                         sar is not None and sar >= s["sar_sodic"]) if x is not None]
    sodic = any(flags)
    saline = ec >= s["ec_saline"]
    return "saline_sodic" if saline and sodic else "saline" if saline else "sodic" if sodic else "normal"


# Gypsum requirement (K5): ~1.7 t pure gypsum per acre-foot per meq exchangeable Na / 100 g replaced
# (Colorado State Univ. Ext. 0.504; same as Oster et al. 1999 / NDSU GR = 8.6*F*D*rho_b*CEC*(ESPi-ESPf)/p in Mg/ha).
# Field factor F = 1.1 for a final ESP of 15 (NDSU). Depth 0.5 ft = 15 cm plough layer. Purity 70 % is the lower
# bound quoted for Pakistani agricultural gypsum (pakissan.com, unverified) - shown to the farmer as an assumption.
GR = {"t_per_acre_ft_per_meq": 1.7, "depth_ft": 0.5, "esp_target": 15, "field_factor": 1.1, "purity": 0.70}


def gypsum_t_acre(esp: float, cec: float) -> float:
    """Tonnes of agricultural gypsum per acre to bring ESP down to the target in the top 15 cm (0 if not needed)."""
    meq = max(esp - GR["esp_target"], 0) / 100 * cec
    return round(GR["t_per_acre_ft_per_meq"] * meq * GR["depth_ft"] * GR["field_factor"] / GR["purity"], 2)


def round_bag(x: float) -> float:
    return round(x * 4) / 4


def product_plan(n: float, p2o5: float, k2o: float) -> dict:
    """DAP for P2O5 (supplies some N), urea for the remaining N, SOP for K2O. Rounded to 0.25 bag."""
    g, bag = SFRI["grades"], SFRI["bag_kg"]
    dap = p2o5 / (g["DAP"]["P2O5"] / 100 * bag)
    urea = max(n - dap * g["DAP"]["N"] / 100 * bag, 0) / (g["Urea"]["N"] / 100 * bag)
    sop = k2o / (g["SOP"]["K2O"] / 100 * bag)
    bags = {"DAP": round_bag(dap), "Urea": round_bag(urea), "SOP": round_bag(sop)}
    delivered = {"N": bags["DAP"] * 0.18 * bag + bags["Urea"] * 0.46 * bag,
                 "P2O5": bags["DAP"] * 0.46 * bag, "K2O": bags["SOP"] * 0.50 * bag}
    return {"bags": bags, "delivered": {k: round(v, 1) for k, v in delivered.items()}}


# SFRI writes "DG Khan"; the area estimate uses 2025 district names. New districts follow their parent for the zone.
DISTRICT_ALIAS = {"dera ghazi khan": "dg khan", "d g khan": "dg khan", "taunsa": "dg khan",
                  "kot addu": "muzaffargarh", "vihari": "vehari", "ry khan": "rahim yar khan"}


def norm_district(d: str) -> str:
    d = " ".join(d.replace(".", "").split()).lower()          # "D.G. Khan" -> "dg khan"
    return DISTRICT_ALIAS.get(d, d)


def crop_key(i: LabInput):
    c, v = i.crop, i.variety
    if c == "wheat":
        return "wheat_irrigated" if i.irrigated else "wheat_barani"
    if c == "rice":
        return None if v not in ("basmati", "coarse") else f"rice_{v}"
    if c == "cotton":
        for zone, ds in SFRI["cotton_zones"].items():
            if i.district and norm_district(i.district) in [norm_district(d) for d in ds]:
                return f"cotton_{zone}"
        return None
    if c == "maize":
        return "maize_hybrid" if v in (None, "hybrid") else None
    if c == "sugarcane":
        return None if v not in ("spring", "ratoon") else f"sugarcane_{v}"
    return None


def micro_advice(i: LabInput, crop: dict, out: Output, area: dict | None = None):
    grades = SFRI["grades"]
    untested = [el for el in ("Zn", "B") if crop.get("micro_kg_acre", {}).get(el) and getattr(i, f"{el.lower()}_mgkg") is None]
    mic = (area or {}).get("micro_low_pct", {})
    if untested and mic:
        facts = [{"k": "micro_fact", "el": el, "lo": f"{mic[el.lower()]['min']:.0f}", "hi": f"{mic[el.lower()]['max']:.0f}",
                  "districts": ", ".join(mic[el.lower()]["districts"])} for el in untested if el.lower() in mic]
        out.advice.append(_advice("crop", "micro_untested", {"els_and": untested, "facts": facts},
                                  rule_ids=["area.micro.untested"], extras={"untested": untested}))
    for el in ("Zn", "Fe", "Mn", "Cu", "B"):
        val = getattr(i, f"{el.lower()}_mgkg")
        rate = crop.get("micro_kg_acre", {}).get(el)
        if val is None or rate is None:
            continue
        if classify(val, SFRI["soil_tests"][f"{el.lower()}_mgkg"]["cuts"]) == "poor":
            prods = [Product(name=f"{name} ({grades[name][el]}% {el})",
                             kg_per_acre=round(rate / grades[name][el] * 100, 1), timing="at sowing/transplanting")
                     for name in SFRI["micro_products"][el]]
            out.advice.append(_advice("crop", "micro_low", {"el": el, "rate": rate},
                                      products=prods, rule_ids=[f"K1.T8.{el}.poor", f"K1.p25.{el}"]))


def advise(i: LabInput, area: dict | None = None) -> Output:
    """area = soil_area.engine_context(...) for the plot (FR2.8). It only fills gaps, always labelled as estimated:
    district (cotton zone), rainfall (barani wheat), and the district's typical class for a missing OM/P/K value."""
    area = area or {}
    district_from_area = i.district is None and bool(area.get("district"))
    if district_from_area:
        i = i.model_copy(update={"district": area["district"]})
    out = Output(inputs_echo=i.model_dump(exclude_none=True))
    w = out.warnings
    if district_from_area:
        _warn(out, "w_district_from_plot", district=area["district"])
    ec = i.ec / 1000 if (i.ec is not None and i.ec_unit == "uS/cm") else i.ec
    # Implausible values are set aside (never used for advice) and the farmer is asked to confirm them.
    held = {}
    if ec is not None and ec > 100:
        _warn(out, "w_ec_unit")
        held["ec"] = i.ec
        ec = None
    for field, name, val, lo, hi in (("ph", "pH", i.ph, 4, 10.5), ("om_pct", "OM %", i.om_pct, 0, 15),
                                     ("p_mgkg", "P", i.p_mgkg, 0, 300), ("k_mgkg", "K", i.k_mgkg, 0, 2000),
                                     ("zn_mgkg", "Zn", i.zn_mgkg, 0, 50), ("b_mgkg", "B", i.b_mgkg, 0, 20)):
        if val is not None and not lo <= val <= hi:
            _warn(out, "w_out_of_range", name=name, val=val, lo=lo, hi=hi)
            held[field] = val
    if held:
        i = i.model_copy(update={k: None for k in held if k != "ec"})
        for k, v in held.items():
            out.needs_input.append(f"confirm {k}")
            out.results.append(Result(name=k, value=v, status=None, colour="grey", confidence=0.0,
                                      method_notes="implausible value - please check the report"))
    om = i.om_pct
    if om is None and i.oc_pct is not None:
        om = i.oc_pct * OM_FACTOR
        _warn(out, "w_om_from_oc", f=OM_FACTOR)
    if i.p_method not in ("olsen", "unknown") or i.k_method not in ("nh4oac", "unknown"):
        _warn(out, "w_method_differs")
    elif i.p_method == "unknown" and i.p_mgkg is not None:
        _warn(out, "w_method_unknown")

    # --- soil-level status labels
    cls: dict[str, str] = {}
    for key, val in (("om_pct", om), ("p_mgkg", i.p_mgkg), ("k_mgkg", i.k_mgkg), ("zn_mgkg", i.zn_mgkg),
                     ("cu_mgkg", i.cu_mgkg), ("fe_mgkg", i.fe_mgkg), ("mn_mgkg", i.mn_mgkg), ("b_mgkg", i.b_mgkg)):
        if val is None:
            continue
        r = SFRI["soil_tests"][key]
        c = classify(val, r["cuts"], r.get("poor_le", False), r.get("high_above"))
        cls[key] = c
        st, col = STATUS[c]
        out.results.append(Result(name=key, value=val, status=st, colour=col, source_ids=["K1"],
                                  rule_ids=[f"K1.T{r['table']}.{key}.{c}"], confidence=0.9 if c != "high" else 0.7,
                                  method_notes=f"SFRI Table {r['table']} p.{r['page']}, method {r['method']}"))
    if ec is not None:
        e = ece_class(ec)
        st, col = {"non_saline": ("Optimal", "green"), "slight": ("Medium", "amber")}.get(e, ("High", "red"))
        out.results.append(Result(name="ece", value=ec, unit="dS/m", band=e, status=st, colour=col,
                                  source_ids=["K1"], rule_ids=[f"K1.T5.{e}"]))
    if i.sat_pct is not None:
        t = texture_class(i.sat_pct)
        out.results.append(Result(name="texture", value=i.sat_pct, unit="% saturation", band=t["en"],
                                  source_ids=["K1"], rule_ids=["K1.T1"], method_notes=t["ur"]))
    st_type = salt_type(ec, i.ph, i.esp, i.sar)
    if st_type in ("saline", "sodic", "saline_sodic"):
        col = "red" if st_type != "saline" else "amber"
        out.results.append(Result(name="salt_class", band=st_type, status="High", colour=col, source_ids=["K1"],
                                  rule_ids=[f"K1.T6.{st_type}"]))
    if i.ph is not None:
        # K1 Table 4 (saturated paste): 7-7.5 all nutrients available; 7.6-8.0 Zn/Fe/B availability falls;
        # 8.1-8.5 P and micronutrients fall significantly; > 8.5 saline (EC > 4) or sodic. Below 7 is not in the table.
        band, st, col = ((">8.5", "High", "red") if i.ph > 8.5 else ("8.1-8.5", "Medium", "amber") if i.ph > 8.0 else
                         ("7.6-8.0", "Medium", "amber") if i.ph > 7.5 else ("7.0-7.5", "Optimal", "green") if i.ph >= 7.0
                         else ("<7.0", None, "grey"))
        out.results.append(Result(name="ph", value=i.ph, unit="pH", source_ids=["K1"], rule_ids=[f"K1.T4.{band}"],
                                  band=band, status=st, colour=col, confidence=0.9 if i.ph_method == "paste" else 0.7,
                                  method_notes="below the SFRI table range; uncommon in Punjab" if st is None else ""))
    # sodicity advice (K1 Table 4: pH>8.5 with EC<4 -> sodicity, use gypsum)
    sodic = st_type in ("sodic", "saline_sodic") or (i.ph is not None and i.ph > 8.5 and (ec is None or ec < 4))
    if sodic:
        if i.gypsum_req_t_acre is not None:
            g = round(i.gypsum_req_t_acre, 2)
            out.advice.append(_advice("soil", "gyp_lab", {"g": g}, rule_ids=["K1.T4", "lab.GR"],
                                      products=[Product(name="Gypsum", kg_per_acre=g * 1000)]))
        elif i.esp is not None and i.cec is not None and i.esp > GR["esp_target"]:
            g = gypsum_t_acre(i.esp, i.cec)
            out.advice.append(_advice(
                "soil", "gyp_formula", {"g": g, "esp": f"{i.esp:g}", "cec": f"{i.cec:g}", "cm": f"{GR['depth_ft'] * 30.48:.0f}",
                                        "target": GR["esp_target"], "purity": f"{GR['purity']:.0%}"},
                rule_ids=["K1.T4", "K5.GR.formula"], products=[Product(name="Gypsum", kg_per_acre=round(g * 1000))],
                extras={"assumptions": dict(GR)}))
        else:
            out.advice.append(_advice("soil", "gyp_test", {}, rule_ids=["K1.T4"]))
    if st_type in ("saline", "saline_sodic"):
        out.advice.append(_advice("soil", "saline", {}, rule_ids=["K1.T5"]))
    # irrigation water
    for key, val, name in (("ec_uscm", i.ec_iw, "ec_iw"), ("sar", i.sar_iw, "sar_iw"), ("rsc", i.rsc, "rsc")):
        if val is None:
            continue
        a, b = SFRI["water"][key]["cuts"]
        band = "suitable" if val < a else "marginal" if val <= b else "unsuitable"
        out.results.append(Result(name=name, value=val, band=band, source_ids=["K1"], rule_ids=[f"K1.T11.{key}.{band}"],
                                  colour={"suitable": "green", "marginal": "amber", "unsuitable": "red"}[band],
                                  status={"suitable": "Optimal", "marginal": "Medium", "unsuitable": "High"}[band]))
    if ec is not None and (i.ec_iw is not None and i.ec_iw > SFRI["water"]["ec_uscm"]["cuts"][1]):
        _warn(out, "w_water_bad")

    # --- crop plan
    if i.crop is None:
        out.needs_input.append("crop")
        return out
    prov = i.province or "punjab"
    if prov != "punjab":
        return _fallback(i, out, prov)
    key = crop_key(i)
    if key is None:
        out.needs_input.append({"rice": "variety(basmati|coarse)", "cotton": "district (Markazi/Sanvi zone)",
                                "maize": "variety=hybrid (OPV rows not implemented)",
                                "sugarcane": "variety(spring|ratoon)"}.get(i.crop, "crop details"))
        return out
    crop = SFRI["crops"][key]
    if "by_rainfall_mm" in crop:
        rain = i.rainfall_mm
        if rain is None and area.get("rainfall_mm"):
            rain = area["rainfall_mm"]
            _warn(out, "w_rain_area", rain=f"{rain:.0f}")
        if rain is None:
            out.needs_input.append("rainfall_mm (barani wheat dose depends on rainfall)")
            return out
        # K1: <350 low, 350-600 medium, >600 high
        cname = "low" if rain < 350 else "medium" if rain <= 600 else "high"
        npk = crop["classes"][cname]["npk"]
        used = {"k": "used_rain", "cls": {"k": f"cls_{cname}"}}
    elif "all" in crop["classes"]:
        npk, used = crop["classes"]["all"]["npk"], {"k": "used_single"}
    else:
        picks = []
        typical = area.get("typical_class", {})
        for label, tk, ak in (({"k": "lbl_n"}, "om_pct", "om"), ({"k": "lbl_p"}, "p_mgkg", "p"), ({"k": "lbl_k"}, "k_mgkg", "k")):
            c = cls.get(tk)
            if c is None and ak in typical:
                t = typical[ak]
                c = t["class"]
                if t["basis"] == "district_average":
                    _warn(out, "w_typ_avg", label=label, cls={"k": f"cls_{c}"}, n=t["n_tests"], avg=f"{t['average']:g}",
                          unit=t["unit"])
                else:
                    where = "where_district" if t["basis"] == "district_survey" else "where_punjab"
                    _warn(out, "w_typ_share", label=label, cls={"k": f"cls_{c}"}, pct=f"{t['pct_low']:.0f}",
                          where={"k": where})
            elif c is None:
                _warn(out, "w_class_unknown", label=label)
            picks.append(CLASS_FOR_DOSE[c or "medium"])
        npk = [crop["classes"][p]["npk"][n] for n, p in enumerate(picks)]
        used = {"k": "used_classes", "cn": {"k": f"cls_{picks[0]}"}, "cp": {"k": f"cls_{picks[1]}"},
                "ck": {"k": f"cls_{picks[2]}"}}
        alt_npk = crop["classes"][picks[1]]["npk"]     # alternative: one class chosen by the P rank (D-08)
        if alt_npk != npk:
            _warn(out, "w_alt_single", alt=str(alt_npk))
    plan = product_plan(*npk)
    prods = [Product(name=n, bags_per_acre=b, timing=crop["timing_en"]) for n, b in plan["bags"].items() if b > 0]
    d = plan["delivered"]
    p = {"crop": {"k": f"crop_{i.crop}"}, "n": npk[0], "p": npk[1], "k": npk[2], "used": used,
         "bags": [{"k": "bag_item", "name": n, "bags": f"{b:g}"} for n, b in plan["bags"].items() if b > 0],
         "dn": f"{d['N']:g}", "dp": f"{d['P2O5']:g}", "dk": f"{d['K2O']:g}", "timing": {"k": TIMING_KEY.get(key, f"timing_{key}")}}
    out.advice.append(_advice("crop", "crop_plan", p, rule_ids=[f"K1.p{crop['page']}.{key}"], products=prods,
                              extras={"target_npk": npk, "delivered": plan["delivered"],
                                      "class_used": _msg(used["k"], **{x: y for x, y in used.items() if x != "k"})["en"]}))
    micro_advice(i, crop, out, area)
    return out


def _fallback(i: LabInput, out: Output, prov: str) -> Output:
    key = {"wheat": "wheat_irrigated" if i.irrigated else "wheat_barani", "rice": f"rice_{i.variety or 'coarse'}",
           "cotton": "cotton_markazi", "maize": "maize_hybrid", "sugarcane": f"sugarcane_{i.variety or 'spring'}"}[i.crop]
    r = K6["ranges_kg_ha"].get(key, {}).get(prov)
    _warn(out, "w_k6")
    if r is None:
        _warn(out, "w_k6_none", crop={"k": f"crop_{i.crop}"}, prov={"k": f"prov_{prov}"})
        return out
    ac = [None if v is None else round(v * ACRE_PER_HA, 1) for v in r]
    out.advice.append(_advice("crop", "k6_range", {"crop": {"k": f"crop_{i.crop}"}, "prov": {"k": f"prov_{prov}"},
                                                    "a": ac[0], "b": ac[1], "c": ac[2], "d": ac[3], "e": ac[4], "f": ac[5]},
                              rule_ids=[f"K6.T4.{key}.{prov}"], extras={"range_kg_acre": ac, "confidence": "low"}))
    return out
