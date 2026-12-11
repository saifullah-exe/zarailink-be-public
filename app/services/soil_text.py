# Module 2 soil texts in English, Urdu, Punjabi (Shahmukhi) and Saraiki - same pattern as zarai_agent_text.py.
# The engine records every message as {"key", "params"}; English is rendered at once (text_en, warnings) and
# localize() renders the farmer's language. Numbers, product names (DAP, SOP) and lab symbols (pH, EC, ESP) stay as is.
# Reviewed by Saif (native Urdu/Punjabi/Saraiki) 2026-12-04: plain everyday words, common English loanwords
# (آفر, آٹومیٹک, ٹائم), کلر for salinity, کھارا پن for pH, digits for numbers, bookish words explained or avoided.
from __future__ import annotations

from typing import Any

from app.services.zarai_agent_text import LANGS, norm

T: dict[str, dict[str, str]] = {
    # ── words used inside other messages ──
    "and": {"en": "and", "ur": "اور", "pa": "تے", "skr": "تے"},
    "cls_poor": {"en": "poor", "ur": "کم", "pa": "گھٹ", "skr": "گھٹ"},
    "cls_medium": {"en": "medium", "ur": "درمیانہ", "pa": "درمیانہ", "skr": "درمیانہ"},
    "cls_adequate": {"en": "adequate", "ur": "کافی", "pa": "کافی", "skr": "کافی"},
    "cls_fertile": {"en": "fertile", "ur": "زرخیز", "pa": "زرخیز", "skr": "زرخیز"},
    "cls_low": {"en": "low", "ur": "کم", "pa": "گھٹ", "skr": "گھٹ"},
    "cls_high": {"en": "high", "ur": "زیادہ", "pa": "ودھ", "skr": "ودھ"},
    "lbl_n": {"en": "N from OM", "ur": "نائٹروجن (نامیاتی مادے سے)", "pa": "نائٹروجن (نامیاتی مادے توں)",
              "skr": "نائٹروجن (نامیاتی مادے کنوں)"},
    "lbl_p": {"en": "P2O5 from P", "ur": "فاسفورس (P2O5)", "pa": "فاسفورس (P2O5)", "skr": "فاسفورس (P2O5)"},
    "lbl_k": {"en": "K2O from K", "ur": "پوٹاش (K2O)", "pa": "پوٹاش (K2O)", "skr": "پوٹاش (K2O)"},
    "where_district": {"en": "fields tested in your district", "ur": "آپ کے ضلع کے ٹیسٹ شدہ کھیتوں",
                       "pa": "تہاڈے ضلعے دے ٹیسٹ کیتے کھیتاں", "skr": "تہاڈے ضلعے دے ٹیسٹ تھئے کھیتاں"},
    "where_punjab": {"en": "fields tested across Punjab", "ur": "پورے پنجاب کے ٹیسٹ شدہ کھیتوں",
                     "pa": "سارے پنجاب دے ٹیسٹ کیتے کھیتاں", "skr": "سارے پنجاب دے ٹیسٹ تھئے کھیتاں"},
    "crop_wheat": {"en": "Wheat", "ur": "گندم", "pa": "کنک", "skr": "کݨک"},
    "crop_rice": {"en": "Rice", "ur": "چاول", "pa": "چول", "skr": "چانول"},
    "crop_cotton": {"en": "Cotton", "ur": "کپاس", "pa": "کپاس", "skr": "کپاس"},
    "crop_maize": {"en": "Maize", "ur": "مکئی", "pa": "مکئی", "skr": "مکئی"},
    "crop_sugarcane": {"en": "Sugarcane", "ur": "گنا", "pa": "کماد", "skr": "کمند"},
    "prov_punjab": {"en": "punjab", "ur": "پنجاب", "pa": "پنجاب", "skr": "پنجاب"},
    "prov_sindh": {"en": "sindh", "ur": "سندھ", "pa": "سندھ", "skr": "سندھ"},
    "prov_kp": {"en": "kp", "ur": "خیبر پختونخوا", "pa": "خیبر پختونخوا", "skr": "خیبر پختونخوا"},
    "prov_balochistan": {"en": "balochistan", "ur": "بلوچستان", "pa": "بلوچستان", "skr": "بلوچستان"},
    "prov_gb": {"en": "gb", "ur": "گلگت بلتستان", "pa": "گلگت بلتستان", "skr": "گلگت بلتستان"},
    "prov_ajk": {"en": "ajk", "ur": "آزاد کشمیر", "pa": "آزاد کشمیر", "skr": "آزاد کشمیر"},
    "prov_ict": {"en": "ict", "ur": "اسلام آباد", "pa": "اسلام آباد", "skr": "اسلام آباد"},
    "used_classes": {"en": "N:{cn} P2O5:{cp} K2O:{ck}", "ur": "نائٹروجن: {cn}، فاسفورس: {cp}، پوٹاش: {ck}",
                     "pa": "نائٹروجن: {cn}، فاسفورس: {cp}، پوٹاش: {ck}", "skr": "نائٹروجن: {cn}، فاسفورس: {cp}، پوٹاش: {ck}"},
    "used_rain": {"en": "rainfall class {cls}", "ur": "بارش کا درجہ: {cls}", "pa": "بارش دا درجہ: {cls}",
                  "skr": "بارش دا درجہ: {cls}"},
    "used_single": {"en": "single dose (no fertility class in K1)", "ur": "صرف 1 خوراک (اس فصل کی زرخیزی کی کلاس نہیں)",
                    "pa": "صرف 1 خوراک (ایس فصل دی زرخیزی دی کلاس نئیں)", "skr": "صرف 1 خوراک (ایں فصل دی زرخیزی دی کلاس کائنی)"},
    "bag_item": {"en": "{name} {bags}", "ur": "{name} {bags}", "pa": "{name} {bags}", "skr": "{name} {bags}"},
    "micro_fact": {"en": "{el} low in {lo}-{hi} % of samples ({districts})",
                   "ur": "{el} {lo} سے {hi} فیصد نمونوں میں کم ({districts})",
                   "pa": "{el} {lo} توں {hi} فیصد نمونیاں وچ گھٹ ({districts})",
                   "skr": "{el} {lo} کنوں {hi} فیصد نمونیاں وچ گھٹ ({districts})"},

    # ── crop advice (FR2.4) ──
    "crop_plan": {
        "en": "{crop} target {n}-{p}-{k} kg/acre N-P2O5-K2O ({used}). Bags (50 kg) per acre: {bags}; "
              "delivers N {dn}, P2O5 {dp}, K2O {dk} kg/acre. {timing}",
        "ur": "{crop}: ہدف {n}-{p}-{k} کلو فی ایکڑ (نائٹروجن-فاسفورس-پوٹاش) ({used})۔ فی ایکڑ بوریاں (50 کلو): {bags}؛ "
              "اس سے ملے گا: نائٹروجن {dn}، فاسفورس {dp}، پوٹاش {dk} کلو فی ایکڑ۔ {timing}",
        "pa": "{crop}: ہدف {n}-{p}-{k} کلو فی ایکڑ (نائٹروجن-فاسفورس-پوٹاش) ({used})۔ فی ایکڑ بوریاں (50 کلو): {bags}؛ "
              "ایہدے نال ملے گا: نائٹروجن {dn}، فاسفورس {dp}، پوٹاش {dk} کلو فی ایکڑ۔ {timing}",
        "skr": "{crop}: ہدف {n}-{p}-{k} کلو فی ایکڑ (نائٹروجن-فاسفورس-پوٹاش) ({used})۔ فی ایکڑ بوریاں (50 کلو): {bags}؛ "
               "ایں نال ملسی: نائٹروجن {dn}، فاسفورس {dp}، پوٹاش {dk} کلو فی ایکڑ۔ {timing}"},
    "timing_wheat_irrigated": {
        "en": "All DAP and SOP at sowing; urea in 2 splits (part at sowing, rest at 1st or 2nd irrigation).",
        "ur": "ساری ڈی اے پی اور ایس او پی بوائی پر؛ یوریا 2 حصوں میں (کچھ بوائی پر، باقی پہلے یا دوسرے پانی پر)۔",
        "pa": "ساری ڈی اے پی تے ایس او پی بجائی دے ٹائم تے؛ یوریا 2 حصیاں وچ (کجھ بجائی دے ٹائم تے، باقی پہلے یا دوجے پانی نال)۔",
        "skr": "ساری ڈی اے پی تے ایس او پی بجائی دے ٹائم تے؛ یوریا 2 حصیاں وچ (کجھ بجائی دے ٹائم تے، باقی پہلے یا ݙوجھے پاݨی نال)۔"},
    "timing_wheat_barani": {
        "en": "Apply before sowing (high-rainfall areas: part of urea at rainfall).",
        "ur": "بوائی سے پہلے ڈالیں (زیادہ بارش والے علاقوں میں یوریا کا کچھ حصہ بارش کے وقت)۔",
        "pa": "بجائی توں پہلاں پاؤ (بہتی بارش والے علاقیاں وچ یوریا دا کجھ حصہ بارش دے ٹائم تے)۔",
        "skr": "بجائی کنوں پہلے پاؤ (ٻہوں بارش والے علاقیاں وچ یوریا دا کجھ حصہ بارش دے ٹائم تے)۔"},
    "timing_rice_coarse": {
        "en": "1 bag urea + all DAP + all SOP at puddling; rest of urea 30-35 days after transplanting.",
        "ur": "کدو (گندال) کرتے وقت 1 بوری یوریا + ساری ڈی اے پی + ساری ایس او پی؛ باقی یوریا پنیری لگانے کے 30-35 دن بعد۔",
        "pa": "کدو (گندال) دے ٹائم تے 1 بوری یوریا + ساری ڈی اے پی + ساری ایس او پی؛ باقی یوریا پنیری لان توں 30-35 دن بعد۔",
        "skr": "کدو (گندال) دے ٹائم تے 1 بوری یوریا + ساری ڈی اے پی + ساری ایس او پی؛ باقی یوریا پنیری لاوݨ کنوں 30-35 ݙینہ بعد۔"},
    "timing_cotton": {
        "en": "1 bag urea + all DAP + all SOP at sowing; rest of urea at 1st irrigation and at flowering.",
        "ur": "بوائی پر 1 بوری یوریا + ساری ڈی اے پی + ساری ایس او پی؛ باقی یوریا پہلے پانی اور پھول آنے پر۔",
        "pa": "بجائی دے ٹائم تے 1 بوری یوریا + ساری ڈی اے پی + ساری ایس او پی؛ باقی یوریا پہلے پانی تے پھل آن دے ٹائم تے۔",
        "skr": "بجائی دے ٹائم تے 1 بوری یوریا + ساری ڈی اے پی + ساری ایس او پی؛ باقی یوریا پہلے پاݨی تے پھُل آوݨ دے ٹائم تے۔"},
    "timing_maize_hybrid": {
        "en": "All DAP and SOP at sowing; urea in splits (sowing, 5-6 leaf, 8-10 leaf, 15 days before flowering).",
        "ur": "ساری ڈی اے پی اور ایس او پی بوائی پر؛ یوریا قسطوں میں (بوائی، 5-6 پتے، 8-10 پتے، پھول سے 15 دن پہلے)۔",
        "pa": "ساری ڈی اے پی تے ایس او پی بجائی دے ٹائم تے؛ یوریا قسطاں وچ (بجائی، 5-6 پتے، 8-10 پتے، پھل توں 15 دن پہلاں)۔",
        "skr": "ساری ڈی اے پی تے ایس او پی بجائی دے ٹائم تے؛ یوریا قسطاں وچ (بجائی، 5-6 پتر، 8-10 پتر، پھُل کنوں 15 ݙینہ پہلے)۔"},
    "timing_sugarcane_spring": {
        "en": "All DAP, SOP and 1 bag urea in furrows before sowing; rest of urea in equal splits in April, May and end June at earthing up.",
        "ur": "بوائی سے پہلے کھیلیوں میں ساری ڈی اے پی، ایس او پی اور 1 بوری یوریا؛ باقی یوریا برابر حصوں میں اپریل، مئی اور جون کے آخر میں مٹی چڑھاتے وقت۔",
        "pa": "بجائی توں پہلاں کھالیاں وچ ساری ڈی اے پی، ایس او پی تے 1 بوری یوریا؛ باقی یوریا برابر حصیاں وچ اپریل، مئی تے جون دے آخر وچ مٹی چاڑھن دے ٹائم تے۔",
        "skr": "بجائی کنوں پہلے کھالیاں وچ ساری ڈی اے پی، ایس او پی تے 1 بوری یوریا؛ باقی یوریا برابر حصیاں وچ اپریل، مئی تے جون دے آخر وچ مٹی چاڑھݨ دے ٹائم تے۔"},
    "timing_sugarcane_ratoon": {
        "en": "2 bags urea + all DAP + all SOP at first irrigation; rest of urea in April and June at earthing up.",
        "ur": "پہلے پانی پر 2 بوری یوریا + ساری ڈی اے پی + ساری ایس او پی؛ باقی یوریا اپریل اور جون میں مٹی چڑھاتے وقت۔",
        "pa": "پہلے پانی نال 2 بوری یوریا + ساری ڈی اے پی + ساری ایس او پی؛ باقی یوریا اپریل تے جون وچ مٹی چاڑھن دے ٹائم تے۔",
        "skr": "پہلے پاݨی نال 2 بوری یوریا + ساری ڈی اے پی + ساری ایس او پی؛ باقی یوریا اپریل تے جون وچ مٹی چاڑھݨ دے ٹائم تے۔"},
    "micro_low": {"en": "{el} is low: apply {rate} kg {el}/acre.",
                  "ur": "{el} کم ہے: {rate} کلو {el} فی ایکڑ ڈالیں۔",
                  "pa": "{el} گھٹ اے: {rate} کلو {el} فی ایکڑ پاؤ۔",
                  "skr": "{el} گھٹ ہے: {rate} کلو {el} فی ایکڑ پاؤ۔"},
    "micro_untested": {"en": "{els_and} not tested. Punjab surveys: {facts}. Ask the lab to test them; no dose is given without a test.",
                       "ur": "{els_and} کا ٹیسٹ نہیں ہوا۔ پنجاب کے سروے: {facts}۔ لیبارٹری سے ان کا ٹیسٹ کروائیں؛ ٹیسٹ کے بغیر مقدار نہیں بتائی جاتی۔",
                       "pa": "{els_and} دا ٹیسٹ نئیں ہویا۔ پنجاب دے سروے: {facts}۔ لیب توں ایہناں دا ٹیسٹ کراؤ؛ ٹیسٹ توں بغیر مقدار نئیں دسی جاندی۔",
                       "skr": "{els_and} دا ٹیسٹ نئیں تھیا۔ پنجاب دے سروے: {facts}۔ لیب کنوں اینہاں دا ٹیسٹ کراؤ؛ ٹیسٹ دے بغیر مقدار نئیں ݙسی ویندی۔"},
    "k6_range": {"en": "{crop} ({prov}): N {a}-{b}, P2O5 {c}-{d}, K2O {e}-{f} kg/acre (FAO 2004 range; low end for fertile soils, high end for poor soils).",
                 "ur": "{crop} ({prov}): نائٹروجن {a}-{b}، فاسفورس {c}-{d}، پوٹاش {e}-{f} کلو فی ایکڑ (FAO 2004 کی حد؛ زرخیز زمین کے لیے کم والا عدد، کمزور زمین کے لیے زیادہ والا)۔",
                 "pa": "{crop} ({prov}): نائٹروجن {a}-{b}، فاسفورس {c}-{d}، پوٹاش {e}-{f} کلو فی ایکڑ (FAO 2004 دی حد؛ زرخیز زمین لئی گھٹ والا عدد، کمزور زمین لئی ودھ والا)۔",
                 "skr": "{crop} ({prov}): نائٹروجن {a}-{b}، فاسفورس {c}-{d}، پوٹاش {e}-{f} کلو فی ایکڑ (FAO 2004 دی حد؛ زرخیز زمین کیتے گھٹ والا عدد، کمزور زمین کیتے ودھ والا)۔"},

    # ── soil advice (gypsum, salinity) ──
    "gyp_lab": {"en": "Sodic soil: apply gypsum {g} t/acre (lab gypsum requirement).",
                "ur": "کلر والی (سوڈک) زمین: {g} ٹن فی ایکڑ جپسم ڈالیں (لیبارٹری کی بتائی ہوئی مقدار)۔",
                "pa": "کلر والی (سوڈک) زمین: {g} ٹن فی ایکڑ جپسم پاؤ (لیب دی دسی ہوئی مقدار)۔",
                "skr": "کلر والی (سوڈک) زمین: {g} ٹن فی ایکڑ جپسم پاؤ (لیب دی ݙسی ہوئی مقدار)۔"},
    "gyp_formula": {
        "en": "Sodic soil: about {g} t/acre of agricultural gypsum, calculated from ESP {esp} and CEC {cec} "
              "(top {cm} cm, down to ESP {target}, assumed {purity} purity - check the bag). "
              "A lab gypsum-requirement test gives the exact amount.",
        "ur": "کلر والی (سوڈک) زمین: تقریباً {g} ٹن فی ایکڑ زرعی جپسم، جو ESP {esp} اور CEC {cec} سے حساب لگایا گیا ہے "
              "(اوپر کی {cm} سینٹی میٹر مٹی، ESP {target} تک، جپسم کی خالصیت {purity} فرض کی گئی - بوری پر دیکھیں)۔ "
              "لیبارٹری کا جپسم ٹیسٹ صحیح مقدار بتاتا ہے۔",
        "pa": "کلر والی (سوڈک) زمین: لگ بھگ {g} ٹن فی ایکڑ زرعی جپسم، جیہڑا ESP {esp} تے CEC {cec} توں حساب لایا گیا اے "
              "(اُتلی {cm} سینٹی میٹر مٹی، ESP {target} تک، جپسم دی خالصیت {purity} من کے - بوری تے ویکھو)۔ "
              "لیب دا جپسم ٹیسٹ ٹھیک مقدار دسدا اے۔",
        "skr": "کلر والی (سوڈک) زمین: تقریباً {g} ٹن فی ایکڑ زرعی جپسم، جیہڑا ESP {esp} تے CEC {cec} کنوں حساب لایا ڳیا ہے "
               "(اُتلی {cm} سینٹی میٹر مٹی، ESP {target} تئیں، جپسم دی خالصیت {purity} منیندے ہوئے - بوری تے ݙیکھو)۔ "
               "لیب دا جپسم ٹیسٹ ٹھیک مقدار ݙسیندا ہے۔"},
    "gyp_test": {"en": "Sodicity present: gypsum is needed. Get a gypsum-requirement (GR) test; no quantity is guessed here.",
                 "ur": "زمین میں کلر (سوڈیم) ہے: جپسم کی ضرورت ہے۔ جپسم کی مقدار کا ٹیسٹ (GR) کروائیں؛ یہاں اندازے سے مقدار نہیں بتائی جاتی۔",
                 "pa": "زمین وچ کلر (سوڈیم) اے: جپسم دی لوڑ اے۔ جپسم دی مقدار دا ٹیسٹ (GR) کراؤ؛ ایتھے اندازے نال مقدار نئیں دسی جاندی۔",
                 "skr": "زمین وچ کلر (سوڈیم) ہے: جپسم دی لوڑ ہے۔ جپسم دی مقدار دا ٹیسٹ (GR) کراؤ؛ اتھاں اندازے نال مقدار نئیں ݙسی ویندی۔"},
    "saline": {"en": "Saline soil: leach with good-quality water and improve drainage.",
               "ur": "کلر والی زمین: اچھے پانی سے نمک دھوئیں (لیچنگ) اور نکاس بہتر بنائیں۔",
               "pa": "کلر والی زمین: چنگے پانی نال لُون دھوو تے پانی دے نکاس نوں ٹھیک کرو۔",
               "skr": "کلر والی زمین: چنگے پاݨی نال لُوݨ دھوؤ تے پاݨی دے نکاس کوں ٹھیک کرو۔"},

    # ── warnings ──
    "w_district_from_plot": {"en": "District {district} taken from the plot location.",
                             "ur": "ضلع {district} آپ کے کھیت کے مقام سے لیا گیا ہے۔",
                             "pa": "ضلع {district} تہاڈے کھیت دی تھاں توں لیا گیا اے۔",
                             "skr": "ضلع {district} تہاڈے کھیت دی جاہ کنوں گھدا ڳیا ہے۔"},
    "w_ec_unit": {"en": "EC > 100 dS/m is implausible; values this large are usually uS/cm. Please confirm the unit.",
                  "ur": "EC کی قیمت 100 dS/m سے زیادہ ممکن نہیں؛ اتنا بڑا عدد عموماً uS/cm میں ہوتا ہے۔ براہ کرم اکائی کی تصدیق کریں۔",
                  "pa": "EC دی قیمت 100 dS/m توں ودھ نئیں ہو سکدی؛ اینا وڈا عدد اکثر uS/cm وچ ہوندا اے۔ مہربانی کر کے اکائی پکی کرو۔",
                  "skr": "EC دی قیمت 100 dS/m کنوں ودھ نئیں تھی سگدی؛ اتنا وݙا عدد اکثر uS/cm وچ ہوندا ہے۔ مہربانی کر تے اکائی پکی کرو۔"},
    "w_out_of_range": {"en": "{name}={val} is outside the usual range {lo}-{hi}; please check the report. Not used until confirmed.",
                       "ur": "{name}={val} عام حد {lo}-{hi} سے باہر ہے؛ رپورٹ دوبارہ دیکھیں۔ تصدیق تک استعمال نہیں ہوگا۔",
                       "pa": "{name}={val} عام حد {lo}-{hi} توں باہر اے؛ رپورٹ فیر ویکھو۔ پکا ہون تک ورتیا نئیں جاوے گا۔",
                       "skr": "{name}={val} عام حد {lo}-{hi} کنوں باہر ہے؛ رپورٹ ولا ݙیکھو۔ پکا تھیوݨ تئیں ورتیا نہ ویسی۔"},
    "w_om_from_oc": {"en": "OM calculated from OC x {f} (SFRI factor).",
                     "ur": "نامیاتی مادہ (OM) نامیاتی کاربن (OC) کو {f} سے ضرب دے کر نکالا گیا (SFRI کا فارمولا)۔",
                     "pa": "نامیاتی مادہ (OM) نامیاتی کاربن (OC) نوں {f} نال ضرب دے کے کڈھیا گیا (SFRI دا فارمولا)۔",
                     "skr": "نامیاتی مادہ (OM) نامیاتی کاربن (OC) کوں {f} نال ضرب ݙے تے کڈھیا ڳیا (SFRI دا فارمولا)۔"},
    "w_method_differs": {"en": "P/K extraction method differs from SFRI (Olsen / NH4OAc): thresholds may not apply. Medium confidence.",
                         "ur": "فاسفورس/پوٹاش کا ٹیسٹ کا طریقہ SFRI (اولسن / NH4OAc) سے مختلف ہے: حدیں شاید لاگو نہ ہوں۔ اعتماد درمیانہ۔",
                         "pa": "فاسفورس/پوٹاش دے ٹیسٹ دا طریقہ SFRI (اولسن / NH4OAc) توں وکھرا اے: حداں شاید لاگو نہ ہون۔ بھروسہ درمیانہ۔",
                         "skr": "فاسفورس/پوٹاش دے ٹیسٹ دا طریقہ SFRI (اولسن / NH4OAc) کنوں وکھرا ہے: حداں شاید لاگو نہ تھیون۔ بھروسہ درمیانہ۔"},
    "w_method_unknown": {"en": "P/K extraction method not stated: SFRI (Olsen/NH4OAc) thresholds assumed, medium confidence.",
                         "ur": "فاسفورس/پوٹاش کے ٹیسٹ کا طریقہ نہیں لکھا: SFRI (اولسن/NH4OAc) کی حدیں مانی گئیں، اعتماد درمیانہ۔",
                         "pa": "فاسفورس/پوٹاش دے ٹیسٹ دا طریقہ نئیں لکھیا: SFRI (اولسن/NH4OAc) دیاں حداں منیاں گئیاں، بھروسہ درمیانہ۔",
                         "skr": "فاسفورس/پوٹاش دے ٹیسٹ دا طریقہ نئیں لکھیا: SFRI (اولسن/NH4OAc) دیاں حداں منیاں ڳئیاں، بھروسہ درمیانہ۔"},
    "w_water_bad": {"en": "Irrigation water is unsuitable and soil EC is known: salinity risk is high.",
                    "ur": "آبپاشی کا پانی ٹھیک نہیں اور زمین کا EC معلوم ہے: کلر کا خطرہ زیادہ ہے۔",
                    "pa": "پانی لان والا پانی ٹھیک نئیں تے زمین دا EC پتہ اے: کلر دا خطرہ ودھ اے۔",
                    "skr": "پاݨی لاوݨ والا پاݨی ٹھیک کائنی تے زمین دا EC پتہ ہے: کلر دا خطرہ ودھ ہے۔"},
    "w_rain_area": {"en": "Rainfall {rain} mm/year is the long-term average for your area (WorldClim), not your field.",
                    "ur": "سالانہ بارش {rain} ملی میٹر آپ کے علاقے کی لمبے عرصے کی اوسط ہے (WorldClim)، آپ کے کھیت کی نہیں۔",
                    "pa": "سالانہ بارش {rain} ملی میٹر تہاڈے علاقے دی لمے عرصے دی اوسط اے (WorldClim)، تہاڈے کھیت دی نئیں۔",
                    "skr": "سالانہ بارش {rain} ملی میٹر تہاڈے علاقے دی لمے عرصے دی اوسط ہے (WorldClim)، تہاڈے کھیت دی کائنی۔"},
    "w_typ_avg": {"en": "{label}: not in your report - estimated '{cls}' from the average of {n} soil tests in your district "
                        "({avg} {unit}; not your field; a test is better).",
                  "ur": "{label}: آپ کی رپورٹ میں نہیں - آپ کے ضلع کے {n} مٹی کے ٹیسٹوں کی اوسط ({avg} {unit}) سے '{cls}' مانا گیا "
                        "(یہ آپ کا کھیت نہیں؛ ٹیسٹ بہتر ہے)۔",
                  "pa": "{label}: تہاڈی رپورٹ وچ نئیں - تہاڈے ضلعے دے {n} مٹی دے ٹیسٹاں دی اوسط ({avg} {unit}) توں '{cls}' منیا گیا "
                        "(ایہ تہاڈا کھیت نئیں؛ ٹیسٹ چنگا اے)۔",
                  "skr": "{label}: تہاڈی رپورٹ وچ کائنی - تہاڈے ضلعے دے {n} مٹی دے ٹیسٹاں دی اوسط ({avg} {unit}) کنوں '{cls}' منیا ڳیا "
                         "(ایہ تہاڈا کھیت کائنی؛ ٹیسٹ چنگا ہے)۔"},
    "w_typ_share": {"en": "{label}: not in your report - estimated '{cls}' because {pct} % of {where} are low "
                          "(not your field; a test is better).",
                    "ur": "{label}: آپ کی رپورٹ میں نہیں - '{cls}' مانا گیا کیونکہ {where} میں سے {pct} فیصد میں یہ کم ہے "
                          "(یہ آپ کا کھیت نہیں؛ ٹیسٹ بہتر ہے)۔",
                    "pa": "{label}: تہاڈی رپورٹ وچ نئیں - '{cls}' منیا گیا کیونکہ {where} وچوں {pct} فیصد وچ ایہ گھٹ اے "
                          "(ایہ تہاڈا کھیت نئیں؛ ٹیسٹ چنگا اے)۔",
                    "skr": "{label}: تہاڈی رپورٹ وچ کائنی - '{cls}' منیا ڳیا کیوں جو {where} وچوں {pct} فیصد وچ ایہ گھٹ ہے "
                           "(ایہ تہاڈا کھیت کائنی؛ ٹیسٹ چنگا ہے)۔"},
    "w_class_unknown": {"en": "{label} class unknown: Medium assumed.",
                        "ur": "{label} کا درجہ معلوم نہیں: درمیانہ مانا گیا۔",
                        "pa": "{label} دا درجہ پتہ نئیں: درمیانہ منیا گیا۔",
                        "skr": "{label} دا درجہ پتہ کائنی: درمیانہ منیا ڳیا۔"},
    "w_alt_single": {"en": "Single-class (by P) alternative would be {alt}.",
                     "ur": "اگر صرف فاسفورس کے درجے سے دیکھیں تو خوراک {alt} ہوتی۔",
                     "pa": "جے صرف فاسفورس دے درجے توں ویکھیے تے خوراک {alt} ہوندی۔",
                     "skr": "جے صرف فاسفورس دے درجے کنوں ݙیکھوں تاں خوراک {alt} ہوندی۔"},
    "w_k6": {"en": "National guideline range (FAO 2004); provincial guide unavailable. Lower confidence.",
             "ur": "قومی رہنما حد (FAO 2004)؛ صوبے کی رہنمائی دستیاب نہیں۔ اعتماد کم۔",
             "pa": "قومی رہنما حد (FAO 2004)؛ صوبے دی رہنمائی نئیں ملی۔ بھروسہ گھٹ۔",
             "skr": "قومی رہنما حد (FAO 2004)؛ صوبے دی رہنمائی کائنی ملی۔ بھروسہ گھٹ۔"},
    "w_k6_none": {"en": "No guideline range found for {crop} in {prov}.",
                  "ur": "{prov} میں {crop} کے لیے کوئی رہنما حد نہیں ملی۔",
                  "pa": "{prov} وچ {crop} لئی کوئی رہنما حد نئیں لبھی۔",
                  "skr": "{prov} وچ {crop} کیتے کوئی رہنما حد نئیں لبھی۔"},

    # ── result labels (FR2.3) ──
    "st_Low": {"en": "Low", "ur": "کم", "pa": "گھٹ", "skr": "گھٹ"},
    "st_Medium": {"en": "Medium", "ur": "درمیانہ", "pa": "درمیانہ", "skr": "درمیانہ"},
    "st_Optimal": {"en": "Optimal", "ur": "بہترین", "pa": "ودھیا", "skr": "ودھیا"},
    "st_High": {"en": "High", "ur": "زیادہ", "pa": "ودھ", "skr": "ودھ"},
    "res_om_pct": {"en": "Organic matter", "ur": "نامیاتی مادہ", "pa": "نامیاتی مادہ", "skr": "نامیاتی مادہ"},
    "res_p_mgkg": {"en": "Phosphorus", "ur": "فاسفورس", "pa": "فاسفورس", "skr": "فاسفورس"},
    "res_k_mgkg": {"en": "Potassium", "ur": "پوٹاش", "pa": "پوٹاش", "skr": "پوٹاش"},
    "res_zn_mgkg": {"en": "Zinc", "ur": "زنک", "pa": "زنک", "skr": "زنک"},
    "res_fe_mgkg": {"en": "Iron", "ur": "آئرن (لوہا)", "pa": "آئرن (لوہا)", "skr": "آئرن (لوہا)"},
    "res_mn_mgkg": {"en": "Manganese", "ur": "مینگنیز", "pa": "مینگنیز", "skr": "مینگنیز"},
    "res_cu_mgkg": {"en": "Copper", "ur": "کاپر (تانبا)", "pa": "کاپر (تانبا)", "skr": "کاپر (ترامہ)"},
    "res_b_mgkg": {"en": "Boron", "ur": "بوران", "pa": "بوران", "skr": "بوران"},
    "res_ph": {"en": "pH", "ur": "پی ایچ (کھارا پن)", "pa": "پی ایچ (کھارا پن)", "skr": "پی ایچ (کھارا پن)"},
    "res_ece": {"en": "Salinity (EC)", "ur": "کلر (EC)", "pa": "کلر (EC)", "skr": "کلر (EC)"},
    "res_ec": {"en": "Salinity (EC)", "ur": "کلر (EC)", "pa": "کلر (EC)", "skr": "کلر (EC)"},
    "res_texture": {"en": "Soil type", "ur": "زمین کی قسم", "pa": "زمین دی قسم", "skr": "زمین دی قسم"},
    "res_salt_class": {"en": "Salt problem", "ur": "کلر کا مسئلہ", "pa": "کلر دا مسئلہ", "skr": "کلر دا مسئلہ"},
    "res_ec_iw": {"en": "Water salinity (EC)", "ur": "پانی میں نمک (EC)", "pa": "پانی وچ لُون (EC)", "skr": "پاݨی وچ لُوݨ (EC)"},
    "res_sar_iw": {"en": "Water SAR", "ur": "پانی کا SAR", "pa": "پانی دا SAR", "skr": "پاݨی دا SAR"},
    "res_rsc": {"en": "Water RSC", "ur": "پانی کا RSC", "pa": "پانی دا RSC", "skr": "پاݨی دا RSC"},
    "note_implausible": {"en": "implausible value - please check the report", "ur": "ناممکن قیمت - رپورٹ دوبارہ دیکھیں",
                         "pa": "ناممکن قیمت - رپورٹ فیر ویکھو", "skr": "ناممکن قیمت - رپورٹ ولا ݙیکھو"},
    "note_ph_below": {"en": "below the SFRI table range; uncommon in Punjab", "ur": "عام حد سے بھی کم؛ پنجاب میں ایسا کم ہی ہوتا ہے",
                      "pa": "عام حد توں وی گھٹ؛ پنجاب وچ ایہو جیہا گھٹ ای ہوندا اے", "skr": "عام حد کنوں وی گھٹ؛ پنجاب وچ ایہو جیہا گھٹ ای تھیندا ہے"},

    # ── what the farmer still has to give (needs_input) ──
    "ni_crop": {"en": "Select your crop to get the fertiliser plan.", "ur": "کھاد کا پلان دیکھنے کے لیے اپنی فصل چنیں۔",
                "pa": "کھاد دا پلان ویکھن لئی اپنی فصل چنو۔", "skr": "کھاد دا پلان ݙیکھݨ کیتے اپݨی فصل چݨو۔"},
    "ni_variety_rice": {"en": "Tell us the rice type: basmati or coarse.", "ur": "چاول کی قسم بتائیں: باسمتی یا موٹا۔",
                        "pa": "چولاں دی قسم دسو: باسمتی یا موٹا۔", "skr": "چانولاں دی قسم ݙسو: باسمتی یا موٹا۔"},
    "ni_district_cotton": {"en": "Tell us your district (cotton dose depends on the zone).",
                           "ur": "اپنا ضلع بتائیں (کپاس کی خوراک علاقے پر منحصر ہے)۔",
                           "pa": "اپنا ضلع دسو (کپاس دی خوراک علاقے تے منحصر اے)۔",
                           "skr": "اپݨا ضلع ݙسو (کپاس دی خوراک علاقے تے منحصر ہے)۔"},
    "ni_maize_opv": {"en": "Only hybrid maize doses are available.", "ur": "صرف ہائبرڈ مکئی (کمپنی کا بیج جو ہر سال نیا لیا جاتا ہے) کی خوراک دستیاب ہے۔",
                     "pa": "صرف ہائبرڈ مکئی (کمپنی دا بیج جیہڑا ہر سال نواں لئی دا اے) دی خوراک ملدی اے۔", "skr": "صرف ہائبرڈ مکئی (کمپنی دا ٻیج جیہڑا ہر سال نواں گھندے ہن) دی خوراک ملدی ہے۔"},
    "ni_variety_sugarcane": {"en": "Tell us the sugarcane type: spring crop or ratoon.",
                             "ur": "گنے کی قسم بتائیں: بہاریہ کاشت یا مونڈھی۔", "pa": "کماد دی قسم دسو: بہاری بجائی یا مونڈھی۔",
                             "skr": "کمند دی قسم ݙسو: بہاری بجائی یا مونڈھی۔"},
    "ni_rainfall": {"en": "Tell us your yearly rainfall (barani wheat dose depends on it).",
                    "ur": "سالانہ بارش بتائیں (بارانی گندم کی خوراک اس پر منحصر ہے)۔",
                    "pa": "سالانہ بارش دسو (بارانی کنک دی خوراک ایہدے تے منحصر اے)۔",
                    "skr": "سالانہ بارش ݙسو (بارانی کݨک دی خوراک ایں تے منحصر ہے)۔"},
    "ni_confirm": {"en": "Check this value on your report: {field}.", "ur": "اپنی رپورٹ پر یہ قیمت دوبارہ دیکھیں: {field}۔",
                   "pa": "اپنی رپورٹ تے ایہ قیمت فیر ویکھو: {field}۔", "skr": "اپݨی رپورٹ تے ایہ قیمت ولا ݙیکھو: {field}۔"},
    "ni_crop_details": {"en": "More crop details are needed.", "ur": "فصل کی مزید تفصیل درکار ہے۔",
                        "pa": "فصل دی ہور تفصیل چاہیدی اے۔", "skr": "فصل دی ٻئی تفصیل چاہیدی ہے۔"},

    # ── area estimate (FR2.8) ──
    "area_disclaimer": {"en": "Area estimate for your location - not a test of your field. Only a lab soil test tells you your field.",
                        "ur": "یہ آپ کے علاقے کا اندازہ ہے - آپ کے کھیت کا ٹیسٹ نہیں۔ آپ کے کھیت کا حال صرف لیبارٹری کا مٹی ٹیسٹ بتاتا ہے۔",
                        "pa": "ایہ تہاڈے علاقے دا اندازہ اے - تہاڈے کھیت دا ٹیسٹ نئیں۔ تہاڈے کھیت دا حال صرف لیب دا مٹی ٹیسٹ دسدا اے۔",
                        "skr": "ایہ تہاڈے علاقے دا اندازہ ہے - تہاڈے کھیت دا ٹیسٹ کائنی۔ تہاڈے کھیت دا حال صرف لیب دا مٹی ٹیسٹ ݙسیندا ہے۔"},
    "area_outside": {"en": "No area estimate is available for this location yet (Punjab only). Get a lab soil test.",
                     "ur": "اس جگہ کے لیے ابھی علاقائی اندازہ دستیاب نہیں (صرف پنجاب)۔ لیبارٹری سے مٹی کا ٹیسٹ کروائیں۔",
                     "pa": "ایس تھاں لئی اجے علاقے دا اندازہ نئیں (صرف پنجاب)۔ لیب توں مٹی دا ٹیسٹ کراؤ۔",
                     "skr": "ایں جاہ کیتے ہݨ علاقے دا اندازہ کائنی (صرف پنجاب)۔ لیب کنوں مٹی دا ٹیسٹ کراؤ۔"},
    "soil_light": {"en": "Sandy loam (light soil)", "ur": "ریتلی میرا (ہلکی زمین)", "pa": "ریتلی میرا (ہولی زمین)",
                   "skr": "ریتلی میرا (ہولی زمین)"},
    "soil_medium": {"en": "Loam (medium soil)", "ur": "میرا (درمیانی زمین)", "pa": "میرا (درمیانی زمین)",
                    "skr": "میرا (درمیانی زمین)"},
    "soil_heavy": {"en": "Clay loam (heavy soil)", "ur": "بھاری میرا (بھاری زمین)", "pa": "بھاری میرا (بھاری زمین)",
                   "skr": "بھاری میرا (بھاری زمین)"},
    "soil_light/medium": {"en": "Sandy loam to loam", "ur": "ریتلی میرا سے میرا", "pa": "ریتلی میرا توں میرا",
                          "skr": "ریتلی میرا کنوں میرا"},
    "area_ph_punjab": {"en": "In Punjab soil surveys, {lo}-{hi} % of fields are pH 7.5-8.5 (alkaline).",
                       "ur": "پنجاب کے مٹی کے سروے میں {lo} سے {hi} فیصد کھیتوں کا پی ایچ 7.5 سے 8.5 (کھارا پن) ہے۔",
                       "pa": "پنجاب دے مٹی دے سروے وچ {lo} توں {hi} فیصد کھیتاں دا پی ایچ 7.5 توں 8.5 (کھارا پن) اے۔",
                       "skr": "پنجاب دے مٹی دے سروے وچ {lo} کنوں {hi} فیصد کھیتاں دا پی ایچ 7.5 کنوں 8.5 (کھارا پن) ہے۔"},
    "area_sodic_unknown": {"en": "Sodic (kallar) patches occur in Punjab; no survey for this district - a lab test with pH and SAR/ESP tells you.",
                           "ur": "پنجاب میں کلر والے ٹکڑے ملتے ہیں؛ اس ضلع کا سروے نہیں - پی ایچ اور SAR/ESP والا لیبارٹری ٹیسٹ بتائے گا۔",
                           "pa": "پنجاب وچ کلر والے ٹوٹے ملدے نیں؛ ایس ضلعے دا سروے نئیں - پی ایچ تے SAR/ESP والا لیب ٹیسٹ دسے گا۔",
                           "skr": "پنجاب وچ کلر والے ٹکڑے ملدے ہن؛ ایں ضلعے دا سروے کائنی - پی ایچ تے SAR/ESP والا لیب ٹیسٹ ݙسیسی۔"},
    "area_micro": {"en": "Zinc and boron are often low in Punjab soils; ask the lab to test them.",
                   "ur": "پنجاب کی زمینوں میں زنک اور بوران اکثر کم ہوتے ہیں؛ لیبارٹری سے ان کا ٹیسٹ کروائیں۔",
                   "pa": "پنجاب دیاں زمیناں وچ زنک تے بوران اکثر گھٹ ہوندے نیں؛ لیب توں ایہناں دا ٹیسٹ کراؤ۔",
                   "skr": "پنجاب دیاں زمیناں وچ زنک تے بوران اکثر گھٹ ہوندے ہن؛ لیب کنوں اینہاں دا ٹیسٹ کراؤ۔"},
    "area_islamabad": {"en": "Islamabad has no soil survey of its own; the figures for Rawalpindi district are shown.",
                       "ur": "اسلام آباد کا اپنا مٹی کا سروے نہیں ہے؛ ضلع راولپنڈی کے اعداد دکھائے گئے ہیں۔",
                       "pa": "اسلام آباد دا اپنا مٹی دا سروے نہیں؛ ضلع راولپنڈی دے انکڑے وکھائے گئے نیں۔",
                       "skr": "اسلام آباد دا اپنا مٹی دا سروے کائنی؛ ضلع راولپنڈی دے انکڑے ݙکھائے ڳئے ہن۔"},
    "area_parent": {"en": "Facts for {parent} are shown (your district was part of it before 2022).",
                    "ur": "{parent} کے اعداد دکھائے گئے ہیں (2022 سے پہلے آپ کا ضلع اسی کا حصہ تھا)۔",
                    "pa": "{parent} دے انکڑے وکھائے گئے نیں (2022 توں پہلاں تہاڈا ضلع ایسے دا حصہ سی)۔",
                    "skr": "{parent} دے انکڑے ݙکھائے ڳئے ہن (2022 کنوں پہلے تہاڈا ضلع ایندا حصہ ہا)۔"},
    "ec_normal": {"en": "normal", "ur": "معمول کے مطابق", "pa": "ٹھیک", "skr": "ٹھیک"},
    "ec_slightly saline": {"en": "slightly saline", "ur": "تھوڑا کلر", "pa": "تھوڑا کلر", "skr": "تھوڑا کلر"},
    "ec_saline": {"en": "saline", "ur": "کلر والی (نمک زیادہ)", "pa": "کلر والی (لُون ودھ)", "skr": "کلر والی (لُوݨ ودھ)"},
    # report fields the parser can read (soil_parse.py) that had no label yet (2026-12-04)
    "res_oc_pct": {"en": "Organic carbon", "ur": "نامیاتی کاربن", "pa": "نامیاتی کاربن", "skr": "نامیاتی کاربن"},
    "res_n_total_pct": {"en": "Total nitrogen", "ur": "کل نائٹروجن", "pa": "کل نائٹروجن", "skr": "کل نائٹروجن"},
    "res_sat_pct": {"en": "Saturation %", "ur": "سیچوریشن فیصد", "pa": "سیچوریشن فیصد", "skr": "سیچوریشن فیصد"},
    "res_sar": {"en": "Soil SAR", "ur": "مٹی کا SAR", "pa": "مٹی دا SAR", "skr": "مٹی دا SAR"},
    "res_esp": {"en": "ESP (sodium %)", "ur": "ESP (سوڈیم فیصد)", "pa": "ESP (سوڈیم فیصد)", "skr": "ESP (سوڈیم فیصد)"},
    "res_cec": {"en": "CEC", "ur": "CEC", "pa": "CEC", "skr": "CEC"},
    "res_gypsum_req_t_acre": {"en": "Gypsum requirement", "ur": "جپسم کی ضرورت", "pa": "جپسم دی لوڑ", "skr": "جپسم دی لوڑ"},
    # report-parse warnings (POST /soil/report/parse)
    "pw_two_values": {
        "en": "{name}: the report shows more than one value. The first one, {val}, was used; please check it.",
        "ur": "{name}: رپورٹ میں 1 سے زیادہ قیمتیں ہیں۔ پہلی قیمت {val} لی گئی ہے؛ براہ کرم اسے دیکھ لیں۔",
        "pa": "{name}: رپورٹ وچ اک توں ودھ قیمتاں نیں۔ پہلی قیمت {val} لئی گئی اے؛ مہربانی کر کے ایہنوں ویکھ لوو۔",
        "skr": "{name}: رپورٹ وچ 1 کنوں ودھ قیمتاں ہن۔ پہلی قیمت {val} گھدی ڳئی اے؛ مہربانی کر تے ایکوں ݙیکھ گھنو۔"},
    "pw_two_depths": {
        "en": "The report has values for two depths. The top layer (0-15 cm) was used; please check the numbers.",
        "ur": "رپورٹ میں 2 گہرائیوں کی قیمتیں ہیں۔ اوپر والی تہہ (0-15 سینٹی میٹر) کی قیمتیں لی گئی ہیں؛ براہ کرم نمبر دیکھ لیں۔",
        "pa": "رپورٹ وچ 2 گہرائیاں دیاں قیمتاں نیں۔ اتلی تہہ (0-15 سینٹی میٹر) دیاں قیمتاں لئیاں گئیاں نیں؛ مہربانی کر کے نمبر ویکھ لوو۔",
        "skr": "رپورٹ وچ 2 گہرائیاں دیاں قیمتاں ہن۔ اُتلی تہہ (0-15 سینٹی میٹر) دیاں قیمتاں گھدیاں ڳیاں ہن؛ مہربانی کر تے نمبر ݙیکھ گھنو۔"},
    "pw_not_soil": {
        "en": "This does not look like a soil test report. Take a clear, straight photo of the whole report, or type the values.",
        "ur": "یہ مٹی کے ٹیسٹ کی رپورٹ نہیں لگتی۔ پوری رپورٹ کی صاف اور سیدھی تصویر لیں، یا قیمتیں خود لکھیں۔",
        "pa": "ایہہ مٹی دے ٹیسٹ دی رپورٹ نہیں لگدی۔ پوری رپورٹ دی صاف تے سدھی فوٹو لوو، یا قیمتاں آپ لکھو۔",
        "skr": "ایہ مٹی دے ٹیسٹ دی رپورٹ کائنی لڳدی۔ پوری رپورٹ دی صاف تے سدھی فوٹو گھنو، یا قیمتاں آپ لکھو۔"},
}

# needs_input strings the engine emits -> message keys (the engine keeps its codes; the app shows the text)
NEEDS = {"crop": "ni_crop", "variety(basmati|coarse)": "ni_variety_rice", "district (Markazi/Sanvi zone)": "ni_district_cotton",
         "variety=hybrid (OPV rows not implemented)": "ni_maize_opv", "variety(spring|ratoon)": "ni_variety_sugarcane",
         "rainfall_mm (barani wheat dose depends on rainfall)": "ni_rainfall", "crop details": "ni_crop_details"}


def t(key: str, lang: str = "en", **kw: Any) -> str:
    """Render one message; nested {"k": key, ...} params and lists are rendered in the same language."""
    lang = norm(lang)
    tmpl = T[key].get(lang) or T[key]["en"]
    return tmpl.format(**{n: _val(v, lang, n) for n, v in kw.items()})


# Names written in Urdu script for ur / pa / skr (English keeps the Latin spelling).
NAMES = {
    "DAP": "ڈی اے پی", "Urea": "یوریا", "SOP": "ایس او پی", "Zn": "زنک", "B": "بوران",
    "Attock": "اٹک", "Bahawalnagar": "بہاولنگر", "Bahawalpur": "بہاولپور", "Bhakkar": "بھکر", "Chakwal": "چکوال",
    "Chiniot": "چنیوٹ", "Dera Ghazi Khan": "ڈیرہ غازی خان", "Faisalabad": "فیصل آباد", "Gujranwala": "گوجرانوالہ",
    "Gujrat": "گجرات", "Hafizabad": "حافظ آباد", "Jhang": "جھنگ", "Jhelum": "جہلم", "Kasur": "قصور",
    "Khanewal": "خانیوال", "Khushab": "خوشاب", "Kot Addu": "کوٹ ادو", "Lahore": "لاہور", "Layyah": "لیہ",
    "Lodhran": "لودھراں", "Mandi Bahauddin": "منڈی بہاؤالدین", "Mianwali": "میانوالی", "Multan": "ملتان",
    "Murree": "مری", "Muzaffargarh": "مظفر گڑھ", "Nankana Sahib": "ننکانہ صاحب", "Narowal": "نارووال", "Okara": "اوکاڑہ",
    "Pakpattan": "پاکپتن", "Rahim Yar Khan": "رحیم یار خان", "Rajanpur": "راجن پور", "Rawalpindi": "راولپنڈی",
    "Sahiwal": "ساہیوال", "Sargodha": "سرگودھا", "Sheikhupura": "شیخوپورہ", "Sialkot": "سیالکوٹ", "Talagang": "تلہ گنگ",
    "Taunsa": "تونسہ", "Toba Tek Singh": "ٹوبہ ٹیک سنگھ", "Vehari": "وہاڑی", "Wazirabad": "وزیرآباد"}
NAME_PARAMS = {"name", "el", "els_and", "district", "districts", "parent"}


def _val(v: Any, lang: str, name: str) -> Any:
    if isinstance(v, dict) and "k" in v:
        p = {n: x for n, x in v.items() if n != "k"}
        return t(v["k"], lang, **p)
    if isinstance(v, list):
        parts = [str(_val(x, lang, name)) for x in v]
        return f" {t('and', lang)} ".join(parts) if name.endswith("_and") else ("، " if lang != "en" else ", " if name == "bags" else "; ").join(parts)
    if lang != "en" and name in NAME_PARAMS and isinstance(v, str):
        return "، ".join(NAMES.get(x.strip(), x.strip()) for x in v.split(","))
    return v


def msg(key: str, **params: Any) -> dict:
    """{"key", "params"} plus the English text - what the engine stores."""
    return {"key": key, "params": params, "en": t(key, "en", **params)}


def localize(out, lang: str):
    """Copy of an engine Output with farmer-language text: advice[].text, warnings_text, needs_input_text, result labels."""
    lang = norm(lang)
    o = out.model_copy(deep=True)
    o.lang = lang
    for a in o.advice:
        a.text = t(a.msg["key"], lang, **a.msg["params"]) if a.msg else a.text_en
    o.warnings_text = [t(m["key"], lang, **m["params"]) for m in o.warning_msgs]
    o.needs_input_text = [t("ni_confirm", lang, field=t(f"res_{n[8:]}", lang) if f"res_{n[8:]}" in T else n[8:])
                          if n.startswith("confirm ") else t(NEEDS.get(n, "ni_crop_details"), lang) for n in o.needs_input]
    for r in o.results:
        r.label = t(f"res_{r.name}", lang) if f"res_{r.name}" in T else r.name
        r.status_text = t(f"st_{r.status}", lang) if r.status else None
        if r.method_notes in NOTE_KEYS:
            r.method_notes = t(NOTE_KEYS[r.method_notes], lang)
    return o


NOTE_KEYS = {T["note_implausible"]["en"]: "note_implausible", T["note_ph_below"]["en"]: "note_ph_below"}


def localize_area(area: dict, lang: str) -> dict:
    """Farmer-language text for a soil_area.lookup() result (numbers and sources unchanged)."""
    lang = norm(lang)
    a = dict(area)
    a["lang"] = lang
    if not a.get("available"):
        a["message"] = t("area_outside", lang)
        return a
    a["disclaimer"] = t("area_disclaimer", lang)
    if a.get("soil_type"):
        a["soil_type"] = {**a["soil_type"], "text": t(f"soil_{a['soil_type']['class']}", lang)}
    ph = a.get("ph") or {}
    if ph.get("basis") == "punjab_wide":
        a["ph"] = {**ph, "text": t("area_ph_punjab", lang, **ph["text_params"])}
    if (a.get("sodic_risk") or {}).get("level") == "unknown":
        a["sodic_risk"] = {**a["sodic_risk"], "text": t("area_sodic_unknown", lang)}
    if a.get("micronutrients"):
        a["micronutrients"] = {**a["micronutrients"], "text": t("area_micro", lang)}
    if a.get("salinity_average"):
        a["salinity_average"] = {**a["salinity_average"], "class_text": t(f"ec_{a['salinity_average']['ffc_class']}", lang)}
    if a.get("region_note") == "islamabad":
        a["region_text"] = t("area_islamabad", lang)
    if a.get("facts_from_parent_district"):
        a["parent_text"] = t("area_parent", lang, parent=a["facts_from_parent_district"])
    return a


assert all(set(v) == set(LANGS) for v in T.values()), [k for k, v in T.items() if set(v) != set(LANGS)]
