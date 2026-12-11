from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import get_settings
from app.core.utc import UTCMiddleware

settings = get_settings()

_dev = settings.app_env == "development"
app = FastAPI(
    title="ZaraiLink API",
    version="1.0.0",
    # API explorer + schema only outside production (docs_url alone left /redoc and /openapi.json public)
    docs_url="/docs" if _dev else None,
    redoc_url="/redoc" if _dev else None,
    openapi_url="/openapi.json" if _dev else None,
)

app.add_middleware(UTCMiddleware)  # added first = inside CORS, so CORS headers still get added
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check():
    return {"status": "ok", "env": settings.app_env}


@app.get("/health/connections")
async def health_connections():
    """Test all external service connections. Public, so it reports only connected/error per service;
    the error text goes to the server log (audit A3: it used to leak hostnames and driver messages)."""
    import logging
    log = logging.getLogger("health")
    results = {}

    # Test Redis (Upstash REST — HTTPS port 443)
    try:
        from upstash_redis.asyncio import Redis as UpstashRedis
        client = UpstashRedis(
            url=settings.upstash_redis_rest_url,
            token=settings.upstash_redis_rest_token,
        )
        await client.set("zarailink:health_check", "ok", ex=60)
        val = await client.get("zarailink:health_check")
        results["redis"] = {"status": "connected" if val == "ok" else "error"}
    except Exception:
        log.exception("health: redis")
        results["redis"] = {"status": "error"}

    # Test Database (Supabase PostgreSQL)
    try:
        from sqlalchemy.ext.asyncio import create_async_engine
        from sqlalchemy import text
        engine = create_async_engine(settings.database_url, pool_pre_ping=True)
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT 1"))
            result.fetchone()
        await engine.dispose()
        results["database"] = {"status": "connected"}
    except Exception:
        log.exception("health: database")
        results["database"] = {"status": "error"}

    # Test Cloudinary
    try:
        import cloudinary
        import cloudinary.api
        cloudinary.config(
            cloud_name=settings.cloudinary_cloud_name,
            api_key=settings.cloudinary_api_key,
            api_secret=settings.cloudinary_api_secret,
        )
        ping = cloudinary.api.ping()
        results["cloudinary"] = {"status": "connected" if ping.get("status", "ok") == "ok" else "error"}
    except Exception:
        log.exception("health: cloudinary")
        results["cloudinary"] = {"status": "error"}

    all_ok = all(r["status"] == "connected" for r in results.values())
    return {"status": "all_connected" if all_ok else "partial_failure", "services": results}


# Routers
from app.api.v1 import (
    auth, users, crops, alerts, disease, soil, market,
    listings, negotiations, deals, notifications, reels, admin, disease_context,
    market_insights, advisory, feedback
)

app.include_router(auth.router, prefix="/api/v1/auth", tags=["Auth"])
app.include_router(users.router, prefix="/api/v1/users", tags=["Users"])
app.include_router(crops.router, prefix="/api/v1/crops", tags=["Crop Advisory"])
app.include_router(alerts.router, prefix="/api/v1/alerts", tags=["Crop Advisory"])
app.include_router(disease.router, prefix="/api/v1/disease", tags=["Disease Detections"])
app.include_router(disease_context.router, prefix="/api/v1/disease", tags=["Disease Detections"])
app.include_router(soil.router, prefix="/api/v1/soil", tags=["Soil Analysis"])
app.include_router(market.router, prefix="/api/v1/market", tags=["Market"])
app.include_router(market_insights.router, prefix="/api/v1/market-insights", tags=["Market Insights"])
app.include_router(listings.router, prefix="/api/v1/listings", tags=["Listings"])
app.include_router(negotiations.router, prefix="/api/v1/negotiations", tags=["Negotiations"])
app.include_router(deals.router, prefix="/api/v1/deals", tags=["Deals"])
app.include_router(advisory.router, prefix="/api/v1/advisory", tags=["Crop Advisory"])
app.include_router(notifications.router, prefix="/api/v1/notifications", tags=["Notifications"])
app.include_router(reels.router, prefix="/api/v1/reels", tags=["ZaraiReels"])
app.include_router(feedback.router, prefix="/api/v1/feedback", tags=["Feedback & Support"])
app.include_router(admin.router, prefix="/api/v1/admin", tags=["Admin"])
