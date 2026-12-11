"""Checks on every model answer before it reaches a farmer.

- shape: answer text, at most 4 key points, 3 follow-ups, 2 actions
- actions: only the app's whitelist; crop ids must exist in the context
- length (SDS FR3.3): over 150 words -> cut to the first sentences, the
  rest becomes key points
- language: an Urdu answer must be in Urdu script
- safety: banned / highly hazardous pesticides are removed; doses that
  appear in neither the knowledge nor the context are replaced by
  "follow the label"
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .prompts import ACTIONS
from .text import normalize, script_share, word_count

# Persistent organic pollutants (Stockholm Convention Annex A/B) and highly
# hazardous products deregistered in Pakistan. Extend from the Punjab
# Agriculture Department's current banned list before deployment.
BANNED = [
    "endosulfan", "monocrotophos", "methyl parathion", "parathion", "ddt", "aldrin", "dieldrin", "endrin",
    "lindane", "chlordane", "heptachlor", "toxaphene", "mirex", "dicofol",
    "اینڈوسلفان", "مونوکروٹوفاس", "ڈی ڈی ٹی", "لنڈین", "پیراتھیان",
]
_BANNED_N = [normalize(b) for b in BANNED]

_SENT_SPLIT = re.compile(r"(?<=[.!?۔؟])\s+")
# number + unit: 2 bags, 500 ml, 1.5 کلو, ڈیڑھ بوری is not caught (no digit) on purpose
_DOSE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:-|to|سے)?\s*(?:\d+(?:[.,]\d+)?)?\s*"
    r"(kg|kgs|kilo|kilogram|g\b|gram|grams|ml|millilit|litre|liter|l\b|bag|bags|"
    r"کلو|کلوگرام|گرام|ملی لیٹر|ملی|لیٹر|بوری|بوریاں|بیگ)",
    re.I,
)

_PLACEHOLDER = re.compile(r"[\s.…\-_?!\"']*")
_MIXED_WORD = re.compile(r"[؀-ۿ][A-Za-z]|[A-Za-z][؀-ۿ]")
_LEAKS = [
    (re.compile(r"\b(?:the )?(?:KNOWLEDGE|KEY FACTS|FARMER CONTEXT)(?: passages?)? (?:says|say|shows|show)(?: that)?\b,?", re.I), "The recommendation is"),
    (re.compile(r"\b(?:according to|as per|based on) (?:the )?(?:KNOWLEDGE|KEY FACTS|FARMER CONTEXT|app data)\b,?", re.I), ""),
    (re.compile(r"\b(?:in|from) the (?:app data|FARMER CONTEXT|KEY FACTS|KNOWLEDGE)\b", re.I), "in the app"),
]
_TEMPLATE_BITS = ("wheat or null", "id or null", "passage ids", "high|medium|low", "used_sources")

LABEL_NOTE = {"ur": "مقدار کے لیے دوا کے لیبل یا زرعی افسر کی ہدایت پر عمل کریں۔",
              "en": "For the dose, follow the product label or your agriculture officer."}
BANNED_NOTE = {"ur": "ممنوعہ زہریلی دوا استعمال نہ کریں۔ زرعی افسر سے منظور شدہ دوا پوچھیں۔",
               "en": "Do not use banned pesticides. Ask your agriculture officer for an approved product."}


@dataclass
class Checked:
    answer: str
    key_points: list[str]
    actions: list[dict]
    follow_ups: list[str]
    used_sources: list[str]
    confidence: str
    flags: list[str] = field(default_factory=list)


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text.strip()) if s.strip()]


def _strings(v, n: int) -> list[str]:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        s = str(x).strip().lstrip("-•* ").strip()
        if s and s not in out:
            out.append(s)
    return out[:n]


def _has_banned(text: str) -> bool:
    n = normalize(text)
    return any(b and b in n for b in _BANNED_N)


_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_UNIT_FAMILY = {
    "bag": ("bag", "bags", "بوری", "بوریاں", "بیگ"),
    "kg": ("kg", "kgs", "kilo", "kilogram", "کلو", "کلوگرام"),
    "g": ("g", "gram", "grams", "گرام"),
    "ml": ("ml", "millilit", "ملی لیٹر", "ملی"),
    "l": ("l", "litre", "liter", "لیٹر"),
}
_DOSE_PAIR = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:(?:-|to|سے)\s*(\d+(?:[.,]\d+)?))?\s*"
    r"(kgs|kg|kilogram|kilo|grams|gram|g\b|millilit\w*|ml|litre|liter|l\b|bags|bag|"
    r"کلوگرام|کلو|گرام|ملی لیٹر|ملی(?!\s*میٹر)|لیٹر|بوریاں|بوری|بیگ)", re.I)  # ملی میٹر = mm of rain, not ml


def _family(unit: str) -> str:
    u = unit.lower()
    return next((f for f, names in _UNIT_FAMILY.items() if any(u.startswith(n) for n in names)), u)


def _dose_set(text: str) -> set[tuple[str, str]]:
    """(number, unit family) for every amount in the text, both ends of a range."""
    out = set()
    for m in _DOSE_PAIR.finditer(text.translate(_DIGITS).lower()):
        fam = _family(m.group(3))
        for n in (m.group(1), m.group(2)):
            if n:
                out.add((n.replace(",", "."), fam))
    return out


def _ungrounded_doses(text: str, grounding: str) -> list[str]:
    """Amounts whose number is not written with the same kind of unit in the knowledge / context
    ("5 bags" is not grounded by "5 mm")."""
    have = _dose_set(grounding)
    out = []
    for m in _DOSE_PAIR.finditer(text.translate(_DIGITS)):
        fam = _family(m.group(3))
        nums = [n.replace(",", ".") for n in (m.group(1), m.group(2)) if n]
        if any((n, fam) not in have for n in nums):
            out.append(m.group(0))
    return out


_MONTHS = {**{m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                          "nov", "dec"], 1)},
           **{m: i for i, m in enumerate(["جنوری", "فروری", "مارچ", "اپریل", "مئی", "جون", "جولائی", "اگست", "ستمبر",
                                          "اکتوبر", "نومبر", "دسمبر"], 1)}}
_MON = (r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)(?:uary|ruary|ch|il|e|y|ust|tember|t|ober|ember)?\b"
        r"|(جنوری|فروری|مارچ|اپریل|مئی|جون|جولائی|اگست|ستمبر|اکتوبر|نومبر|دسمبر)")
_DATE_PATTERNS = [
    re.compile(rf"(?<![\d.])(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:{_MON})", re.I),
    re.compile(rf"(?:{_MON})\.?\s*(\d{{1,2}})(?![\d.])", re.I),
    re.compile(r"(?<!\d)20\d\d-(\d\d)-(\d\d)(?!\d)"),
]


def _dates(text: str) -> set[tuple[int, int]]:
    """(day, month) for every calendar date in the text: 20 Nov, November 20, 20 نومبر, 2026-11-20."""
    t = text.translate(_DIGITS).lower()
    out = set()
    for i, p in enumerate(_DATE_PATTERNS):
        for m in p.finditer(t):
            g = m.groups()
            if i == 2:
                day, mon = int(g[1]), int(g[0])
            else:
                day = int(g[0] if i == 0 else g[2])
                name = (g[1] or g[2]) if i == 0 else (g[0] or g[1])
                if i == 1 and name == "may":
                    continue  # "you may 2 ..." is the verb; "2 May" is still a date
                mon = _MONTHS.get(name[:3] if name.isascii() else name, 0)
            if 1 <= day <= 31 and 1 <= mon <= 12:
                out.add((day, mon))
    return out


def _ungrounded_dates(text: str, have: set[tuple[int, int]]) -> bool:
    return bool(_dates(text) - have)


_SPAN_UNIT = r"(days?|weeks?|months?|دنوں|دن|ہفتوں|ہفتے|ہفتہ|مہینوں|مہینے|ماہ)"
_SPANS = [
    re.compile(rf"(?<![\d.])(\d+)\s*(?:(?:-|to|سے)\s*(\d+)\s*)?{_SPAN_UNIT}", re.I),   # 22 days, 3-4 ہفتے
    re.compile(rf"{_SPAN_UNIT}\s*(\d+)(?:\s*(?:-|to|سے)\s*(\d+))?(?![\d.])", re.I),   # Day 22, دن 22
]


def _span_family(u: str) -> str:
    u = u.lower()
    if u.startswith("day") or u.startswith("دن"):
        return "d"
    if u.startswith("week") or u.startswith("ہفت"):
        return "w"
    return "m"


def _spans(text: str) -> set[tuple[str, str]]:
    """(number, d|w|m) for every 'N days / weeks / months' (either word order, both ends of a range)."""
    t = text.translate(_DIGITS)
    out = set()
    for i, p in enumerate(_SPANS):
        for m in p.finditer(t):
            g = m.groups()
            unit, nums = (g[2], g[:2]) if i == 0 else (g[0], g[1:])
            out.update((n, _span_family(unit)) for n in nums if n)
    return out


def _ungrounded_spans(text: str, have: set[tuple[str, str]]) -> bool:
    """'second split after 5 weeks' when the knowledge says day 50: the model converted or invented it."""
    return bool(_spans(text) - have)


def clean_actions(raw, crop_ids: set[str], crop_names: set[str]) -> list[dict]:
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for a in raw:
        if isinstance(a, str):
            a = {"type": a}
        if not isinstance(a, dict) or a.get("type") not in ACTIONS:
            continue
        crop = a.get("crop")
        crop = crop.strip() if isinstance(crop, str) and crop.strip().lower() not in {"", "null", "none"} else None
        if crop and crop_names and crop.lower() not in crop_names:
            crop = crop.title()  # still a crop name; the app matches case-insensitively
        cid = a.get("crop_id")
        cid = cid if isinstance(cid, str) and cid in crop_ids else None
        if a["type"] == "open_crop_dashboard" and cid is None and not crop:
            a = {"type": "open_crop_hub"}
            crop = None
        item = {"type": a["type"], "crop": crop, "crop_id": cid}
        if all(item["type"] != o["type"] for o in out):
            out.append(item)
    return out[:2]


def _unleak(text: str) -> str:
    """The prompt's section names must not reach the farmer ("The KNOWLEDGE says ...")."""
    for pat, rep in _LEAKS:
        text = pat.sub(rep, text)
    return re.sub(r"\s{2,}", " ", text).strip()


def check(reply: dict, *, lang: str, grounding: str, crop_ids: set[str], crop_names: set[str],
          source_ids: set[str], max_words: int = 150, reasons: list[str] | None = None) -> Checked | None:
    """None when the reply is unusable; then `reasons` (if given) says why, for the retry prompt."""
    why = reasons if reasons is not None else []
    answer = _unleak(str(reply.get("answer") or ""))
    if not answer or _PLACEHOLDER.fullmatch(answer) or any(t in answer.lower() for t in _TEMPLATE_BITS):
        why.append("the answer was empty or copied the reply format; write a real answer")
        return None  # empty, "..." or the reply format echoed back (small models do this)
    flags: list[str] = []
    points = [_unleak(p) for p in _strings(reply.get("key_points"), 6) if not _PLACEHOLDER.fullmatch(p)]
    follow = [f for f in _strings(reply.get("follow_ups"), 3) if not _PLACEHOLDER.fullmatch(f)]

    if lang == "ur":
        ar, la = script_share(answer + " " + " ".join(points))
        if ar < 0.6:
            why.append("it was not written in Urdu script")
            return None  # answered in English / Roman: the pipeline retries or falls back
        if _MIXED_WORD.search(answer + " " + " ".join(points)):
            why.append("a word mixed Urdu and English letters; write every word in Urdu script")
            return None  # "کrop": broken mixed-script word, retry
    # calendar dates must come from the knowledge or the context (the model likes to compute its own)
    have_dates = _dates(grounding)
    if _ungrounded_dates(answer + " " + " ".join(points), have_dates):
        flags.append("ungrounded_date")
        bad = sorted(_dates(answer + " " + " ".join(points)) - have_dates)
        answer = " ".join(s for s in sentences(answer) if not _ungrounded_dates(s, have_dates))
        points = [p for p in points if not _ungrounded_dates(p, have_dates)]
        if not answer:
            why.append("it gave a date that is not in KEY FACTS or KNOWLEDGE (day/month " +
                       ", ".join(f"{d}/{m}" for d, m in bad) + "); use only dates written there, or days after sowing")
            return None  # nothing reliable left: retry, then the grounded fallback
    # day / week counts likewise ("every 10-14 days", "after 5 weeks")
    have_spans = _spans(grounding)
    if _ungrounded_spans(answer + " " + " ".join(points), have_spans):
        flags.append("ungrounded_number")
        answer = " ".join(s for s in sentences(answer) if not _ungrounded_spans(s, have_spans))
        points = [p for p in points if not _ungrounded_spans(p, have_spans)]
        if not answer:
            why.append("it gave a number of days or weeks that is not written in KEY FACTS or KNOWLEDGE; "
                       "copy the day numbers exactly (e.g. 'day 50'), do not convert them to weeks")
            return None
    # safety: drop sentences that name a banned pesticide
    if _has_banned(answer) or any(_has_banned(p) for p in points):
        answer = " ".join(s for s in sentences(answer) if not _has_banned(s)) or BANNED_NOTE[lang]
        points = [p for p in points if not _has_banned(p)]
        points.append(BANNED_NOTE[lang])
        flags.append("banned_pesticide_removed")
    # doses must come from the knowledge or the context
    bad = _ungrounded_doses(answer + " " + " ".join(points), grounding)
    if bad:
        flags.append("ungrounded_dose")
        answer = " ".join(s for s in sentences(answer) if not _DOSE.search(s) or not _ungrounded_doses(s, grounding))
        points = [p for p in points if not _ungrounded_doses(p, grounding)]
        if LABEL_NOTE[lang] not in points:
            points.append(LABEL_NOTE[lang])
        if not answer:
            answer = LABEL_NOTE[lang]
    # FR3.3: long answers become key points
    if word_count(answer) > max_words:
        flags.append("shortened")
        sents = sentences(answer)
        head, rest = [], []
        for s in sents:
            (head if word_count(" ".join(head + [s])) <= max_words * 0.5 or not head else rest).append(s)
        answer = " ".join(head)
        if word_count(answer) > max_words:  # one giant sentence
            answer = " ".join(answer.split()[: int(max_words * 0.6)]) + " …"
        points = (rest + points)
    points = [" ".join(p.split()[:30]) for p in points][:4]

    used = [s for s in _strings(reply.get("used_sources"), 6) if s in source_ids]
    conf = str(reply.get("confidence") or "medium").lower()
    if conf not in {"high", "medium", "low"}:
        conf = "medium"
    return Checked(
        answer=answer,
        key_points=points,
        actions=clean_actions(reply.get("actions"), crop_ids, crop_names),
        follow_ups=follow,
        used_sources=used,
        confidence=conf,
        flags=flags,
    )
