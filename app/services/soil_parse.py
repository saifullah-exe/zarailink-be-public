"""Module 2 FR2.1-2.2: lab-report text -> LabValues fields.

The phone reads the photo with Google ML Kit (Latin) and sends only the recognised lines; the image never leaves the
phone. This file turns those lines into report values. Rules:
- Never guess: a field under 0.60 confidence comes back with value None and is listed in `unreadable`;
  0.60-0.80 is listed in `low_confidence` (the app highlights it).
- Privacy: only the label..value span of a line is echoed (`source_text`), long digit runs are masked, so names,
  phone numbers and CNICs on the report are never returned.
- Layouts: "label value" on one line; label and value in separate cells of one table row (joined by their boxes);
  a header row of labels with the values in the row(s) below (matched by column overlap, or by order when there are
  no boxes, at low confidence); a label whose value is on the next line.
- The first value wins (reports list the 0-15 cm depth first); a different second value is flagged.
Tested on layouts modelled on SFRI and FFC report fields (tests/test_soil_parse.py); real-photo accuracy is to be
measured with the app team.
"""
import re
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

UNREADABLE, LOW = 0.60, 0.80
DEFAULT_CONF = 0.90           # ML Kit on iOS gives no per-line confidence
ORDER_FACTOR = 0.85           # header/value matched by position only
NEXT_LINE_FACTOR = 0.85      # value paired by position (next line): always highlighted
OCR_FIX_FACTOR = 0.85         # '8.O' read as 8.0

# a lone P / K / B / N is a label only when a unit, value, bracket, cell gap or another short label follows
AFTER = (r"(?=\s*[(:%]|\s+\d|\s*(?:mg|ppm)|\s*$|\s{2,}"
         r"|\s+(?:k|p|b|n|zn|fe|mn|cu|ece?|ph|om|oc|sp|sar|esp|cec|rsc|texture)\b)")
# field -> label pattern (lower-cased text). Order matters when two labels start at the same place.
LABELS = [
    ("om_pct", r"organic\s*matter|\bo\.\s?m\b\.?|\bom\b"),
    ("oc_pct", r"organic\s*carbon|\bo\.\s?c\b\.?|\boc\b"),
    ("n_total_pct", r"(?:total\s+)?nitrogen|\bn\b" + AFTER),
    ("p_mgkg", r"phosph[a-z]*|avail[a-z]*\.?\s+p\b|\bp\b" + AFTER),
    ("k_mgkg", r"potass[a-z]*|potash|(?:avail|exch)[a-z]*\.?\s+k\b|\bk\b" + AFTER),
    ("zn_mgkg", r"zinc|\bzn\b"),
    ("fe_mgkg", r"\biron\b|\bfe\b"),
    ("mn_mgkg", r"mangan[a-z]*|\bmn\b"),
    ("cu_mgkg", r"copper|\bcu\b"),
    ("b_mgkg", r"boron|\bb\b" + AFTER),
    ("sat_pct", r"saturation(?:\s*percentage)?|\bs\.?\s?p\b\.?(?!\s*no)"),
    ("esp", r"\besp\b|exch[a-z]*\.?\s+sodium\s+per[a-z]*"),
    ("sar", r"\bsar\b|sodium\s+adsorption\s+ratio"),
    ("cec", r"\bcec\b|cation\s+exchange\s+capacity"),
    ("gypsum_req_t_acre", r"gypsum\s+req[a-z]*|\bg\.\s?r\b\.?"),
    ("rsc", r"\brsc\b|residual\s+sodium\s+carbonate"),
    ("ec", r"electrical\s+conductivity|\bece?\b|\be\.\s?c\b\.?"),
    ("ph", r"\bp\s?h[se]?\b(?!\.?\s*(?:no\b|#|number))"),
]
LABEL_RE = re.compile("|".join(f"(?P<{f}>{p})" for f, p in LABELS))
UNIT = {"om_pct": "%", "oc_pct": "%", "n_total_pct": "%", "p_mgkg": "mg/kg", "k_mgkg": "mg/kg", "zn_mgkg": "mg/kg",
        "fe_mgkg": "mg/kg", "mn_mgkg": "mg/kg", "cu_mgkg": "mg/kg", "b_mgkg": "mg/kg", "sat_pct": "%", "esp": "%",
        "cec": "cmol/kg", "gypsum_req_t_acre": "t/acre", "rsc": "me/L", "ec_iw": "uS/cm"}
# what a report can plausibly print; outside it the reading is treated as an OCR error (unreadable)
BOUNDS = {"ph": (0, 14), "ec": (0, 200), "om_pct": (0, 20), "oc_pct": (0, 12), "n_total_pct": (0, 1.5),
          "p_mgkg": (0, 500), "k_mgkg": (0, 3000), "zn_mgkg": (0, 100), "fe_mgkg": (0, 500), "mn_mgkg": (0, 300),
          "cu_mgkg": (0, 100), "b_mgkg": (0, 20), "sat_pct": (10, 100), "esp": (0, 100), "sar": (0, 200),
          "cec": (0, 100), "gypsum_req_t_acre": (0, 50), "rsc": (-50, 50), "ec_iw": (0, 20000), "sar_iw": (0, 100)}
SOIL_FIELDS = {"ph", "ec", "om_pct", "oc_pct", "p_mgkg", "k_mgkg", "sat_pct", "zn_mgkg", "b_mgkg", "esp", "sar",
               "gypsum_req_t_acre"}
METHOD_FIELD = {"ph": "ph_method", "p_mgkg": "p_method", "k_mgkg": "k_method"}
AUX_FIELDS = {"ph_method", "p_method", "k_method", "ec_unit"}

STRIP = re.compile(
    r"\([^)]*\)|1\s*:\s*(?:2\.5|10|1|2|5)\b|\d+\s*[-–]\s*\d+\s*cm|p2o5|k2o|nh4\s*oac|caso4|caco3|nahco3|ab[\s-]*dtpa"
    r"|mg\s*/\s*kg|mg\s*kg\s*-?\s*1|meq\s*/\s*l|me\s*/\s*l|cmol[a-z()+]*\s*/?\s*kg|ds\s*/?\s*m(?:-1)?|m?s\s*/\s*cm"
    r"|mmhos\s*/\s*cm|[µup]s\s*/\s*cm|ppm|tons?\s*/\s*acre|t\s*/\s*acre|[<>≤≥]\s*\d+(?:\.\d+)?"
    r"|\d+(?:\.\d+)?\s*[-–]\s*\d+(?:\.\d+)?|%")
NUM = re.compile(r"(?<![a-z0-9.])-?[0-9ol]+(?:[.,][0-9ol]+)?(?![a-z0-9])")
RECO = re.compile(r"recommend|kg\s*/\s*acre|per\s+acre|/\s*acre|\bbags?\b")
WATER_HDR = re.compile(r"\bwater\b")
SOIL_HDR = re.compile(r"\bsoil\b.*\b(?:analysis|report|test|result|sample)")
LAB = re.compile(r"laborator|\blab\b|institute|soil\s*(?:and|&)\s*water\s+testing|farm\s+advisory|testing\s+cent")
NOT_LAB = re.compile(r"(?:lab|ref|sample|serial|sr)\.?\s*(?:no|#|number)|incharge|in-charge|officer|chemist|signature"
                     r"|\b(?:dr|mr|mrs|ms)\.|:\s*\d")
LONG_DIGITS = re.compile(r"\d[\d\s-]{5,}\d")
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"), 1)}
DATES = [
    (re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?!\d)"), "dmy"),
    (re.compile(r"(?<!\d)(\d{4})[./-](\d{1,2})[./-](\d{1,2})(?!\d)"), "ymd"),
    (re.compile(r"(?<!\d)(\d{1,2})[\s.-]*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s.,-]*(\d{4})"), "dMy"),
    (re.compile(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})"), "Mdy"),
]
DATE_PRIORITY = ((re.compile(r"sampl|collect|drawn"), 0), (re.compile(r"receiv"), 1),
                 (re.compile(r"report|issue|print"), 3), (re.compile(r"date"), 2))


@dataclass
class Cell:
    text: str
    box: Optional[list] = None
    conf: Optional[float] = None


@dataclass
class Row:
    cells: list = field(default_factory=list)

    @property
    def text(self) -> str:
        return "  ".join(c.text for c in self.cells)

    @property
    def conf(self) -> float:
        cs = [c.conf for c in self.cells if c.conf is not None]
        return min(cs) if cs else DEFAULT_CONF

    def cell_at(self, offset: int) -> Cell:
        pos = 0
        for c in self.cells:
            pos += len(c.text) + 2
            if offset < pos:
                return c
        return self.cells[-1]


def _rows(lines: list[dict]) -> list[Row]:
    """Join ML Kit lines into table rows when boxes are given (>= 80 % of lines), else one line per row."""
    cells = [Cell(ln["text"], ln.get("box"), ln.get("confidence")) for ln in lines]
    boxed = [c for c in cells if c.box]
    if not cells or len(boxed) < 0.8 * len(cells):
        return [Row([c]) for c in cells]
    tol = 0.6 * statistics.median(max(c.box[3] - c.box[1], 1) for c in boxed)
    rows: list[tuple[float, Row]] = []
    for c in sorted(boxed, key=lambda c: (c.box[1] + c.box[3]) / 2):
        cy = (c.box[1] + c.box[3]) / 2
        if rows and abs(cy - rows[-1][0]) <= tol:
            rows[-1][1].cells.append(c)
        else:
            rows.append((cy, Row([c])))
    for _, r in rows:
        r.cells.sort(key=lambda c: c.box[0])
    return [r for _, r in rows] + [Row([c]) for c in cells if not c.box]


def _number(tok: str) -> tuple[Optional[float], bool]:
    """'8.o' -> (8.0, fixed=True). Comma + 3 digits is a thousands separator, other commas are decimals."""
    if not re.search(r"\d", tok):
        return None, False
    fixed = bool(re.search(r"[ol]", tok))
    t = tok.replace("o", "0").replace("l", "1")
    t = t.replace(",", "") if re.fullmatch(r"-?\d+,\d{3}", t) else t.replace(",", ".")
    try:
        return float(t), fixed
    except ValueError:
        return None, False


def _numbers(seg: str) -> list[tuple[float, bool, int]]:
    """(value, ocr_fixed, end offset) for each number left after units, methods, ranges and brackets are removed."""
    clean = STRIP.sub(lambda m: " " * len(m.group(0)), seg.lower())
    out = []
    for m in NUM.finditer(clean):
        v, fixed = _number(m.group(0))
        if v is not None:
            out.append((v, fixed, m.end()))
    return out


def _labels(low: str) -> list[tuple[str, int, int]]:
    out = []
    for m in LABEL_RE.finditer(low):
        if out and out[-1][0] == m.lastgroup:
            continue                                    # "Saturation Percentage (SP)" is one label
        out.append((m.lastgroup, m.start(), m.end()))
    return out


def _ec_unit(seg: str) -> Optional[str]:
    if re.search(r"[µup]s\s*/\s*cm|micro", seg):
        return "uS/cm"
    if re.search(r"mmhos", seg):
        return "mmhos/cm"
    if re.search(r"ms\s*/\s*cm", seg):
        return "mS/cm"
    if re.search(r"ds\s*/?\s*m", seg):
        return "dS/m"
    return None


def _method(f: str, text: str) -> Optional[str]:
    rules = {"ph": ((r"1\s*:\s*2\.5", "1:2.5"), (r"1\s*:\s*1\b", "1:1"), (r"paste|saturat|\bphs\b", "paste")),
             "p_mgkg": ((r"olsen|nahco3|bicarbonate", "olsen"), (r"ab[\s-]*dtpa", "ab_dtpa"), (r"bray", "bray")),
             "k_mgkg": ((r"ammonium\s+acetate|nh4\s*oac", "nh4oac"), (r"ab[\s-]*dtpa", "ab_dtpa"))}
    return next((v for rx, v in rules.get(f, ()) if re.search(rx, text)), None)


def _source(text: str, start: int = 0, end: Optional[int] = None) -> str:
    return LONG_DIGITS.sub("…", text[start:end].strip())[:80]


def _date(text: str) -> Optional[date]:
    low = text.lower()
    for rx, kind in DATES:
        for m in rx.finditer(low):
            g = m.groups()
            try:
                if kind == "dmy":
                    d = date(int(g[2]) + (2000 if len(g[2]) == 2 else 0), int(g[1]), int(g[0]))
                elif kind == "ymd":
                    d = date(int(g[0]), int(g[1]), int(g[2]))
                elif kind == "dMy":
                    d = date(int(g[2]), MONTHS[g[1]], int(g[0]))
                else:
                    d = date(int(g[2]), MONTHS[g[0]], int(g[1]))
            except ValueError:
                continue
            if date(2000, 1, 1) <= d <= date.today() + timedelta(days=1):
                return d
    return None


def _meta(rows: list[Row]) -> dict:
    lab_name, best = None, None
    for r in rows:
        low = r.text.lower()
        if lab_name is None and LAB.search(low) and not NOT_LAB.search(low) and len(re.findall(r"[a-z]{3,}", low)) >= 2:
            lab_name = re.sub(r"\s{2,}", " ", LONG_DIGITS.sub("", r.text)).strip(" :-|")[:200] or None
        d = _date(r.text)
        if d:
            pr = next((p for rx, p in DATE_PRIORITY if rx.search(low)), 4)
            if best is None or pr < best[0]:
                best = (pr, d)
    return {"lab_name": lab_name, "sample_date": best[1].isoformat() if best else None}


def _overlap(a: list, b: list) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0]))


class _Parser:
    def __init__(self, lines: list[dict]):
        self.rows = _rows(lines)
        self.low = [r.text.lower() for r in self.rows]
        self.everything = " ".join(self.low)
        self.fields: dict[str, dict] = {}
        self.warnings: list[dict] = []
        self.seen: set[str] = set()
        self.section = "soil"

    def field_for(self, f: str) -> Optional[str]:
        if self.section == "water":
            f = {"ec": "ec_iw", "sar": "sar_iw"}.get(f, f)
            return None if f == "ph" else f          # no water-pH field
        return f

    def put(self, f: str, value: Optional[float], conf: float, src: str, unit_text: str, method_text: str,
            second: Optional[float] = None) -> None:
        self.seen.add(f)
        if f in self.fields:
            return
        if value is not None and second is not None and second != value:
            self.warnings.append({"key": "pw_two_values", "params": {"name": {"k": f"res_{f}"}, "val": value}})
        lo, hi = BOUNDS.get(f, (float("-inf"), float("inf")))
        if value is None or not lo <= value <= hi:
            conf = min(conf, 0.3) if value is not None else 0.0
        unit = UNIT.get(f, "")
        if f in ("ec", "ec_iw"):
            u = _ec_unit(unit_text)
            if f == "ec":
                unit = u or "dS/m"
            elif u and u != "uS/cm" and value is not None:
                value = round(value * 1000, 1)       # dS/m, mS/cm, mmhos/cm -> uS/cm
        conf = round(conf, 2)
        ok = conf >= UNREADABLE
        self.fields[f] = {"value": value if ok else None, "unit": unit, "confidence": conf, "source_text": src}
        if not ok:
            return
        if f == "ec" and _ec_unit(unit_text):
            self.fields["ec_unit"] = {"value": unit, "unit": "", "confidence": conf, "source_text": src}
        m = _method(f, method_text) or _method(f, self.everything)
        if m:
            self.fields[METHOD_FIELD[f]] = {"value": m, "unit": "", "confidence": conf, "source_text": src}

    def data_rows(self, i: int) -> list[int]:
        out = []
        for k in range(i + 1, min(i + 5, len(self.rows))):
            if LABEL_RE.search(self.low[k]):
                break
            if _numbers(self.low[k]):
                out.append(k)
        return out[:2]

    def header(self, i: int, matches: list) -> None:
        """A row of labels; values in the next row(s): 0-15 cm first, a second depth only flags a warning."""
        row, low = self.rows[i], self.low[i]
        data = self.data_rows(i)
        by_box = (len(row.cells) > 1 and all(c.box for c in row.cells)
                  and len({id(row.cell_at(s)) for _, s, _ in matches}) == len(matches))

        def value_in(k: int, j: int, start: int):
            d = self.rows[k]
            if by_box and all(c.box for c in d.cells):
                h = row.cell_at(start)
                cand = max(d.cells, key=lambda c: _overlap(h.box, c.box))
                if _overlap(h.box, cand.box) <= 0:
                    return None
                nums = _numbers(cand.text)
                conf = min(h.conf if h.conf is not None else DEFAULT_CONF,
                           cand.conf if cand.conf is not None else DEFAULT_CONF)
                return (nums[0][0], nums[0][1], conf, cand.text) if nums else None
            nums = _numbers(self.low[k])
            if len(nums) != len(matches):
                return None
            return nums[j][0], nums[j][1], d.conf * ORDER_FACTOR, self.rows[k].text

        two_depths = False
        for j, (f0, start, end) in enumerate(matches):
            f = self.field_for(f0)
            if not f:
                continue
            nxt = matches[j + 1][1] if j + 1 < len(matches) else len(low)
            head = low[start:nxt]
            first = value_in(data[0], j, start) if data else None
            second = value_in(data[1], j, start) if len(data) > 1 else None
            if not first:
                self.put(f, None, 0.0, _source(row.text, start, nxt), head, head)
                continue
            v, fixed, conf, cell_text = first
            src = _source(row.text, start, nxt) + " … " + _source(cell_text)
            self.put(f, v, conf * (OCR_FIX_FACTOR if fixed else 1), src, head, head)
            two_depths = two_depths or bool(second and second[0] != v)
        if two_depths and not any(w["key"] == "pw_two_depths" for w in self.warnings):
            self.warnings.append({"key": "pw_two_depths", "params": {}})

    def inline(self, i: int, matches: list) -> None:
        row, low = self.rows[i], self.low[i]
        for j, (f0, start, end) in enumerate(matches):
            f = self.field_for(f0)
            if not f:
                continue
            nxt = matches[j + 1][1] if j + 1 < len(matches) else len(low)
            seg = low[end:nxt]
            nums = _numbers(seg)
            conf = row.conf
            src = _source(row.text, start, end + (nums[0][2] if nums else len(seg)))
            if not nums and j == len(matches) - 1 and i + 1 < len(self.rows) and not LABEL_RE.search(self.low[i + 1]):
                below = _numbers(self.low[i + 1])     # value on the next line (no boxes)
                if below:
                    nums = below
                    conf = min(conf, self.rows[i + 1].conf) * NEXT_LINE_FACTOR
                    src = _source(row.text, start, end) + " " + _source(self.rows[i + 1].text, 0, below[0][2])
            if not nums:
                self.put(f, None, 0.0, src, seg, low[start:nxt])
                continue
            v, fixed, _ = nums[0]
            second = nums[1][0] if len(nums) > 1 else None
            self.put(f, v, conf * (OCR_FIX_FACTOR if fixed else 1), src, seg, low[start:nxt], second)

    def run(self) -> dict:
        for i, low in enumerate(self.low):
            matches = _labels(low)
            if not matches:
                if not _numbers(low):
                    if WATER_HDR.search(low) and not re.search(r"\bsoil\b", low):
                        self.section = "water"
                    elif SOIL_HDR.search(low):
                        self.section = "soil"
                continue
            if RECO.search(low):                       # fertiliser recommendations, not lab values
                matches = [m for m in matches if m[0] == "gypsum_req_t_acre"]
                if not matches:
                    continue
            segs = [low[e:(matches[j + 1][1] if j + 1 < len(matches) else len(low))]
                    for j, (_, _, e) in enumerate(matches)]
            if len(matches) >= 2 and not any(_numbers(s) for s in segs):
                self.header(i, matches)
            else:
                self.inline(i, matches)
        found = self.seen & SOIL_FIELDS
        is_soil = len(found) >= 2 or (len(found) == 1 and "soil" in self.everything)
        if not is_soil:
            self.warnings.append({"key": "pw_not_soil", "params": {}})
        values = [k for k in self.fields if k not in AUX_FIELDS]
        return {
            "is_soil_report": is_soil,
            "fields": self.fields,
            "low_confidence": [k for k in values if UNREADABLE <= self.fields[k]["confidence"] < LOW],
            "unreadable": [k for k in values if self.fields[k]["confidence"] < UNREADABLE],
            "meta": _meta(self.rows),
            "warning_msgs": self.warnings,
        }


def parse(lines: list[dict]) -> dict:
    """lines = [{"text", "confidence"?, "box"?: [left, top, right, bottom]}] as ML Kit gives them.
    -> {"is_soil_report", "fields": {field: {"value", "unit", "confidence", "source_text"}}, "low_confidence",
        "unreadable", "meta": {"lab_name", "sample_date"}, "warning_msgs": [{"key", "params"}]}"""
    return _Parser(lines).run()
