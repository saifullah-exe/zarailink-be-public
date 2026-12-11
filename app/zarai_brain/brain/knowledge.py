"""The knowledge base: hand-written guides plus the app's own data files.

Sources, all versioned in this repo:
  knowledge/**/*.md                         agronomy and app guides (en + ur)
  assets/crop_advisory/crop_calendar.json   sowing windows, stages, irrigation, fertiliser, watch lists
  assets/disease_context/disease_weather_rules.json  weather that favours each disease

The calendar is the same file the phone's advisory engine and the backend
jobs read, so ZaraiDost never contradicts the crop dashboard.

Markdown front matter (optional, first lines):
  ---
  title: Wheat
  crop: wheat
  topic: crop_guide
  ---
Each `## heading` section becomes one passage (long sections are split).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .text import crops_in, topics_in

MAX_CHARS = 1400  # passage size: a few short paragraphs


@dataclass
class Passage:
    id: str
    title: str
    text: str
    source: str  # file or data set the passage came from
    crop: str | None = None
    topic: str | None = None
    meta: dict = field(default_factory=dict)

    @property
    def crops(self) -> list[str]:
        """Every crop the passage is about (guides can cover several)."""
        many = self.meta.get("crops") if isinstance(self.meta, dict) else None
        return list(many) if many else ([self.crop] if self.crop else [])

    def short(self, n: int = 220) -> str:
        t = re.sub(r"\s+", " ", self.text).strip()
        return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0] + "…"


def _front_matter(raw: str) -> tuple[dict, str]:
    if not raw.startswith("---"):
        return {}, raw
    end = raw.find("\n---", 3)
    if end < 0:
        return {}, raw
    meta = {}
    for line in raw[3:end].strip().splitlines():
        k, _, v = line.partition(":")
        if k.strip():
            meta[k.strip()] = v.strip()
    return meta, raw[end + 4 :].lstrip("\n")


def _split(text: str) -> list[str]:
    """Split on blank lines into chunks of at most MAX_CHARS."""
    out, cur = [], ""
    for para in re.split(r"\n\s*\n", text.strip()):
        if cur and len(cur) + len(para) > MAX_CHARS:
            out.append(cur.strip())
            cur = ""
        cur += para + "\n\n"
    if cur.strip():
        out.append(cur.strip())
    return out


def load_markdown(root: Path) -> list[Passage]:
    passages: list[Passage] = []
    for path in sorted(root.rglob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        meta, body = _front_matter(path.read_text(encoding="utf-8"))
        doc_title = meta.get("title") or path.stem.replace("_", " ").title()
        rel = path.relative_to(root).as_posix()
        sections = re.split(r"^##\s+", body, flags=re.M)
        intro, rest = sections[0], sections[1:]
        blocks = [(doc_title, re.sub(r"^#\s+.*\n", "", intro))] + [
            (f"{doc_title}: {s.splitlines()[0].strip()}", "\n".join(s.splitlines()[1:])) for s in rest
        ]
        n = 0
        for title, text in blocks:
            # multi-crop guides: the section title names the crop / topic
            section = title.split(": ", 1)[-1]
            sec_crops = crops_in(section)
            sec_topics = topics_in(section)
            doc_crops = [c.strip() for c in meta.get("crops", "").split(",") if c.strip()]
            # crops this section is about: its own title first, else the document's
            crops = ([meta["crop"]] if meta.get("crop") else []) or sec_crops or doc_crops
            topic = (sec_topics[0] if sec_topics else None) or meta.get("topic") or None
            for chunk in _split(text):
                if len(chunk) < 40:
                    continue
                n += 1
                passages.append(Passage(
                    id=f"{path.stem}#{n}", title=title, text=chunk, source=rel,
                    crop=crops[0] if len(crops) == 1 else None, topic=topic, meta={"crops": crops},
                ))
    return passages


def _lt(v: dict | None) -> tuple[str, str]:
    v = v or {}
    return v.get("en", ""), v.get("ur", "")


def _md(md: str) -> str:
    m, d = md.split("-")
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    return f"{int(d)} {months[int(m) - 1]}"


_UR_MONTHS = ["جنوری", "فروری", "مارچ", "اپریل", "مئی", "جون", "جولائی", "اگست", "ستمبر", "اکتوبر", "نومبر", "دسمبر"]
_UR_PROV = {"Punjab": "پنجاب", "Sindh": "سندھ", "KPK": "خیبر پختونخوا"}
_UR_DAY0 = {"sowing": "بوائی", "transplanting": "پنیری کی منتقلی", "nursery": "پنیری کی بوائی"}


def _md_ur(md: str) -> str:
    m, d = md.split("-")
    return f"{int(d)} {_UR_MONTHS[int(m) - 1]}"


def _passage(pid: str, title: str, en: list[str], ur: list[str], **kw) -> Passage:
    """Bilingual passage: [text] has both (best for retrieval and the model),
    meta['en'] / meta['ur'] one language each (for quoting without a model)."""
    en_t, ur_t = "\n".join(en), "\n".join(ur)
    return Passage(pid, title, en_t + "\n" + ur_t, "crop_calendar.json", meta={"en": en_t, "ur": ur_t}, **kw)


def load_calendar(path: Path) -> list[Passage]:
    if not path.is_file():
        return []
    cal = json.loads(path.read_text(encoding="utf-8"))
    out: list[Passage] = []
    skip_mm = (cal.get("irrigation_rules") or {}).get("skip_if_rain_next24_mm", 5)
    for key, c in cal.get("crops", {}).items():
        en, ur = _lt(c.get("name"))
        dmin, dmax = c.get("duration_days", [0, 0])
        day0 = c.get("day0", "sowing")
        d0u = _UR_DAY0.get(day0, "بوائی")
        g = c.get("germination_temp_c") or [None, None]

        se = [f"{en} sowing time. Season: {c.get('season')}. Day 0 is the {day0} date; "
              f"the crop takes {dmin}-{dmax} days after {day0}."]
        su = [f"{ur} کی بوائی کا وقت۔ {d0u} کے بعد فصل {dmin} سے {dmax} دن لیتی ہے۔"]
        if g[0] is not None:
            se.append(f"Good germination at about {g[0]}-{g[1]} °C average temperature.")
            su.append(f"اچھے اگاؤ کے لیے اوسط درجہ حرارت تقریباً {g[0]} سے {g[1]} ڈگری۔")
        for prov, wins in c.get("sowing", {}).items():
            for w in wins:
                se.append(f"{prov} ({w.get('season')}): {day0} from {_md(w['start'])} to {_md(w['end'])}, "
                          f"best until {_md(w['best_end'])}.")
                su.append(f"{_UR_PROV.get(prov, prov)}: {d0u} {_md_ur(w['start'])} سے {_md_ur(w['end'])} تک، "
                          f"بہترین وقت {_md_ur(w['best_end'])} تک۔")
        ln_en, ln_ur = _lt(c.get("late_note"))
        if ln_en:
            se.append(f"Late sowing: {ln_en}")
            su.append(f"پچھیتی بوائی: {ln_ur}")
        out.append(_passage(f"cal:{key}:sowing", f"{en} sowing time / {ur} بوائی کا وقت", se, su,
                            crop=key, topic="sowing"))

        ste = [f"{en} growth stages (days after {day0}):"]
        stu = [f"{ur} کے مراحل ({d0u} کے بعد دن):"]
        for s in c.get("stages", []):
            n_en, n_ur = _lt(s.get("name"))
            t_en, t_ur = _lt(s.get("tip"))
            ste.append(f"- {n_en}: day {s['from']}-{s['to']}. {t_en}")
            stu.append(f"- {n_ur}: دن {s['from']} سے {s['to']}۔ {t_ur}")
        for code, items in (c.get("watch") or {}).items():
            ste.append(f"Watch during {code}: " + ", ".join(a.get("en", "") for a in items) + ".")
            stu.append("اس مرحلے میں نظر رکھیں: " + "، ".join(a.get("ur", "") for a in items) + "۔")
        out.append(_passage(f"cal:{key}:stages", f"{en} growth stages / {ur} کے مراحل", ste, stu,
                            crop=key, topic="stage"))

        ie = [f"{en} irrigation schedule (days after {day0}). Do not water if more than {skip_mm} mm rain "
              "is forecast in the next 24 hours."]
        iu = [f"{ur} کو پانی کا شیڈول ({d0u} کے بعد دن)۔ اگر اگلے 24 گھنٹے میں {skip_mm} ملی میٹر سے زیادہ "
              "بارش متوقع ہو تو پانی نہ لگائیں۔"]
        for i in c.get("irrigations", []):
            n_en, n_ur = _lt(i.get("name"))
            ie.append(f"- Day {i['day']}: {n_en}" + (" (critical, do not miss)" if i.get("critical") else ""))
            iu.append(f"- دن {i['day']}: {n_ur}" + (" (اہم، ضرور لگائیں)" if i.get("critical") else ""))
        out.append(_passage(f"cal:{key}:irrigation", f"{en} irrigation / {ur} کو پانی", ie, iu,
                            crop=key, topic="irrigation"))

        ne = [f"{en} fertiliser plan per acre (general guidance; a soil test gives exact doses):"]
        nu = [f"{ur} کے لیے کھاد فی ایکڑ (عمومی رہنمائی؛ درست مقدار مٹی کے تجزیے سے):"]
        for n in c.get("nutrients", []):
            n_en, n_ur = _lt(n.get("name"))
            d_en, d_ur = _lt(n.get("detail"))
            ne.append(f"- Day {n['day']}: {n_en}. {d_en}".strip())
            nu.append(f"- دن {n['day']}: {n_ur}۔ {d_ur}".strip())
        out.append(_passage(f"cal:{key}:fertilizer", f"{en} fertiliser / {ur} کی کھاد", ne, nu,
                            crop=key, topic="fertilizer"))

    wa = cal.get("weather_alerts") or {}
    if wa:
        def lv(k: str) -> tuple:
            v = wa.get(k) or {}
            return v.get("amber"), v.get("red")

        r, f, h, w = lv("rain_24h_mm"), lv("frost_c"), lv("heat_c"), lv("wind_kmh")
        out.append(_passage(
            "cal:alerts",
            "Weather alerts / موسمی الرٹ",
            ["ZaraiLink weather alerts look 48 hours ahead. "
             f"Heavy rain: over {r[0]} mm in 24 h (urgent over {r[1]}). Frost: below {f[0]} °C (urgent below {f[1]}). "
             f"Heat: above {h[0]} °C (urgent above {h[1]}). Wind: above {w[0]} km/h (urgent above {w[1]}). "
             "Red = act now, amber = prepare, green = information."],
            ["موسمی الرٹ اگلے 48 گھنٹے دیکھتے ہیں۔ "
             f"تیز بارش: 24 گھنٹے میں {r[0]} ملی میٹر سے زیادہ۔ کہر: {f[0]} ڈگری سے کم۔ گرمی: {h[0]} ڈگری سے زیادہ۔ "
             f"تیز ہوا: {w[0]} کلومیٹر فی گھنٹہ سے زیادہ۔ سرخ = فوری عمل، پیلا = تیاری، سبز = معلومات۔"],
            topic="weather",
        ))
    return out


def load_disease_rules(path: Path) -> list[Passage]:
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    out: list[Passage] = []
    spray = data.get("spray") or {}
    src = "disease_weather_rules.json"
    if spray:
        hrs, wind, tmax = spray.get("rain_free_hours", 6), spray.get("wind_max_kmh", 20), spray.get("temp_max_c", 30)
        en = (f"Spray only in daylight, with no rain expected for {hrs} hours, wind below {wind} km/h and "
              f"temperature below {tmax} °C. The product label's rain-free time and temperature limit come first.")
        ur = (f"سپرے دن کی روشنی میں کریں، جب {hrs} گھنٹے بارش کا امکان نہ ہو، ہوا {wind} کلومیٹر فی گھنٹہ سے کم "
              f"اور درجہ حرارت {tmax} ڈگری سے کم ہو۔ دوا کے لیبل کی ہدایت سب سے پہلے ہے۔")
        out.append(Passage("rules:spray", "When to spray / سپرے کب کریں", en + "\n" + ur, src, topic="spray",
                           meta={"en": en, "ur": ur}))
    for crop, diseases in (data.get("crops") or {}).items():
        for label, d in diseases.items():
            if d.get("kind") == "healthy":
                continue
            n_en, n_ur = _lt(d.get("name"))
            s_en, s_ur = _lt(d.get("why_supports"))
            a_en, a_ur = _lt(d.get("why_against"))
            if not (s_en or a_en):
                continue
            en = f"{n_en} on {crop}, weather risk. Favoured by: {s_en} Less likely when: {a_en}".strip()
            ur = f"{n_ur}: موسم کا خطرہ۔ کب زیادہ: {s_ur} کب کم: {a_ur}".strip()
            slug = re.sub(r"\W+", "_", label.lower()).strip("_")
            out.append(Passage(f"rules:{crop}:{slug}", f"{n_en} weather risk / {n_ur}", en + "\n" + ur, src,
                               crop=crop, topic="disease",
                               meta={"label": label, "kind": d.get("kind"), "en": en, "ur": ur}))
    return out


def load_all(knowledge_dir: Path, calendar: Path, disease_rules: Path) -> list[Passage]:
    passages = load_markdown(knowledge_dir) + load_calendar(calendar) + load_disease_rules(disease_rules)
    seen: set[str] = set()
    unique = []
    for p in passages:
        if p.id in seen:
            continue
        seen.add(p.id)
        unique.append(p)
    return unique
