"""Pure forecasting, signal, risk and anomaly logic for Market Intelligence (Module 7). No DB, no network.

Model: statsmodels ETS (exponential smoothing, additive error + damped additive trend). With two
full years of daily history it adds a yearly additive seasonal term, i.e. Holt-Winters. Prediction
intervals come straight from the ETS state-space model.
"""
import math
import statistics
import warnings
from dataclasses import dataclass
from datetime import date, timedelta

MODEL_VERSION = "ets-v1"
INTERVAL = 0.8                # 80% prediction interval -> market_forecasts.confidence
HORIZON_DAYS = 30
MIN_POINTS_FORECAST = 30      # observed days needed before we forecast at all
SEASONAL_MIN_DAYS = 730       # Holt-Winters seasonality needs two full yearly cycles
MIN_POINTS_RISK = 30          # SDS FR7.4: fewer -> "insufficient data"
RISK_LOW_PCT, RISK_HIGH_PCT = 10.0, 25.0  # SDS FR7.4: Low <10%, Medium 10-25%, High >25%
# ponytail: tunable thresholds
SIGNAL_THRESHOLD_PCT = 3.0    # predicted 7-day move that flips a buy/sell signal
ANOMALY_SIGMA, ANOMALY_MIN_HISTORY = 3.0, 10  # SDS: reject > 3 sigma from the 30-day mean...
ANOMALY_PEER_DEVIATION = 0.5  # ...but only if also >50% off the same-day median of all markets


class InsufficientData(Exception):
    pass


@dataclass(frozen=True)
class ForecastPoint:
    day: date
    mean: float
    low: float
    high: float


def fill_daily(points: dict[date, float]) -> list[tuple[date, float]]:
    """Daily series from first to last observed day, gaps forward-filled (markets skip days)."""
    days = sorted(points)
    out, last, d = [], points[days[0]], days[0]
    while d <= days[-1]:
        last = points.get(d, last)
        out.append((d, last))
        d += timedelta(days=1)
    return out


def forecast(points: dict[date, float], horizon: int = HORIZON_DAYS) -> list[ForecastPoint]:
    """Daily forecasts for the `horizon` days after the last observed day."""
    if len(points) < MIN_POINTS_FORECAST:
        raise InsufficientData(f"{len(points)} observed days, need {MIN_POINTS_FORECAST}")
    import pandas as pd  # heavy imports kept off the request path
    from statsmodels.tsa.exponential_smoothing.ets import ETSModel

    series = fill_daily(points)
    y = pd.Series([v for _, v in series], index=pd.date_range(series[0][0], periods=len(series), freq="D"))
    seasonal = {"seasonal": "add", "seasonal_periods": 365, "initialization_method": "heuristic"} \
        if len(y) >= SEASONAL_MIN_DAYS else {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # convergence chatter on short/flat series
        fit = ETSModel(y, error="add", trend="add", damped_trend=True, **seasonal).fit(disp=False)
        frame = fit.get_prediction(start=len(y), end=len(y) + horizon - 1).summary_frame(alpha=1 - INTERVAL)
    base = series[-1][0]
    return [ForecastPoint(base + timedelta(days=i + 1), round(r["mean"], 2),
                          round(max(r["pi_lower"], 0.0), 2), round(r["pi_upper"], 2))
            for i, (_, r) in enumerate(frame.iterrows())]


def change_pct(current: float, future: float) -> float:
    return round((future - current) / current * 100, 2)


def signals(current: float, future: float) -> tuple[str, str]:
    """(seller_signal, buyer_signal) from the predicted move. Rising -> farmer holds, buyer buys now."""
    pct = change_pct(current, future)
    if pct > SIGNAL_THRESHOLD_PCT:
        return "hold", "buy_now"
    if pct < -SIGNAL_THRESHOLD_PCT:
        return "sell_now", "wait"
    return "neutral", "neutral"


def volatility_pct(prices: list[float]) -> float:
    """30-day volatility: stdev of daily log returns scaled to 30 days, in percent."""
    returns = [math.log(b / a) for a, b in zip(prices, prices[1:]) if a > 0 and b > 0]
    if len(returns) < 2:
        return 0.0
    return round(statistics.stdev(returns) * math.sqrt(30) * 100, 2)


def risk_level(vol_pct: float) -> str:
    if vol_pct < RISK_LOW_PCT:
        return "low"
    return "medium" if vol_pct <= RISK_HIGH_PCT else "high"


def is_anomaly(value: float, history: list[float], peer_median: float) -> bool:
    """Outlier vs this market's own last 30 days AND vs today's other markets. The peer check keeps
    real market-wide moves (onion/tomato spikes): rejected values are never stored, so without it a
    market's history would freeze at the old level and keep rejecting the new real price."""
    if len(history) < ANOMALY_MIN_HISTORY or abs(value / peer_median - 1) <= ANOMALY_PEER_DEVIATION:
        return False
    sd = statistics.stdev(history)
    return sd > 0 and abs(value - statistics.fmean(history)) > ANOMALY_SIGMA * sd
