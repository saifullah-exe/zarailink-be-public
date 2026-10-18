"""Pure unit tests for Market Insights / Forecasting: no DB, no network, no Redis."""
import math
from datetime import date, timedelta

import pytest

from app.services import amis_client as amis
from app.services import price_forecast as pf

# Real rows captured from amis.pk ViewPrices.aspx?searchType=0&commodityId=3 on 2026-10-18 (Karachi row
# hand-made: a market outside the Punjab district map, with a comma in the price).
PAGE = (
    '<td style="border-right: 1px solid black;font-family:verdana;">&nbsp;Dated:18-10-2026</td>'
    '<tr style="font-family:verdana;"><td style="border-right: 1px solid black;">&nbsp;<b>1&nbsp<a href=\'http://www.amis.pk/ViewPrices.aspx?searchType=1&commodityId=1\'>Lahore</a></b></td><td style="border-right: 1px solid black;">&nbsp; <a href="http://www.amis.pk/reports/CommodityChart.aspx?cmd=3&city=1">Graph</a></td><td style="border-right: 1px solid black;">&nbsp;30500</td><td style="border-right: 1px solid black;">&nbsp;30500</td><td style="border-right: 1px solid black;">&nbsp;30500</td><td>&nbsp;-</td></tr>'
    '<tr style="background-color:#CCCCCC;font-family:verdana;"><td style="border-right: 1px solid black;">&nbsp;<b>2&nbsp<a href=\'http://www.amis.pk/ViewPrices.aspx?searchType=1&commodityId=5\'>Sargodha</a></b></td><td style="border-right: 1px solid black;">&nbsp; <a href="http://www.amis.pk/reports/CommodityChart.aspx?cmd=3&city=5">Graph</a></td><td style="border-right: 1px solid black;">&nbsp;-</td><td style="border-right: 1px solid black;">&nbsp;-</td><td style="border-right: 1px solid black;">&nbsp;-</td><td>&nbsp;-</td></tr>'
    '<tr style="font-family:verdana;"><td style="border-right: 1px solid black;">&nbsp;<b>3&nbsp<a href=\'http://www.amis.pk/ViewPrices.aspx?searchType=1&commodityId=999\'>Karachi</a></b></td><td style="border-right: 1px solid black;">&nbsp; <a href="http://www.amis.pk/reports/CommodityChart.aspx?cmd=3&city=999">Graph</a></td><td style="border-right: 1px solid black;">&nbsp;31,000</td><td style="border-right: 1px solid black;">&nbsp;33,000</td><td style="border-right: 1px solid black;">&nbsp;-</td><td>&nbsp;-</td></tr>'
)


def test_parse_prices():
    assert amis.page_date(PAGE) == date(2026, 10, 18)
    rows = amis.parse_prices(PAGE)
    assert [(r.city, r.fqp) for r in rows] == [("Lahore", 30500.0), ("Karachi", 32000.0)]  # "-" row dropped
    assert rows[0].district == "Lahore" and rows[0].price_min == 30500.0
    assert rows[1].district == "Karachi"  # unmapped market falls back to its own name
    assert amis.page_date("<html>no date</html>") is None


def test_anomaly_filter():
    hist = [2300.0 + (i % 5) * 10 for i in range(20)]
    assert not pf.is_anomaly(2330, hist, 2320)
    assert pf.is_anomaly(4000, hist, 2320)              # off its own history AND off today's peers
    assert not pf.is_anomaly(4000, hist, 3900)          # market-wide spike (every market moved): keep it
    assert not pf.is_anomaly(4000, hist[:5], 2320)      # too little history to judge
    assert not pf.is_anomaly(9999, [2300.0] * 15, 2300)  # flat history: stdev 0, never flags


def test_risk_buckets_and_volatility():
    assert pf.risk_level(9.99) == "low"
    assert pf.risk_level(10) == pf.risk_level(25) == "medium"
    assert pf.risk_level(25.01) == "high"
    assert pf.volatility_pct([100.0] * 30) == 0.0
    # 110,100,110,... : 29 log returns alternating -a,+a (a = ln 1.1); sample stdev ~= a * sqrt(29/28)
    swing = [100.0 if i % 2 else 110.0 for i in range(30)]
    expected = math.log(1.1) * math.sqrt(29 / 28) * math.sqrt(30) * 100
    assert pf.volatility_pct(swing) == pytest.approx(expected, rel=0.01)
    assert pf.risk_level(pf.volatility_pct(swing)) == "high"


def test_signals():
    assert pf.signals(100, 104) == ("hold", "buy_now")
    assert pf.signals(100, 96) == ("sell_now", "wait")
    assert pf.signals(100, 102) == ("neutral", "neutral")
    assert pf.change_pct(200, 210) == 5.0


def test_fill_daily_forward_fills_gaps():
    d = date(2026, 1, 1)
    assert pf.fill_daily({d: 1.0, d + timedelta(days=3): 4.0}) == [
        (d, 1.0), (d + timedelta(days=1), 1.0), (d + timedelta(days=2), 1.0), (d + timedelta(days=3), 4.0)]


def test_forecast_shape_and_intervals():
    start = date(2026, 1, 1)
    pts = {start + timedelta(days=i): 2300 + 2 * i + (15 if i % 3 else -15) for i in range(90) if i % 4}
    fc = pf.forecast(pts)
    last = max(pts)
    assert len(fc) == pf.HORIZON_DAYS
    assert fc[0].day == last + timedelta(days=1) and fc[-1].day == last + timedelta(days=30)
    assert all(0 <= p.low <= p.mean <= p.high for p in fc)
    assert fc[-1].high - fc[-1].low >= fc[0].high - fc[0].low  # uncertainty grows with horizon
    assert fc[6].mean > 2300  # follows the upward trend
    with pytest.raises(pf.InsufficientData):
        pf.forecast(dict(list(pts.items())[:10]))
