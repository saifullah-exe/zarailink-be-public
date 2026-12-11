"""
Redis client using the Upstash REST SDK (HTTP/HTTPS port 443).
This bypasses firewall restrictions on port 6380 (raw rediss://).
The upstash_redis.Redis client is async-compatible and has the same
interface as redis-py for GET/SET/DEL/SETEX operations.
"""
from functools import lru_cache
from upstash_redis.asyncio import Redis
from app.core.config import get_settings

settings = get_settings()

# Redis key naming conventions
WEATHER_KEY = "weather:{geohash}"
MARKET_KEY = "market:{crop_type}:{district}:{period}"
MARKET_FORECAST_KEY = "market:forecast:{crop_type}"
LISTINGS_KEY = "listings:active:{province}:{crop_type}"
USER_KEY = "user:{user_id}"
BOT_CONTEXT_KEY = "bot_context:{user_id}:{crop_id}"
ACTIONS_KEY = "actions:{crop_id}"
DISEASE_KEY = "disease:{detection_id}"
NOTIF_UNREAD_KEY = "notif_unread:{user_id}"
REELS_FEED_KEY = "reels:feed:{user_id}"
REELS_TRENDING_KEY = "reels:trending"
REELS_ADMIN_ANALYTICS_KEY = "reels:admin_analytics"
RATE_LIMIT_KEY = "ratelimit:{action}:{user_id}"
ADVISORY_WX_KEY = "advisory:wx:{lat}:{lng}"  # Open-Meteo hourly JSON per 0.1° cell (Module 3 daily job)
TTL_ADVISORY_WX = 60 * 60
YIELD_WX_KEY = "yield:wx:{lat}:{lng}:{start}:{today}"  # Open-Meteo daily season JSON (yield estimate)
TTL_YIELD_WX = 60 * 60 * 6

# TTL constants (seconds)
TTL_WEATHER = 60 * 60 * 3        # 3 hours
TTL_MARKET = 60 * 60 * 6         # 6 hours
TTL_LISTINGS = 60 * 5             # 5 minutes
TTL_USER = 60 * 15                # 15 minutes
TTL_BOT_CONTEXT = 60 * 30         # 30 minutes
TTL_ACTIONS = 60 * 10             # 10 minutes
TTL_DISEASE = 60 * 60             # 1 hour
TTL_REELS_FEED = 60 * 15          # 15 minutes
TTL_REELS_TRENDING = 60 * 10      # 10 minutes
TTL_REELS_ADMIN_ANALYTICS = 60 * 10


@lru_cache()
def get_redis() -> Redis:
    """Returns a cached async Upstash Redis client using REST (port 443)."""
    return Redis(
        url=settings.upstash_redis_rest_url,
        token=settings.upstash_redis_rest_token,
    )


async def cache_get(key: str) -> str | None:
    client = get_redis()
    return await client.get(key)


async def cache_set(key: str, value: str, ttl: int) -> None:
    client = get_redis()
    await client.set(key, value, ex=ttl)


async def cache_delete(key: str) -> None:
    client = get_redis()
    await client.delete(key)


async def cache_delete_pattern(pattern: str) -> None:
    """Delete all keys matching a pattern. Use sparingly."""
    client = get_redis()
    keys = await client.keys(pattern)
    if keys:
        await client.delete(*keys)


async def rate_limit(key: str, limit: int, window_sec: int) -> bool:
    """True if allowed. Fixed window. Fails open (returns True) if Redis errors."""
    try:
        client = get_redis()
        # SET NX EX first so the TTL is always set (INCR-then-EXPIRE leaks immortal keys)
        await client.set(key, 0, ex=window_sec, nx=True)
        return await client.incr(key) <= limit
    except Exception:
        return True
