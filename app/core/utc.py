"""Every timestamp the API sends is UTC, but the database stores them naive, so they used to go out as
"2026-12-05T08:15:26.828509" with no zone and phones read them as local time (app team, 2026-12-05 #1).
This middleware appends "Z" to every zone-less ISO date-time string in a JSON response."""
import re

from starlette.middleware.base import BaseHTTPMiddleware

# a whole JSON string that is exactly a zone-less date-time; strings with Z or an offset do not match
NAIVE = re.compile(rb'"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?)"')


def add_z(body: bytes) -> bytes:
    return NAIVE.sub(rb'"\1Z"', body)


class UTCMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        res = await call_next(request)
        if not res.headers.get("content-type", "").startswith("application/json"):
            return res
        body = add_z(b"".join([chunk async for chunk in res.body_iterator]))
        headers = {k: v for k, v in res.headers.items() if k.lower() != "content-length"}
        from starlette.responses import Response
        return Response(body, status_code=res.status_code, headers=headers, media_type="application/json")
