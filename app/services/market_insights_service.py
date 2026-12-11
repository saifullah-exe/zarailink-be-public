"""Market Insights (Module 6) + Market Intelligence & Forecasting (Module 7).

Data: daily AMIS.pk wholesale prices (see amis_client), stored per market in commodity_prices at
Rs/maund. A region's daily price is the MEDIAN across its reporting markets: some AMIS markets
report the same commodity at a very different level (grade/unit mismatch, e.g. a few potato markets
sit at ~1/4 of the rest), and which markets report changes day to day, so a mean jumps around.
"Punjab" = every Punjab market. Forecasts are Punjab-level only (single districts are too sparse).
"""
import asyncio
import csv
import io
import json
import logging
import statistics
from datetime import date, datetime, time, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import (MARKET_FORECAST_KEY, MARKET_KEY, TTL_MARKET, cache_delete_pattern,
                            cache_get, cache_set)
from app.models.commodity_price import CommodityPrice
from app.models.listing import Listing
from app.services.listing_rules import open_for_sale, canonical_crop
from app.models.market_forecast import MarketForecast
from app.models.negotiation_thread import NegotiationThread
from app.models.user import User
from app.services import amis_client as amis
from app.services import price_forecast as pf
from app.services.amis_markets import PUNJAB_DISTRICTS

log = logging.getLogger(__name__)

PUNJAB = "Punjab"
CROPS = {crop.lower(): (cmd, crop, variety) for cmd, (crop, variety) in amis.TRACKED.items()}
PERIOD_DAYS = {"24h": 2, "7d": 7, "30d": 30}  # AMIS is daily: "24h" = latest day vs the one before
MIN_COMPARE_POINTS = 5          # SDS FR6.3 "Insufficient Data" below this
MIN_LISTINGS_PER_REGION = 5     # SDS FR7.3: smaller regions are folded into "Other"
STALE_AFTER = timedelta(hours=24)
INGEST_CONCURRENCY = 6
FETCH_DEADLINE_SEC = 110        # per commodity/day, keeps the cron inside Vercel's 300s
HISTORY_DAYS = 3 * 365          # forecast training window
# ponytail: fixed floor; Sundays/holidays often have 1-2 markets whose median is noise. Make it
# relative to each crop's typical market count if crops with few markets lose too many days.
MIN_MARKETS_FOR_MODEL = 3


def pk_today() -> date:
    return (datetime.utcnow() + timedelta(hours=5)).date()


def crop_or_404(crop_type: str) -> tuple[int, str, str]:
    hit = CROPS.get(crop_type.strip().lower())
    if not hit:
        raise HTTPException(404, f"Unknown crop_type. Use one of: {', '.join(c for _, c, _ in CROPS.values())}")
    return hit


def _day(dt: datetime) -> date:
    return dt.date() if isinstance(dt, datetime) else dt


# ─── Ingest (cron + backfill) ───────────────────────────────────────────────

async def _fetch_all(days: list[date]) -> list[tuple[int, date, Optional[list[amis.MarketPrice]]]]:
    sem = asyncio.Semaphore(INGEST_CONCURRENCY)

    async def one(cmd: int, day: date):
        async with sem:
            try:
                async with amis.new_client() as client:
                    _, rows = await asyncio.wait_for(amis.fetch_prices(client, cmd, day), FETCH_DEADLINE_SEC)
                return cmd, day, rows
            except Exception as e:  # one dead commodity must not sink the whole run
                log.warning("AMIS fetch failed cmd=%s day=%s: %r", cmd, day, e)
                return cmd, day, None

    return await asyncio.gather(*(one(cmd, d) for cmd in amis.TRACKED for d in days))


async def _recent_by_city(db: AsyncSession, crop_type: str, day: date) -> dict[str, list[float]]:
    since = datetime.combine(day - timedelta(days=30), time())
    rows = (await db.execute(
        select(CommodityPrice.city, CommodityPrice.price_pkr)
        .where(CommodityPrice.crop_type == crop_type, CommodityPrice.recorded_at >= since,
               CommodityPrice.recorded_at < datetime.combine(day, time())))).all()
    out: dict[str, list[float]] = {}
    for city, price in rows:
        out.setdefault(city, []).append(price)
    return out


async def ingest_prices(db: AsyncSession, days: list[date]) -> dict:
    """Scrape every tracked commodity for `days` and insert new rows. Idempotent. Caller commits."""
    fetched = await _fetch_all(days)
    stats = {"inserted": 0, "anomalies": 0, "failed_fetches": 0, "days": [d.isoformat() for d in days]}
    for cmd, day, rows in fetched:
        if rows is None:
            stats["failed_fetches"] += 1
            continue
        crop_type, variety = amis.TRACKED[cmd]
        history = await _recent_by_city(db, crop_type, day)
        peer_median = statistics.median(r.fqp for r in rows) * amis.PER_MAUND if rows else 0
        values = []
        for r in rows:
            price = round(r.fqp * amis.PER_MAUND, 2)
            if pf.is_anomaly(price, history.get(r.city, []), peer_median):
                log.warning("AMIS anomaly skipped: %s %s %s Rs%s/maund", crop_type, r.city, day, price)
                stats["anomalies"] += 1
                continue
            values.append({
                "crop_type": crop_type, "variety": variety, "region": r.district, "city": r.city,
                "price_pkr": price,
                "price_min": round(r.price_min * amis.PER_MAUND, 2) if r.price_min is not None else None,
                "price_max": round(r.price_max * amis.PER_MAUND, 2) if r.price_max is not None else None,
                "unit": "maund", "source": "amis", "recorded_at": datetime.combine(day, time()),
            })
        if values:
            res = await db.execute(pg_insert(CommodityPrice).values(values)
                                   .on_conflict_do_nothing(constraint="uq_prices_crop_variety_city_day"))
            stats["inserted"] += res.rowcount or 0
    if stats["inserted"]:
        await cache_delete_pattern("market:*")
    return stats


# ─── Price series helpers ───────────────────────────────────────────────────

def _median(col):
    return func.percentile_cont(0.5).within_group(col)


def _region_filter(stmt, district: Optional[str]):
    if district:
        return stmt.where(func.lower(CommodityPrice.region) == district.strip().lower())
    return stmt.where(CommodityPrice.region.in_(sorted(PUNJAB_DISTRICTS)))


async def _latest_day(db: AsyncSession, crop_type: str, district: Optional[str] = None) -> Optional[date]:
    stmt = _region_filter(select(func.max(CommodityPrice.recorded_at))
                          .where(CommodityPrice.crop_type == crop_type), district)
    latest = (await db.execute(stmt)).scalar()
    return _day(latest) if latest else None


async def _daily(db: AsyncSession, crop_type: str, start: date, end: date, district: Optional[str] = None):
    """[(day, median, min, max, markets)] across the district's (or Punjab's) markets."""
    stmt = _region_filter(
        select(CommodityPrice.recorded_at, _median(CommodityPrice.price_pkr),
               func.min(func.coalesce(CommodityPrice.price_min, CommodityPrice.price_pkr)),
               func.max(func.coalesce(CommodityPrice.price_max, CommodityPrice.price_pkr)),
               func.count())
        .where(CommodityPrice.crop_type == crop_type,
               CommodityPrice.recorded_at >= datetime.combine(start, time()),
               CommodityPrice.recorded_at <= datetime.combine(end, time()))
        .group_by(CommodityPrice.recorded_at).order_by(CommodityPrice.recorded_at), district)
    return [(_day(d), round(a, 2), round(lo, 2), round(hi, 2), n) for d, a, lo, hi, n in (await db.execute(stmt)).all()]


async def _punjab_points(db: AsyncSession, crop_type: str, days: int) -> dict[date, float]:
    end = await _latest_day(db, crop_type)
    if not end:
        return {}
    rows = await _daily(db, crop_type, end - timedelta(days=days - 1), end)
    return {d: a for d, a, _, _, n in rows if n >= MIN_MARKETS_FOR_MODEL}


async def _cached(key: str, build):
    hit = await cache_get(key)
    if hit:
        return json.loads(hit)
    data = await build()
    await cache_set(key, json.dumps(data, default=str), TTL_MARKET)
    return data


# ─── Module 6 ───────────────────────────────────────────────────────────────

async def commodities(db: AsyncSession) -> list[dict]:
    rows = dict((await db.execute(
        select(CommodityPrice.crop_type, func.max(CommodityPrice.recorded_at))
        .group_by(CommodityPrice.crop_type))).all())
    return [{"crop_type": crop, "amis_name": variety, "latest_data_date": _day(rows[crop]) if crop in rows else None}
            for _, crop, variety in CROPS.values()]


async def price_trend(db: AsyncSession, crop_type: str, district: Optional[str], period: str) -> dict:
    _, crop, _ = crop_or_404(crop_type)

    async def build():
        end = await _latest_day(db, crop, district)
        points = await _daily(db, crop, end - timedelta(days=PERIOD_DAYS[period] - 1), end, district) if end else []
        return {
            "crop_type": crop, "region": district or PUNJAB, "period": period, "unit": "PKR/maund",
            "data_as_of": end, "is_stale": end is None or end < pk_today() - timedelta(days=1),
            "change_pct": pf.change_pct(points[0][1], points[-1][1]) if len(points) > 1 else None,
            "points": [{"date": d, "median_price": a, "min_price": lo, "max_price": hi, "markets": n}
                       for d, a, lo, hi, n in points],
        }

    return await _cached(MARKET_KEY.format(crop_type=crop.lower(), district=(district or PUNJAB).lower(), period=period), build)


async def price_compare(db: AsyncSession, crop_type: str, regions: list[str], period: str) -> dict:
    _, crop, _ = crop_or_404(crop_type)
    if not 1 <= len(regions) <= 3:
        raise HTTPException(422, "Pick 1 to 3 regions")
    end = await _latest_day(db, crop)
    out = []
    for region in regions:
        median, n = (await db.execute(_region_filter(
            select(_median(CommodityPrice.price_pkr), func.count())
            .where(CommodityPrice.crop_type == crop,
                   CommodityPrice.recorded_at >= datetime.combine(end - timedelta(days=PERIOD_DAYS[period] - 1), time()),
                   CommodityPrice.recorded_at <= datetime.combine(end, time())), region))).one() if end else (None, 0)
        enough = n >= MIN_COMPARE_POINTS
        out.append({"region": region, "data_points": n, "insufficient_data": not enough,
                    "median_price": round(median, 2) if enough else None})
    return {"crop_type": crop, "period": period, "unit": "PKR/maund", "data_as_of": end, "regions": out}


async def listing_summary(db: AsyncSession) -> list[dict]:
    crop = func.initcap(func.trim(Listing.crop_type))
    rows = (await db.execute(
        select(crop, func.count(), func.avg(Listing.unit_price_pkr), func.min(Listing.unit_price_pkr),
               func.max(Listing.unit_price_pkr))
        .where(open_for_sale()).group_by(crop).order_by(func.count().desc()))).all()  # same rule as the market
    merged: dict = {}  # Corn and Maize are one crop
    for c, n, a, lo, hi in rows:
        m = merged.setdefault(canonical_crop(c), [0, 0.0, lo, hi])
        m[0], m[1], m[2], m[3] = m[0] + n, m[1] + a * n, min(m[2], lo), max(m[3], hi)
    return [{"crop_type": c, "active_listings": n, "avg_price": round(tot / n, 2), "min_price": lo, "max_price": hi}
            for c, (n, tot, lo, hi) in sorted(merged.items(), key=lambda kv: -kv[1][0])]


async def demand_map(db: AsyncSession, crop_type: Optional[str]) -> dict:
    """Supply = active listings per farmer district; demand = open negotiation threads on them."""
    district = func.coalesce(func.nullif(func.initcap(func.trim(User.district)), ""), "Unknown")
    threads = (select(NegotiationThread.listing_id, func.count().label("n"))
               .where(NegotiationThread.status == "active").group_by(NegotiationThread.listing_id).subquery())
    stmt = (select(district, func.count(Listing.id), func.coalesce(func.sum(threads.c.n), 0))
            .join(User, Listing.farmer_id == User.id)
            .outerjoin(threads, threads.c.listing_id == Listing.id)
            .where(open_for_sale()).group_by(district))
    if crop_type:
        stmt = stmt.where(func.lower(Listing.crop_type).contains(crop_type.strip().lower()))
    regions, other = [], {"listings": 0, "demand": 0}
    for name, listings, demand in (await db.execute(stmt)).all():
        if listings < MIN_LISTINGS_PER_REGION or name == "Unknown":
            other["listings"] += listings
            other["demand"] += int(demand)
        else:
            regions.append({"district": name, "listings": listings, "demand": int(demand)})
    if other["listings"]:
        regions.append({"district": "Other", **other})
    top = max((r["demand"] for r in regions), default=0)
    for r in regions:  # heat-map gradient relative to the busiest region (SDS: green/amber/red)
        share = r["demand"] / top if top else 0
        r["level"] = "high" if share > 2 / 3 else "moderate" if share > 1 / 3 else "low"
    return {"crop_type": crop_type, "generated_at": datetime.utcnow(),
            "regions": sorted(regions, key=lambda r: -r["demand"])}


async def report_csv(db: AsyncSession, crop_types: list[str], start: date, end: date) -> str:
    if end < start or (end - start).days > 366:
        raise HTTPException(422, "Date range must be 0-366 days, from <= to")
    crops = [crop_or_404(c)[1] for c in crop_types] or [c for _, c, _ in CROPS.values()]
    buf = io.StringIO()
    w = csv.writer(buf)
    # price rows: median/min/max over the district's markets that day; listings rows: avg asking price
    w.writerow(["section", "date", "crop_type", "region", "price_pkr_per_maund", "min_price", "max_price", "count"])
    for crop in crops:
        rows = (await db.execute(
            select(CommodityPrice.recorded_at, CommodityPrice.region, _median(CommodityPrice.price_pkr),
                   func.min(CommodityPrice.price_pkr), func.max(CommodityPrice.price_pkr), func.count())
            .where(CommodityPrice.crop_type == crop,
                   CommodityPrice.recorded_at >= datetime.combine(start, time()),
                   CommodityPrice.recorded_at <= datetime.combine(end, time()))
            .group_by(CommodityPrice.recorded_at, CommodityPrice.region)
            .order_by(CommodityPrice.recorded_at, CommodityPrice.region))).all()
        for d, region, a, lo, hi, n in rows:
            w.writerow(["price", _day(d), crop, region, round(a, 2), lo, hi, n])
    for s in await listing_summary(db):
        w.writerow(["listings", "", s["crop_type"], "", s["avg_price"], s["min_price"], s["max_price"], s["active_listings"]])
    for r in (await demand_map(db, None))["regions"]:
        w.writerow(["demand", "", "", r["district"], "", "", "", r["demand"]])
    return buf.getvalue()


# ─── Module 7 ───────────────────────────────────────────────────────────────

async def run_forecasts(db: AsyncSession) -> dict:
    """Refit every tracked crop's Punjab model and upsert its next 30 days. Caller commits."""
    done, skipped = [], []
    for _, crop, _ in CROPS.values():
        points = await _punjab_points(db, crop, HISTORY_DAYS)
        try:
            fc = await asyncio.to_thread(pf.forecast, points)  # CPU-bound fit off the event loop
        except pf.InsufficientData as e:
            skipped.append({"crop_type": crop, "reason": str(e)})
            continue
        rows = [{"crop_type": crop, "region": PUNJAB, "forecast_date": p.day, "predicted_price_low": p.low,
                 "predicted_price_high": p.high, "confidence": pf.INTERVAL, "model_version": pf.MODEL_VERSION}
                for p in fc]
        stmt = pg_insert(MarketForecast).values(rows)
        await db.execute(stmt.on_conflict_do_update(
            constraint="uq_forecasts_crop_region_date",
            set_={"predicted_price_low": stmt.excluded.predicted_price_low,
                  "predicted_price_high": stmt.excluded.predicted_price_high,
                  "confidence": stmt.excluded.confidence, "model_version": stmt.excluded.model_version,
                  "created_at": func.now()}))
        done.append(crop)
    await cache_delete_pattern("market:forecast:*")
    return {"forecasted": done, "skipped": skipped}


async def _latest_run(db: AsyncSession, crop: str) -> list[MarketForecast]:
    newest = (select(func.max(MarketForecast.created_at))
              .where(MarketForecast.crop_type == crop, MarketForecast.region == PUNJAB).scalar_subquery())
    return list((await db.execute(
        select(MarketForecast).where(MarketForecast.crop_type == crop, MarketForecast.region == PUNJAB,
                                     MarketForecast.created_at == newest)
        .order_by(MarketForecast.forecast_date))).scalars())


async def price_forecast(db: AsyncSession, crop_type: str) -> dict:
    _, crop, _ = crop_or_404(crop_type)

    async def build():
        rows = await _latest_run(db, crop)
        if not rows:
            raise HTTPException(404, f"No forecast yet for {crop} (needs {pf.MIN_POINTS_FORECAST}+ days of prices)")
        recent = await _punjab_points(db, crop, 14)  # same thin-day filter the model saw
        base = max(recent) if recent else None
        current = recent[base] if base else None
        points = [{"date": r.forecast_date, "mean": round((r.predicted_price_low + r.predicted_price_high) / 2, 2),
                   "low": r.predicted_price_low, "high": r.predicted_price_high} for r in rows]

        def at(i):
            return points[min(i, len(points)) - 1]

        return {"crop_type": crop, "region": PUNJAB, "unit": "PKR/maund", "model_version": rows[0].model_version,
                "confidence": rows[0].confidence, "generated_at": rows[0].created_at, "based_on_data_until": base,
                "current_price": current, "next_week": at(7), "next_month": at(30), "points": points}

    data = await _cached(MARKET_FORECAST_KEY.format(crop_type=crop.lower()), build)
    generated = datetime.fromisoformat(str(data["generated_at"]))
    data["is_stale"] = datetime.utcnow() - generated > STALE_AFTER
    data["warning"] = "Forecast is more than 24 hours old" if data["is_stale"] else None
    return data


async def recommendation(db: AsyncSession, crop_type: str) -> dict:
    fc = await price_forecast(db, crop_type)
    current, week = fc["current_price"], fc["next_week"]["mean"]
    seller, buyer = pf.signals(current, week)
    pct = pf.change_pct(current, week)
    move = "rise" if pct > 0 else "fall"
    first = await _first_day(db, fc["crop_type"])
    return {
        "crop_type": fc["crop_type"], "seller_signal": seller, "buyer_signal": buyer,
        "predicted_change_pct_7d": pct, "current_price": current, "predicted_price_7d": week,
        "rationale": (f"Punjab {fc['crop_type']} prices are forecast to {move} {abs(pct)}% over the next 7 days "
                      f"(Rs {current} -> Rs {week}/maund, {int(fc['confidence'] * 100)}% range "
                      f"Rs {fc['next_week']['low']}-{fc['next_week']['high']}). Signals flip beyond "
                      f"±{pf.SIGNAL_THRESHOLD_PCT}%."),
        "data_period": {"from": first, "to": fc["based_on_data_until"]},
        "generated_at": fc["generated_at"], "is_stale": fc["is_stale"], "warning": fc["warning"],
    }


async def _first_day(db: AsyncSession, crop: str) -> Optional[date]:
    first = (await db.execute(select(func.min(CommodityPrice.recorded_at))
                              .where(CommodityPrice.crop_type == crop))).scalar()
    return _day(first) if first else None


async def risk_analysis(db: AsyncSession, crop_type: str) -> dict:
    _, crop, _ = crop_or_404(crop_type)
    points = await _punjab_points(db, crop, 60)
    prices = [points[d] for d in sorted(points)][-pf.MIN_POINTS_RISK:]
    base = {"crop_type": crop, "region": PUNJAB, "data_points": len(prices)}
    if len(prices) < pf.MIN_POINTS_RISK:
        return {**base, "insufficient_data": True, "risk_level": None, "volatility_pct": None, "factors": [],
                "message": "Insufficient data for reliable analysis, check back later."}
    vol = pf.volatility_pct(prices)
    factors = [f"30-day price volatility {vol}%",
               f"Price moved {pf.change_pct(prices[0], prices[-1])}% across the last {len(prices)} trading days"]
    rows = await _latest_run(db, crop)
    if len(rows) >= 7:
        wk = rows[6]
        mid = (wk.predicted_price_low + wk.predicted_price_high) / 2
        factors.append(f"7-day forecast range ±{round((wk.predicted_price_high - wk.predicted_price_low) / 2 / mid * 100, 1)}%")
    return {**base, "insufficient_data": False, "risk_level": pf.risk_level(vol), "volatility_pct": vol,
            "factors": factors, "message": None}
