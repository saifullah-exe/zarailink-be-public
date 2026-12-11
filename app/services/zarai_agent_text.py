# Module 12 FR12.2 / FE-4: ZaraiAgent texts outside the chat, in the reader's `users.preferred_language`.
# Farmer-facing texts (alerts, expiry summary, mandate confirmation, audit log, second-contact notice) come in
# Urdu, English, Punjabi (Shahmukhi) and Saraiki; buyer-facing notices in Urdu or English (SDS FR12.2), so a
# buyer with pa/skr gets Urdu. Chat messages stay bilingual Urdu + English: both sides read the same chat.
# Reviewed by Saif (native ur/pa/skr) 2026-12-04; style rules in the header of soil_text.py.
from datetime import datetime, timedelta, timezone
from typing import Optional

LANGS = ("ur", "en", "pa", "skr")
PKT = timedelta(hours=5)
ALIASES = {"urdu": "ur", "english": "en", "punjabi": "pa", "pnb": "pa", "saraiki": "skr", "seraiki": "skr",
           "siraiki": "skr"}

T = {
    # ── farmer: escalation alert (FR12.4) ──
    "esc_title": {"en": "ZaraiAgent needs your decision", "ur": "زرعی ایجنٹ کو آپ کا فیصلہ چاہیے",
                  "pa": "زرعی ایجنٹ نوں تہاڈا فیصلہ چاہیدا اے", "skr": "زرعی ایجنٹ کوں تہاڈا فیصلہ چاہیدا ہے"},
    "esc_body": {
        "en": "Offer Rs. {p}/maund for {q} maund: {why}. Open the chat to accept, reject or counter.",
        "ur": "آفر {p} روپے فی من، {q} من: {why}۔ قبول، رد یا جوابی آفر کے لیے چیٹ کھولیں۔",
        "pa": "بولی {p} روپے فی من، {q} من: {why}۔ منن، رد کرن یا جوابی بولی لئی چیٹ کھولو۔",
        "skr": "بولی {p} روپے فی من، {q} من: {why}۔ منݨ، رد کرݨ یا جوابی بولی کیتے چیٹ کھولو۔"},
    "why_low_trust": {"en": "the buyer's reliability score is below your minimum",
                      "ur": "خریدار کا اعتماد اسکور آپ کی کم از کم حد سے کم ہے",
                      "pa": "خریدار دا بھروسہ اسکور تہاڈی گھٹ توں گھٹ حد توں تھلے اے",
                      "skr": "خریدار دا بھروسہ اسکور تہاڈی گھٹ توں گھٹ حد کنوں تلے ہے"},
    "why_auto_accept_off": {"en": "auto-accept is off for this listing",
                            "ur": "اس فصل کے لیے آٹومیٹک منظوری بند ہے",
                            "pa": "ایس فصل لئی آٹومیٹک منظوری بند اے",
                            "skr": "ایں فصل کیتے آٹومیٹک منظوری بند ہے"},
    "why_max_rounds": {"en": "the buyer and the agent could not agree after several rounds",
                       "ur": "کئی مرحلوں کے بعد بھی خریدار اور ایجنٹ متفق نہیں ہو سکے",
                       "pa": "کئی واری گل بات توں بعد وی خریدار تے ایجنٹ راضی نئیں ہوئے",
                       "skr": "کئی واری گالھ مہاڑ دے بعد وی خریدار تے ایجنٹ راضی نئیں تھئے"},
    "why_default": {"en": "this offer reached your alert price (the agent has sent a counter offer)",
                    "ur": "یہ آفر آپ کی الرٹ قیمت تک پہنچ گئی ہے (ایجنٹ نے جوابی آفر بھیج دی ہے)",
                    "pa": "ایہ بولی تہاڈی الرٹ قیمت تک اپڑ گئی اے (ایجنٹ نے جوابی بولی بھیج دتی اے)",
                    "skr": "ایہ بولی تہاڈی الرٹ قیمت تئیں پُج گئی ہے (ایجنٹ جوابی بولی بھیج ݙتی ہے)"},
    # ── farmer: deadline close, no deal yet (FR12.4, daily cron) ──
    "near_title": {"en": "ZaraiAgent: deadline close", "ur": "زرعی ایجنٹ: آخری تاریخ قریب ہے",
                   "pa": "زرعی ایجنٹ: آخری تریخ نیڑے اے", "skr": "زرعی ایجنٹ: آخری تاریخ نیڑے ہے"},
    "near_body": {"en": "Your deadline to sell {crop} is close and there is no deal yet. Best buyer offer: {best}.",
                  "ur": "آپ کی {crop} بیچنے کی آخری تاریخ قریب ہے اور ابھی سودا نہیں ہوا۔ سب سے اچھی آفر: {best}۔",
                  "pa": "تہاڈی {crop} ویچن دی آخری تریخ نیڑے اے تے اجے سودا نئیں ہویا۔ سب توں چنگی بولی: {best}۔",
                  "skr": "تہاڈی {crop} ویچݨ دی آخری تاریخ نیڑے ہے تے ہݨ تئیں سودا نئیں تھیا۔ سب کنوں چنگی بولی: {best}۔"},
    # ── farmer: deadline passed (SDS event table) ──
    "exp_title": {"en": "ZaraiAgent deadline passed", "ur": "زرعی ایجنٹ: آخری تاریخ گزر گئی",
                  "pa": "زرعی ایجنٹ: آخری تریخ لنگھ گئی", "skr": "زرعی ایجنٹ: آخری تاریخ لنگھ گئی"},
    "exp_body": {"en": "No deal before your deadline for {crop}. {n} open chat(s) closed. Best buyer offer: {best}. You can relist with a new mandate.",
                 "ur": "{crop} کا سودا آخری تاریخ سے پہلے نہیں ہوا۔ {n} کھلی چیٹ بند کر دی گئیں۔ سب سے اچھی آفر: {best}۔ آپ نئے اختیار نامے کے ساتھ دوبارہ لگا سکتے ہیں۔",
                 "pa": "{crop} دا سودا آخری تریخ توں پہلاں نئیں ہویا۔ {n} کھلیاں چیٹاں بند کر دتیاں۔ سب توں چنگی بولی: {best}۔ تسیں نویں اختیار نامے نال دوبارہ لا سکدے او۔",
                 "skr": "{crop} دا سودا آخری تاریخ کنوں پہلے نئیں تھیا۔ {n} کھلیاں چیٹاں بند کر ݙتیاں۔ سب کنوں چنگی بولی: {best}۔ تساں نویں اختیار نامے نال ولا لا سگدے ہو۔"},
    "best_none": {"en": "none", "ur": "کوئی نہیں", "pa": "کوئی نئیں", "skr": "کوئی نئیں"},
    "per_maund": {"en": "Rs. {p}/maund", "ur": "{p} روپے فی من", "pa": "{p} روپے فی من", "skr": "{p} روپے فی من"},
    # ── second contact: unanswered alert forwarded (FR12.4) ──
    "fwd_title": {"en": "{farmer} needs help with a crop sale", "ur": "{farmer} کو فصل کے سودے میں مدد چاہیے",
                  "pa": "{farmer} نوں فصل دے سودے وچ مدد چاہیدی اے", "skr": "{farmer} کوں فصل دے سودے وچ مدد چاہیدی ہے"},
    "fwd_body": {"en": "ZaraiAgent asked {farmer} to decide on an offer for their {crop} and has had no answer. Please call them: {phone}.",
                 "ur": "زرعی ایجنٹ نے {farmer} سے ان کی {crop} کی ایک آفر پر فیصلہ مانگا ہے مگر جواب نہیں آیا۔ براہ کرم انہیں فون کریں: {phone}۔",
                 "pa": "زرعی ایجنٹ نے {farmer} کولوں اوہناں دی {crop} دی اک بولی تے فیصلہ منگیا اے پر جواب نئیں آیا۔ مہربانی کر کے اوہناں نوں فون کرو: {phone}۔",
                 "skr": "زرعی ایجنٹ {farmer} کنوں انہاں دی {crop} دی ہک بولی تے فیصلہ منگیا ہے پر جواب نئیں آیا۔ مہربانی کر تے انہاں کوں فون کرو: {phone}۔"},
    # ── farmer: mandate confirmation, read aloud by the app (FR12.3) ──
    "mandate": {"en": "ZaraiAgent will sell your {crop}. It aims for Rs. {pref} per maund and never goes below Rs. {res}. Deadline: {date}. Split orders: {split}. Minimum buyer score: {score}. Alert price: {alert}. Auto-accept: {auto}. Second contact: {contact}.",
                "ur": "زرعی ایجنٹ آپ کی {crop} بیچے گا۔ ہدف {pref} روپے فی من ہے اور یہ {res} روپے سے کم کبھی نہیں جائے گا۔ آخری تاریخ: {date}۔ حصوں میں فروخت: {split}۔ خریدار کا کم از کم اسکور: {score}۔ الرٹ قیمت: {alert}۔ آٹومیٹک منظوری: {auto}۔ دوسرا رابطہ: {contact}۔",
                "pa": "زرعی ایجنٹ تہاڈی {crop} ویچے گا۔ ٹیچا {pref} روپے فی من اے تے ایہ {res} روپے توں تھلے کدی نئیں جاوے گا۔ آخری تریخ: {date}۔ حصیاں وچ ویچنا: {split}۔ خریدار دا گھٹ توں گھٹ اسکور: {score}۔ الرٹ قیمت: {alert}۔ آٹومیٹک منظوری: {auto}۔ دوجا رابطہ: {contact}۔",
                "skr": "زرعی ایجنٹ تہاڈی {crop} ویچیسی۔ ٹیچا {pref} روپے فی من ہے تے ایہ {res} روپے کنوں تلے کݙاہیں نئیں ویسی۔ آخری تاریخ: {date}۔ حصیاں وچ ویچݨ: {split}۔ خریدار دا گھٹ توں گھٹ اسکور: {score}۔ الرٹ قیمت: {alert}۔ آٹومیٹک منظوری: {auto}۔ ݙوجھا رابطہ: {contact}۔"},
    "yes": {"en": "yes", "ur": "ہاں", "pa": "ہاں", "skr": "ہا"},
    "no": {"en": "no", "ur": "نہیں", "pa": "نئیں", "skr": "نئیں"},
    # ── farmer: audit log lines (FR12.9) ──
    "you": {"en": "You", "ur": "آپ", "pa": "تسیں", "skr": "تساں"},
    "agent": {"en": "ZaraiAgent", "ur": "زرعی ایجنٹ", "pa": "زرعی ایجنٹ", "skr": "زرعی ایجنٹ"},
    "buyer": {"en": "Buyer", "ur": "خریدار", "pa": "خریدار", "skr": "خریدار"},
    "log_offer": {"en": "{who} offered Rs. {p}/maund for {q} maund", "ur": "{who} نے {q} من کے لیے {p} روپے فی من کی آفر کی",
                  "pa": "{who} نے {q} من لئی {p} روپے فی من دی بولی لائی", "skr": "{who} {q} من کیتے {p} روپے فی من دی بولی لائی"},
    "log_offer_accepted": {"en": "{who} accepted Rs. {p}/maund for {q} maund", "ur": "{who} نے {q} من کے لیے {p} روپے فی من منظور کیا",
                           "pa": "{who} نے {q} من لئی {p} روپے فی من من لیا", "skr": "{who} {q} من کیتے {p} روپے فی من منظور کیتا"},
    "log_offer_rejected": {"en": "{who} declined Rs. {p}/maund for {q} maund", "ur": "{who} نے {q} من کے لیے {p} روپے فی من رد کر دیا",
                           "pa": "{who} نے {q} من لئی {p} روپے فی من رد کر دتا", "skr": "{who} {q} من کیتے {p} روپے فی من رد کر ݙتا"},
    "log_deal_confirmed": {"en": "Deal confirmed: Rs. {p}/maund for {q} maund", "ur": "سودا طے: {q} من، {p} روپے فی من",
                           "pa": "سودا پکا: {q} من، {p} روپے فی من", "skr": "سودا پکا: {q} من، {p} روپے فی من"},
    # ── buyer notices (Urdu or English) ──
    "b_rejected_title": {"en": "Your offer was declined", "ur": "آپ کی آفر رد ہو گئی"},
    "b_rejected_body": {"en": "ZaraiAgent: the price is too low. You can send a new offer.",
                        "ur": "زرعی ایجنٹ: قیمت بہت کم ہے۔ آپ نئی آفر بھیج سکتے ہیں۔"},
    "b_counter_title": {"en": "Counter offer", "ur": "جوابی آفر"},
    "b_counter_body": {"en": "ZaraiAgent: Rs. {p}/maund for {q} maund", "ur": "زرعی ایجنٹ: {q} من، {p} روپے فی من"},
    "b_lost_title": {"en": "Quantity no longer available", "ur": "یہ مقدار اب دستیاب نہیں"},
    "b_lost_body": {"en": "ZaraiAgent: another buyer was faster. You can make a new offer for what is left.",
                    "ur": "زرعی ایجنٹ: ایک اور خریدار پہلے سودا کر گیا۔ باقی بچی ہوئی فصل کے لیے نئی آفر بھیج سکتے ہیں۔"},
    "b_sold_title": {"en": "Sold out", "ur": "فصل بک گئی"},
    "b_sold_body": {"en": "ZaraiAgent: this crop has been sold to another buyer.",
                    "ur": "زرعی ایجنٹ: یہ فصل کسی اور خریدار کو بیچ دی گئی ہے۔"},
    "b_less_title": {"en": "Less quantity left", "ur": "کم مقدار باقی ہے"},
    "b_less_body": {"en": "ZaraiAgent: {left} maund left. Send a new offer.",
                    "ur": "زرعی ایجنٹ: {left} من باقی ہے۔ نئی آفر بھیجیں۔"},
    "b_expired_title": {"en": "Negotiation closed", "ur": "بات چیت بند"},
    "b_expired_body": {"en": "ZaraiAgent: the farmer's deadline has passed.",
                       "ur": "زرعی ایجنٹ: کسان کی آخری تاریخ گزر گئی ہے۔"},
}


def norm(v: Optional[str]) -> str:
    """'ur' | 'en' | 'pa' | 'skr'; names like 'Saraiki' are accepted, anything unknown -> 'ur'."""
    v = (v or "ur").strip().lower()
    v = ALIASES.get(v, v)
    v = v.replace("_", "-").split("-")[0]  # "en-US", "en_PK" -> "en"
    v = ALIASES.get(v, v)
    return v if v in LANGS else "ur"


def lang_of(user) -> str:
    return norm(getattr(user, "preferred_language", None))


def t(key: str, lang: str, **kw) -> str:
    """Text for `lang`, falling back to Urdu then English (buyer texts have no pa/skr)."""
    d = T[key]
    return (d.get(lang) or d.get("ur") or d["en"]).format(**kw)


def num(x) -> str:
    return f"{x:g}" if isinstance(x, (int, float)) else str(x)


def price(p: Optional[float], lang: str) -> str:
    return t("per_maund", lang, p=num(p)) if p else t("best_none", lang)


def mandate_confirmation(m, crop: str, contact: Optional[str], lang: str) -> str:
    d = m.deadline
    if isinstance(d, datetime):  # stored as UTC; farmers read Pakistan time
        d = (d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d) + PKT
    deadline = d.strftime("%d-%m-%Y %H:%M") if isinstance(d, datetime) else str(d)
    yn = lambda b: t("yes" if b else "no", lang)  # noqa: E731
    return t("mandate", lang, crop=crop, pref=num(m.preferred_price), res=num(m.reservation_price), date=deadline,
             split=yn(m.split_order_allowed), score=num(m.min_buyer_score),
             alert=num(m.escalation_threshold) if m.escalation_threshold else t("no", lang),
             auto=yn(m.auto_accept_enabled), contact=contact or t("no", lang))
