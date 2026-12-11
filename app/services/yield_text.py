# Yield estimate texts in English, Urdu, Punjabi (Shahmukhi) and Saraiki - same pattern as soil_text.py /
# zarai_agent_text.py: plain everyday words, common English loanwords, digits for numbers, "من" for maund.
# Written 2026-12-10 in the style of Saif's 2026-12-04 review; ur / pa / skr wording NOT yet reviewed by Saif.
from __future__ import annotations

from typing import Optional

from app.services.zarai_agent_text import norm

T: dict[str, dict[str, str]] = {
    # ── what went right / wrong (one line per factor; {pct} is added by the route) ──
    "f_sowing_late": {
        "en": "Sown {days} days after the best sowing time",
        "ur": "بوائی بہترین وقت کے {days} دن بعد ہوئی",
        "pa": "بجائی سب توں ودھیا ویلے توں {days} دن بعد ہوئی",
        "skr": "بیجائی سب کنوں چنگے ویلے کنوں {days} ݙینہ بعد تھئی"},
    "f_water": {
        "en": "{n} irrigation(s) late or missed ({critical} at a critical stage)",
        "ur": "{n} پانی دیر سے لگے یا رہ گئے (ان میں {critical} نازک مرحلے پر)",
        "pa": "{n} پانی دیر نال لگے یا رہ گئے (اینہاں وچ {critical} نازک ویلے تے)",
        "skr": "{n} پانی دیر نال لڳے یا رہ ڳئے (اینہاں وچ {critical} نازک ویلے تے)"},
    "f_nutrient": {
        "en": "{n} fertiliser dose(s) late or missed",
        "ur": "{n} بار کھاد دیر سے ڈالی یا رہ گئی",
        "pa": "{n} واری کھاد دیر نال پائی یا رہ گئی",
        "skr": "{n} واری کھاد دیر نال پائی یا رہ ڳئی"},
    "f_disease_active": {
        "en": "{name}: treatment not finished yet",
        "ur": "{name}: علاج ابھی مکمل نہیں ہوا",
        "pa": "{name}: علاج ہالے پورا نئیں ہویا",
        "skr": "{name}: علاج ہݨ تئیں پورا کائنی تھیا"},
    "f_disease_finished": {
        "en": "{name}: treatment finished",
        "ur": "{name}: علاج مکمل ہو گیا",
        "pa": "{name}: علاج پورا ہو گیا",
        "skr": "{name}: علاج پورا تھی ڳیا"},
    "f_disease_cured": {
        "en": "{name}: cured",
        "ur": "{name}: ٹھیک ہو گیا",
        "pa": "{name}: ٹھیک ہو گیا",
        "skr": "{name}: ٹھیک تھی ڳیا"},
    "f_disease_healthy": {
        "en": "{name}: leaf scanned healthy again",
        "ur": "{name}: دوبارہ اسکین میں پتا صحت مند نکلا",
        "pa": "{name}: دوبارہ اسکین وچ پتا صحت مند نکلیا",
        "skr": "{name}: دوبارہ اسکین وچ پتا صحت مند نکلیا"},
    "f_disease_not_working": {
        "en": "{name}: the medicine is not working",
        "ur": "{name}: دوا اثر نہیں کر رہی",
        "pa": "{name}: دوا اثر نئیں کر رہی",
        "skr": "{name}: دوا اثر نئیں کر رہی"},
    "f_disease_unclear": {
        "en": "A scan was not clear; scan the leaf again",
        "ur": "ایک اسکین واضح نہیں تھا؛ پتا دوبارہ اسکین کریں",
        "pa": "اک اسکین صاف نئیں سی؛ پتا مڑ اسکین کرو",
        "skr": "ہک اسکین صاف کائنی ہا؛ پتا مڑ اسکین کرو"},
    "f_health_flag": {
        "en": "The crop is marked \"{status}\"",
        "ur": "فصل کو \"{status}\" لکھا گیا ہے",
        "pa": "فصل نوں \"{status}\" لکھیا گیا اے",
        "skr": "فصل کوں \"{status}\" لکھیا ڳیا ہے"},
    "s_attention": {"en": "needs attention", "ur": "توجہ چاہیے", "pa": "دھیان چاہیدا اے", "skr": "دھیان چاہیدا ہے"},
    "s_critical": {"en": "critical", "ur": "نازک", "pa": "نازک", "skr": "نازک"},
    "f_soil_salinity": {
        "en": "Salty soil (EC {ece} dS/m in the soil report)",
        "ur": "کلر والی زمین (مٹی کی رپورٹ میں EC {ece} dS/m)",
        "pa": "کلر والی زمین (مٹی دی رپورٹ وچ EC {ece} dS/m)",
        "skr": "کلر والی زمین (مٹی دی رپورٹ وچ EC {ece} dS/m)"},
    "f_soil_phosphorus": {
        "en": "Phosphorus is short in the soil report",
        "ur": "مٹی کی رپورٹ میں فاسفورس کم ہے",
        "pa": "مٹی دی رپورٹ وچ فاسفورس گھٹ اے",
        "skr": "مٹی دی رپورٹ وچ فاسفورس گھٹ ہے"},
    "f_soil_potassium": {
        "en": "Potash is short in the soil report",
        "ur": "مٹی کی رپورٹ میں پوٹاش کم ہے",
        "pa": "مٹی دی رپورٹ وچ پوٹاش گھٹ اے",
        "skr": "مٹی دی رپورٹ وچ پوٹاش گھٹ ہے"},
    "f_soil_organic": {
        "en": "Organic matter is low in the soil report",
        "ur": "مٹی کی رپورٹ میں نامیاتی مادہ کم ہے",
        "pa": "مٹی دی رپورٹ وچ نامیاتی مادہ گھٹ اے",
        "skr": "مٹی دی رپورٹ وچ نامیاتی مادہ گھٹ ہے"},
    "f_soil_ph": {
        "en": "Soil pH is high ({ph})",
        "ur": "مٹی کا pH زیادہ ہے ({ph})",
        "pa": "مٹی دا pH ودھ اے ({ph})",
        "skr": "مٹی دا pH ودھ ہے ({ph})"},
    "f_soil_sodic": {
        "en": "Sodic soil (ESP {esp})",
        "ur": "تھور والی زمین (ESP {esp})",
        "pa": "تھور والی زمین (ESP {esp})",
        "skr": "تھور والی زمین (ESP {esp})"},
    "f_heat": {
        "en": "{days} hot days above {temp}°C (up to {max}°C) while the crop was at a heat-sensitive stage",
        "ur": "{days} دن گرمی {temp}°C سے اوپر رہی ({max}°C تک) جب فصل گرمی کے لیے نازک مرحلے پر تھی",
        "pa": "{days} دن گرمی {temp}°C توں اتے رہی ({max}°C تک) جدوں فصل گرمی لئی نازک ویلے تے سی",
        "skr": "{days} ݙینہ گرمی {temp}°C کنوں اتے رہی ({max}°C تئیں) جݙاں فصل گرمی کیتے نازک ویلے تے ہئی"},
    "f_frost": {
        "en": "{nights} frost night(s)",
        "ur": "{nights} راتوں کو پالا پڑا",
        "pa": "{nights} راتاں نوں پالا پیا",
        "skr": "{nights} راتیں کوں پالا پیا"},

    # ── what to do next ──
    "stake": {
        "en": "{name}: about {kg} kg per acre ({pct}%) depends on doing it on time",
        "ur": "{name}: تقریباً {kg} کلو فی ایکڑ ({pct}%) کا انحصار اسے وقت پر کرنے پر ہے",
        "pa": "{name}: تقریباً {kg} کلو فی ایکڑ ({pct}%) دا دارومدار اینوں ویلے سر کرن تے اے",
        "skr": "{name}: تقریباً {kg} کلو فی ایکڑ ({pct}%) دا دارومدار ایں کوں ویلے سر کرݨ تے ہے"},

    # ── summary + tips ──
    "summary_total": {
        "en": "About {exp} maund per acre expected ({lo} to {hi}). For {area} acres: about {tot} maund.",
        "ur": "فی ایکڑ تقریباً {exp} من پیداوار متوقع ہے ({lo} سے {hi})۔ {area} ایکڑ کی: تقریباً {tot} من۔",
        "pa": "فی ایکڑ تقریباً {exp} من پیداوار دی امید اے ({lo} توں {hi})۔ {area} ایکڑ دی: تقریباً {tot} من۔",
        "skr": "فی ایکڑ تقریباً {exp} من پیداوار دی امید ہے ({lo} کنوں {hi})۔ {area} ایکڑ دی: تقریباً {tot} من۔"},
    "summary": {
        "en": "About {exp} maund per acre expected ({lo} to {hi}).",
        "ur": "فی ایکڑ تقریباً {exp} من پیداوار متوقع ہے ({lo} سے {hi})۔",
        "pa": "فی ایکڑ تقریباً {exp} من پیداوار دی امید اے ({lo} توں {hi})۔",
        "skr": "فی ایکڑ تقریباً {exp} من پیداوار دی امید ہے ({lo} کنوں {hi})۔"},
    "tip_log_steps": {
        "en": "Log your watering, fertiliser and sprays in the app: steps you did but did not log lower the estimate.",
        "ur": "پانی، کھاد اور سپرے ایپ میں لکھتے رہیں: جو کام کیا مگر نہیں لکھا وہ اندازے کو کم کر دیتا ہے۔",
        "pa": "پانی، کھاد تے سپرے ایپ وچ لکھدے رہو: جیہڑا کم کیتا پر نئیں لکھیا اوہ اندازے نوں گھٹا دیندا اے۔",
        "skr": "پانی، کھاد تے سپرے ایپ وچ لکھیندے رہو: جہڑا کم کیتا پر کائنی لکھیا او اندازے کوں گھٹا ݙیندا ہے۔"},
    "tip_area": {
        "en": "Add the field area (acres) to see the total yield.",
        "ur": "کل پیداوار دیکھنے کے لیے کھیت کا رقبہ (ایکڑ) لکھیں۔",
        "pa": "کل پیداوار ویکھن لئی کھیت دا رقبہ (ایکڑ) لکھو۔",
        "skr": "کل پیداوار ݙیکھݨ کیتے کھیت دا رقبہ (ایکڑ) لکھو۔"},
    "tip_soil": {
        "en": "A soil test would make this estimate more accurate.",
        "ur": "مٹی کا ٹیسٹ کروانے سے یہ اندازہ زیادہ درست ہو جائے گا۔",
        "pa": "مٹی دا ٹیسٹ کروان نال ایہہ اندازہ ہور ٹھیک ہو جاوے گا۔",
        "skr": "مٹی دا ٹیسٹ کروݨ نال ایہہ اندازہ ہور ٹھیک تھی ویسی۔"},
    "tip_weather": {
        "en": "Weather data was not available, so heat, frost and rain are not counted.",
        "ur": "موسم کا ڈیٹا نہیں ملا، اس لیے گرمی، پالا اور بارش شامل نہیں کی گئیں۔",
        "pa": "موسم دا ڈیٹا نئیں ملیا، ایس لئی گرمی، پالا تے بارش شامل نئیں کیتے گئے۔",
        "skr": "موسم دا ڈیٹا کائنی ملیا، ایں کیتے گرمی، پالا تے بارش شامل کائنی کیتے ڳئے۔"},
    "tip_harvest": {
        "en": "After harvest, record your real yield so the estimate can be corrected.",
        "ur": "کٹائی کے بعد اصل پیداوار لکھ دیں تاکہ اندازہ درست کیا جا سکے۔",
        "pa": "وڈھائی توں بعد اصل پیداوار لکھ دیو تاں جے اندازہ ٹھیک کیتا جا سکے۔",
        "skr": "وڈھائی کنوں بعد اصل پیداوار لکھ ݙیو تاں جو اندازہ ٹھیک کیتا ونڄ سڳے۔"},
    "tip_early": {
        "en": "It is early in the season: the range is wide and will narrow as the crop grows.",
        "ur": "ابھی موسم کا آغاز ہے: دائرہ وسیع ہے اور فصل بڑھنے کے ساتھ تنگ ہوتا جائے گا۔",
        "pa": "ہالے موسم دا شروع اے: دائرہ کھلا اے تے فصل ودھن نال تنگ ہندا جاوے گا۔",
        "skr": "ہݨ موسم دا شروع ہے: دائرہ کھلا ہے تے فصل ودھݨ نال تنگ تھیندا ویسی۔"},
    "conf_high": {"en": "good", "ur": "اچھا", "pa": "چنگا", "skr": "چنگا"},
    "conf_medium": {"en": "fair", "ur": "درمیانہ", "pa": "درمیانہ", "skr": "درمیانہ"},
    "conf_low": {"en": "rough", "ur": "موٹا موٹا", "pa": "موٹا موٹا", "skr": "موٹا موٹا"},
    "disclaimer": {
        "en": "A rule-based estimate from your calendar, logs, soil report and weather: not a guarantee.",
        "ur": "یہ اندازہ آپ کے کیلنڈر، لکھے ہوئے کاموں، مٹی کی رپورٹ اور موسم سے قاعدوں پر لگایا گیا ہے: ضمانت نہیں۔",
        "pa": "ایہہ اندازہ تہاڈے کیلنڈر، لکھے کماں، مٹی دی رپورٹ تے موسم توں قاعدیاں نال لایا گیا اے: ضمانت نئیں۔",
        "skr": "ایہہ اندازہ تہاڈے کیلنڈر، لکھے کماں، مٹی دی رپورٹ تے موسم کنوں قاعدیاں نال لایا ڳیا ہے: ضمانت کائنی۔"},
    "income_basis": {
        "en": "Price: Rs {p}/maund ({basis})",
        "ur": "قیمت: {p} روپے فی من ({basis})",
        "pa": "قیمت: {p} روپے فی من ({basis})",
        "skr": "قیمت: {p} روپے فی من ({basis})"},
    "basis_forecast": {"en": "forecast for the harvest month", "ur": "کٹائی کے مہینے کی پیش گوئی",
                       "pa": "وڈھائی دے مہینے دی پیش گوئی", "skr": "وڈھائی دے مہینے دی پیش گوئی"},
    "basis_current": {"en": "today's market price", "ur": "آج کی منڈی کی قیمت", "pa": "اج دی منڈی دی قیمت",
                      "skr": "اڄ دی منڈی دی قیمت"},
}


def t(key: str, lang: Optional[str] = "en", **kw) -> str:
    d = T[key]
    return (d.get(norm(lang)) or d["ur"] or d["en"]).format(**kw)


def pick(d, lang: Optional[str]) -> str:
    """A {"en", "ur"} text of the calendar (steps, problem names): the language, else Urdu for pa / skr, else English."""
    if not isinstance(d, dict):
        return str(d or "")
    lang = norm(lang)
    return d.get(lang) or d.get("ur" if lang != "en" else "en") or d.get("en") or ""
