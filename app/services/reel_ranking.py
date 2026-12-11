"""Pure scoring, re-ranking and cursor helpers for ZaraiReels. No DB, no Redis."""
import base64
import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from fastapi import HTTPException

# ponytail: tunable thresholds
SOIL_PH_LOW, SOIL_PH_HIGH, SOIL_EC_HIGH = 6.0, 8.0, 4.0
W_CROP, W_DISEASE, W_SOIL, W_SEASON = 3.0, 4.0, 2.0, 1.5
JITTER_MAX = 0.3


@dataclass(frozen=True)
class UserContext:
    crops: frozenset = frozenset()
    disease_tags: frozenset = frozenset()
    soil_topics: frozenset = frozenset()
    season_topics: frozenset = frozenset()


@dataclass(frozen=True)
class Candidate:
    id: uuid.UUID
    contributor_id: uuid.UUID
    crop_tags: tuple
    topic_tags: tuple
    like_count: int
    save_count: int
    share_count: int
    view_count: int
    created_at: datetime


def soil_topics(ph: Optional[float], ec: Optional[float], organic_matter_level: Optional[str]) -> frozenset:
    """None means 'no signal'."""
    out = set()
    if ph is not None and (ph < SOIL_PH_LOW or ph > SOIL_PH_HIGH):
        out.add("soil_health")
    if ec is not None and ec > SOIL_EC_HIGH:
        out.add("salinity")
    if organic_matter_level == "low":
        out.add("organic")
    return frozenset(out)


def jitter(user_id, reel_id, date_pk: str) -> float:
    """Stable per user per day, in [0, 0.3). blake2b, not hash(): hash() is salted per process."""
    h = hashlib.blake2b(f"{user_id}:{reel_id}:{date_pk}".encode(), digest_size=8).digest()
    return JITTER_MAX * int.from_bytes(h, "big") / 2**64


def seen_factor(max_watch_pct: Optional[int]) -> float:
    if max_watch_pct is None:
        return 1.0
    return 0.5 if max_watch_pct < 80 else 0.2


def score(c: Candidate, ctx: UserContext, now: datetime, seen_pct: Optional[int] = None, jit: float = 0.0) -> float:
    crops, topics = set(c.crop_tags or ()), set(c.topic_tags or ())
    relevance = (
        W_CROP * bool(crops & ctx.crops)
        + W_DISEASE * bool(topics & ctx.disease_tags)
        + W_SOIL * bool(topics & ctx.soil_topics)
        + W_SEASON * bool(topics & ctx.season_topics)
    )
    q = (c.like_count + 2 * c.save_count + 2 * c.share_count + 1) / (c.view_count + 10)
    quality = 2.0 * min(q / 0.25, 1.0)
    age_days = max((now - c.created_at).total_seconds(), 0) / 86400
    freshness = 1.5 * 0.5 ** (age_days / 14)
    return (relevance + quality + freshness + jit) * seen_factor(seen_pct)


def diversify(items: list) -> list:
    """items: [(id, contributor_id)] in score order. No contributor 3x in a row (best effort)."""
    remaining, out = list(items), []
    while remaining:
        pick = 0
        for i, (_, cid) in enumerate(remaining):
            if not (len(out) >= 2 and out[-1][1] == out[-2][1] == cid):
                pick = i
                break
        out.append(remaining.pop(pick))
    return out


def rank(cands: list, ctx: UserContext, seen: dict, user_id, now: datetime, date_pk: str, top: int = 200) -> list:
    """Returns ranked reel ids (top N) with diversity applied."""
    scored = sorted(
        ((score(c, ctx, now, seen.get(c.id), jitter(user_id, c.id, date_pk)), c) for c in cands),
        key=lambda t: t[0], reverse=True,
    )
    return [i for i, _ in diversify([(c.id, c.contributor_id) for _, c in scored])][:top]


# --- cursors -----------------------------------------------------------------

def encode_cursor(ts: datetime, id_) -> str:
    return base64.urlsafe_b64encode(json.dumps([ts.isoformat(), str(id_)]).encode()).decode()


def decode_cursor(cursor: str) -> tuple:
    try:
        ts, id_ = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        return datetime.fromisoformat(ts), uuid.UUID(id_)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid cursor")


_FEED_CURSOR_RE = re.compile(r"^f(\d{1,4})$")


def parse_feed_cursor(cursor: Optional[str]) -> int:
    if cursor is None:
        return 0
    m = _FEED_CURSOR_RE.match(cursor)
    if not m:
        raise HTTPException(status_code=400, detail="Invalid cursor")
    return int(m.group(1))


def escape_like(q: str) -> str:
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
