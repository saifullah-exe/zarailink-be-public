from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel

Period = Literal["24h", "7d", "30d"]
Signal = Literal["hold", "sell_now", "buy_now", "wait", "neutral"]


class CommodityOut(BaseModel):
    crop_type: str          # value to pass as crop_type everywhere else
    amis_name: str          # the AMIS commodity it is scraped from
    latest_data_date: Optional[date] = None


class TrendPoint(BaseModel):
    date: date
    median_price: float     # median across the region's reporting markets
    min_price: float
    max_price: float
    markets: int            # markets that reported that day


class PriceTrendOut(BaseModel):
    crop_type: str
    region: str             # district, or "Punjab" (all Punjab markets)
    period: Period
    unit: str
    data_as_of: Optional[date] = None   # show "Price data as of <date>"
    is_stale: bool
    change_pct: Optional[float] = None  # first -> last point
    points: list[TrendPoint]


class RegionPrice(BaseModel):
    region: str
    data_points: int
    insufficient_data: bool
    median_price: Optional[float] = None  # median of every market price in the period


class PriceCompareOut(BaseModel):
    crop_type: str
    period: Period
    unit: str
    data_as_of: Optional[date] = None
    regions: list[RegionPrice]


class ListingSummaryOut(BaseModel):
    crop_type: str
    active_listings: int
    avg_price: float
    min_price: float
    max_price: float


class DemandRegion(BaseModel):
    district: str           # "Other" aggregates districts with < 5 active listings
    listings: int           # supply: active listings
    demand: int             # open negotiation threads on those listings
    level: Literal["low", "moderate", "high"]  # green / amber / red


class DemandMapOut(BaseModel):
    crop_type: Optional[str] = None
    generated_at: datetime
    regions: list[DemandRegion]


class ForecastPointOut(BaseModel):
    date: date
    mean: float
    low: float
    high: float


class ForecastOut(BaseModel):
    crop_type: str
    region: str
    unit: str
    model_version: Optional[str] = None
    confidence: Optional[float] = None  # prediction-interval level of low/high, e.g. 0.8
    generated_at: datetime
    based_on_data_until: Optional[date] = None
    current_price: Optional[float] = None
    next_week: ForecastPointOut
    next_month: ForecastPointOut
    points: list[ForecastPointOut]      # one per day, up to 30
    is_stale: bool
    warning: Optional[str] = None


class RecommendationOut(BaseModel):
    crop_type: str
    seller_signal: Signal   # for farmers: hold | sell_now | neutral
    buyer_signal: Signal    # for buyers: buy_now | wait | neutral
    predicted_change_pct_7d: float
    current_price: float
    predicted_price_7d: float
    rationale: str
    data_period: dict[str, Optional[date]]  # {"from": ..., "to": ...}
    generated_at: datetime
    is_stale: bool
    warning: Optional[str] = None


class RiskOut(BaseModel):
    crop_type: str
    region: str
    data_points: int
    insufficient_data: bool
    risk_level: Optional[Literal["low", "medium", "high"]] = None
    volatility_pct: Optional[float] = None
    factors: list[str]
    message: Optional[str] = None
