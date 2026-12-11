"""Scraper for AMIS.pk (Punjab Agriculture Marketing Information Service) wholesale prices.

AMIS has no API. Its ViewPrices page is ASP.NET WebForms:
- `?searchType=0&commodityId=<id>` lists one commodity across every market for the server's today.
- For a past date, POST the page's hidden fields back with DateTextBox + the "Show prices" button.
Prices are Rs/100kg (Min, Max, FQP = fair-quality price). "-" means the market didn't report.
The site is slow (cold GETs of 55-90s seen) and sometimes times out, hence the long timeout + retries.
"""
import html
import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

import httpx

from app.services.amis_markets import MARKET_DISTRICT

BASE_URL = "http://www.amis.pk/ViewPrices.aspx"
TIMEOUT = httpx.Timeout(120.0, connect=30.0)
RETRIES = 2
HEADERS = {"User-Agent": "Mozilla/5.0 (ZaraiLink market-insights)"}
PER_MAUND = 0.4  # Rs/100kg -> Rs/maund (40kg), the unit listings use

# AMIS commodity id -> (our crop_type, AMIS commodity name stored as `variety`). All priced per 100kg.
TRACKED = {
    1: ("Wheat", "Wheat"),
    3: ("Rice Basmati", "Rice Basmati Super (New)"),
    4: ("Rice IRRI", "Rice (IRRI)"),
    5: ("Paddy Basmati", "Paddy Basmati"),
    6: ("Paddy IRRI", "Paddy (IRRI)"),
    49: ("Cotton", "Seed Cotton(Phutti)"),
    17: ("Maize", "Maize"),
    7: ("Sugar", "Sugar"),
    21: ("Potato", "Potato Fresh"),
    23: ("Onion", "Onion"),
    26: ("Tomato", "Tomato"),
    9: ("Gram", "Gram Black Bareek"),
    11: ("Moong", "Moong"),
    13: ("Mash", "Mash"),
    15: ("Masoor", "Masoor Whole(local)"),
    117: ("Canola", "Canola"),
    # AMIS's only cane line is گنڈیری (peeled chewing cane, fruit market): Rs 1,700-4,800/maund,
    # several times the mill rate. Added at the evaluator's request; the variety name says what it is.
    125: ("Sugarcane", "Sugarcane (Gandheri)"),
}

HIDDEN_RE = re.compile(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"')
DATED_RE = re.compile(r"Dated:\s*(\d{2})-(\d{2})-(\d{4})")
# One market row: city link, "Graph" cell, then Min / Max / FQP cells. Stays inside one <tr>.
ROW_RE = re.compile(
    r"searchType=1&(?:amp;)?commodityId=(\d+)'>([^<]+)</a>(?:(?!</tr>).)*?Graph</a>\s*</td>"
    r"\s*<td[^>]*>&nbsp;([^<]*)</td>\s*<td[^>]*>&nbsp;([^<]*)</td>\s*<td[^>]*>&nbsp;([^<]*)</td>",
    re.S,
)


class AmisError(Exception):
    pass


@dataclass(frozen=True)
class MarketPrice:
    city_id: int
    city: str
    price_min: Optional[float]
    price_max: Optional[float]
    fqp: float  # Rs/100kg

    @property
    def district(self) -> str:
        return MARKET_DISTRICT.get(self.city_id, self.city)


def _num(cell: str) -> Optional[float]:
    cell = cell.replace(",", "").strip()
    try:
        return float(cell)
    except ValueError:
        return None  # "-"


def page_date(page: str) -> Optional[date]:
    m = DATED_RE.search(page)
    return date(int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None


def parse_prices(page: str) -> list[MarketPrice]:
    out = []
    for city_id, city, lo, hi, fqp in ROW_RE.findall(page):
        lo, hi, fqp = _num(lo), _num(hi), _num(fqp)
        if fqp is None and lo is not None and hi is not None:
            fqp = (lo + hi) / 2
        if fqp:  # skip unreported and zero rows
            out.append(MarketPrice(int(city_id), html.unescape(city).strip(), lo, hi, fqp))
    return out


async def _request(client: httpx.AsyncClient, method: str, url: str, **kw) -> str:
    for attempt in range(RETRIES + 1):
        try:
            r = await client.request(method, url, **kw)
            r.raise_for_status()
            return r.text
        except httpx.HTTPError:
            if attempt == RETRIES:
                raise


async def fetch_prices(client: httpx.AsyncClient, commodity_id: int,
                       day: Optional[date] = None) -> tuple[date, list[MarketPrice]]:
    """Prices for one commodity on `day` (default: AMIS's today). Use one client per call: the
    postback rides on the GET's session, and ASP.NET serializes requests within a session."""
    url = f"{BASE_URL}?searchType=0&commodityId={commodity_id}"
    page = await _request(client, "GET", url)
    if day and page_date(page) != day:
        form = {k: html.unescape(v) for k, v in HIDDEN_RE.findall(page)}
        form["ctl00$cphPage$DateTextBox"] = day.strftime("%m/%d/%Y")
        form["ctl00$cphPage$ReminderButton"] = "Show prices"
        page = await _request(client, "POST", url, data=form)
    got = page_date(page)
    if got is None or (day and got != day):
        raise AmisError(f"commodity {commodity_id}: asked for {day}, page shows {got}")
    return got, parse_prices(page)


def new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS, follow_redirects=True)
