"""Urdu / Punjabi (Shahmukhi) / Roman-Urdu text handling.

The phone sends what the farmer typed or what speech-to-text heard. The same
crop can arrive as گندم, کنک, kanak, gandum or wheat, so retrieval works on a
normalised form and the glossary below adds the canonical terms.
"""

from __future__ import annotations

import re
import unicodedata

# Same letter folding as the app (lib/core/voice/intent_router.dart), so
# a phrase matches the same way on the phone and here.
_SOUND_ALIKE = {
    "ط": "ت", "ٹ": "ت", "ص": "س", "ث": "س", "ذ": "ز", "ض": "ز", "ظ": "ز",
    "ڈ": "د", "ڑ": "ر", "ح": "ہ", "ه": "ہ", "ں": "ن", "ى": "ی", "أ": "ا", "إ": "ا", "آ": "ا",
    "ي": "ی", "ك": "ک", "ؤ": "و", "ھ": "ہ", "ۃ": "ہ", "ة": "ہ", "ۓ": "ے",
}
_DIACRITICS = re.compile("[ً-ٰٟۖ-ۭ]")
_PUNCT = re.compile(r"[^\w\s؀-ۿ]|[،؛؟۔]")
_URDU_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_ARABIC_SCRIPT = re.compile(r"[؀-ۿ]")
_LATIN = re.compile(r"[A-Za-z]")


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFC", text or "").translate(_URDU_DIGITS).lower()
    t = "".join(_SOUND_ALIKE.get(c, c) for c in t)
    t = _DIACRITICS.sub("", t)
    t = _PUNCT.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def tokens(text: str) -> list[str]:
    return [w for w in normalize(text).split(" ") if len(w) > 1 or w.isdigit()]


def word_count(text: str) -> int:
    return len([w for w in re.split(r"\s+", text or "") if w.strip()])


def script_share(text: str) -> tuple[float, float]:
    """(share of Arabic-script letters, share of Latin letters)."""
    ar = len(_ARABIC_SCRIPT.findall(text or ""))
    la = len(_LATIN.findall(text or ""))
    total = ar + la
    return (ar / total, la / total) if total else (0.0, 0.0)


def detect_lang(text: str) -> str:
    """'ur' for Arabic script (Urdu and Shahmukhi Punjabi), 'en' for Latin.
    Roman Urdu is Latin; the app's UI language decides the answer language."""
    ar, la = script_share(text)
    return "ur" if ar >= la else "en"


# canonical crop key -> spellings (Urdu, Punjabi, Roman, English)
CROP_WORDS: dict[str, list[str]] = {
    "wheat": ["گندم", "کنک", "کنڑک", "wheat", "gandum", "gandam", "kanak"],
    "rice": ["چاول", "دھان", "مونجی", "rice", "chawal", "dhan", "paddy", "monji"],
    "cotton": ["کپاس", "کپاہ", "نرما", "cotton", "kapas", "kapah", "narma"],
    "sugarcane": ["گنا", "گنے", "کماد", "sugarcane", "ganna", "kamad"],
    "maize": ["مکئی", "مکی", "چھلی", "maize", "corn", "makai", "makki", "chhalli"],
    "potato": ["آلو", "potato", "aloo", "alu"],
    "tomato": ["ٹماٹر", "tomato", "tamatar", "timatar"],
    "chilli": ["مرچ", "مرچیں", "chilli", "chili", "pepper", "mirch"],
    "onion": ["پیاز", "گنڈا", "onion", "piaz", "pyaz", "ganda"],
    "gram": ["چنا", "چنے", "چھولے", "gram", "chickpea", "chana", "channa"],
    "mustard": ["سرسوں", "سرہوں", "کینولا", "رایا", "mustard", "canola", "sarson", "sarhon", "raya"],
    "mango": ["آم", "mango", "aam"],
    "banana": ["کیلا", "کیلے", "banana", "kela"],
    "apple": ["سیب", "apple", "saib", "seb"],
}

# topic -> spellings; expanded into the retrieval query so a Roman-Urdu or
# Punjabi question still finds the English/Urdu passages.
TOPIC_WORDS: dict[str, list[str]] = {
    "irrigation": ["پانی", "آبپاشی", "سیراب", "پانڑی", "پانڑیں", "نہری", "ٹیوب ویل", "water", "watering",
                   "irrigation", "irrigate", "pani", "paani", "sairab"],
    "fertilizer": ["کھاد", "یوریا", "ڈی اے پی", "پوٹاش", "نائٹروجن", "فاسفورس", "زنک", "khad", "khaad",
                   "fertilizer", "fertiliser", "urea", "dap", "potash", "nitrogen", "phosphorus", "zinc"],
    "disease": ["بیماری", "کنگی", "زنگ", "پھپھوندی", "جھلساؤ", "داغ", "دھبے", "بیمار", "مرجھا", "مروڑ",
                "پتے مڑ", "گلنا", "گل رہا", "گل رہے", "سڑ", "پیلی", "پیلے", "پیلا", "زرد", "دھاری", "دھاریاں", "سوکھ",
                "disease", "rust", "blight", "fungus", "mildew", "spots", "stripes", "yellowing", "dying",
                "wilt", "virus", "curl", "rot", "bimari", "bemari", "kungi", "peeli", "peela", "pili", "zard",
                "dhari", "dhariyan", "dhabbe", "dhabay", "daag", "jhulsao", "phaphundi", "murjha", "sookh"],
    "pest": ["کیڑا", "کیڑے", "سنڈی", "سنڈیاں", "تیلا", "سفید مکھی", "چست تیلا", "سست تیلا", "مائٹ", "pest", "insect",
             "bollworm", "aphid", "whitefly", "jassid", "borer", "worm", "worms", "caterpillar",
             "keera", "keeray", "keere", "sundi", "sundiyan", "tela"],
    "spray": ["سپرے", "زہر", "دوائی", "اسپرے", "spray", "pesticide", "insecticide", "fungicide", "zehar", "dawai"],
    "sowing": ["بوائی", "کاشت", "بیجائی", "بیج", "لگاؤں", "کب لگائیں", "کب لگانی", "بوؤں", "sow", "sowing", "plant", "planting", "seed",
               "seed rate", "buwai", "bijai", "kasht"],
    "harvest": ["کٹائی", "برداشت", "چنائی", "کاٹنا", "کاٹوں", "harvest", "harvesting", "katai", "picking"],
    "weather": ["موسم", "بارش", "کہر", "کورا", "پالا", "گرمی", "سردی", "آندھی", "لو", "weather", "rain", "frost",
                "fog", "heat", "heatwave", "cold", "wind", "storm", "mausam", "barish", "kohra"],
    "soil": ["مٹی", "زمین", "کلر", "سیم", "تجزیہ", "soil", "saline", "salinity", "ph", "soil test", "mitti", "zameen"],
    "weeds": ["جڑی بوٹی", "جڑی بوٹیاں", "گھاس", "دمبی سٹی", "جنگلی جئی", "weed", "weeds", "weedicide", "herbicide"],
    "market": ["ریٹ", "قیمت", "بھاؤ", "منڈی", "بیچنا", "بیچوں", "فروخت", "خریدار", "price", "rate", "mandi",
               "market", "sell", "sold", "sale", "selling", "buyer", "bhao", "qeemat"],
    "app": ["ایپ", "زرعی لنک", "زرعی دوست", "اکاؤنٹ", "لسٹنگ", "آرڈر", "سودا", "ریلز", "app", "zarailink",
            "zaraidost", "zaraiagent", "zarai agent", "marketplace", "account", "listing", "order", "deal", "reels",
            "how to use", "ایجنٹ", "مارکیٹ پلیس"],
    "stage": ["مرحلہ", "مرحلے", "مرحلوں", "سٹیج", "کتنے دن", "بڑھوتری", "stage", "growth", "days old", "tillering", "flowering"],
}


def _one_edit(a: str, b: str) -> bool:
    """True if a and b differ by exactly one inserted, deleted or changed letter."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i + (len(a) == len(b)):] == b[i + 1:]


_KNOWN: set[str] = set()  # every Latin glossary word; filled below
# common words one letter away from a glossary word ("what" -> "wheat", "heats", "plants")
_COMMON = set("what that when then than them they this with will have here where there these those which while would could should about after other under every their whats thats rates waters ghanta kitna kitni kaise karna karun chahiye chahida lagao lagana sakta sakti".split())


def _has(norm_text: str, toks: list[str], word: str) -> bool:
    w = normalize(word)
    if not w:
        return False
    if " " in w:
        return f" {w} " in f" {norm_text} "
    # a token may extend the word (پانیوں, irrigation) but not hide it
    # inside another word (آلو inside ڈالوں)
    if any(t == w or (len(w) >= 3 and t.startswith(w)) for t in toks):
        return True
    # typed / voice typos in English and Roman Urdu: "wheet", "watr", "fertlizer". Only for words of 5+
    # letters and tokens that are not themselves a known word (so "tomato" never fuzzes into "potato").
    return w.isascii() and len(w) >= 5 and any(
        t.isascii() and t.isalpha() and t not in _KNOWN and t not in _COMMON and _one_edit(t, w) for t in toks)


_KNOWN.update(normalize(w) for ws in (*CROP_WORDS.values(), *TOPIC_WORDS.values()) for w in ws
              if w.isascii() and " " not in w)


def crops_in(text: str) -> list[str]:
    n = normalize(text)
    toks = n.split(" ")
    return [k for k, words in CROP_WORDS.items() if any(_has(n, toks, w) for w in words)]


def topics_in(text: str) -> list[str]:
    n = normalize(text)
    toks = n.split(" ")
    return [k for k, words in TOPIC_WORDS.items() if any(_has(n, toks, w) for w in words)]


# symptom phrases (any spelling) -> the words the knowledge passages use for them, so
# "gandum pe peeli dhariyan" finds the yellow-rust passage, not just "a wheat disease"
SYMPTOM_WORDS: list[tuple[list[str], str]] = [
    (["پیلی دھاری", "پیلی دھاریاں", "peeli dhari", "peeli dhariyan", "pili dhari", "yellow stripe", "yellow stripes"],
     "پیلی کنگی دھاریاں yellow stripe rust"),
    (["بھورے دانے", "بھوری کنگی", "bhoori", "brown rust", "orange pustules"], "بھوری کنگی brown leaf rust"),
    (["سفید سفوف", "سفید پاؤڈر", "safed powder", "white powder"], "سفوفی پھپھوندی powdery mildew"),
    (["پتے مڑ", "patte mur", "leaf curl", "curled leaves"], "پتہ مروڑ leaf curl virus whitefly"),
]


def expand_query(text: str, extra_crops: list[str] | None = None) -> str:
    """The question plus canonical crop / topic / symptom words in both languages."""
    found_crops = crops_in(text)
    crops: list[str] = list(dict.fromkeys([*found_crops, *(extra_crops or [])]))
    parts = [text]
    for c in crops:
        words = CROP_WORDS.get(c, [c])
        parts.append(" ".join(words[:2] + [c]))
    for t in topics_in(text):
        parts.append(" ".join(TOPIC_WORDS[t][:3] + [t]))
    n = normalize(text)
    toks = n.split(" ")
    for spellings, canon in SYMPTOM_WORDS:
        if any(_has(n, toks, w) for w in spellings):
            parts.append(canon)
    return " ".join(parts)


# "what should I do today?" names no crop and no topic, but it is the most farming question there is
_TASK_PHRASES = [normalize(w) for w in [
    "کیا کام", "کام کرنا", "کیا کروں", "کیا کرنا", "کیا کریں", "آج کیا", "اس ہفتے", "کیا کرنا چاہیے",
    "what should i do", "what do i do", "what to do", "to do today", "this week", "my fields", "my farm",
    "kya karun", "kya karna", "kia karun", "kya karein", "aaj kya",
]]


def is_task_question(text: str) -> bool:
    n = f" {normalize(text)} "
    return any(f" {p} " in n or (" " in p and p in n) for p in _TASK_PHRASES)


_GREETINGS = {normalize(w) for w in [
    "السلام علیکم", "سلام", "اسلام علیکم", "assalam o alaikum", "assalamualaikum", "salam", "aoa", "hello", "hi",
    "ہیلو", "شکریہ", "thanks", "thank you", "shukriya", "جزاک اللہ", "ok", "اوکے", "ٹھیک ہے",
]}


def is_small_talk(text: str) -> bool:
    n = normalize(text)
    return n in _GREETINGS or (word_count(text) <= 3 and any(n.startswith(g) for g in _GREETINGS if len(g) > 3))
