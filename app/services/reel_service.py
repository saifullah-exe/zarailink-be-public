"""ZaraiReels business logic. Plain async functions; raises HTTPException directly."""
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import cloudinary.exceptions as cld_exc
from fastapi import HTTPException
from sqlalchemy import ARRAY, Text, case, cast, delete, func, literal, or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import array, insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import redis as rds
from app.models.contributor_follow import ContributorFollow
from app.models.crop import Crop
from app.models.disease_detection import DiseaseDetection
from app.models.reel import Reel
from app.models.reel_comment import ReelComment
from app.models.reel_comment_like import ReelCommentLike
from app.models.reel_engagement import ReelEngagement
from app.models.reel_view import ReelView
from app.models.soil_analysis import SoilAnalysis
from app.models.user import User
from app.schemas.common import CursorPage
from app.schemas.reel import (
    CommentIn, CommentOut, ContributorMini, ContributorProfile, PlatformAnalytics, ReelAnalytics,
    ReelCard, ReelCreate, ReelOwnerView, ReelUpdate,
)
from app.services import notification_service
from app.services import storage_service as storage
from app.services.reel_ranking import (
    Candidate, UserContext, decode_cursor, encode_cursor, escape_like, parse_feed_cursor, rank, soil_topics,
)
from app.services.reel_tags import CROP_TAGS, SEASON_TOPICS, slugify_disease

log = logging.getLogger(__name__)

PUBLIC_ID_RE_TEMPLATE = r"^zarailink/reels/{user_id}/[0-9a-f]{{32}}\Z"
PKT = timezone(timedelta(hours=5))  # Pakistan has no DST, so a fixed offset is exact (no tzdata dependency)
MAX_PENDING_PER_CONTRIBUTOR = 5
SUSPEND_AFTER_REJECTIONS = 3


# --- small helpers -----------------------------------------------------------

def _now_naive() -> datetime:
    """Naive UTC, matching the naive DB columns. Only for Python-side scoring math."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _is_admin(user: User) -> bool:
    return "admin" in (user.roles or [])


def _has_any(col, values):
    return col.op("?|")(cast(array(list(values)), ARRAY(Text)))


async def _limit(action: str, user: User, limit: int, window_sec: int) -> None:
    ok = await rds.rate_limit(rds.RATE_LIMIT_KEY.format(action=action, user_id=user.id), limit, window_sec)
    if not ok:
        raise HTTPException(status_code=429, detail="Too many requests",
                            headers={"Retry-After": str(window_sec)})


async def _invalidate_trending() -> None:
    try:
        await rds.cache_delete(rds.REELS_TRENDING_KEY)
    except Exception:
        log.warning("trending cache invalidation failed", exc_info=True)


def _notify(db: AsyncSession, user_id, type_: str, title: str, body: str, data: dict) -> None:
    notification_service.notify(db, user_id, type_, title, body, data)


def _mini(u: User) -> ContributorMini:
    return ContributorMini(id=u.id, full_name=u.full_name, profile_photo_url=u.profile_photo_url,
                           is_verified=bool(u.is_verified))


# --- querying / card building -----------------------------------------------

def _sel(ts_col=Reel.created_at, id_col=Reel.id):
    """Reel + only the contributor columns ContributorMini needs + keyset columns."""
    return select(
        Reel, User.id.label("c_id"), User.full_name.label("c_name"),
        User.profile_photo_url.label("c_photo"), User.is_verified.label("c_ver"),
        ts_col.label("k_ts"), id_col.label("k_id"),
    )


def _reel_sel():
    return _sel().select_from(Reel).join(User, User.id == Reel.contributor_id)


def _card(reel: Reel, c: ContributorMini, flags: dict, owner: bool):
    base = dict(
        id=reel.id, title=reel.title, description=reel.description,
        playback_url=storage.build_playback_url(reel.cloudinary_public_id) if reel.cloudinary_public_id else reel.video_url,
        hls_url=storage.build_hls_url(reel.cloudinary_public_id) if reel.cloudinary_public_id else None,
        thumbnail_url=reel.thumbnail_url, duration_sec=reel.duration_sec,
        crop_tags=reel.crop_tags or [], topic_tags=reel.topic_tags or [],
        like_count=reel.like_count, save_count=reel.save_count, share_count=reel.share_count,
        comment_count=reel.comment_count, view_count=reel.view_count, created_at=reel.created_at,
        contributor=c,
        liked_by_me="like" in flags.get(reel.id, ()), saved_by_me="save" in flags.get(reel.id, ()),
    )
    if owner:
        return ReelOwnerView(**base, status=reel.status, rejection_reason=reel.rejection_reason,
                             reviewed_at=reel.reviewed_at, video_url=reel.video_url)
    return ReelCard(**base)


def _row_mini(row) -> ContributorMini:
    return ContributorMini(id=row.c_id, full_name=row.c_name, profile_photo_url=row.c_photo,
                           is_verified=bool(row.c_ver))


async def _attach_my_flags(db: AsyncSession, user_id, ids: list) -> dict:
    """{reel_id: {'like','save'}} in one query."""
    if not ids:
        return {}
    rows = await db.execute(select(ReelEngagement.reel_id, ReelEngagement.type)
                            .where(ReelEngagement.user_id == user_id, ReelEngagement.reel_id.in_(ids)))
    flags: dict = {}
    for rid, t in rows:
        flags.setdefault(rid, set()).add(t)
    return flags


async def _keyset_page(db: AsyncSession, user: User, q, limit: int, cursor: Optional[str],
                       asc: bool = False, owner: bool = False, ts_col=Reel.created_at, id_col=Reel.id) -> CursorPage:
    if cursor:
        ts, id_ = decode_cursor(cursor)
        key = (ts_col, id_col)
        left = tuple_(*key)
        right = tuple_(literal(ts, ts_col.type), literal(id_, id_col.type))
        q = q.where(left > right if asc else left < right)
    order = (ts_col.asc(), id_col.asc()) if asc else (ts_col.desc(), id_col.desc())
    rows = (await db.execute(q.order_by(*order).limit(limit + 1))).all()
    more = len(rows) > limit
    rows = rows[:limit]
    flags = await _attach_my_flags(db, user.id, [r[0].id for r in rows])
    items = [_card(r[0], _row_mini(r), flags, owner) for r in rows]
    nxt = encode_cursor(rows[-1].k_ts, rows[-1].k_id) if more and rows else None
    return CursorPage(items=items, next_cursor=nxt)


async def _hydrate(db: AsyncSession, user: User, ids: list) -> list:
    """Active reels for ids, in the order given."""
    if not ids:
        return []
    rows = (await db.execute(_reel_sel().where(Reel.id.in_(ids), Reel.status == "active"))).all()
    by_id = {r[0].id: r for r in rows}
    flags = await _attach_my_flags(db, user.id, list(by_id))
    return [_card(by_id[i][0], _row_mini(by_id[i]), flags, False) for i in ids if i in by_id]


async def _one(db: AsyncSession, user: User, reel_id, owner: bool) -> Optional[ReelCard]:
    row = (await db.execute(_reel_sel().where(Reel.id == reel_id))).first()
    if not row:
        return None
    flags = await _attach_my_flags(db, user.id, [reel_id])
    return _card(row[0], _row_mini(row), flags, owner)


async def _require_active(db: AsyncSession, reel_id) -> uuid.UUID:
    """Returns the contributor_id of an active reel, else 404."""
    cid = (await db.execute(select(Reel.contributor_id).where(Reel.id == reel_id, Reel.status == "active"))).scalar()
    if cid is None:
        raise HTTPException(status_code=404, detail="Reel not found")
    return cid


async def _get_reel(db: AsyncSession, reel_id, lock: bool = False) -> Reel:
    q = select(Reel).where(Reel.id == reel_id)
    if lock:
        q = q.with_for_update()
    reel = (await db.execute(q)).scalars().first()
    if not reel:
        raise HTTPException(status_code=404, detail="Reel not found")
    return reel


def _owned(reel: Reel, user: User, allow_admin: bool) -> None:
    """404 for strangers on hidden reels (don't leak existence), 403 on visible ones."""
    if reel.contributor_id == user.id or (allow_admin and _is_admin(user)):
        return
    raise HTTPException(status_code=403 if reel.status == "active" else 404,
                        detail="Forbidden" if reel.status == "active" else "Reel not found")


# --- viewing -----------------------------------------------------------------

def tag_vocabulary() -> dict:
    from app.services.reel_tags import TOPIC_TAGS
    return {"crop_tags": sorted(CROP_TAGS), "topic_tags": sorted(TOPIC_TAGS), "disease_tag_prefix": "disease:"}


async def list_reels(db: AsyncSession, user: User, crop: Optional[str], topic: Optional[str], q: Optional[str],
                     contributor_id: Optional[uuid.UUID], cursor: Optional[str], limit: int) -> CursorPage:
    query = _reel_sel().where(Reel.status == "active")
    if crop:
        query = query.where(Reel.crop_tags.contains([crop.strip().lower()]))
    if topic:
        query = query.where(Reel.topic_tags.contains([topic.strip().lower()]))
    if contributor_id:
        query = query.where(Reel.contributor_id == contributor_id)
    if q:
        pat = f"%{escape_like(q.strip())}%"
        query = query.where(or_(Reel.title.ilike(pat, escape="\\"), Reel.description.ilike(pat, escape="\\")))
    return await _keyset_page(db, user, query, limit, cursor)


async def following_feed(db: AsyncSession, user: User, cursor: Optional[str], limit: int) -> CursorPage:
    query = (_reel_sel()
             .join(ContributorFollow, ContributorFollow.contributor_id == Reel.contributor_id)
             .where(ContributorFollow.follower_id == user.id, Reel.status == "active"))
    return await _keyset_page(db, user, query, limit, cursor)


async def saved_reels(db: AsyncSession, user: User, cursor: Optional[str], limit: int) -> CursorPage:
    query = (_sel(ReelEngagement.created_at, ReelEngagement.id).select_from(ReelEngagement)
             .join(Reel, Reel.id == ReelEngagement.reel_id)
             .join(User, User.id == Reel.contributor_id)
             .where(ReelEngagement.user_id == user.id, ReelEngagement.type == "save", Reel.status == "active"))
    return await _keyset_page(db, user, query, limit, cursor,
                              ts_col=ReelEngagement.created_at, id_col=ReelEngagement.id)


async def recently_watched(db: AsyncSession, user: User, cursor: Optional[str], limit: int) -> CursorPage:
    """Reels the user played, latest first. reel_views keeps one row per (reel, viewer), so no duplicates."""
    query = (_sel(ReelView.last_viewed_at, ReelView.reel_id).select_from(ReelView)
             .join(Reel, Reel.id == ReelView.reel_id)
             .join(User, User.id == Reel.contributor_id)
             .where(ReelView.user_id == user.id, Reel.status == "active"))
    return await _keyset_page(db, user, query, limit, cursor,
                              ts_col=ReelView.last_viewed_at, id_col=ReelView.reel_id)


async def get_reel(db: AsyncSession, user: User, reel_id: uuid.UUID):
    row = (await db.execute(_reel_sel().where(Reel.id == reel_id))).first()
    if not row:
        raise HTTPException(status_code=404, detail="Reel not found")
    reel = row[0]
    privileged = reel.contributor_id == user.id or _is_admin(user)
    if reel.status != "active" and not privileged:
        raise HTTPException(status_code=404, detail="Reel not found")
    flags = await _attach_my_flags(db, user.id, [reel_id])
    return _card(reel, _row_mini(row), flags, privileged)


# --- recommendation feed -----------------------------------------------------

async def _build_context(db: AsyncSession, user: User) -> UserContext:
    crops = set()
    prefs = user.crop_preferences
    if isinstance(prefs, list):
        crops |= {str(p).strip().lower() for p in prefs}
    rows = await db.execute(select(Crop.crop_type).where(Crop.farmer_id == user.id, Crop.status == "active"))
    crops |= {r[0].strip().lower() for r in rows if r[0]}

    rows = await db.execute(
        select(DiseaseDetection.disease_name)
        .where(DiseaseDetection.farmer_id == user.id,
               DiseaseDetection.created_at >= func.now() - text("interval '30 days'"),
               DiseaseDetection.confidence_score >= 0.40,
               DiseaseDetection.disease_name.is_not(None))
        .order_by(DiseaseDetection.created_at.desc()).limit(3))
    diseases = {slugify_disease(r[0]) for r in rows}

    soil = (await db.execute(
        select(SoilAnalysis.ph, SoilAnalysis.ec, SoilAnalysis.organic_matter_level)
        .where(SoilAnalysis.farmer_id == user.id, SoilAnalysis.created_at >= func.now() - text("interval '180 days'"))
        .order_by(SoilAnalysis.created_at.desc()).limit(1))).first()

    return UserContext(
        crops=frozenset(crops & CROP_TAGS),
        disease_tags=frozenset(diseases),
        soil_topics=soil_topics(*soil) if soil else frozenset(),
        season_topics=frozenset(SEASON_TOPICS[datetime.now(PKT).month]),
    )


async def _rank_for(db: AsyncSession, user: User) -> list:
    ctx = await _build_context(db, user)
    topics = ctx.disease_tags | ctx.soil_topics | ctx.season_topics
    cols = (Reel.id, Reel.contributor_id, Reel.crop_tags, Reel.topic_tags, Reel.like_count, Reel.save_count,
            Reel.share_count, Reel.view_count, Reel.created_at)
    conds = [Reel.created_at >= func.now() - text("interval '60 days'")]
    if ctx.crops:
        conds.append(_has_any(Reel.crop_tags, ctx.crops))
    if topics:
        conds.append(_has_any(Reel.topic_tags, topics))
    rows = (await db.execute(select(*cols).where(Reel.status == "active", or_(*conds))
                             .order_by(Reel.created_at.desc()).limit(400))).all()
    # ponytail: 400-row candidate pool, add a popularity-ordered branch when the catalogue passes ~5k active reels
    if len(rows) < 50:
        extra = (await db.execute(select(*cols).where(Reel.status == "active")
                                  .order_by(Reel.created_at.desc()).limit(200))).all()
        rows = list({r.id: r for r in [*rows, *extra]}.values())
    cands = [Candidate(r.id, r.contributor_id, tuple(r.crop_tags or ()), tuple(r.topic_tags or ()),
                       r.like_count, r.save_count, r.share_count, r.view_count, r.created_at) for r in rows]
    seen = {}
    if cands:
        seen = {r[0]: r[1] for r in await db.execute(
            select(ReelView.reel_id, ReelView.max_watch_pct)
            .where(ReelView.user_id == user.id, ReelView.reel_id.in_([c.id for c in cands])))}
    return rank(cands, ctx, seen, user.id, _now_naive(), datetime.now(PKT).date().isoformat())


async def for_you_feed(db: AsyncSession, user: User, cursor: Optional[str], limit: int) -> CursorPage:
    offset = parse_feed_cursor(cursor)
    key = rds.REELS_FEED_KEY.format(user_id=user.id)
    ranked = None
    if cursor:
        try:
            raw = await rds.cache_get(key)
            if raw:
                ranked = [uuid.UUID(i) for i in json.loads(raw)]
        except Exception:
            log.warning("feed cache read failed", exc_info=True)
    if ranked is None:
        ranked = await _rank_for(db, user)
        try:
            await rds.cache_set(key, json.dumps([str(i) for i in ranked]), rds.TTL_REELS_FEED)
        except Exception:
            log.warning("feed cache write failed", exc_info=True)
    items = await _hydrate(db, user, ranked[offset:offset + limit])
    nxt = f"f{offset + limit}" if offset + limit < len(ranked) else None
    return CursorPage(items=items, next_cursor=nxt)


async def trending(db: AsyncSession, user: User, limit: int) -> list:
    ids = None
    try:
        raw = await rds.cache_get(rds.REELS_TRENDING_KEY)
        if raw:
            ids = [uuid.UUID(i) for i in json.loads(raw)]
    except Exception:
        log.warning("trending cache read failed", exc_info=True)
    if ids is None:
        week = func.now() - text("interval '7 days'")
        eng = (select(ReelEngagement.reel_id.label("rid"),
                      func.sum(case((ReelEngagement.type == "like", 1), else_=0)).label("l"),
                      func.sum(case((ReelEngagement.type == "save", 1), else_=0)).label("s"))
               .where(ReelEngagement.created_at >= week).group_by(ReelEngagement.reel_id).subquery())
        vw = (select(ReelView.reel_id.label("rid"), func.count().label("v"))
              .where(ReelView.first_viewed_at >= week).group_by(ReelView.reel_id).subquery())
        score = func.coalesce(eng.c.l, 0) + 2 * func.coalesce(eng.c.s, 0) + 0.2 * func.coalesce(vw.c.v, 0)
        rows = await db.execute(
            select(Reel.id).outerjoin(eng, eng.c.rid == Reel.id).outerjoin(vw, vw.c.rid == Reel.id)
            .where(Reel.status == "active").order_by(score.desc(), Reel.created_at.desc()).limit(50))
        ids = [r[0] for r in rows]
        try:
            await rds.cache_set(rds.REELS_TRENDING_KEY, json.dumps([str(i) for i in ids]), rds.TTL_REELS_TRENDING)
        except Exception:
            log.warning("trending cache write failed", exc_info=True)
    return await _hydrate(db, user, ids[:limit])


async def related(db: AsyncSession, user: User, reel_id: uuid.UUID, limit: int) -> list:
    x = (await db.execute(select(Reel.crop_tags, Reel.topic_tags).where(Reel.id == reel_id, Reel.status == "active"))).first()
    if not x:
        raise HTTPException(status_code=404, detail="Reel not found")
    crops, topics = set(x.crop_tags or ()), set(x.topic_tags or ())
    conds = ([_has_any(Reel.crop_tags, crops)] if crops else []) + ([_has_any(Reel.topic_tags, topics)] if topics else [])
    if not conds:
        return []
    rows = (await db.execute(select(Reel.id, Reel.crop_tags, Reel.topic_tags, Reel.like_count)
                             .where(Reel.status == "active", Reel.id != reel_id, or_(*conds))
                             .order_by(Reel.like_count.desc(), Reel.created_at.desc()).limit(50))).all()
    rows.sort(key=lambda r: (-(len(crops & set(r.crop_tags or ())) + len(topics & set(r.topic_tags or ()))), -r.like_count))
    return await _hydrate(db, user, [r.id for r in rows[:limit]])


# --- engagement --------------------------------------------------------------

async def _bump(db: AsyncSession, reel_id, col, delta: int) -> int:
    expr = col + delta if delta > 0 else func.greatest(col + delta, 0)
    return (await db.execute(update(Reel).where(Reel.id == reel_id).values({col.key: expr}).returning(col))).scalar()


async def _toggle(db: AsyncSession, user: User, reel_id, kind: str, on: bool) -> int:
    await _limit(kind, user, 60, 60)
    await _require_active(db, reel_id)
    col = Reel.like_count if kind == "like" else Reel.save_count
    if on:
        res = await db.execute(
            pg_insert(ReelEngagement).values(reel_id=reel_id, user_id=user.id, type=kind)
            .on_conflict_do_nothing(constraint="uq_engagements_reel_user_type").returning(ReelEngagement.id))
        changed = res.first() is not None
    else:
        res = await db.execute(delete(ReelEngagement).where(
            ReelEngagement.reel_id == reel_id, ReelEngagement.user_id == user.id,
            ReelEngagement.type == kind).returning(ReelEngagement.id))
        changed = res.first() is not None
    if changed:
        return await _bump(db, reel_id, col, 1 if on else -1)
    return (await db.execute(select(col).where(Reel.id == reel_id))).scalar()


async def like(db, user, reel_id, on: bool) -> dict:
    return {"liked": on, "like_count": await _toggle(db, user, reel_id, "like", on)}


async def save(db, user, reel_id, on: bool) -> dict:
    return {"saved": on, "save_count": await _toggle(db, user, reel_id, "save", on)}


async def share(db: AsyncSession, user: User, reel_id) -> dict:
    await _limit("share", user, 30, 60)
    await _require_active(db, reel_id)
    return {"share_count": await _bump(db, reel_id, Reel.share_count, 1)}


async def record_view(db: AsyncSession, user: User, reel_id, watch_pct: int) -> None:
    await _limit("view", user, 120, 60)
    owner_id = await _require_active(db, reel_id)
    if owner_id == user.id:
        return
    res = await db.execute(pg_insert(ReelView).values(reel_id=reel_id, user_id=user.id, max_watch_pct=watch_pct)
                           .on_conflict_do_nothing().returning(ReelView.reel_id))
    if res.first() is not None:
        await _bump(db, reel_id, Reel.view_count, 1)
    else:
        await db.execute(update(ReelView).where(ReelView.reel_id == reel_id, ReelView.user_id == user.id).values(
            max_watch_pct=func.greatest(ReelView.max_watch_pct, watch_pct),
            play_count=ReelView.play_count + 1, last_viewed_at=func.now()))


# --- comments ----------------------------------------------------------------

async def list_comments(db: AsyncSession, user: User, reel_id, parent_id: Optional[uuid.UUID],
                        cursor: Optional[str], limit: int) -> CursorPage:
    await _require_active(db, reel_id)
    q = (select(ReelComment, User.id.label("c_id"), User.full_name.label("c_name"),
                User.profile_photo_url.label("c_photo"), User.is_verified.label("c_ver"),
                ReelComment.created_at.label("k_ts"), ReelComment.id.label("k_id"))
         .join(User, User.id == ReelComment.user_id).where(ReelComment.reel_id == reel_id))
    q = q.where(ReelComment.parent_comment_id == parent_id) if parent_id else q.where(ReelComment.parent_comment_id.is_(None))
    asc = parent_id is not None
    if cursor:
        ts, id_ = decode_cursor(cursor)
        left = tuple_(ReelComment.created_at, ReelComment.id)
        right = tuple_(literal(ts, ReelComment.created_at.type), literal(id_, ReelComment.id.type))
        q = q.where(left > right if asc else left < right)
    order = (ReelComment.created_at.asc(), ReelComment.id.asc()) if asc else (ReelComment.created_at.desc(), ReelComment.id.desc())
    rows = (await db.execute(q.order_by(*order).limit(limit + 1))).all()
    more = len(rows) > limit
    rows = rows[:limit]
    counts = {}
    if rows and not asc:
        counts = dict((await db.execute(
            select(ReelComment.parent_comment_id, func.count())
            .where(ReelComment.parent_comment_id.in_([r[0].id for r in rows])).group_by(ReelComment.parent_comment_id))).all())
    liked = set()
    if rows:
        liked = set((await db.execute(select(ReelCommentLike.comment_id).where(
            ReelCommentLike.user_id == user.id, ReelCommentLike.comment_id.in_([r[0].id for r in rows])))).scalars())
    items = [CommentOut(id=r[0].id, reel_id=r[0].reel_id, parent_comment_id=r[0].parent_comment_id,
                        text_content=r[0].text_content, created_at=r[0].created_at, author=_row_mini(r),
                        reply_count=counts.get(r[0].id, 0), like_count=r[0].like_count,
                        liked_by_me=r[0].id in liked) for r in rows]
    return CursorPage(items=items, next_cursor=encode_cursor(rows[-1].k_ts, rows[-1].k_id) if more and rows else None)


async def create_comment(db: AsyncSession, user: User, reel_id, data: CommentIn) -> CommentOut:
    await _limit("comment", user, 10, 60)
    await _require_active(db, reel_id)
    parent_id = None
    if data.parent_comment_id:
        parent = (await db.execute(select(ReelComment).where(
            ReelComment.id == data.parent_comment_id, ReelComment.reel_id == reel_id))).scalars().first()
        if not parent:
            raise HTTPException(status_code=404, detail="Parent comment not found")
        parent_id = parent.parent_comment_id or parent.id  # keep the tree one level deep
    c = ReelComment(reel_id=reel_id, user_id=user.id, parent_comment_id=parent_id, text_content=data.text_content)
    db.add(c)
    await db.flush()
    await db.refresh(c)
    await _bump(db, reel_id, Reel.comment_count, 1)
    return CommentOut(id=c.id, reel_id=reel_id, parent_comment_id=parent_id, text_content=c.text_content,
                      created_at=c.created_at, author=_mini(user), reply_count=0)


async def delete_comment(db: AsyncSession, user: User, reel_id, comment_id) -> None:
    c = (await db.execute(select(ReelComment).where(ReelComment.id == comment_id, ReelComment.reel_id == reel_id))).scalars().first()
    if not c:
        raise HTTPException(status_code=404, detail="Comment not found")
    owner_id = (await db.execute(select(Reel.contributor_id).where(Reel.id == reel_id))).scalar()
    if user.id not in (c.user_id, owner_id) and not _is_admin(user):
        raise HTTPException(status_code=403, detail="Forbidden")
    n = (await db.execute(select(func.count()).where(ReelComment.parent_comment_id == comment_id))).scalar()
    await db.execute(delete(ReelComment).where(ReelComment.id == comment_id))  # FK cascade removes replies
    await _bump(db, reel_id, Reel.comment_count, -(1 + n))


async def like_comment(db: AsyncSession, user: User, reel_id, comment_id, on: bool) -> dict:
    """Idempotent like/unlike; the counter only moves when a row was actually added or removed."""
    await _limit("comment_like", user, 60, 60)
    await _require_active(db, reel_id)
    exists = (await db.execute(select(ReelComment.id).where(
        ReelComment.id == comment_id, ReelComment.reel_id == reel_id))).scalar()
    if not exists:
        raise HTTPException(status_code=404, detail="Comment not found")
    if on:
        res = await db.execute(pg_insert(ReelCommentLike).values(comment_id=comment_id, user_id=user.id)
                               .on_conflict_do_nothing().returning(ReelCommentLike.comment_id))
    else:
        res = await db.execute(delete(ReelCommentLike).where(
            ReelCommentLike.comment_id == comment_id, ReelCommentLike.user_id == user.id)
            .returning(ReelCommentLike.comment_id))
    col = ReelComment.like_count
    if res.first() is not None:
        expr = col + 1 if on else func.greatest(col - 1, 0)
        count = (await db.execute(update(ReelComment).where(ReelComment.id == comment_id)
                                  .values(like_count=expr).returning(col))).scalar()
    else:
        count = (await db.execute(select(col).where(ReelComment.id == comment_id))).scalar()
    return {"liked": on, "like_count": count}


# --- contributors / follows --------------------------------------------------

async def _contributor_or_404(db: AsyncSession, user_id) -> User:
    u = (await db.execute(select(User).where(User.id == user_id))).scalars().first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    return u


async def _follower_count(db, contributor_id) -> int:
    return (await db.execute(select(func.count()).where(ContributorFollow.contributor_id == contributor_id))).scalar()


async def contributor_profile(db: AsyncSession, user: User, contributor_id) -> ContributorProfile:
    u = await _contributor_or_404(db, contributor_id)
    reels, likes = (await db.execute(select(func.count(), func.coalesce(func.sum(Reel.like_count), 0))
                                     .where(Reel.contributor_id == u.id, Reel.status == "active"))).one()
    following = (await db.execute(select(func.count()).where(
        ContributorFollow.follower_id == user.id, ContributorFollow.contributor_id == u.id))).scalar() > 0
    return ContributorProfile(**_mini(u).model_dump(), bio=u.bio or None, reel_count=reels, total_likes=int(likes),
                              follower_count=await _follower_count(db, u.id), is_following=following)


async def follow(db: AsyncSession, user: User, contributor_id, on: bool) -> dict:
    await _limit("follow", user, 30, 60)
    if contributor_id == user.id:
        raise HTTPException(status_code=400, detail="You cannot follow yourself")
    await _contributor_or_404(db, contributor_id)
    if on:
        await db.execute(pg_insert(ContributorFollow).values(follower_id=user.id, contributor_id=contributor_id)
                         .on_conflict_do_nothing())
    else:
        await db.execute(delete(ContributorFollow).where(
            ContributorFollow.follower_id == user.id, ContributorFollow.contributor_id == contributor_id))
    return {"following": on, "follower_count": await _follower_count(db, contributor_id)}


# --- authoring ---------------------------------------------------------------

async def _check_eligibility(db: AsyncSession, user: User) -> None:
    recent = (await db.execute(
        select(Reel.reviewed_at).where(Reel.contributor_id == user.id, Reel.status == "rejected",
                                       Reel.reviewed_at >= func.now() - text("interval '30 days'"))
        .order_by(Reel.reviewed_at.desc()))).scalars().all()
    if len(recent) >= SUSPEND_AFTER_REJECTIONS:
        until = recent[SUSPEND_AFTER_REJECTIONS - 1] + timedelta(days=30)  # the 3rd-newest rolls off first
        raise HTTPException(status_code=403, detail=f"Uploads suspended until {until.date().isoformat()}")
    pending = (await db.execute(select(func.count()).where(
        Reel.contributor_id == user.id, Reel.status == "pending_review"))).scalar()
    if pending >= MAX_PENDING_PER_CONTRIBUTOR:
        raise HTTPException(status_code=409, detail="Too many videos awaiting review")


async def upload_signature(db: AsyncSession, user: User) -> dict:
    await _limit("upload_sig", user, 10, 3600)
    await _check_eligibility(db, user)
    return storage.make_reel_signature(user.id)


async def _discard(public_id: str) -> None:
    try:
        await storage.destroy_video(public_id)
    except Exception:
        log.warning("cloudinary destroy failed for %s", public_id, exc_info=True)


async def create_reel(db: AsyncSession, user: User, data: ReelCreate) -> ReelOwnerView:
    await _check_eligibility(db, user)
    if not re.match(PUBLIC_ID_RE_TEMPLATE.format(user_id=re.escape(str(user.id))), data.public_id):
        raise HTTPException(status_code=403, detail="Invalid upload id")
    pid = data.public_id
    try:
        res = await storage.get_video_resource(pid)
    except cld_exc.NotFound:
        raise HTTPException(status_code=422, detail="Upload not found, upload the file first")
    except Exception:
        log.warning("cloudinary resource lookup failed", exc_info=True)
        raise HTTPException(status_code=502, detail="Storage service unavailable")

    duration = res.get("duration") or (res.get("video_metadata") or {}).get("duration")
    problem = None
    if (res.get("bytes") or 0) > storage.REEL_MAX_BYTES:
        problem = "Video is larger than 50 MB"
    elif res.get("format") not in storage.REEL_FORMATS:
        problem = "Only mp4 and mov videos are allowed"
    elif duration is None:
        problem = "Could not read video duration"
    elif not storage.REEL_MIN_DURATION_SEC <= float(duration) <= storage.REEL_MAX_DURATION_SEC:
        problem = "Video must be between 5 seconds and 3 minutes"
    if problem:
        await _discard(pid)
        raise HTTPException(status_code=422, detail=problem)

    reel = Reel(contributor_id=user.id, title=data.title, description=data.description,
                video_url=res["secure_url"], thumbnail_url=storage.build_thumbnail_url(pid),
                duration_sec=round(float(duration)), status="pending_review",
                crop_tags=data.crop_tags, topic_tags=data.topic_tags, cloudinary_public_id=pid)
    db.add(reel)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="This upload was already submitted")
    reel_id = reel.id
    await db.commit()
    try:
        await storage.trigger_playback_derivative(pid)
    except Exception:
        log.warning("eager derivative trigger failed for %s", pid, exc_info=True)
    return await _one(db, user, reel_id, owner=True)


async def my_reels(db: AsyncSession, user: User, status: Optional[str], cursor: Optional[str], limit: int) -> CursorPage:
    q = _reel_sel().where(Reel.contributor_id == user.id)
    if status:
        q = q.where(Reel.status == status)
    return await _keyset_page(db, user, q, limit, cursor, owner=True)


async def update_reel(db: AsyncSession, user: User, reel_id, data: ReelUpdate) -> ReelOwnerView:
    reel = await _get_reel(db, reel_id)
    _owned(reel, user, allow_admin=False)
    if reel.status != "pending_review":
        raise HTTPException(status_code=409, detail="Only videos awaiting review can be edited")
    for f in data.model_fields_set:
        setattr(reel, f, getattr(data, f))
    if not reel.crop_tags and not reel.topic_tags:
        raise HTTPException(status_code=422, detail="At least one tag is required")
    await db.flush()
    return await _one(db, user, reel_id, owner=True)


async def delete_reel(db: AsyncSession, user: User, reel_id) -> None:
    reel = await _get_reel(db, reel_id)
    _owned(reel, user, allow_admin=True)
    pid = reel.cloudinary_public_id
    await db.delete(reel)
    await db.commit()  # commit first: never destroy the asset while the row might still be live
    if pid:
        await _discard(pid)
    await _invalidate_trending()


# --- moderation --------------------------------------------------------------

async def moderation_queue(db: AsyncSession, user: User, cursor: Optional[str], limit: int) -> CursorPage:
    q = _reel_sel().where(Reel.status == "pending_review")
    return await _keyset_page(db, user, q, limit, cursor, asc=True, owner=True)


async def approve(db: AsyncSession, admin: User, reel_id) -> ReelOwnerView:
    reel = await _get_reel(db, reel_id, lock=True)
    if reel.status != "pending_review":
        raise HTTPException(status_code=409, detail="Reel is not awaiting review")
    reel.status, reel.reviewed_at, reel.reviewed_by = "active", func.now(), admin.id
    _notify(db, reel.contributor_id, "reel_approved", "Your video is live",
            f'"{reel.title}" was approved and is now visible to farmers.', {"reel_id": str(reel.id)})
    await db.flush()
    await _invalidate_trending()
    return await _one(db, admin, reel_id, owner=True)


async def reject(db: AsyncSession, admin: User, reel_id, reason: Optional[str]) -> ReelOwnerView:
    reel = await _get_reel(db, reel_id, lock=True)
    if reel.status == "rejected":
        raise HTTPException(status_code=409, detail="Reel is already rejected")
    reel.status, reel.rejection_reason, reel.reviewed_at, reel.reviewed_by = "rejected", reason, func.now(), admin.id
    contributor_id, pid = reel.contributor_id, reel.cloudinary_public_id
    _notify(db, contributor_id, "reel_rejected", "Your video was not approved",
            f'"{reel.title}" was rejected: {reason}' if reason else f'"{reel.title}" did not meet our guidelines.',
            {"reel_id": str(reel.id)})
    await db.flush()
    n = (await db.execute(select(func.count()).where(
        Reel.contributor_id == contributor_id, Reel.status == "rejected",
        Reel.reviewed_at >= func.now() - text("interval '30 days'")))).scalar()
    if n == SUSPEND_AFTER_REJECTIONS:  # exactly, so rejections 4, 5... don't repeat the message
        _notify(db, contributor_id, "contributor_suspended", "Uploads paused",
                "Uploads paused for 30 days after 3 rejected videos.", {})
    await db.commit()  # commit first, then destroy the asset
    if pid:
        await _discard(pid)
    await _invalidate_trending()
    return await _one(db, admin, reel_id, owner=True)


async def cleanup_orphans(db: AsyncSession) -> dict:
    # ponytail: manual trigger; wire a Vercel cron + CRON_SECRET when upload volume justifies it
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    scanned = deleted = 0
    cursor = None
    for _ in range(4):  # up to ~2,000 assets per call
        page = await storage.list_reel_assets(cursor)
        assets = [a for a in page.get("resources", [])
                  if datetime.fromisoformat(a["created_at"].replace("Z", "+00:00")) < cutoff]
        scanned += len(page.get("resources", []))
        pids = [a["public_id"] for a in assets]
        status_by_pid = dict((await db.execute(
            select(Reel.cloudinary_public_id, Reel.status).where(Reel.cloudinary_public_id.in_(pids)))).all()) if pids else {}
        for pid in pids:
            if status_by_pid.get(pid, "orphan") in ("orphan", "rejected"):
                try:
                    await storage.destroy_video(pid)
                    deleted += 1
                except Exception:
                    log.warning("orphan destroy failed for %s", pid, exc_info=True)
        cursor = page.get("next_cursor")
        if not cursor:
            break
    return {"deleted": deleted, "scanned": scanned}


# --- analytics ---------------------------------------------------------------

async def reel_analytics(db: AsyncSession, user: User, reel_id) -> ReelAnalytics:
    reel = await _get_reel(db, reel_id)
    _owned(reel, user, allow_admin=True)
    plays, avg, done = (await db.execute(select(
        func.coalesce(func.sum(ReelView.play_count), 0), func.coalesce(func.avg(ReelView.max_watch_pct), 0),
        func.coalesce(func.avg(case((ReelView.max_watch_pct >= 90, 1), else_=0)), 0))
        .where(ReelView.reel_id == reel_id))).one()
    return ReelAnalytics(reel_id=reel_id, unique_viewers=reel.view_count, total_plays=int(plays),
                         avg_watch_pct=round(float(avg), 1), completion_rate=round(float(done), 3),
                         like_count=reel.like_count, save_count=reel.save_count,
                         share_count=reel.share_count, comment_count=reel.comment_count)


async def platform_analytics(db: AsyncSession) -> PlatformAnalytics:
    try:
        raw = await rds.cache_get(rds.REELS_ADMIN_ANALYTICS_KEY)
        if raw:
            return PlatformAnalytics(**json.loads(raw))
    except Exception:
        log.warning("analytics cache read failed", exc_info=True)

    by_status = dict((await db.execute(select(Reel.status, func.count()).group_by(Reel.status))).all())
    t = (await db.execute(select(
        func.coalesce(func.sum(Reel.view_count), 0), func.coalesce(func.sum(Reel.like_count), 0),
        func.coalesce(func.sum(Reel.save_count), 0), func.coalesce(func.sum(Reel.share_count), 0),
        func.coalesce(func.sum(Reel.comment_count), 0)))).one()
    plays, avg = (await db.execute(select(func.coalesce(func.sum(ReelView.play_count), 0),
                                          func.coalesce(func.avg(ReelView.max_watch_pct), 0)))).one()
    eng = Reel.like_count + 2 * Reel.save_count + 2 * Reel.share_count
    top_reels = [{"id": str(r.id), "title": r.title, "score": r.s} for r in (await db.execute(
        select(Reel.id, Reel.title, eng.label("s")).where(Reel.status == "active").order_by(eng.desc()).limit(10)))]
    top_contrib = [{"id": str(r.id), "full_name": r.full_name, "total_likes": int(r.likes)} for r in (await db.execute(
        select(User.id, User.full_name, func.sum(Reel.like_count).label("likes"))
        .join(Reel, Reel.contributor_id == User.id).where(Reel.status == "active")
        .group_by(User.id, User.full_name).order_by(func.sum(Reel.like_count).desc()).limit(10)))]
    flagged = [{"id": str(r.id), "full_name": r.full_name, "rejections_30d": r.n} for r in (await db.execute(
        select(User.id, User.full_name, func.count().label("n"))
        .join(Reel, Reel.contributor_id == User.id)
        .where(Reel.status == "rejected", Reel.reviewed_at >= func.now() - text("interval '30 days'"))
        .group_by(User.id, User.full_name).having(func.count() >= SUSPEND_AFTER_REJECTIONS)))]
    out = PlatformAnalytics(
        reels_by_status=by_status,
        totals={"views": int(t[0]), "plays": int(plays), "likes": int(t[1]), "saves": int(t[2]),
                "shares": int(t[3]), "comments": int(t[4])},
        avg_watch_pct=round(float(avg), 1), top_reels=top_reels, top_contributors=top_contrib,
        flagged_contributors=flagged)
    try:
        await rds.cache_set(rds.REELS_ADMIN_ANALYTICS_KEY, out.model_dump_json(), rds.TTL_REELS_ADMIN_ANALYTICS)
    except Exception:
        log.warning("analytics cache write failed", exc_info=True)
    return out
