import secrets
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.models.user import User
from app.schemas.market_insights import (CommodityOut, DemandMapOut, ForecastOut, ListingSummaryOut, Period,
                                         PriceCompareOut, PriceTrendOut, RecommendationOut, RiskOut)
from app.services import market_insights_service as svc

router = APIRouter()


def verify_cron(authorization: Optional[str] = Header(None)) -> None:
    """Vercel Cron sends `Authorization: Bearer $CRON_SECRET`."""
    secret = get_settings().cron_secret
    if not secret:
        raise HTTPException(503, "CRON_SECRET is not configured")
    if not secrets.compare_digest(authorization or "", f"Bearer {secret}"):
        raise HTTPException(401, "Invalid cron secret")


# ─── Module 6: Market Insights & Reporting ──────────────────────────────────

@router.get("/commodities", response_model=list[CommodityOut])
async def commodities(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.commodities(db)


@router.get("/prices/trend", response_model=PriceTrendOut)
async def price_trend(crop_type: str, district: Optional[str] = None, period: Period = "7d",
                      user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.price_trend(db, crop_type, district, period)


@router.get("/prices/compare", response_model=PriceCompareOut)
async def price_compare(crop_type: str, regions: str = Query(..., description="1-3 comma-separated districts"),
                        period: Period = "30d", user: User = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)):
    return await svc.price_compare(db, crop_type, [r.strip() for r in regions.split(",") if r.strip()], period)


@router.get("/listings/summary", response_model=list[ListingSummaryOut])
async def listing_summary(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.listing_summary(db)


@router.get("/demand-map", response_model=DemandMapOut)
async def demand_map(crop_type: Optional[str] = None, user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    return await svc.demand_map(db, crop_type)


@router.get("/report.csv", response_class=Response,
            responses={200: {"content": {"text/csv": {}}, "description": "Market report CSV"}})
async def report_csv(crop_types: Optional[str] = Query(None, description="Comma-separated; default all tracked"),
                     date_from: Optional[date] = Query(None, alias="from"),
                     date_to: Optional[date] = Query(None, alias="to"),
                     user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    end = date_to or svc.pk_today()
    start = date_from or end - timedelta(days=29)
    crops = [c.strip() for c in (crop_types or "").split(",") if c.strip()]
    body = await svc.report_csv(db, crops, start, end)
    return Response(body, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="zarailink_market_report_{start}_{end}.csv"'})


# ─── Module 7: Market Intelligence & Forecasting ────────────────────────────

@router.get("/forecast", response_model=ForecastOut)
async def forecast(crop_type: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.price_forecast(db, crop_type)


@router.get("/recommendation", response_model=RecommendationOut)
async def recommendation(crop_type: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.recommendation(db, crop_type)


@router.get("/risk", response_model=RiskOut)
async def risk(crop_type: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.risk_analysis(db, crop_type)


# ─── Scheduled jobs (Vercel Cron, see vercel.json) ──────────────────────────

@router.get("/cron/ingest-prices", dependencies=[Depends(verify_cron)])
async def cron_ingest_prices(db: AsyncSession = Depends(get_db)):
    today = svc.pk_today()
    return await svc.ingest_prices(db, [today - timedelta(days=1), today])  # yesterday catches late uploads


@router.get("/cron/forecast", dependencies=[Depends(verify_cron)])
async def cron_forecast(db: AsyncSession = Depends(get_db)):
    return await svc.run_forecasts(db)
