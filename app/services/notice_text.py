# Notification texts (deals, offers, disputes, feedback, reels) in the reader's `users.preferred_language`:
# ur / en / pa (Shahmukhi) / skr. Same pattern as zarai_agent_text.py (ZaraiAgent + listing notices) and the
# style Saif set in the 2026-12-04 review: plain everyday words, common English loanwords (آفر, کینسل, فیڈبیک),
# digits for numbers. Each key has a _title and a _body. Free text (titles, reasons, addresses) stays as typed.
from app.services import soil_text
from app.services.zarai_agent_text import lang_of, num  # noqa: F401  (lang_of re-exported for callers)

T = {
    # ── deal status changes (deal_service) ──
    "ds_ready_for_pickup_title": {"en": "Ready for pickup", "ur": "مال اٹھانے کے لیے تیار", "pa": "مال چکن لئی تیار",
                                  "skr": "مال چاوݨ کیتے تیار"},
    "ds_ready_for_pickup_body": {"en": "The farmer marked your order ready for pickup.",
                                 "ur": "کسان نے بتایا ہے کہ آپ کا مال اٹھانے کے لیے تیار ہے۔",
                                 "pa": "کسان نے دسیا اے کہ تہاڈا مال چکن لئی تیار اے۔",
                                 "skr": "کسان ݙسیا ہے جو تہاڈا مال چاوݨ کیتے تیار ہے۔"},
    "ds_picked_up_title": {"en": "Order picked up", "ur": "مال اٹھا لیا گیا", "pa": "مال چک لیا گیا",
                           "skr": "مال چا گھدا ڳیا"},
    "ds_picked_up_body": {"en": "The buyer marked the order as picked up.",
                          "ur": "خریدار نے بتایا ہے کہ اس نے مال اٹھا لیا ہے۔",
                          "pa": "خریدار نے دسیا اے کہ اوہنے مال چک لیا اے۔",
                          "skr": "خریدار ݙسیا ہے جو اوں مال چا گھدا ہے۔"},
    "ds_completed_by_farmer_title": {"en": "Please confirm completion", "ur": "سودا مکمل ہونے کی تصدیق کریں",
                                     "pa": "سودا پورا ہون دی تصدیق کرو", "skr": "سودا پورا تھیوݨ دی تصدیق کرو"},
    "ds_completed_by_farmer_body": {"en": "The farmer marked the deal complete. Confirm it to finish.",
                                    "ur": "کسان نے سودا مکمل کر دیا ہے۔ ختم کرنے کے لیے آپ بھی تصدیق کریں۔",
                                    "pa": "کسان نے سودا پورا کر دتا اے۔ مکاؤن لئی تسی وی تصدیق کرو۔",
                                    "skr": "کسان سودا پورا کر ݙتا ہے۔ مکاوݨ کیتے تساں وی تصدیق کرو۔"},
    "ds_completed_by_buyer_title": {"en": "Please confirm completion", "ur": "سودا مکمل ہونے کی تصدیق کریں",
                                    "pa": "سودا پورا ہون دی تصدیق کرو", "skr": "سودا پورا تھیوݨ دی تصدیق کرو"},
    "ds_completed_by_buyer_body": {"en": "The buyer marked the deal complete. Confirm it to finish.",
                                   "ur": "خریدار نے سودا مکمل کر دیا ہے۔ ختم کرنے کے لیے آپ بھی تصدیق کریں۔",
                                   "pa": "خریدار نے سودا پورا کر دتا اے۔ مکاؤن لئی تسی وی تصدیق کرو۔",
                                   "skr": "خریدار سودا پورا کر ݙتا ہے۔ مکاوݨ کیتے تساں وی تصدیق کرو۔"},
    "ds_completed_title": {"en": "Deal completed", "ur": "سودا مکمل", "pa": "سودا پورا", "skr": "سودا پورا"},
    "ds_completed_body": {"en": "Both sides confirmed. You can now leave feedback.",
                          "ur": "دونوں طرف سے تصدیق ہو گئی۔ اب آپ اپنی رائے دے سکتے ہیں۔",
                          "pa": "دوواں پاسیوں تصدیق ہو گئی۔ ہن تسی اپنی رائے دے سکدے او۔",
                          "skr": "ݙوہیں پاسوں تصدیق تھی ڳئی۔ ہݨ تساں اپݨی رائے ݙے سڳدے ہو۔"},
    "ds_cancelled_title": {"en": "Deal cancelled", "ur": "سودا کینسل ہو گیا", "pa": "سودا کینسل ہو گیا",
                           "skr": "سودا کینسل تھی ڳیا"},
    "ds_cancelled_body": {"en": "The other party cancelled this deal.",
                          "ur": "دوسری پارٹی نے یہ سودا کینسل کر دیا ہے۔",
                          "pa": "دوجی پارٹی نے ایہ سودا کینسل کر دتا اے۔",
                          "skr": "ٻئی پارٹی ایہ سودا کینسل کر ݙتا ہے۔"},
    # ── disputes (dispute_service) ──
    "deal_disputed_title": {"en": "Deal flagged as unfulfilled", "ur": "سودے پر شکایت", "pa": "سودے تے شکایت",
                            "skr": "سودے تے شکایت"},
    "deal_disputed_body": {"en": "The other party reported a problem with this deal. Our team will review it.",
                           "ur": "دوسری پارٹی نے اس سودے میں مسئلہ بتایا ہے۔ ہماری ٹیم اسے دیکھے گی۔",
                           "pa": "دوجی پارٹی نے ایس سودے وچ مسئلہ دسیا اے۔ ساڈی ٹیم ایہنوں ویکھے گی۔",
                           "skr": "ٻئی پارٹی ایں سودے وچ مسئلہ ݙسیا ہے۔ ساݙی ٹیم ایکوں ݙیکھسی۔"},
    "dispute_upheld_title": {"en": "Deal dispute reviewed", "ur": "سودے کی شکایت دیکھ لی گئی",
                             "pa": "سودے دی شکایت ویکھ لئی گئی", "skr": "سودے دی شکایت ݙیکھ گھدی ڳئی"},
    "dispute_upheld_body": {"en": "The flag on this deal was upheld.", "ur": "اس سودے پر شکایت درست مانی گئی ہے۔",
                            "pa": "ایس سودے تے شکایت ٹھیک منی گئی اے۔", "skr": "ایں سودے تے شکایت ٹھیک منی ڳئی ہے۔"},
    "dispute_dismissed_title": {"en": "Deal dispute reviewed", "ur": "سودے کی شکایت دیکھ لی گئی",
                                "pa": "سودے دی شکایت ویکھ لئی گئی", "skr": "سودے دی شکایت ݙیکھ گھدی ڳئی"},
    "dispute_dismissed_body": {"en": "The flag on this deal was dismissed. The deal continues.",
                               "ur": "اس سودے پر شکایت رد کر دی گئی ہے۔ سودا جاری ہے۔",
                               "pa": "ایس سودے تے شکایت رد ہو گئی اے۔ سودا چلدا رہوے گا۔",
                               "skr": "ایں سودے تے شکایت رد تھی ڳئی ہے۔ سودا چلدا راہسی۔"},
    # ── feedback (feedback_service) ──
    "feedback_resolved_title": {"en": "Your feedback was resolved", "ur": "آپ کا فیڈبیک حل ہو گیا",
                                "pa": "تہاڈا فیڈبیک حل ہو گیا", "skr": "تہاڈا فیڈبیک حل تھی ڳیا"},
    "feedback_resolved_body": {"en": "Thank you! We have resolved: {title}",
                               "ur": "شکریہ! ہم نے یہ مسئلہ حل کر دیا ہے: {title}",
                               "pa": "شکریہ! اسیں ایہ مسئلہ حل کر دتا اے: {title}",
                               "skr": "شکریہ! اساں ایہ مسئلہ حل کر ݙتا ہے: {title}"},
    # ── negotiation (negotiation_service); pa/skr say بولی, as in the reviewed ZaraiAgent texts ──
    "negotiation_started_title": {"en": "New buyer interested", "ur": "نیا خریدار", "pa": "نواں خریدار",
                                  "skr": "نواں خریدار"},
    "negotiation_started_body": {"en": "A buyer started a negotiation on your {crop} listing.",
                                 "ur": "ایک خریدار نے آپ کی {crop} پر بات چیت شروع کی ہے۔",
                                 "pa": "اک خریدار نے تہاڈی {crop} تے گل بات شروع کیتی اے۔",
                                 "skr": "ہک خریدار تہاڈی {crop} تے گالھ مہاڑ شروع کیتی ہے۔"},
    "offer_new_title": {"en": "New offer", "ur": "نئی آفر", "pa": "نویں بولی", "skr": "نویں بولی"},
    "offer_new_body": {"en": "Offer: Rs. {p}/maund for {q} maund", "ur": "{q} من کے لیے {p} روپے فی من",
                       "pa": "{q} من لئی {p} روپے فی من", "skr": "{q} من کیتے {p} روپے فی من"},
    "offer_counter_title": {"en": "Counter offer", "ur": "جوابی آفر", "pa": "جوابی بولی", "skr": "جوابی بولی"},
    "offer_counter_body": {"en": "Counter offer: Rs. {p}/maund for {q} maund", "ur": "{q} من کے لیے {p} روپے فی من",
                           "pa": "{q} من لئی {p} روپے فی من", "skr": "{q} من کیتے {p} روپے فی من"},
    "offer_accepted_title": {"en": "Your offer was accepted", "ur": "آپ کی آفر منظور ہو گئی",
                             "pa": "تہاڈی بولی منظور ہو گئی", "skr": "تہاڈی بولی منظور تھی ڳئی"},
    "offer_accepted_body": {"en": "Rs. {p}/maund for {q} maund. Open the chat to finish the deal.",
                            "ur": "{q} من، {p} روپے فی من۔ سودا پورا کرنے کے لیے چیٹ کھولیں۔",
                            "pa": "{q} من، {p} روپے فی من۔ سودا پورا کرن لئی چیٹ کھولو۔",
                            "skr": "{q} من، {p} روپے فی من۔ سودا پورا کرݨ کیتے چیٹ کھولو۔"},
    "offer_rejected_title": {"en": "Your offer was declined", "ur": "آپ کی آفر رد ہو گئی", "pa": "تہاڈی بولی رد ہو گئی",
                             "skr": "تہاڈی بولی رد تھی ڳئی"},
    "offer_rejected_body": {"en": "You can send a new offer in the chat.", "ur": "آپ چیٹ میں نئی آفر بھیج سکتے ہیں۔",
                            "pa": "تسی چیٹ وچ نویں بولی بھیج سکدے او۔", "skr": "تساں چیٹ وچ نویں بولی بھیج سڳدے ہو۔"},
    "deal_confirmed_title": {"en": "Deal confirmed", "ur": "سودا پکا ہو گیا", "pa": "سودا پکا ہو گیا",
                             "skr": "سودا پکا تھی ڳیا"},
    "deal_confirmed_body": {"en": "Rs. {p}/maund x {q} maund. Pickup: {pickup}.",
                            "ur": "{q} من، {p} روپے فی من۔ مال اٹھانے کی جگہ: {pickup}۔",
                            "pa": "{q} من، {p} روپے فی من۔ مال چکن دی تھاں: {pickup}۔",
                            "skr": "{q} من، {p} روپے فی من۔ مال چاوݨ دی جاہ: {pickup}۔"},
    # ── reels (reel_service) ──
    "reel_removed_title": {"en": "Your video was removed", "ur": "آپ کی ویڈیو ہٹا دی گئی",
                           "pa": "تہاڈی ویڈیو ہٹا دتی گئی", "skr": "تہاڈی ویڈیو ہٹا ݙتی ڳئی"},
    "reel_removed_body": {"en": '"{title}" did not meet our guidelines.', "ur": '"{title}" ہمارے اصولوں کے مطابق نہیں تھی۔',
                          "pa": '"{title}" ساڈے اصولاں مطابق نئیں سی۔', "skr": '"{title}" ساݙے اصولاں مطابق کائنی ہئی۔'},
    "reel_removed_reason_title": {"en": "Your video was removed", "ur": "آپ کی ویڈیو ہٹا دی گئی",
                                  "pa": "تہاڈی ویڈیو ہٹا دتی گئی", "skr": "تہاڈی ویڈیو ہٹا ݙتی ڳئی"},
    "reel_removed_reason_body": {"en": '"{title}" was removed: {reason}', "ur": '"{title}" ہٹا دی گئی: {reason}',
                                 "pa": '"{title}" ہٹا دتی گئی: {reason}', "skr": '"{title}" ہٹا ݙتی ڳئی: {reason}'},
    "uploads_paused_title": {"en": "Uploads paused", "ur": "ویڈیو اپلوڈ بند", "pa": "ویڈیو اپلوڈ بند",
                             "skr": "ویڈیو اپلوڈ بند"},
    "uploads_paused_body": {"en": "Uploads paused for 30 days after 3 removed videos.",
                            "ur": "3 ویڈیوز ہٹنے کے بعد 30 دن کے لیے اپلوڈ بند کر دیا گیا ہے۔",
                            "pa": "3 ویڈیوز ہٹن توں بعد 30 دناں لئی اپلوڈ بند کر دتا گیا اے۔",
                            "skr": "3 ویڈیوز ہٹݨ دے بعد 30 ݙینہ کیتے اپلوڈ بند کر ݙتا ڳیا ہے۔"},
    # ── offer expiry, 48 h without an answer (SDS FR5.4; zarai_agent.sweep -> negotiation_service) ──
    "offer_expired_title": {"en": "Your offer expired", "ur": "آپ کی آفر ختم ہو گئی", "pa": "تہاڈی بولی مک گئی",
                            "skr": "تہاڈی بولی مُک ڳئی"},
    "offer_expired_body": {"en": "Rs. {p}/maund for {q} maund got no answer in 48 hours. You can send a new offer in the chat.",
                           "ur": "{q} من، {p} روپے فی من کا 48 گھنٹے میں جواب نہیں آیا۔ آپ چیٹ میں نئی آفر بھیج سکتے ہیں۔",
                           "pa": "{q} من، {p} روپے فی من دا 48 گھنٹیاں وچ جواب نئیں آیا۔ تسی چیٹ وچ نویں بولی بھیج سکدے او۔",
                           "skr": "{q} من، {p} روپے فی من دا 48 گھنٹیاں وچ جواب کائنی آیا۔ تساں چیٹ وچ نویں بولی بھیج سڳدے ہو۔"},
    # ── buyer saved searches (market_watch) ──
    "listing_match_title": {"en": "New {crop} listing for you", "ur": "آپ کے لیے {crop} کی نئی لسٹنگ",
                            "pa": "تہاڈے لئی {crop} دی نویں لسٹنگ", "skr": "تہاڈے کیتے {crop} دی نویں لسٹنگ"},
    "listing_match_body": {"en": "{q} maund at Rs. {p}/maund. It matches your saved search.",
                           "ur": "{q} من، {p} روپے فی من۔ یہ آپ کی محفوظ تلاش سے ملتی ہے۔",
                           "pa": "{q} من، {p} روپے فی من۔ ایہ تہاڈی سانبھی ہوئی تلاش نال ملدی اے۔",
                           "skr": "{q} من، {p} روپے فی من۔ ایہ تہاڈی سانبھی ہوئی تلاش نال ملدی ہے۔"},
    # ── price alerts (market_watch, after the daily AMIS import) ──
    "price_above_title": {"en": "{crop} price is up", "ur": "{crop} کا ریٹ بڑھ گیا", "pa": "{crop} دا ریٹ ودھ گیا",
                          "skr": "{crop} دا ریٹ ودھ ڳیا"},
    "price_above_body": {"en": "{place}: Rs. {p}/maund, above your Rs. {target}.",
                         "ur": "{place}: {p} روپے فی من، آپ کے {target} روپے سے زیادہ۔",
                         "pa": "{place}: {p} روپے فی من، تہاڈے {target} روپے توں ودھ۔",
                         "skr": "{place}: {p} روپے فی من، تہاڈے {target} روپے کنوں ودھ۔"},
    "price_below_title": {"en": "{crop} price is down", "ur": "{crop} کا ریٹ کم ہو گیا", "pa": "{crop} دا ریٹ گھٹ گیا",
                          "skr": "{crop} دا ریٹ گھٹ ڳیا"},
    "price_below_body": {"en": "{place}: Rs. {p}/maund, below your Rs. {target}.",
                         "ur": "{place}: {p} روپے فی من، آپ کے {target} روپے سے کم۔",
                         "pa": "{place}: {p} روپے فی من، تہاڈے {target} روپے توں گھٹ۔",
                         "skr": "{place}: {p} روپے فی من، تہاڈے {target} روپے کنوں گھٹ۔"},
}


def bilingual(title_en: str, title_ur: str, body_en: str, body_ur: str) -> tuple[str, str]:
    """FCM notification title/body: English first, then Urdu, whatever the reader's language (the app team's
    `docs/backend/07-bilingual-notifications.md`; same rules as the app's bilingual_text.dart). A side that is empty
    or the same as the other is left out, with no separator."""
    def join(en: str, ur: str, sep: str) -> str:
        en, ur = (en or "").strip(), (ur or "").strip()
        if not ur or ur == en:
            return en
        return ur if not en else f"{en}{sep}{ur}"
    return join(title_en, title_ur, " · "), join(body_en, body_ur, "\n\n")


def en_ur(t, key: str, **kw) -> dict:
    """title_en / title_ur / body_en / body_ur of the `<key>_title` / `<key>_body` texts of `t(key, lang, **kw)`.
    A kw value may be a function of the language (a text that is itself translated)."""
    return {f"{p}_{lang}": t(f"{key}_{p}", lang, **{k: v(lang) if callable(v) else v for k, v in kw.items()})
            for p in ("title", "body") for lang in ("en", "ur")}


def crop(name, lang: str) -> str:
    """Crop name in the reader's language when we have it (wheat, rice, cotton, maize, sugarcane), else as stored."""
    key = f"crop_{str(name or '').strip().lower()}"
    return soil_text.t(key, lang) if lang != "en" and key in soil_text.T else str(name)


def t(key: str, lang: str, **kw) -> str:
    kw = {k: v(lang) if callable(v) else v for k, v in kw.items()}  # a text that is itself translated
    kw = {k: num(v) if isinstance(v, (int, float)) else v for k, v in kw.items()}
    if "crop" in kw:
        kw["crop"] = crop(kw["crop"], lang)
    return (T[key].get(lang) or T[key]["en"]).format(**kw)
